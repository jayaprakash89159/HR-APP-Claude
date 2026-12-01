"""HR Request Inbox: approve or reject employee requests that need HR, and apply what an approval means.

Each kind knows how to describe a request and what to change when it is approved
(credit comp off, deduct encashed leave and create the payroll earning, correct a
balance, record overtime, assign a shift, mark on-duty days, cancel a started leave,
confirm an employee). Leave, attendance punches and missed punches keep using the
approver-chain pages.
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils import timezone


from .self_service import fmt_days  # noqa: E402


class Refuse(Exception):
    """Raised by an approve handler to stop the approval with a message for HR."""


def _balance(employee, leave_type, year):
    from apps.leave_management.models import LeaveBalance
    bal, _ = LeaveBalance.objects.select_for_update().get_or_create(
        employee=employee, leave_type=leave_type, year=year, defaults={'entitled_days': Decimal('0')})
    return bal


# ── approve handlers ─────────────────────────────────────────────────────────

def _approve_comp_off(obj, user):
    from apps.leave_management.models import LeaveType
    lt = LeaveType.objects.filter(category='comp_off', is_active=True).first()
    if lt is None:
        raise Refuse('There is no active leave type with category "Comp Off". Create one under Leave Types first.')
    bal = _balance(obj.employee, lt, obj.worked_date.year)
    bal.entitled_days += obj.days
    bal.save(update_fields=['entitled_days'])
    return f'{fmt_days(obj.days)} day(s) added to {lt.name}.'


def _approve_encashment(obj, user):
    from apps.payroll.models import EmployeeSalary, PayrollAdjustment, PayrollPeriod
    from apps.payroll.services.policy import statutory_setting
    today = timezone.localdate()
    bal = _balance(obj.employee, obj.leave_type, today.year)
    floor = obj.leave_type.min_balance_for_encashment or Decimal('0')
    if bal.available_days - obj.days < floor:
        raise Refuse(f'Only {fmt_days(bal.available_days)} day(s) available and {fmt_days(floor)} must stay in the balance.')
    period = (PayrollPeriod.objects.filter(status='draft', year__gte=today.year)
              .exclude(year=today.year, month__lt=today.month).order_by('year', 'month').first())
    if period is None:
        raise Refuse('Create a draft payroll period for this month (Payroll Periods) so the encashment can be paid.')
    salary = (EmployeeSalary.objects.filter(employee=obj.employee, is_active=True, effective_from__lte=today)
              .order_by('-effective_from').first())
    if salary is None:
        raise Refuse('The employee has no salary record, so the encashment amount cannot be worked out.')
    setting = statutory_setting(today)
    divisor = Decimal(getattr(setting, 'leave_encashment_divisor', None) or 26)
    amount = (Decimal(salary.basic) / divisor * obj.days).quantize(Decimal('0.01'))
    bal.encashed += obj.days
    bal.save(update_fields=['encashed'])
    PayrollAdjustment.objects.create(
        employee=obj.employee, payroll_period=period, adjustment_type='other_earning', amount=amount,
        is_taxable=True, description=f'Leave encashment: {fmt_days(obj.days)} day(s) {obj.leave_type.name}',
        status='approved', created_by=user)
    obj.amount = amount
    return f'₹{amount:,.2f} added to {period.name} payroll.'


def _approve_adjustment(obj, user):
    bal = _balance(obj.employee, obj.leave_type, timezone.localdate().year)
    if bal.available_days + obj.days < 0:
        raise Refuse(f'That would make the balance negative ({fmt_days(bal.available_days)} available).')
    bal.entitled_days += obj.days
    bal.save(update_fields=['entitled_days'])
    return f'{obj.leave_type.name} balance changed by {fmt_days(obj.days, True)} day(s).'


def _approve_overtime(obj, user):
    from apps.attendance.models import Attendance
    att = Attendance.objects.filter(employee=obj.employee, date=obj.date).first()
    if att is None:
        raise Refuse('There is no attendance on that date. Overtime can only be added to a day the employee worked.')
    att.overtime_minutes = max(att.overtime_minutes or 0, obj.minutes)
    att.save(update_fields=['overtime_minutes'])
    note = '' if att.approval_status == 'approved' else ' The punch itself is still waiting for approval.'
    return f'{obj.minutes} overtime minutes recorded on {obj.date:%d %b}.{note}'


def _approve_shift_change(obj, user):
    from apps.shifts.models import EmployeeShiftAssignment
    if obj.to_date is None:
        (EmployeeShiftAssignment.objects.filter(employee=obj.employee, is_active=True, effective_to__isnull=True,
                                                effective_from__lt=obj.from_date)
         .update(effective_to=obj.from_date - timedelta(days=1)))
    EmployeeShiftAssignment.objects.create(employee=obj.employee, shift=obj.requested_shift, effective_from=obj.from_date,
                                           effective_to=obj.to_date, assigned_by=user, is_active=True)
    obj.hr_approved, obj.hr_approved_by, obj.hr_approved_at = True, user, timezone.now()
    span = f'{obj.from_date:%d %b}' + (f' to {obj.to_date:%d %b}' if obj.to_date else ' onwards')
    return f'{obj.requested_shift.name} assigned from {span}.'


def _approve_on_duty(obj, user):
    from apps.attendance.models import Attendance
    day, marked = obj.from_date, 0
    while day <= obj.to_date:
        att, created = Attendance.objects.get_or_create(
            employee=obj.employee, date=day, defaults={'status': 'on_duty', 'approval_status': 'approved',
                                                        'approved_by': user, 'approved_at': timezone.now()})
        if not created and not (att.approval_status == 'approved' and att.status in ('present', 'late_mark')):
            att.status, att.approval_status, att.approved_by, att.approved_at = 'on_duty', 'approved', user, timezone.now()
            att.save(update_fields=['status', 'approval_status', 'approved_by', 'approved_at'])
        marked += 1
        day += timedelta(days=1)
    obj.hr_approved, obj.hr_approved_by, obj.hr_approved_at = True, user, timezone.now()
    return f'{marked} day(s) marked On Duty in attendance.'


def _approve_sto(obj, user):
    obj.approved_by, obj.approved_at = user, timezone.now()
    return ''


def _approve_leave_cancellation(obj, user):
    from apps.leave_management.views import adjust_leave_balance
    app = obj.leave_application
    if app.status == 'approved':
        adjust_leave_balance(app, -app.total_days)
    app.status, app.cancelled_at, app.cancellation_reason = 'cancelled', timezone.now(), obj.reason
    app.save(update_fields=['status', 'cancelled_at', 'cancellation_reason', 'updated_at'])
    return f'Leave {app.application_number} cancelled and {fmt_days(app.total_days)} day(s) returned.'


def _approve_confirmation(obj, user):
    emp = obj.employee
    if not emp.confirmation_date:
        emp.confirmation_date = timezone.localdate()
        emp.save(update_fields=['confirmation_date', 'updated_at'])
    return f'{emp.get_full_name()} confirmed from {emp.confirmation_date:%d %b %Y}.'


def _approve_reimbursement(obj, user):
    from apps.payroll.models import PayrollAdjustment, PayrollPeriod
    today = timezone.localdate()
    period = (PayrollPeriod.objects.filter(status='draft', year__gte=today.year)
              .exclude(year=today.year, month__lt=today.month).order_by('year', 'month').first())
    if period is None:
        raise Refuse('Create a draft payroll period for this month (Payroll Periods) so the claim can be paid.')
    PayrollAdjustment.objects.create(
        employee=obj.employee, payroll_period=period, adjustment_type='reimbursement', amount=obj.amount,
        is_taxable=False, description=f'Reimbursement: {obj.get_claim_type_display()} {obj.expense_date:%d %b %Y}',
        status='approved', created_by=user)
    return f'₹{obj.amount:,.2f} added to {period.name} payroll.'


def _model(label):
    from django.apps import apps
    return apps.get_model(label)


KINDS = {
    'comp_off': {'label': 'Comp Off', 'model': 'leave_management.CompOffRequest', 'approve': _approve_comp_off,
                 'detail': lambda o: f'Worked {o.worked_date:%d %b %Y} · {fmt_days(o.days)} day(s) · {o.reason}'},
    'encashment': {'label': 'Leave Encashment', 'model': 'leave_management.LeaveEncashmentRequest', 'approve': _approve_encashment,
                   'detail': lambda o: f'{fmt_days(o.days)} day(s) {o.leave_type.name}' + (f' · {o.reason}' if o.reason else '')},
    'leave_adjustment': {'label': 'Leave Adjustment', 'model': 'leave_management.LeaveAdjustmentRequest', 'approve': _approve_adjustment,
                         'detail': lambda o: f'{o.leave_type.name} {fmt_days(o.days, True)} day(s) · {o.reason}'},
    'leave_cancellation': {'label': 'Leave Cancellation', 'model': 'leave_management.LeaveCancellation',
                           'approve': _approve_leave_cancellation, 'employee': 'leave_application__employee',
                           'remarks_field': 'remarks',
                           'detail': lambda o: f'{o.leave_application.leave_type.name} {o.leave_application.from_date:%d %b}–{o.leave_application.to_date:%d %b} (already started) · {o.reason}'},
    'overtime': {'label': 'Overtime', 'model': 'attendance.OvertimeRequest', 'approve': _approve_overtime,
                 'detail': lambda o: f'{o.date:%d %b %Y} · {o.minutes / 60:g} hour(s) · {o.reason}'},
    'shift_change': {'label': 'Shift Change', 'model': 'shifts.ShiftChangeRequest', 'approve': _approve_shift_change,
                     'remarks_field': 'hr_remarks', 'reviewed': False,
                     'detail': lambda o: f'{(o.current_shift.name + " → ") if o.current_shift_id else ""}{o.requested_shift.name} · from {o.from_date:%d %b}' + (f' to {o.to_date:%d %b}' if o.to_date else ' (permanent)') + f' · {o.reason}'},
    'on_duty': {'label': 'On Duty', 'model': 'attendance.ODApplication', 'approve': _approve_on_duty,
                'remarks_field': 'hr_remarks', 'reviewed': False,
                'detail': lambda o: f'{o.from_date:%d %b} – {o.to_date:%d %b} · {o.get_od_type_display()} · {o.client_name or o.location or ""} · {o.reason}'},
    'short_time_off': {'label': 'Short Time Off', 'model': 'attendance.ShortTimeOff', 'approve': _approve_sto,
                       'remarks_field': 'remarks', 'reviewed': False,
                       'detail': lambda o: f'{o.date:%d %b %Y} · {o.from_time:%H:%M}–{o.to_time:%H:%M} ({o.duration_minutes} min) · {o.reason}'},
    'reimbursement': {'label': 'Reimbursement', 'model': 'employees.ReimbursementClaim', 'approve': _approve_reimbursement,
                      'detail': lambda o: f'{o.get_claim_type_display()} · {o.expense_date:%d %b %Y} · ₹{o.amount:,.2f} · {o.description}'},
    'confirmation': {'label': 'Confirmation', 'model': 'employees.SelfServiceRequest', 'approve': _approve_confirmation,
                     'filter': {'request_type': 'confirmation'},
                     'detail': lambda o: o.message or 'Requested confirmation'},
}


def _queryset(kind):
    k = KINDS[kind]
    qs = _model(k['model']).objects.filter(status='pending', **k.get('filter', {}))
    return qs.select_related(k.get('employee', 'employee'))


def _employee(kind, obj):
    return obj.leave_application.employee if kind == 'leave_cancellation' else obj.employee


def pending_counts():
    return {kind: _queryset(kind).count() for kind in KINDS}


def decide(kind, obj, user, decision, remarks=''):
    """Approve or reject one request. Returns a message; raises Refuse to stop."""
    k = KINDS[kind]
    with transaction.atomic():
        obj = type(obj).objects.select_for_update().get(pk=obj.pk)
        if obj.status != 'pending':
            raise Refuse('This request has already been decided.')
        result = ''
        if decision == 'approved':
            result = k['approve'](obj, user) or ''
        obj.status = decision
        setattr(obj, k.get('remarks_field', 'review_remarks'), remarks)
        if k.get('reviewed', True):
            obj.reviewed_by, obj.reviewed_at = user, timezone.now()
        obj.save()
    emp = _employee(kind, obj)
    if emp.user_id:
        from apps.notifications.models import Notification
        Notification.objects.create(user=emp.user, notification_type='general',
                                    title=f'{k["label"]} request {decision}',
                                    message=(result if decision == 'approved' else remarks) or f'Your request was {decision}.',
                                    link='/me/requests/')
    return result


@login_required
def inbox(request):
    if not getattr(request.user, 'can_manage_employees', False):
        raise PermissionDenied('HR access required.')
    if request.method == 'POST':
        kind, pk, decision = request.POST.get('kind'), request.POST.get('pk'), request.POST.get('decision')
        if kind in KINDS and decision in ('approved', 'rejected'):
            obj = _model(KINDS[kind]['model']).objects.filter(pk=pk).first()
            if obj is None:
                messages.error(request, 'That request no longer exists.')
            elif _employee(kind, obj).user_id == request.user.id:
                messages.error(request, 'You cannot decide your own request.')
            else:
                try:
                    note = decide(kind, obj, request.user, decision, request.POST.get('remarks', '').strip())
                    messages.success(request, f'{KINDS[kind]["label"]} request {decision}. {note}'.strip())
                except Refuse as exc:
                    messages.error(request, str(exc))
        return redirect(f'/manage/requests/?kind={kind}')
    counts = pending_counts()
    kind = request.GET.get('kind') or next((k for k, n in counts.items() if n), 'comp_off')
    if kind not in KINDS:
        kind = 'comp_off'
    rows = []
    for obj in _queryset(kind).order_by('created_at')[:300]:
        emp = _employee(kind, obj)
        rows.append({'pk': obj.pk, 'name': emp.get_full_name(), 'code': emp.employee_code,
                     'detail': KINDS[kind]['detail'](obj), 'when': obj.created_at, 'own': emp.user_id == request.user.id})
    tabs = [{'key': k, 'label': v['label'], 'count': counts[k]} for k, v in KINDS.items()]
    return render(request, 'hr_admin/request_inbox.html', {'tabs': tabs, 'kind': kind, 'label': KINDS[kind]['label'],
                                                           'rows': rows, 'total': sum(counts.values())})
