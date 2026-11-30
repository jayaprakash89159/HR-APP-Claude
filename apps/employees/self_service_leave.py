"""Leave and Time menu pages: leave register and rules, planner, cancellations,
comp off, encashment, balance adjustment, overtime and shift change."""
import calendar
from datetime import date, timedelta
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.db.models import Q
from django.http import Http404
from django.shortcuts import redirect
from django.utils import timezone

from .self_service import fmt_days, _hr_users, _notify, _section, _style_form, self_required

DATE = lambda: forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}))  # noqa: E731


def _status_items(qs, describe):
    return [{'detail': describe(o), 'status': o.status, 'when': o.created_at,
             'cancel': o.pk if o.status == 'pending' else None} for o in qs]


# ── My Info ──────────────────────────────────────────────────────────────────

@self_required
def leave_register(request):
    from apps.leave_management.models import (CompOffRequest, LeaveAdjustmentRequest, LeaveApplication, LeaveBalance,
                                              LeaveEncashmentRequest)
    emp = request.employee
    year = int(request.GET.get('year') or timezone.localdate().year)
    balances = LeaveBalance.objects.filter(employee=emp, year=year).select_related('leave_type').order_by('leave_type__name')
    tx = []
    for a in LeaveApplication.objects.filter(employee=emp, status='approved', from_date__year=year).select_related('leave_type'):
        tx.append({'date': a.from_date, 'type': a.leave_type.name, 'what': f'Leave taken {a.from_date:%d %b}–{a.to_date:%d %b}', 'days': -a.total_days})
    for c in CompOffRequest.objects.filter(employee=emp, status='approved', worked_date__year=year):
        tx.append({'date': c.worked_date, 'type': 'Comp Off', 'what': f'Comp off for working {c.worked_date:%d %b}', 'days': c.days})
    for e in LeaveEncashmentRequest.objects.filter(employee=emp, status='approved', created_at__year=year).select_related('leave_type'):
        tx.append({'date': e.created_at.date(), 'type': e.leave_type.name, 'what': 'Encashed' + (f' (₹{e.amount:,.0f})' if e.amount else ''), 'days': -e.days})
    for j in LeaveAdjustmentRequest.objects.filter(employee=emp, status='approved', created_at__year=year).select_related('leave_type'):
        tx.append({'date': j.created_at.date(), 'type': j.leave_type.name, 'what': f'Adjustment: {j.reason[:60]}', 'days': j.days})
    tx.sort(key=lambda t: t['date'], reverse=True)
    years = sorted({year, timezone.localdate().year, timezone.localdate().year - 1}, reverse=True)
    return _section(request, 'self_service/leave_register.html', balances=balances, tx=tx, year=year, years=years)


@self_required
def leave_rules(request):
    from apps.leave_management.models import LeaveType
    types = LeaveType.objects.filter(is_active=True).order_by('name')
    return _section(request, 'self_service/leave_rules.html', types=types)


# ── Planner ──────────────────────────────────────────────────────────────────

class PlanForm(forms.Form):
    from_date = DATE()
    to_date = DATE()
    leave_type = forms.ModelChoiceField(queryset=None, required=False, empty_label='Not decided')
    note = forms.CharField(max_length=255, required=False)

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        from apps.leave_management.models import LeaveType
        self.fields['leave_type'].queryset = LeaveType.objects.filter(is_active=True)

    def clean(self):
        d = super().clean()
        if d.get('from_date') and d.get('to_date') and d['from_date'] > d['to_date']:
            self.add_error('to_date', 'To date must be on or after the from date.')
        if d.get('from_date') and d['from_date'] < timezone.localdate():
            self.add_error('from_date', 'Plans are for future dates.')
        return d


@self_required
def planner_add(request):
    from apps.leave_management.models import LeavePlan
    form = _style_form(PlanForm(request.POST or None))
    if request.method == 'POST' and form.is_valid():
        d = form.cleaned_data
        LeavePlan.objects.create(employee=request.employee, **d)
        messages.success(request, 'Added to your leave planner. Apply for the leave when you are ready.')
        return redirect(f'/me/leave/planner/?month={d["from_date"]:%Y-%m}')
    return _section(request, 'self_service/form.html', title='Add planned leave', form=form, back='/me/leave/planner/',
                    crumb='Leave Planner', note='A plan is only a note for you and your team. It is not a leave application.')


@self_required
def planner_view(request):
    from apps.leave_management.models import HolidayCalendar, LeaveApplication, LeavePlan
    from apps.employees.models import Employee
    emp = request.employee
    if request.method == 'POST' and request.POST.get('delete'):
        LeavePlan.objects.filter(employee=emp, pk=request.POST['delete']).delete()
        messages.success(request, 'Plan removed.')
        return redirect(request.get_full_path())
    today = timezone.localdate()
    try:
        y, m = map(int, (request.GET.get('month') or f'{today:%Y-%m}').split('-'))
        first = date(y, m, 1)
    except ValueError:
        first = today.replace(day=1)
    last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    team_ids = list(Employee.objects.filter(reporting_manager_id=emp.reporting_manager_id, status='active')
                    .exclude(id=emp.id).values_list('id', flat=True)) if emp.reporting_manager_id else []
    marks = {}

    def add(d1, d2, label, kind):
        d = max(d1, first)
        while d <= min(d2, last):
            marks.setdefault(d, []).append({'label': label, 'kind': kind})
            d += timedelta(days=1)
    plans = list(LeavePlan.objects.filter(employee=emp, to_date__gte=first, from_date__lte=last).select_related('leave_type'))
    for p in plans:
        add(p.from_date, p.to_date, 'Planned' + (f' · {p.leave_type.code}' if p.leave_type_id else ''), 'plan')
    for a in LeaveApplication.objects.filter(employee=emp, status__in=('pending', 'approved'), to_date__gte=first,
                                             from_date__lte=last).select_related('leave_type'):
        add(a.from_date, a.to_date, f'{a.leave_type.code} {a.status}', 'mine' if a.status == 'approved' else 'pending')
    for a in LeaveApplication.objects.filter(employee_id__in=team_ids, status='approved', to_date__gte=first,
                                             from_date__lte=last).select_related('employee'):
        add(a.from_date, a.to_date, a.employee.first_name.title() + ' on leave', 'team')
    for p in LeavePlan.objects.filter(employee_id__in=team_ids, to_date__gte=first, from_date__lte=last).select_related('employee'):
        add(p.from_date, p.to_date, p.employee.first_name.title() + ' plans leave', 'team')
    for h in HolidayCalendar.objects.filter(date__range=(first, last), is_active=True):
        add(h.date, h.date, h.name, 'holiday')
    weeks, d = [], first - timedelta(days=first.weekday())
    while d <= last or d.weekday() != 0:
        week = []
        for _ in range(7):
            week.append({'date': d, 'in_month': d.month == first.month, 'today': d == today, 'marks': marks.get(d, [])})
            d += timedelta(days=1)
        weeks.append(week)
    prev_m = (first - timedelta(days=1)).strftime('%Y-%m')
    next_m = (last + timedelta(days=1)).strftime('%Y-%m')
    return _section(request, 'self_service/planner.html', weeks=weeks, month=first, prev_m=prev_m, next_m=next_m,
                    plans=plans)


# ── Leave cancellation ───────────────────────────────────────────────────────

@self_required
def leave_cancel(request):
    from apps.leave_management.models import LeaveApplication, LeaveCancellation
    from apps.leave_management.views import adjust_leave_balance
    emp, today = request.employee, timezone.localdate()
    if request.method == 'POST':
        app = LeaveApplication.objects.filter(employee=emp, pk=request.POST.get('pk'), status__in=('pending', 'approved')).first()
        reason = request.POST.get('reason', '').strip()
        if app is None:
            messages.error(request, 'That leave cannot be cancelled.')
        elif app.status == 'approved' and app.from_date <= today:
            if not reason:
                messages.error(request, 'Give a reason; leave that has started is cancelled by HR.')
            elif LeaveCancellation.objects.filter(leave_application=app, status='pending').exists():
                messages.error(request, 'A cancellation request for this leave is already waiting for HR.')
            else:
                LeaveCancellation.objects.create(leave_application=app, reason=reason)
                _notify(_hr_users(), 'Leave cancellation request', f'{emp.get_full_name()} asked to cancel leave {app.application_number}.', '/manage/requests/?kind=leave_cancellation')
                messages.success(request, 'This leave has started, so your cancellation was sent to HR.')
        else:
            if app.status == 'approved':
                adjust_leave_balance(app, -app.total_days)
            app.status, app.cancelled_at, app.cancellation_reason = 'cancelled', timezone.now(), reason
            app.save(update_fields=['status', 'cancelled_at', 'cancellation_reason', 'updated_at'])
            messages.success(request, f'Leave cancelled{" and the days returned to your balance" if app.total_days else ""}.')
        return redirect('/me/leave/cancel/')
    apps = (LeaveApplication.objects.filter(employee=emp, status__in=('pending', 'approved'), to_date__gte=today - timedelta(days=60))
            .select_related('leave_type').order_by('from_date'))
    pending_cancel = set(LeaveCancellation.objects.filter(leave_application__employee=emp, status='pending')
                         .values_list('leave_application_id', flat=True))
    rows = [{'app': a, 'started': a.status == 'approved' and a.from_date <= today, 'requested': a.id in pending_cancel}
            for a in apps]
    return _section(request, 'self_service/leave_cancel.html', rows=rows)


# ── Simple requests: comp off, encashment, adjustment, overtime, shift change ─

class CompOffForm(forms.Form):
    worked_date = DATE()
    days = forms.ChoiceField(choices=[('1', 'Full day'), ('0.5', 'Half day')])
    reason = forms.CharField(widget=forms.Textarea, help_text='e.g. Worked on Sunday for the client go-live')

    def clean_worked_date(self):
        d = self.cleaned_data['worked_date']
        today = timezone.localdate()
        if d > today:
            raise forms.ValidationError('You can claim comp off only for a day you have already worked.')
        if d < today - timedelta(days=60):
            raise forms.ValidationError('Comp off must be claimed within 60 days.')
        return d


class EncashForm(forms.Form):
    leave_type = forms.ModelChoiceField(queryset=None)
    days = forms.DecimalField(min_value=Decimal('0.5'), max_digits=5, decimal_places=1)
    reason = forms.CharField(widget=forms.Textarea, required=False)

    def __init__(self, employee, *a, **kw):
        super().__init__(*a, **kw)
        from apps.leave_management.models import LeaveType
        self.employee = employee
        self.fields['leave_type'].queryset = LeaveType.objects.filter(is_active=True, is_encashable=True)
        self.fields['leave_type'].help_text = 'Only leave types HR allows to be encashed are listed.'

    def clean(self):
        d = super().clean()
        lt, days = d.get('leave_type'), d.get('days')
        if lt and days:
            from apps.leave_management.models import LeaveBalance
            bal = LeaveBalance.objects.filter(employee=self.employee, leave_type=lt, year=timezone.localdate().year).first()
            available = bal.available_days if bal else Decimal('0')
            floor = lt.min_balance_for_encashment or Decimal('0')
            if days > available - floor:
                self.add_error('days', f'You can encash up to {fmt_days(max(available - floor, 0))} day(s): {fmt_days(available)} available, {fmt_days(floor)} must remain.')
        return d


class AdjustForm(forms.Form):
    leave_type = forms.ModelChoiceField(queryset=None)
    days = forms.DecimalField(max_digits=5, decimal_places=1, help_text='Positive to add days, negative to remove, e.g. 2 or -1')
    reason = forms.CharField(widget=forms.Textarea, help_text='Explain what is wrong with the balance.')

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        from apps.leave_management.models import LeaveType
        self.fields['leave_type'].queryset = LeaveType.objects.filter(is_active=True)

    def clean_days(self):
        v = self.cleaned_data['days']
        if v == 0:
            raise forms.ValidationError('Enter a number of days other than 0.')
        return v


class OTForm(forms.Form):
    date = DATE()
    hours = forms.DecimalField(min_value=Decimal('0.5'), max_value=Decimal('12'), max_digits=4, decimal_places=1)
    reason = forms.CharField(widget=forms.Textarea)

    def clean_date(self):
        d = self.cleaned_data['date']
        if d > timezone.localdate():
            raise forms.ValidationError('Claim overtime after you have worked it.')
        return d


class ShiftForm(forms.Form):
    requested_shift = forms.ModelChoiceField(queryset=None, label='New shift')
    from_date = DATE()
    to_date = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}), required=False,
                              help_text='Leave empty for a permanent change.')
    reason = forms.CharField(widget=forms.Textarea)

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        from apps.shifts.models import Shift
        self.fields['requested_shift'].queryset = Shift.objects.filter(is_active=True)

    def clean(self):
        d = super().clean()
        if d.get('from_date') and d['from_date'] < timezone.localdate():
            self.add_error('from_date', 'Choose today or a later date.')
        if d.get('from_date') and d.get('to_date') and d['to_date'] < d['from_date']:
            self.add_error('to_date', 'To date must be on or after the from date.')
        return d


def _cancel_pending(request, model, emp, url):
    obj = model.objects.filter(employee=emp, pk=request.POST.get('cancel'), status='pending').first()
    if obj:
        obj.status = 'cancelled'
        obj.save(update_fields=['status'])
        messages.success(request, 'Request cancelled.')
    else:
        messages.error(request, 'Only your own pending requests can be cancelled.')
    return redirect(url)


@self_required
def simple_request(request, kind):
    from apps.attendance.models import OvertimeRequest
    from apps.leave_management.models import CompOffRequest, LeaveAdjustmentRequest, LeaveEncashmentRequest
    from apps.shifts.models import ShiftChangeRequest, current_shift
    emp = request.employee
    url = request.path
    spec = {
        'comp-off': (CompOffRequest, 'Comp Off', 'Claim a day off for working on a holiday or weekly off.', CompOffForm,
                     lambda o: f'Worked {o.worked_date:%d %b %Y} · {fmt_days(o.days)} day(s)', 'comp_off'),
        'encashment': (LeaveEncashmentRequest, 'Leave Encashment', 'Convert unused leave into pay.', EncashForm,
                       lambda o: f'{fmt_days(o.days)} day(s) {o.leave_type.name}' + (f' · ₹{o.amount:,.0f}' if o.amount else ''), 'encashment'),
        'adjustment': (LeaveAdjustmentRequest, 'Leave Adjustment', 'Ask HR to correct your leave balance.', AdjustForm,
                       lambda o: f'{o.leave_type.name} {fmt_days(o.days, True)} day(s)', 'leave_adjustment'),
        'overtime': (OvertimeRequest, 'Overtime', 'Claim extra hours you worked. Approved overtime is paid with salary.', OTForm,
                     lambda o: f'{o.date:%d %b %Y} · {o.minutes / 60:g} hour(s)', 'overtime'),
        'shift-change': (ShiftChangeRequest, 'Shift Change', 'Ask to work a different shift, for some days or permanently.', ShiftForm,
                         lambda o: f'{o.requested_shift.name} from {o.from_date:%d %b}' + (f' to {o.to_date:%d %b}' if o.to_date else ' (permanent)'), 'shift_change'),
    }.get(kind)
    if spec is None:
        raise Http404
    model, title, intro, Form, describe, inbox_kind = spec
    if request.method == 'POST' and request.POST.get('cancel'):
        return _cancel_pending(request, model, emp, url)
    form = Form(emp, request.POST or None) if Form is EncashForm else Form(request.POST or None)
    _style_form(form)
    if request.method == 'POST' and form.is_valid():
        d = form.cleaned_data
        if kind == 'comp-off':
            model.objects.create(employee=emp, worked_date=d['worked_date'], days=Decimal(d['days']), reason=d['reason'])
        elif kind == 'encashment':
            model.objects.create(employee=emp, leave_type=d['leave_type'], days=d['days'], reason=d['reason'])
        elif kind == 'adjustment':
            model.objects.create(employee=emp, leave_type=d['leave_type'], days=d['days'], reason=d['reason'])
        elif kind == 'overtime':
            model.objects.create(employee=emp, date=d['date'], minutes=int(d['hours'] * 60), reason=d['reason'])
        else:
            model.objects.create(employee=emp, current_shift=current_shift(emp, d['from_date']), requested_shift=d['requested_shift'],
                                 from_date=d['from_date'], to_date=d['to_date'], reason=d['reason'])
        _notify(_hr_users(), f'{title} request', f'{emp.get_full_name()} ({emp.employee_code}) raised a {title.lower()} request.',
                f'/manage/requests/?kind={inbox_kind}')
        messages.success(request, f'{title} request sent to HR.')
        return redirect(url)
    items = _status_items(model.objects.filter(employee=emp).order_by('-created_at')[:30], describe)
    extra = None
    if kind == 'shift-change':
        s = current_shift(emp)
        extra = f'Your current shift: {s.name} ({s.start_time:%H:%M}–{s.end_time:%H:%M})' if s else 'You have no shift assigned yet.'
    return _section(request, 'self_service/time_request.html', title=title, intro=intro, form=form, items=items,
                    cancellable=True, extra=extra, section_label='Leave' if kind in ('comp-off', 'encashment', 'adjustment') else 'Time')


@self_required
def od_cancel(request):
    from apps.attendance.models import ODApplication
    emp = request.employee
    if request.method == 'POST':
        return _cancel_pending(request, ODApplication, emp, request.path)
    items = _status_items(ODApplication.objects.filter(employee=emp).order_by('-created_at')[:50],
                          lambda o: f'{o.from_date:%d %b} – {o.to_date:%d %b} · {o.get_od_type_display()}')
    return _section(request, 'self_service/cancel_list.html', title='Outdoor Duty Cancellation', items=items,
                    apply_url='/me/time/on-duty/', section_label='Leave')
