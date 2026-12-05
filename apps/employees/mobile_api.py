"""Mobile app API (Spine-style home, Self Service, Quick Info, Applications, Approvals).

The server describes each screen, so the app stays small and always matches the
web portal's rules:

  GET  /api/v1/m/home/                 home tiles (Applications + View) and profile
  GET  /api/v1/m/grid/<key>/           tile grid: self_service, quick_info
  GET  /api/v1/m/page/<key>/           read-only page made of blocks
  GET  /api/v1/m/form/<kind>/[?pk=]    form description (fields, choices, initial values, history)
  POST /api/v1/m/form/<kind>/[?pk=]    submit (JSON or multipart); 400 {"errors": {...}}
  POST /api/v1/m/action/               small actions: cancel a request or a leave
  GET  /api/v1/m/approvals/            everything waiting on me
  POST /api/v1/m/approvals/            decide an HR-inbox request (others use their own endpoints)
  GET  /api/v1/m/download/<what>/      PDFs: ctc, tax, policy/<id>

Pages are {"title", "note", "blocks": [...], "actions": [...]} with block types
"fields" (label/value rows), "items" (cards, optional actions/route) and "idcard".
Routes inside responses: "page:<key>", "form:<kind>[:<pk>]", "grid:<key>",
"screen:<attendance|leave|payslips|approvals>".
"""
import io
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from django import forms
from django.contrib.auth import password_validation
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, HttpResponse
from django.utils import timezone
from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import (CompanyPolicy, EmergencyContact, Employee, EmployeeAsset, EmployeeBank, EmployeeDocument,
                     EmployeeEducation, EmployeeExperience, EmployeeFamily, EmployeeImmigration, EmployeeLanguage,
                     EmployeeSkill, EmployeeSocialProfile, EmployeeStatutory, ReimbursementClaim)
from .self_service import (EMPLOYMENT_ROWS, SINGLES, STATUTORY_VIEW, BankChangeForm, ODForm, STOForm, _display,
                           _hr_users, _mask, _model_form, _notify, fmt_days)
from .self_service_leave import CompOffForm, OTForm, ShiftForm

# ── small helpers ────────────────────────────────────────────────────────────


def _emp(user):
    return Employee.objects.select_related('designation', 'department', 'location', 'reporting_manager').filter(
        user=user).first()


def _d(value, fmt='%d %b %Y'):
    return value.strftime(fmt) if value else '—'


def _money(v):
    try:
        return f'₹{Decimal(v):,.2f}'
    except (InvalidOperation, TypeError):
        return '—'


def _t(dt):
    return timezone.localtime(dt).strftime('%H:%M') if dt else '—'


def fields_block(rows, title=None):
    return {'type': 'fields', 'title': title, 'rows': [{'label': str(l), 'value': str(v if v not in (None, '') else '—')}
                                                       for l, v in rows]}


def items_block(items, title=None, empty='Nothing here yet.'):
    return {'type': 'items', 'title': title, 'items': items, 'empty': empty}


def item(title, subtitle='', lines=(), status=None, route=None, actions=None):
    out = {'title': str(title), 'subtitle': str(subtitle or ''), 'lines': [str(x) for x in lines if x]}
    if status:
        out['status'] = str(status)
    if route:
        out['route'] = route
    if actions:
        out['actions'] = actions
    return out


def cancel_action(kind, pk, label='Cancel request', needs_reason=False, confirm='Cancel this request?'):
    return {'label': label, 'style': 'danger', 'confirm': confirm, 'needs_reason': needs_reason,
            'post': '/api/v1/m/action/', 'body': {'action': 'cancel', 'kind': kind, 'id': str(pk)}}


def tile(key, label, icon, color, route, badge=None):
    t = {'key': key, 'label': label, 'icon': icon, 'color': color, 'route': route}
    if badge:
        t['badge'] = badge
    return t


class NoProfile(Exception):
    pass


class MobileView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def employee(self, request):
        emp = _emp(request.user)
        if emp is None:
            raise NoProfile
        return emp

    def handle_exception(self, exc):
        if isinstance(exc, NoProfile):
            return Response({'error': 'Your login is not linked to an employee record yet. Ask HR to add you '
                                      'as an employee with this email.'}, status=404)
        return super().handle_exception(exc)


# ── approvals waiting on the user ────────────────────────────────────────────

def approval_items(user):
    """Leave, punches and missed punches where the user is the approver now,
    plus HR-inbox requests for HR users."""
    from apps.attendance.models import Attendance
    from apps.leave_management.models import LeaveApplication
    from apps.workflow import approvers
    from apps.workflow.models import SwipeRequest
    from .request_inbox import KINDS, _employee, _queryset
    out = []

    def label(emp, module, level):
        stage, total = approvers.stage_at(emp, module, level)
        return stage, ('HR Team' if stage.is_hr_team and total == 1 else f'Stage {stage.number} of {total}')

    for a in (LeaveApplication.objects.filter(status='pending')
              .filter(approvers.pending_queue_q(user, 'leave', 'current_approval_level'))
              .exclude(employee__user=user).select_related('employee', 'leave_type').order_by('created_at')[:100]):
        stage, st = label(a.employee, 'leave', a.current_approval_level)
        if not approvers.can_act(user, a.employee, stage):
            continue
        out.append({'kind': 'leave', 'group': 'Leave', 'id': str(a.id), 'name': a.employee.get_full_name(),
                    'code': a.employee.employee_code, 'title': a.leave_type.name,
                    'detail': f'{_d(a.from_date, "%d %b")} – {_d(a.to_date, "%d %b %Y")} · {fmt_days(a.total_days)} day(s)',
                    'note': a.reason, 'stage': st, 'when': a.created_at.isoformat(),
                    'extra': [_leave_balance_line(a)],
                    'decide': {'method': 'PATCH', 'url': f'/api/v1/leave/applications/{a.id}/', 'field': 'status'}})
    for att in (Attendance.objects.filter(approval_status='pending')
                .filter(approvers.pending_queue_q(user, 'attendance', 'approval_level'))
                .exclude(employee__user=user).select_related('employee').order_by('date')[:100]):
        stage, st = label(att.employee, 'attendance', att.approval_level)
        if not approvers.can_act(user, att.employee, stage):
            continue
        bits = [f'In {_t(att.clock_in)}', f'Out {_t(att.clock_out)}']
        if att.late_minutes:
            bits.append(f'late {att.late_minutes} min (#{att.late_count})')
        if att.clock_in_within_geofence is False:
            bits.append('outside geo-fence')
        out.append({'kind': 'attendance', 'group': 'Attendance', 'id': str(att.id), 'name': att.employee.get_full_name(),
                    'code': att.employee.employee_code, 'title': f'Punch · {_d(att.date)}', 'detail': ' · '.join(bits),
                    'note': att.status_label, 'stage': st, 'when': att.created_at.isoformat(),
                    'extra': [x for x in (
                        f'Clock-in location {att.clock_in_latitude}, {att.clock_in_longitude}'
                        + (' (inside office geo-fence)' if att.clock_in_within_geofence else
                           ' (OUTSIDE office geo-fence)' if att.clock_in_within_geofence is False else '')
                        if att.clock_in_latitude else 'No location captured',
                        att.clock_in_address or '') if x],
                    'photos': [{'label': lbl, 'url': f.url} for lbl, f in (('Clock in', att.clock_in_selfie),
                                                                           ('Clock out', att.clock_out_selfie)) if f],
                    'decide': {'method': 'POST', 'url': f'/api/v1/attendance/{att.id}/approve/', 'field': 'decision'}})
    for sw in (SwipeRequest.objects.filter(status='pending')
               .filter(approvers.pending_queue_q(user, 'swipe_request', 'current_level'))
               .exclude(employee__user=user).select_related('employee', 'attendance').order_by('created_at')[:100]):
        stage, st = label(sw.employee, 'swipe_request', sw.current_level)
        if not approvers.can_act(user, sw.employee, stage):
            continue
        day = sw.attendance.date if sw.attendance else sw.created_at.date()
        times = ' · '.join(x for x in (f'In {_t(sw.requested_in)}' if sw.requested_in else '',
                                       f'Out {_t(sw.requested_out)}' if sw.requested_out else '') if x)
        out.append({'kind': 'swipe', 'group': 'Missed Punch', 'id': str(sw.id), 'name': sw.employee.get_full_name(),
                    'code': sw.employee.employee_code, 'title': f'Missed punch · {_d(day)}', 'detail': times,
                    'note': sw.reason, 'stage': st, 'when': sw.created_at.isoformat(),
                    'decide': {'method': 'POST', 'url': f'/api/v1/workflow/swipe-requests/{sw.id}/decision/',
                               'field': 'decision'}})
    if getattr(user, 'can_manage_employees', False):
        for kind, spec in KINDS.items():
            for obj in _queryset(kind).order_by('created_at')[:100]:
                emp = _employee(kind, obj)
                if emp.user_id == user.id:
                    continue
                out.append({'kind': kind, 'group': spec['label'], 'id': str(obj.pk), 'name': emp.get_full_name(),
                            'code': emp.employee_code, 'title': spec['label'], 'detail': spec['detail'](obj),
                            'note': '', 'stage': 'HR', 'when': obj.created_at.isoformat(),
                            'decide': {'method': 'POST', 'url': '/api/v1/m/approvals/', 'field': 'decision',
                                       'extra': {'kind': kind, 'id': str(obj.pk)}}})
    out.sort(key=lambda i: i['when'])
    return out


def _leave_balance_line(app):
    from apps.leave_management.models import LeaveBalance
    bal = LeaveBalance.objects.filter(employee=app.employee, leave_type=app.leave_type, year=app.from_date.year).first()
    if bal is None:
        return f'No {app.leave_type.name} balance set up for {app.from_date.year}'
    return f'{app.leave_type.name} balance: {fmt_days(bal.available_days)} day(s) available'


class ApprovalsView(MobileView):
    def get(self, request):
        items = approval_items(request.user)
        groups = {}
        for i in items:
            groups[i['group']] = groups.get(i['group'], 0) + 1
        return Response({'items': items, 'counts': groups, 'total': len(items)})

    def post(self, request):
        from .request_inbox import KINDS, Refuse, _employee, _model, decide
        kind, pk, decision = request.data.get('kind'), request.data.get('id'), request.data.get('decision')
        if not getattr(request.user, 'can_manage_employees', False):
            return Response({'error': 'Only HR can decide this request.'}, status=403)
        if kind not in KINDS or decision not in ('approved', 'rejected'):
            return Response({'error': 'Invalid request.'}, status=400)
        obj = _model(KINDS[kind]['model']).objects.filter(pk=pk).first()
        if obj is None:
            return Response({'error': 'That request no longer exists.'}, status=404)
        if _employee(kind, obj).user_id == request.user.id:
            return Response({'error': 'You cannot decide your own request.'}, status=403)
        try:
            note = decide(kind, obj, request.user, decision, str(request.data.get('remarks', '')).strip())
        except Refuse as exc:
            return Response({'error': str(exc)}, status=409)
        return Response({'message': f'{KINDS[kind]["label"]} request {decision}. {note}'.strip()})


# ── home and grids ───────────────────────────────────────────────────────────

APPLICATIONS = [
    # Attendance first: clocking in is the most frequent action when the app is opened.
    tile('attendance', 'Atten.', 'clock', '#0EA5E9', 'screen:attendance'),
    tile('leave', 'Leave', 'beach', '#0E7490', 'screen:leave'),
    tile('leave_cancel', 'Leave Cancellation', 'beach_cancel', '#155E75', 'page:leave_cancel'),
    tile('od', 'OD', 'walk', '#059669', 'form:od'),
    tile('comp_off', 'CO+', 'org', '#7E22CE', 'form:comp_off'),
    tile('swipe', 'Swipe', 'swipe', '#F59E0B', 'form:swipe'),
    tile('short_time_off', 'Short Time Off', 'timer', '#A3A300', 'form:short_time_off'),
    tile('shift_change', 'Shift Change', 'shift', '#475569', 'form:shift_change'),
    tile('overtime', 'Overtime', 'overtime', '#BE185D', 'form:overtime'),
    tile('reimbursement', 'Reimburse', 'receipt', '#0F766E', 'form:reimbursement'),
]


def home_payload(user):
    emp = _emp(user)
    n_approvals = len(approval_items(user))
    view = [tile('self_service', 'Self Service', 'person', '#0891B2', 'grid:self_service')]
    is_manager = bool(emp and Employee.objects.filter(reporting_manager=emp, status='active').exists())
    if is_manager:
        view.append(tile('my_team', 'My Team', 'team', '#0891B2', 'page:my_team'))
    view += [tile('my_attendance', 'My Attendance', 'calendar', '#0891B2', 'page:my_attendance'),
             tile('quick_info', 'Quick Info', 'info', '#0891B2', 'grid:quick_info'),
             tile('approvals', 'Approvals', 'approval', '#DC2626', 'screen:approvals', badge=n_approvals or None),
             tile('my_requests', 'My Requests', 'requests', '#0891B2', 'page:my_requests'),
             tile('payslips', 'Payslips', 'payslip', '#0891B2', 'screen:payslips')]
    sections = []
    if emp:
        sections.append({'title': 'Applications', 'style': 'app', 'tiles': APPLICATIONS})
    else:
        view = [t for t in view if t['key'] == 'approvals']
    sections.append({'title': 'View', 'style': 'view', 'tiles': view})
    profile = {'name': user.email, 'code': '', 'designation': user.get_role_display(), 'department': '',
               'initials': user.email[:1].upper(), 'linked': False}
    today = None
    if emp:
        from apps.attendance.models import Attendance
        profile = {'name': emp.get_full_name(), 'code': emp.employee_code,
                   'designation': emp.designation.name if emp.designation_id else '',
                   'department': emp.department.name if emp.department_id else '',
                   'initials': (emp.first_name[:1] + (emp.last_name[:1] or '')).upper(), 'linked': True}
        att = Attendance.objects.filter(employee=emp, date=timezone.localdate()).first()
        today = {'status': att.status_label if att else 'Not clocked in', 'clock_in': _t(att.clock_in) if att else '—',
                 'clock_out': _t(att.clock_out) if att else '—'}
    return {'profile': profile, 'today': today, 'sections': sections, 'approvals_pending': n_approvals,
            'notice': None if emp else 'Your login is not linked to an employee record, so only Approvals is '
                                       'available. Ask HR to add you as an employee with this email.'}


class HomeView(MobileView):
    def get(self, request):
        return Response(home_payload(request.user))


GRIDS = {
    'self_service': ('Self Service', [
        tile('employment', 'Employment', 'people', '#29A8E0', 'page:employment'),
        tile('contact', 'Contact', 'contact', '#22B573', 'page:contact'),
        tile('personal', 'Personal', 'person_edit', '#8E24AA', 'page:personal'),
        tile('statutory', 'Statutory', 'statutory', '#3F6E66', 'page:statutory'),
        tile('bank', 'Bank', 'bank', '#F9B233', 'page:bank'),
        tile('family', 'Family', 'family', '#5C6BC0', 'page:family'),
        tile('nominee', 'Nominee', 'nominee', '#C4955A', 'page:nominee'),
        tile('immigration', 'Immigration', 'passport', '#D64532', 'page:immigration'),
        tile('driving', 'Driving Licenses', 'license', '#3F7D6E', 'page:driving'),
        tile('skills', 'Skills', 'skills', '#5B4A8B', 'page:skills'),
        tile('languages', 'Languages', 'language', '#6B7A2A', 'page:languages'),
        tile('qualifications', 'Qualifications', 'school', '#8E2C6E', 'page:qualifications'),
        tile('social', 'Social Details', 'social', '#4B9B45', 'page:social'),
        tile('assets', 'Assets List', 'assets', '#9C8A2E', 'page:assets'),
        tile('experience', 'Previous Experience', 'work', '#8E2C6E', 'page:experience'),
        tile('emergency', 'Emergency Contacts', 'phone', '#E11D48', 'page:emergency'),
        tile('policy', 'Policy', 'shield', '#4B6CB7', 'page:policy'),
        tile('ctc', 'Download CTC', 'download', '#64A8C8', 'page:ctc'),
        tile('payslip', 'Download Payslip', 'download', '#64A8C8', 'screen:payslips'),
        tile('tax_projection', 'Download Tax Projection', 'tax', '#5E8F6E', 'page:tax_projection'),
        tile('tax_eligibility', 'Edit Tax Eligibility', 'tax_edit', '#8A8E5E', 'form:tax_eligibility'),
    ]),
    'quick_info': ('Quick Info', [
        tile('leave_balances', 'Leave Balances', 'leave_balance', '#29A8E0', 'page:leave_balances'),
        tile('reimbursements', 'Reimbursement Details', 'sync', '#29A8E0', 'page:reimbursements'),
        tile('holidays', 'Holiday List', 'holiday', '#29A8E0', 'page:holidays'),
        tile('documents', 'My Documents', 'document', '#29A8E0', 'page:documents'),
        tile('approvers', 'My Approvers', 'approver', '#29A8E0', 'page:approvers'),
    ]),
}


class GridView(MobileView):
    def get(self, request, key):
        if key not in GRIDS:
            return Response({'error': 'Not found'}, status=404)
        title, tiles = GRIDS[key]
        return Response({'title': title, 'tiles': tiles})


# ── pages ────────────────────────────────────────────────────────────────────

LIST_PAGES = {
    # key: (model, title, form kind, title fn, subtitle fn, lines fn)
    'family': (EmployeeFamily, 'Family', 'family', lambda o: o.name,
               lambda o: o.get_relationship_display(),
               lambda o: [f'Born {_d(o.date_of_birth)}' if o.date_of_birth else '',
                          f'Nominee {fmt_days(o.nominee_percentage or 0)}%' if o.is_nominee else '',
                          'Dependent' if o.is_dependent else '']),
    'emergency': (EmergencyContact, 'Emergency Contacts', 'emergency', lambda o: o.name, lambda o: o.get_relationship_display(),
                  lambda o: [o.phone, o.alternate_phone, 'Primary contact' if o.is_primary else '']),
    'skills': (EmployeeSkill, 'Skills', 'skills', lambda o: o.skill_name, lambda o: _display(o, 'proficiency'),
               lambda o: [f'{o.years_of_experience} year(s)' if o.years_of_experience else '']),
    'languages': (EmployeeLanguage, 'Languages', 'languages', lambda o: o.language, lambda o: o.get_proficiency_display(),
                  lambda o: [' · '.join(x for x, ok in (('Read', o.can_read), ('Write', o.can_write), ('Speak', o.can_speak)) if ok)]),
    'qualifications': (EmployeeEducation, 'Qualifications', 'qualifications', lambda o: o.degree, lambda o: o.institution,
                       lambda o: [o.field_of_study, f'{o.start_year or ""}–{o.end_year or ""}'.strip('–'),
                                  f'Grade {o.grade}' if o.grade else '', 'Highest qualification' if o.is_highest else '']),
    'experience': (EmployeeExperience, 'Previous Experience', 'experience', lambda o: o.company_name, lambda o: o.designation,
                   lambda o: [f'{_d(o.start_date, "%b %Y")} – {"Present" if o.is_current else _d(o.end_date, "%b %Y")}',
                              o.reason_for_leaving]),
    'social': (EmployeeSocialProfile, 'Social Details', 'social', lambda o: o.get_platform_display(), lambda o: o.url,
               lambda o: []),
}


def _list_page(emp, key):
    model, title, kind, t, s, lines = LIST_PAGES[key]
    items = [item(t(o), s(o), lines(o), route=f'form:{kind}:{o.pk}') for o in model.objects.filter(employee=emp)]
    return {'title': title, 'note': 'Tap an entry to edit or remove it.',
            'blocks': [items_block(items, empty=f'No {title.lower()} added yet.')],
            'actions': [{'label': 'Add', 'icon': 'add', 'route': f'form:{kind}'}]}


def _status_items(qs, describe, cancel_kind=None):
    out = []
    for o in qs:
        acts = [cancel_action(cancel_kind, o.pk)] if cancel_kind and o.status == 'pending' else None
        out.append(item(describe(o), _d(timezone.localtime(o.created_at), '%d %b %Y'), status=o.get_status_display(),
                        actions=acts))
    return out


def page_payload(request, key, emp):
    from apps.attendance.models import Attendance
    today = timezone.localdate()
    if key == 'employment':
        return {'title': 'Employment', 'note': 'Maintained by HR.',
                'blocks': [fields_block([(l, fn(emp)) for l, fn in EMPLOYMENT_ROWS])]}
    if key in ('contact', 'personal'):
        spec = SINGLES[key]
        rows = [(str(emp._meta.get_field(n).verbose_name).capitalize(), _display(emp, n)) for n in spec['view']]
        return {'title': spec['title'], 'blocks': [fields_block(rows)],
                'note': 'Name, gender and date of birth can only be corrected by HR.' if key == 'personal' else
                        'Your official email is managed by HR.',
                'actions': [{'label': 'Edit', 'icon': 'edit', 'route': f'form:{key}'}]}
    if key == 'statutory':
        st = EmployeeStatutory.objects.filter(employee=emp).first()
        rows = [(label, ((_mask(getattr(st, n, ''), 4) if keep else getattr(st, n, '')) if st else '') or '—')
                for label, n, keep in STATUTORY_VIEW]
        if st:
            rows += [('PF applicable', 'Yes' if st.is_pf_applicable else 'No'),
                     ('ESI applicable', 'Yes' if st.is_esi_applicable else 'No')]
        return {'title': 'Statutory', 'blocks': [fields_block(rows)],
                'note': 'PAN, Aadhaar, UAN, PF and ESI numbers are kept by HR because payroll uses them.'}
    if key == 'bank':
        items = []
        for a in EmployeeBank.objects.filter(employee=emp).order_by('-is_primary', '-is_verified'):
            state = 'Salary account' if a.is_primary and a.is_verified else ('Waiting for HR verification' if not a.is_verified else 'Verified')
            items.append(item(a.bank_name, _mask(a.account_number, 4), [f'IFSC {a.ifsc_code}', a.branch_name,
                                                                         a.get_account_type_display()], status=state))
        return {'title': 'Bank', 'blocks': [items_block(items, empty='No bank account on record.')],
                'note': 'A new account is used for salary only after HR verifies it.',
                'actions': [{'label': 'Change bank account', 'icon': 'edit', 'route': 'form:bank'}]}
    if key in LIST_PAGES:
        return _list_page(emp, key)
    if key == 'nominee':
        qs = EmployeeFamily.objects.filter(employee=emp, is_nominee=True)
        total = sum((o.nominee_percentage or Decimal('0')) for o in qs)
        items = [item(o.name, o.get_relationship_display(), [f'Share {fmt_days(o.nominee_percentage or 0)}%'],
                      route=f'form:family:{o.pk}') for o in qs]
        return {'title': 'Nominee', 'note': f'Nomination total {fmt_days(total)}%' + ('' if total == 100 or not qs else ' — it should add up to 100%.'),
                'blocks': [items_block(items, empty='No nominees. Add a family member and mark them as nominee.')],
                'actions': [{'label': 'Add family member', 'icon': 'add', 'route': 'form:family'}]}
    if key == 'immigration':
        st = EmployeeStatutory.objects.filter(employee=emp).first()
        passport = fields_block([('Passport number', st.passport_number if st else ''),
                                 ('Passport expiry', _d(st.passport_expiry) if st and st.passport_expiry else '')],
                                title='Passport')
        items = [item(f'{o.get_document_type_display()} · {o.country}', o.document_number,
                      [o.visa_category, f'Valid {_d(o.issue_date)} – {_d(o.expiry_date)}', o.remarks],
                      status='Expired' if o.expiry_date and o.expiry_date < today else None,
                      route=f'form:immigration:{o.pk}') for o in EmployeeImmigration.objects.filter(employee=emp)]
        return {'title': 'Immigration', 'blocks': [passport, items_block(items, 'Visas and permits', 'No visas or permits added.')],
                'actions': [{'label': 'Edit passport', 'icon': 'edit', 'route': 'form:passport'},
                            {'label': 'Add visa / permit', 'icon': 'add', 'route': 'form:immigration'}]}
    if key == 'driving':
        st = EmployeeStatutory.objects.filter(employee=emp).first()
        expired = bool(st and st.driving_license_expiry and st.driving_license_expiry < today)
        return {'title': 'Driving Licenses', 'blocks': [fields_block([
            ('Licence number', st.driving_license_number if st else ''),
            ('Valid until', _d(st.driving_license_expiry) if st and st.driving_license_expiry else ''),
            ('Status', 'Expired' if expired else ('Valid' if st and st.driving_license_number else 'Not added'))])],
            'actions': [{'label': 'Edit', 'icon': 'edit', 'route': 'form:driving'}]}
    if key == 'assets':
        items = [item(o.name, o.get_asset_type_display(), [f'Tag {o.asset_code}' if o.asset_code else '',
                                                           f'Issued {_d(o.issued_on)}', o.condition, o.remarks],
                      status=f'Returned {_d(o.returned_on)}' if o.returned_on else 'With you')
                 for o in EmployeeAsset.objects.filter(employee=emp)]
        return {'title': 'Assets List', 'note': 'Company property issued to you. HR/IT keeps this list.',
                'blocks': [items_block(items, empty='No assets issued to you.')]}
    if key == 'policy':
        items = []
        for p in CompanyPolicy.objects.filter(is_active=True):
            acts = [{'label': 'Open document', 'style': 'primary', 'download': f'/api/v1/m/download/policy/{p.pk}/',
                     'filename': f'{p.title}.pdf'}] if p.document else None
            items.append(item(p.title, p.get_category_display(),
                              [p.summary, f'Effective {_d(p.effective_from)}' if p.effective_from else ''], actions=acts))
        return {'title': 'Policy', 'blocks': [items_block(items, empty='HR has not published any policies yet.')]}
    if key == 'ctc':
        salary, lines = _ctc(emp)
        if salary is None:
            return {'title': 'CTC', 'blocks': [items_block([], empty='No salary record yet.')]}
        rows = [(l, f'{_money(m)} / month · {_money(m * 12)} / year') for l, m in lines]
        return {'title': 'CTC', 'blocks': [fields_block([('Annual CTC', _money(salary.ctc)),
                                                         ('Monthly CTC', _money(salary.monthly_ctc)),
                                                         ('Effective from', _d(salary.effective_from))]),
                                           fields_block(rows, 'Breakup')],
                'actions': [{'label': 'Download CTC (PDF)', 'icon': 'download', 'download': '/api/v1/m/download/ctc/',
                             'filename': f'CTC_{emp.employee_code}.pdf'}]}
    if key == 'tax_projection':
        proj = _tax_projection(emp)
        if proj is None:
            return {'title': 'Tax Projection', 'blocks': [items_block([], empty='No salary record yet, so tax cannot be projected.')]}
        blocks = [fields_block([('Financial year', proj['fy']), ('Annual gross', _money(proj['gross'])),
                                ('Your regime', proj['chosen_label'])])]
        for r in proj['regimes']:
            blocks.append(fields_block([('Taxable income', _money(r['taxable'])), ('Annual tax', _money(r['tax'])),
                                        ('Monthly TDS (approx.)', _money(r['tax'] / 12))], r['label']))
        return {'title': 'Tax Projection', 'blocks': blocks,
                'note': 'Estimate from your current salary and declarations. Actual TDS is worked out each payroll.',
                'actions': [{'label': 'Download (PDF)', 'icon': 'download', 'download': '/api/v1/m/download/tax/',
                             'filename': f'Tax_Projection_{emp.employee_code}.pdf'},
                            {'label': 'Edit tax eligibility', 'icon': 'edit', 'route': 'form:tax_eligibility'}]}
    if key == 'leave_balances':
        from apps.leave_management.models import LeaveBalance
        items = [item(b.leave_type.name, f'{fmt_days(b.available_days)} day(s) available',
                      [f'Entitled {fmt_days(b.entitled_days)} · Carried {fmt_days(b.carried_forward)} · '
                       f'Taken {fmt_days(b.availed)} · Encashed {fmt_days(b.encashed)}'])
                 for b in LeaveBalance.objects.filter(employee=emp, year=today.year).select_related('leave_type')]
        return {'title': 'Leave Balances', 'note': f'Year {today.year}',
                'blocks': [items_block(items, empty='Balances appear after HR sets them up.')]}
    if key == 'holidays':
        from apps.leave_management.models import HolidayCalendar
        items = [item(h.name, h.date.strftime('%a, %d %b %Y'), [h.get_holiday_type_display()],
                      status='Past' if h.date < today else None)
                 for h in HolidayCalendar.objects.filter(date__year=today.year).order_by('date')]
        return {'title': 'Holiday List', 'note': f'Holidays in {today.year}', 'blocks': [items_block(items, empty='No holidays published.')]}
    if key == 'reimbursements':
        items = _status_items(ReimbursementClaim.objects.filter(employee=emp)[:50],
                              lambda o: f'{o.get_claim_type_display()} · {_money(o.amount)} · {_d(o.expense_date)}', 'reimbursement')
        return {'title': 'Reimbursement Details', 'note': 'Approved claims are paid with your next salary.',
                'blocks': [items_block(items, empty='No claims yet.')],
                'actions': [{'label': 'New claim', 'icon': 'add', 'route': 'form:reimbursement'}]}
    if key == 'documents':
        items = [item(d.document_type, f'Added {_d(timezone.localtime(d.created_at))}' if d.created_at else '',
                      [d.review_remarks], status=d.get_status_display(),
                      route='form:document' if d.status in ('requested', 'rejected') else None)
                 for d in EmployeeDocument.objects.filter(employee=emp).order_by('-created_at')]
        return {'title': 'My Documents', 'note': 'Documents HR asks for show as "Requested" — tap to upload.',
                'blocks': [items_block(items, empty='No documents yet.')],
                'actions': [{'label': 'Upload document', 'icon': 'upload', 'route': 'form:document'}]}
    if key == 'approvers':
        from apps.workflow import approvers
        blocks = []
        for module, label in approvers.MODULES:
            rows = [(f'Stage {s.number}', s.as_dict()['approver_name'] + (f' · {s.approver.designation.name}' if s.approver and s.approver.designation_id else '')
                     + (' (unavailable → HR)' if s.unavailable else '')) for s in approvers.chain(emp, module)]
            blocks.append(fields_block(rows, label))
        blocks.append(fields_block([('On duty, short time off, comp off, overtime, shift change, '
                                     'encashment, reimbursement', 'HR Team')], 'Other requests'))
        return {'title': 'My Approvers', 'blocks': blocks}
    if key == 'my_team':
        team = Employee.objects.filter(reporting_manager=emp, status='active').select_related('designation')
        atts = {a.employee_id: a for a in Attendance.objects.filter(employee__in=team, date=today)}
        from apps.leave_management.models import LeaveApplication
        on_leave = set(LeaveApplication.objects.filter(employee__in=team, status='approved', from_date__lte=today,
                                                       to_date__gte=today).values_list('employee_id', flat=True))
        items = []
        for m in team:
            a = atts.get(m.id)
            state = 'On leave' if m.id in on_leave else (a.status_label if a else 'Not clocked in')
            items.append(item(m.get_full_name(), m.designation.name if m.designation_id else '',
                              [f'{m.employee_code} · In {_t(a.clock_in)} · Out {_t(a.clock_out)}' if a else m.employee_code],
                              status=state))
        return {'title': 'My Team', 'note': f'Today, {today:%d %b %Y}', 'blocks': [items_block(items, empty='No one reports to you.')]}
    if key == 'my_attendance':
        start = today - timedelta(days=30)
        items = []
        for a in Attendance.objects.filter(employee=emp, date__gte=start).order_by('-date'):
            lines = [f'In {_t(a.clock_in)} · Out {_t(a.clock_out)} · {a.working_hours_display}']
            if a.late_minutes:
                lines.append(f'Late by {a.late_minutes} min (late no. {a.late_count} this month)')
            items.append(item(a.date.strftime('%a, %d %b'), '', lines, status=a.status_label))
        return {'title': 'My Attendance', 'note': 'Last 30 days. A day is marked only after both punches are approved.',
                'blocks': [items_block(items, empty='No attendance in the last 30 days.')],
                'actions': [{'label': 'Clock in / out', 'icon': 'clock', 'route': 'screen:attendance'},
                            {'label': 'Missed punch', 'icon': 'swipe', 'route': 'form:swipe'}]}
    if key == 'leave_cancel':
        from apps.leave_management.models import LeaveApplication, LeaveCancellation
        pending_cancel = set(LeaveCancellation.objects.filter(leave_application__employee=emp, status='pending')
                             .values_list('leave_application_id', flat=True))
        items = []
        for a in (LeaveApplication.objects.filter(employee=emp, status__in=('pending', 'approved'),
                                                  to_date__gte=today - timedelta(days=60))
                  .select_related('leave_type').order_by('from_date')):
            started = a.status == 'approved' and a.from_date <= today
            if a.id in pending_cancel:
                acts, note = None, 'Cancellation sent to HR'
            elif started:
                acts, note = [cancel_action('leave', a.pk, 'Ask HR to cancel', True, 'This leave has started, so HR will cancel it. Give a reason.')], 'Started — HR cancels'
            else:
                acts, note = [cancel_action('leave', a.pk, 'Cancel leave', False, 'Cancel this leave?')], ''
            items.append(item(a.leave_type.name, f'{_d(a.from_date, "%d %b")} – {_d(a.to_date)} · {fmt_days(a.total_days)} day(s)',
                              [a.reason, note], status=a.get_status_display(), actions=acts))
        return {'title': 'Leave Cancellation', 'blocks': [items_block(items, empty='No leave you can cancel.')]}
    if key == 'my_requests':
        return {'title': 'My Requests', 'blocks': [items_block(_my_requests(emp), empty='No requests yet.')]}
    if key == 'id_card':
        st = EmergencyContact.objects.filter(employee=emp).order_by('-is_primary').first()
        return {'title': 'ID Card', 'blocks': [{'type': 'idcard', 'name': emp.get_full_name(), 'code': emp.employee_code,
                                                'designation': emp.designation.name if emp.designation_id else '',
                                                'department': emp.department.name if emp.department_id else '',
                                                'rows': [{'label': 'Location', 'value': emp.location.name if emp.location_id else '—'},
                                                         {'label': 'Blood group', 'value': _display(emp, 'blood_group')},
                                                         {'label': 'Joined', 'value': _d(emp.joining_date)},
                                                         {'label': 'Mobile', 'value': emp.mobile or '—'},
                                                         {'label': 'Emergency', 'value': f'{st.name} {st.phone}' if st else '—'}]}]}
    return None


def _my_requests(emp):
    from apps.attendance.models import ODApplication, OvertimeRequest, ShortTimeOff
    from apps.leave_management.models import CompOffRequest, LeaveApplication
    from apps.shifts.models import ShiftChangeRequest
    from apps.workflow.models import SwipeRequest
    rows = []

    def add(when, title, sub, status, kind=None, pk=None, pending=False):
        rows.append((when, item(title, sub, status=status, actions=[cancel_action(kind, pk)] if kind and pending else None)))

    for a in LeaveApplication.objects.filter(employee=emp).select_related('leave_type')[:40]:
        add(a.created_at, f'Leave · {a.leave_type.name}', f'{_d(a.from_date, "%d %b")} – {_d(a.to_date, "%d %b")} · {fmt_days(a.total_days)} day(s)', a.get_status_display())
    for s in SwipeRequest.objects.filter(employee=emp).select_related('attendance')[:40]:
        day = s.attendance.date if s.attendance else s.created_at.date()
        add(s.created_at, 'Missed punch', f'{_d(day)} · {s.get_request_type_display()}', s.get_status_display())
    for o in ODApplication.objects.filter(employee=emp)[:40]:
        add(o.created_at, 'On duty', f'{_d(o.from_date, "%d %b")} – {_d(o.to_date, "%d %b")} · {o.get_od_type_display()}', o.get_status_display(), 'od', o.pk, o.status == 'pending')
    for t in ShortTimeOff.objects.filter(employee=emp)[:40]:
        add(t.created_at, 'Short time off', f'{_d(t.date)} · {t.from_time:%H:%M}–{t.to_time:%H:%M}', t.get_status_display(), 'sto', t.pk, t.status == 'pending')
    for model, label, kind, desc in (
            (CompOffRequest, 'Comp off', 'comp_off', lambda o: f'Worked {_d(o.worked_date)} · {fmt_days(o.days)} day(s)'),
            (OvertimeRequest, 'Overtime', 'overtime', lambda o: f'{_d(o.date)} · {o.minutes / 60:g} hour(s)'),
            (ReimbursementClaim, 'Reimbursement', 'reimbursement', lambda o: f'{o.get_claim_type_display()} · {_money(o.amount)}'),
            (ShiftChangeRequest, 'Shift change', 'shift_change', lambda o: f'{o.requested_shift.name} from {_d(o.from_date, "%d %b")}')):
        for o in model.objects.filter(employee=emp)[:40]:
            add(o.created_at, label, desc(o), o.get_status_display(), kind, o.pk, o.status == 'pending')
    rows.sort(key=lambda r: r[0], reverse=True)
    return [r[1] for r in rows[:120]]


class PageView(MobileView):
    def get(self, request, key):
        payload = page_payload(request, key, self.employee(request))
        if payload is None:
            return Response({'error': 'Not found'}, status=404)
        return Response(payload)


# ── salary, tax and PDFs ─────────────────────────────────────────────────────

def _ctc(emp):
    from apps.payroll.models import EmployeeSalary
    today = timezone.localdate()
    salaries = list(EmployeeSalary.objects.filter(employee=emp).order_by('-effective_from'))
    current = next((s for s in salaries if s.is_active and s.effective_from <= today
                    and (s.effective_to is None or s.effective_to >= today)), salaries[0] if salaries else None)
    lines = []
    if current:
        for label, name in (('Basic', 'basic'), ('HRA', 'hra'), ('Special allowance', 'special_allowance'),
                            ('Medical allowance', 'medical_allowance'), ('Conveyance', 'conveyance_allowance'),
                            ('Other allowances', 'other_allowances')):
            v = Decimal(getattr(current, name, 0) or 0)
            if v:
                lines.append((label, v))
    return current, lines


def _tax_projection(emp):
    from apps.payroll.models import EmployeeSalary, TaxDeclaration
    from apps.payroll.services.adjustments import FIXED_FIELDS
    from apps.payroll.services.tax import regime_config, tax_on_income, taxable_income
    from apps.payroll.services.policy import financial_year_for
    fy = financial_year_for(timezone.localdate())
    salary = EmployeeSalary.objects.filter(employee=emp, is_active=True).order_by('-effective_from').first()
    if salary is None:
        return None
    declaration = TaxDeclaration.objects.filter(employee=emp, financial_year=fy).first()
    gross = sum((Decimal(getattr(salary, f)) for f in FIXED_FIELDS), Decimal('0')) * 12
    regimes = []
    for regime, label in (('new', 'New regime'), ('old', 'Old regime')):
        config = regime_config(fy, regime)
        if config is None:
            continue
        income = taxable_income(config, declaration, gross=gross, basic=Decimal(salary.basic) * 12,
                                hra=Decimal(salary.hra) * 12, professional_tax=Decimal('2500'))
        regimes.append({'label': label, 'taxable': income['taxable_income'],
                        'tax': Decimal(tax_on_income(config, income['taxable_income'])['total'])})
    chosen = declaration.regime if declaration else 'new'
    return {'fy': fy, 'gross': gross, 'regimes': regimes,
            'chosen_label': ('New regime' if chosen == 'new' else 'Old regime') + ('' if declaration else ' (default)')}


def _pdf(title, emp, sections, footnote=''):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=18 * mm)
    ss = getSampleStyleSheet()
    story = [Paragraph(title, ss['Title']),
             Paragraph(f'{emp.get_full_name()} · {emp.employee_code} · '
                       f'{emp.designation.name if emp.designation_id else ""} · {emp.department.name if emp.department_id else ""}',
                       ss['Normal']),
             Paragraph(f'Generated {timezone.localtime():%d %b %Y %H:%M}', ss['Italic']), Spacer(1, 8 * mm)]
    for heading, rows in sections:
        if heading:
            story.append(Paragraph(heading, ss['Heading3']))
        t = Table([[str(a), str(b)] for a, b in rows], colWidths=[85 * mm, 85 * mm])
        t.setStyle(TableStyle([('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#CBD5E1')),
                               ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#F1F5F9')),
                               ('FONTSIZE', (0, 0), (-1, -1), 9), ('PADDING', (0, 0), (-1, -1), 5)]))
        story += [t, Spacer(1, 6 * mm)]
    if footnote:
        story.append(Paragraph(footnote, ss['Italic']))
    doc.build(story)
    return buf.getvalue()


def _rs(v):
    return f'Rs. {Decimal(v):,.2f}'


class DownloadView(MobileView):
    def get(self, request, what, pk=None):
        emp = self.employee(request)
        if what == 'ctc':
            salary, lines = _ctc(emp)
            if salary is None:
                return Response({'error': 'No salary record yet.'}, status=404)
            rows = [(l, f'{_rs(m)} / month   {_rs(m * 12)} / year') for l, m in lines]
            data = _pdf('Cost to Company', emp, [
                ('Summary', [('Annual CTC', _rs(salary.ctc)), ('Monthly CTC', _rs(salary.monthly_ctc)),
                             ('Effective from', _d(salary.effective_from))]), ('Breakup', rows)])
            name = f'CTC_{emp.employee_code}.pdf'
        elif what == 'tax':
            proj = _tax_projection(emp)
            if proj is None:
                return Response({'error': 'No salary record yet.'}, status=404)
            sections = [('Summary', [('Financial year', proj['fy']), ('Annual gross', _rs(proj['gross'])),
                                     ('Chosen regime', proj['chosen_label'])])]
            sections += [(r['label'], [('Taxable income', _rs(r['taxable'])), ('Annual tax', _rs(r['tax'])),
                                       ('Monthly TDS (approx.)', _rs(r['tax'] / 12))]) for r in proj['regimes']]
            data = _pdf('Income Tax Projection', emp, sections,
                        'Estimate from current salary and declarations; actual TDS is calculated in each payroll run.')
            name = f'Tax_Projection_{emp.employee_code}.pdf'
        elif what == 'policy' and pk:
            p = CompanyPolicy.objects.filter(pk=pk, is_active=True).first()
            if p is None or not p.document:
                return Response({'error': 'Not found'}, status=404)
            return FileResponse(p.document.open('rb'), as_attachment=True, filename=p.document.name.rsplit('/', 1)[-1])
        else:
            return Response({'error': 'Not found'}, status=404)
        resp = HttpResponse(data, content_type='application/pdf')
        resp['Content-Disposition'] = f'attachment; filename="{name}"'
        return resp


# ── forms ────────────────────────────────────────────────────────────────────

def field_spec(form, name):
    bf = form[name]
    f = bf.field
    w = f.widget
    if isinstance(f, forms.FileField):
        kind = 'file'
    elif isinstance(f, forms.BooleanField):
        kind = 'checkbox'
    elif isinstance(f, (forms.ChoiceField, forms.ModelChoiceField)):
        kind = 'select'
    elif isinstance(f, forms.DateField):
        kind = 'date'
    elif isinstance(f, forms.TimeField):
        kind = 'time'
    elif isinstance(f, (forms.DecimalField, forms.IntegerField, forms.FloatField)):
        kind = 'number'
    elif isinstance(f, forms.EmailField):
        kind = 'email'
    elif isinstance(f, forms.URLField):
        kind = 'url'
    elif isinstance(w, forms.Textarea):
        kind = 'textarea'
    elif isinstance(w, forms.PasswordInput):
        kind = 'password'
    else:
        kind = 'text'
    spec = {'name': name, 'label': str(bf.label), 'type': kind, 'required': f.required,
            'help': str(f.help_text or '')}
    if kind == 'select':
        spec['choices'] = [{'value': str(v.value if hasattr(v, 'value') else v), 'label': str(l)}
                           for v, l in f.choices if str(v.value if hasattr(v, 'value') else v) != '']
    value = bf.value() if kind != 'file' else None
    if hasattr(value, 'isoformat'):
        value = value.isoformat()[:5] if kind == 'time' else value.isoformat()
    elif isinstance(value, Decimal):
        value = format(value.normalize(), 'f')
    elif value is not None and kind not in ('checkbox',):
        value = str(value)
    spec['initial'] = value
    return spec


def _errors(form):
    return {k: [str(m) for m in v] for k, v in form.errors.items()}


class PassportForm(forms.Form):
    passport_number = forms.CharField(max_length=20, required=False)
    passport_expiry = forms.DateField(required=False)


class DrivingForm(forms.Form):
    driving_license_number = forms.CharField(max_length=30, required=False, label='Licence number')
    driving_license_expiry = forms.DateField(required=False, label='Valid until')


class SwipeForm(forms.Form):
    date = forms.DateField(label='Date')
    request_type = forms.ChoiceField(choices=[('both', 'Both in and out'), ('in', 'In punch'), ('out', 'Out punch')],
                                     label='Missed')
    in_time = forms.TimeField(required=False, label='In time')
    out_time = forms.TimeField(required=False, label='Out time')
    reason = forms.CharField(widget=forms.Textarea)

    def clean(self):
        d = super().clean()
        if d.get('date') and d['date'] > timezone.localdate():
            self.add_error('date', 'Choose today or an earlier date.')
        rt = d.get('request_type')
        if rt in ('in', 'both') and not d.get('in_time'):
            self.add_error('in_time', 'Enter the in time.')
        if rt in ('out', 'both') and not d.get('out_time'):
            self.add_error('out_time', 'Enter the out time.')
        if rt == 'both' and d.get('in_time') and d.get('out_time') and d['out_time'] <= d['in_time']:
            self.add_error('out_time', 'Out time must be after the in time.')
        return d


class ReimbursementForm(forms.Form):
    claim_type = forms.ChoiceField(choices=ReimbursementClaim.CLAIM_TYPES, label='Expense type')
    expense_date = forms.DateField()
    amount = forms.DecimalField(min_value=Decimal('1'), max_digits=10, decimal_places=2, label='Amount (₹)')
    description = forms.CharField(max_length=300, widget=forms.Textarea)
    receipt = forms.FileField(required=False, help_text='Photo or PDF of the bill, up to 5 MB.')

    def clean_expense_date(self):
        d = self.cleaned_data['expense_date']
        if d > timezone.localdate():
            raise forms.ValidationError('Claim expenses you have already spent.')
        if d < timezone.localdate() - timedelta(days=90):
            raise forms.ValidationError('Claims must be made within 90 days of the expense.')
        return d

    def clean_receipt(self):
        f = self.cleaned_data.get('receipt')
        if f and (f.size > 5 * 1024 * 1024 or not f.name.lower().endswith(('.pdf', '.jpg', '.jpeg', '.png'))):
            raise forms.ValidationError('Upload a PDF, JPG or PNG up to 5 MB.')
        return f


class DocumentUploadForm(forms.Form):
    request = forms.ChoiceField(required=False, label='For HR request', choices=[])
    document_type = forms.CharField(max_length=50, required=False, label='Document name', help_text='e.g. PAN card')
    file = forms.FileField(help_text='PDF, JPG or PNG, up to 5 MB.')

    def __init__(self, emp, *a, **kw):
        super().__init__(*a, **kw)
        self.emp = emp
        self.fields['request'].choices = [('', 'None — a new document')] + [
            (str(d.pk), d.document_type) for d in EmployeeDocument.objects.filter(employee=emp, status__in=('requested', 'rejected'))]

    def clean(self):
        d = super().clean()
        if not d.get('request') and not (d.get('document_type') or '').strip():
            self.add_error('document_type', 'Name the document, or pick the HR request it answers.')
        f = d.get('file')
        if f and (f.size > 5 * 1024 * 1024 or not f.name.lower().endswith(('.pdf', '.jpg', '.jpeg', '.png'))):
            self.add_error('file', 'Upload a PDF, JPG or PNG up to 5 MB.')
        return d


TAX_SECTIONS = [('80C', '80C — PF, PPF, ELSS, LIC, tuition (₹)'), ('80CCD1B', '80CCD(1B) — additional NPS (₹)'),
                ('80D', '80D — medical insurance (₹)'), ('80E', '80E — education loan interest (₹)'),
                ('80G', '80G — donations (₹)'), ('24B', '24(b) — home loan interest (₹)'),
                ('HRA_RENT', 'Annual rent paid, for HRA (₹)'), ('OTHER', 'Other deductions (₹)')]


class TaxEligibilityForm(forms.Form):
    regime = forms.ChoiceField(choices=[('new', 'New regime'), ('old', 'Old regime')], label='Tax regime',
                               help_text='Deductions below count only under the old regime.')
    is_metro = forms.BooleanField(required=False, label='Rented house in Delhi, Mumbai, Kolkata or Chennai')
    previous_employer_income = forms.DecimalField(min_value=0, max_digits=12, decimal_places=2, required=False,
                                                  label='Income from previous employer this year (₹)')
    previous_employer_tds = forms.DecimalField(min_value=0, max_digits=12, decimal_places=2, required=False,
                                               label='TDS by previous employer (₹)')
    submit = forms.BooleanField(required=False, label='Submit to HR for verification')

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        for code, label in TAX_SECTIONS:
            self.fields[f'sec_{code}'] = forms.DecimalField(min_value=0, max_digits=12, decimal_places=2,
                                                            required=False, label=label)
        # keep the submit tick last
        self.fields['submit'] = self.fields.pop('submit')


class PasswordForm(forms.Form):
    current_password = forms.CharField(widget=forms.PasswordInput)
    new_password = forms.CharField(widget=forms.PasswordInput)
    confirm_password = forms.CharField(widget=forms.PasswordInput, label='Re-enter new password')

    def __init__(self, user, *a, **kw):
        super().__init__(*a, **kw)
        self.user = user

    def clean(self):
        d = super().clean()
        if d.get('current_password') and not self.user.check_password(d['current_password']):
            self.add_error('current_password', 'That is not your current password.')
        if d.get('new_password') and d.get('new_password') != d.get('confirm_password'):
            self.add_error('confirm_password', 'The passwords do not match.')
        elif d.get('new_password'):
            try:
                password_validation.validate_password(d['new_password'], self.user)
            except forms.ValidationError as e:
                self.add_error('new_password', e)
        return d


MODEL_LISTS = {
    # kind: (model, fields, singular)
    'family': (EmployeeFamily, ['name', 'relationship', 'date_of_birth', 'is_nominee', 'nominee_percentage', 'is_dependent'], 'family member'),
    'emergency': (EmergencyContact, ['name', 'relationship', 'phone', 'alternate_phone', 'address', 'is_primary'], 'emergency contact'),
    'skills': (EmployeeSkill, ['skill_name', 'proficiency', 'years_of_experience'], 'skill'),
    'languages': (EmployeeLanguage, ['language', 'proficiency', 'can_read', 'can_write', 'can_speak'], 'language'),
    'qualifications': (EmployeeEducation, ['degree', 'institution', 'field_of_study', 'start_year', 'end_year', 'grade', 'is_highest'], 'qualification'),
    'experience': (EmployeeExperience, ['company_name', 'designation', 'start_date', 'end_date', 'is_current', 'reason_for_leaving'], 'previous job'),
    'social': (EmployeeSocialProfile, ['platform', 'url'], 'social profile'),
    'immigration': (EmployeeImmigration, ['document_type', 'country', 'document_number', 'visa_category', 'issue_date', 'expiry_date', 'remarks'], 'visa / permit'),
}

REQUEST_FORMS = {
    # kind: (title, intro, form class)
    'od': ('Outdoor Duty', 'Apply when you work away from your office: client visits, travel, training.', ODForm),
    'short_time_off': ('Short Time Off', 'Ask for a few hours off: late arrival, early leaving or a long break.', STOForm),
    'comp_off': ('Comp Off (CO+)', 'Claim a day off for working on a holiday or weekly off.', CompOffForm),
    'overtime': ('Overtime', 'Claim extra hours you worked. Approved overtime is paid with salary.', OTForm),
    'shift_change': ('Shift Change', 'Ask to work a different shift, for some days or permanently.', ShiftForm),
    'swipe': ('Swipe (Missed Punch)', 'Forgot to clock in or out? Ask your approver to add the punch.', SwipeForm),
    'reimbursement': ('Reimbursement', 'Claim money you spent for work. Approved claims are paid with salary.', ReimbursementForm),
}


def _form_history(kind, emp):
    from apps.attendance.models import ODApplication, OvertimeRequest, ShortTimeOff
    from apps.leave_management.models import CompOffRequest
    from apps.shifts.models import ShiftChangeRequest
    from apps.workflow.models import SwipeRequest
    if kind == 'od':
        return _status_items(ODApplication.objects.filter(employee=emp).order_by('-created_at')[:20],
                             lambda o: f'{_d(o.from_date, "%d %b")} – {_d(o.to_date, "%d %b")} · {o.get_od_type_display()}', 'od')
    if kind == 'short_time_off':
        return _status_items(ShortTimeOff.objects.filter(employee=emp).order_by('-created_at')[:20],
                             lambda o: f'{_d(o.date)} · {o.from_time:%H:%M}–{o.to_time:%H:%M}', 'sto')
    if kind == 'comp_off':
        return _status_items(CompOffRequest.objects.filter(employee=emp)[:20],
                             lambda o: f'Worked {_d(o.worked_date)} · {fmt_days(o.days)} day(s)', 'comp_off')
    if kind == 'overtime':
        return _status_items(OvertimeRequest.objects.filter(employee=emp)[:20],
                             lambda o: f'{_d(o.date)} · {o.minutes / 60:g} hour(s)', 'overtime')
    if kind == 'shift_change':
        return _status_items(ShiftChangeRequest.objects.filter(employee=emp).select_related('requested_shift').order_by('-created_at')[:20],
                             lambda o: f'{o.requested_shift.name} from {_d(o.from_date, "%d %b")}' + (f' to {_d(o.to_date, "%d %b")}' if o.to_date else ' (permanent)'),
                             'shift_change')
    if kind == 'swipe':
        return [item(f'{_d(s.attendance.date if s.attendance else s.created_at.date())} · {s.get_request_type_display()}',
                     s.reason[:60], status=s.get_status_display())
                for s in SwipeRequest.objects.filter(employee=emp).select_related('attendance').order_by('-created_at')[:20]]
    if kind == 'reimbursement':
        return _status_items(ReimbursementClaim.objects.filter(employee=emp)[:20],
                             lambda o: f'{o.get_claim_type_display()} · {_money(o.amount)} · {_d(o.expense_date)}', 'reimbursement')
    return []


def _save_request(kind, form, emp, user):
    from apps.attendance.models import ODApplication, OvertimeRequest, ShortTimeOff
    from apps.leave_management.models import CompOffRequest
    from apps.shifts.models import ShiftChangeRequest, current_shift
    d = form.cleaned_data
    title = REQUEST_FORMS[kind][0]
    if kind == 'od':
        ODApplication.objects.create(employee=emp, od_type=d['od_type'], from_date=d['from_date'], to_date=d['to_date'],
                                     total_days=(d['to_date'] - d['from_date']).days + 1, client_name=d['client_name'],
                                     location=d['location'], reason=d['reason'])
        link = '/manage/requests/?kind=on_duty'
    elif kind == 'short_time_off':
        minutes = int((datetime.combine(d['date'], d['to_time']) - datetime.combine(d['date'], d['from_time'])).total_seconds() // 60)
        ShortTimeOff.objects.create(employee=emp, date=d['date'], from_time=d['from_time'], to_time=d['to_time'],
                                    duration_minutes=minutes, reason=d['reason'])
        link = '/manage/requests/?kind=short_time_off'
    elif kind == 'comp_off':
        CompOffRequest.objects.create(employee=emp, worked_date=d['worked_date'], days=Decimal(d['days']), reason=d['reason'])
        link = '/manage/requests/?kind=comp_off'
    elif kind == 'overtime':
        OvertimeRequest.objects.create(employee=emp, date=d['date'], minutes=int(d['hours'] * 60), reason=d['reason'])
        link = '/manage/requests/?kind=overtime'
    elif kind == 'shift_change':
        ShiftChangeRequest.objects.create(employee=emp, current_shift=current_shift(emp, d['from_date']),
                                          requested_shift=d['requested_shift'], from_date=d['from_date'],
                                          to_date=d['to_date'], reason=d['reason'])
        link = '/manage/requests/?kind=shift_change'
    elif kind == 'reimbursement':
        ReimbursementClaim.objects.create(employee=emp, claim_type=d['claim_type'], expense_date=d['expense_date'],
                                          amount=d['amount'], description=d['description'], receipt=d.get('receipt'))
        link = '/manage/requests/?kind=reimbursement'
    elif kind == 'swipe':
        from apps.attendance.models import Attendance
        from apps.workflow import approvers
        from apps.workflow.models import SwipeRequest

        def at(t):
            return timezone.make_aware(datetime.combine(d['date'], t)) if t else None
        att, _ = Attendance.objects.get_or_create(employee=emp, date=d['date'],
                                                  defaults={'status': 'pending', 'approval_status': 'pending'})
        rt = d['request_type']
        sw = SwipeRequest.objects.create(employee=emp, attendance=att, request_type=rt,
                                         requested_in=at(d.get('in_time')) if rt in ('in', 'both') else None,
                                         requested_out=at(d.get('out_time')) if rt in ('out', 'both') else None,
                                         reason=d['reason'], status='pending', current_level=1)
        stage, _ = approvers.stage_at(emp, 'swipe_request', 1)
        if stage.approver_user_id:
            sw.current_approver_id = stage.approver_user_id
            sw.save(update_fields=['current_approver'])
        return f'Missed punch sent to {stage.as_dict()["approver_name"]}.'
    _notify(_hr_users(), f'{title} request', f'{emp.get_full_name()} ({emp.employee_code}) raised a {title.lower()} request.', link)
    return f'{title} request sent to HR.'


class FormView(MobileView):
    """Describe and submit forms. ?pk= edits an existing row of a list."""

    def _build(self, request, kind, emp, data=None, files=None):
        pk = request.query_params.get('pk') or (request.data.get('pk') if data is not None else None)
        if kind in ('contact', 'personal'):
            spec = SINGLES[kind]
            Form = _model_form(Employee, spec['edit'])
            return Form(data, instance=emp), {'title': f'Edit {spec["title"].lower()} details'}
        if kind in ('passport', 'driving'):
            st = EmployeeStatutory.objects.filter(employee=emp).first()
            Form = PassportForm if kind == 'passport' else DrivingForm
            initial = {n: getattr(st, n) for n in Form.base_fields} if st else {}
            return Form(data, initial=initial), {'title': 'Passport' if kind == 'passport' else 'Driving licence'}
        if kind in MODEL_LISTS:
            model, fields, singular = MODEL_LISTS[kind]
            instance = model.objects.filter(employee=emp, pk=pk).first() if pk else None
            Form = _model_form(model, fields)
            return Form(data, files, instance=instance), {'title': ('Edit ' if instance else 'Add ') + singular,
                                                          'can_delete': instance is not None, 'instance': instance}
        if kind in REQUEST_FORMS:
            title, intro, Form = REQUEST_FORMS[kind]
            extra = {}
            if kind == 'shift_change':
                from apps.shifts.models import current_shift
                s = current_shift(emp)
                extra['note'] = f'Your current shift: {s.name} ({s.start_time:%H:%M}–{s.end_time:%H:%M})' if s else 'You have no shift assigned yet.'
            return Form(data, files), {'title': title, 'intro': intro, 'history': _form_history(kind, emp), **extra}
        if kind == 'bank':
            return BankChangeForm(data), {'title': 'Change bank account',
                                          'intro': 'The new account is used for salary only after HR verifies it.'}
        if kind == 'document':
            return DocumentUploadForm(emp, data, files), {'title': 'Upload document'}
        if kind == 'tax_eligibility':
            from apps.payroll.models import TaxDeclaration
            from apps.payroll.services.policy import financial_year_for
            fy = financial_year_for(timezone.localdate())
            dec = TaxDeclaration.objects.filter(employee=emp, financial_year=fy).prefetch_related('items').first()
            initial = {}
            if dec:
                initial = {'regime': dec.regime, 'is_metro': dec.is_metro,
                           'previous_employer_income': dec.previous_employer_income,
                           'previous_employer_tds': dec.previous_employer_tds}
                for it in dec.items.all():
                    initial[f'sec_{it.section}'] = (initial.get(f'sec_{it.section}') or 0) + it.declared_amount
            status = dec.get_status_display() if dec else 'Not started'
            return TaxEligibilityForm(data, initial=initial), {
                'title': 'Edit Tax Eligibility', 'intro': f'Financial year {fy} · status: {status}.',
                'locked': bool(dec and dec.status in ('approved', 'locked'))}
        if kind == 'password':
            return PasswordForm(request.user, data), {'title': 'Change password'}
        return None, None

    def get(self, request, kind):
        emp = None if kind == 'password' else self.employee(request)
        form, meta = self._build(request, kind, emp)
        if form is None:
            return Response({'error': 'Not found'}, status=404)
        meta.pop('instance', None)
        return Response({**meta, 'submit_label': 'Submit' if kind in REQUEST_FORMS else 'Save',
                         'fields': [field_spec(form, n) for n in form.fields]})

    def post(self, request, kind):
        emp = None if kind == 'password' else self.employee(request)
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        form, meta = self._build(request, kind, emp, data, request.FILES)
        if form is None:
            return Response({'error': 'Not found'}, status=404)
        if str(data.get('_delete', '')).lower() in ('1', 'true') and meta.get('instance') is not None:
            meta['instance'].delete()
            return Response({'message': 'Removed.'})
        if meta.get('locked'):
            return Response({'errors': {'__all__': ['HR has approved this declaration; it can no longer be changed.']}}, status=400)
        if not form.is_valid():
            return Response({'errors': _errors(form)}, status=400)
        with transaction.atomic():
            message = self._save(kind, form, emp, request.user, meta)
        if isinstance(message, dict):
            return Response({'errors': message}, status=400)
        return Response({'message': message})

    def _save(self, kind, form, emp, user, meta):
        import re
        d = form.cleaned_data
        if kind in ('contact', 'personal'):
            if 'mobile' in d and not re.fullmatch(r'[0-9+\- ]{7,15}', d['mobile'] or ''):
                return {'mobile': ['Enter a valid phone number.']}
            form.save()
            return 'Details updated.'
        if kind in ('passport', 'driving'):
            st = EmployeeStatutory.objects.filter(employee=emp).first() or EmployeeStatutory(employee=emp)
            for n, v in d.items():
                setattr(st, n, (v or '') if n.endswith('number') else v)
            st.save()
            return 'Saved.'
        if kind in MODEL_LISTS:
            if kind == 'family' and d.get('is_nominee'):
                others = EmployeeFamily.objects.filter(employee=emp, is_nominee=True)
                if meta.get('instance') is not None:
                    others = others.exclude(pk=meta['instance'].pk)
                total = sum((o.nominee_percentage or Decimal('0')) for o in others) + (d.get('nominee_percentage') or 0)
                if total > 100:
                    return {'nominee_percentage': [f'Nominee shares would add up to {fmt_days(total)}%. The total cannot exceed 100%.']}
            obj = form.save(commit=False)
            obj.employee = emp
            obj.save()
            return 'Saved.'
        if kind in REQUEST_FORMS:
            return _save_request(kind, form, emp, user)
        if kind == 'bank':
            EmployeeBank.objects.filter(employee=emp, is_verified=False).delete()
            EmployeeBank.objects.create(employee=emp, bank_name=d['bank_name'], account_number=d['account_number'],
                                        ifsc_code=d['ifsc_code'], branch_name=d.get('branch_name', ''),
                                        account_type=d['account_type'], is_primary=False, is_verified=False)
            _notify(_hr_users(), 'Bank account change to verify',
                    f'{emp.get_full_name()} ({emp.employee_code}) asked to change their salary account.',
                    f'/manage/employees/{emp.id}/')
            return 'Bank change submitted. Salary keeps going to your current account until HR verifies the new one.'
        if kind == 'document':
            if d.get('request'):
                doc = EmployeeDocument.objects.filter(employee=emp, pk=d['request'], status__in=('requested', 'rejected')).first()
                if doc is None:
                    return {'request': ['That request is no longer open.']}
                doc.file, doc.status = d['file'], 'submitted'
                doc.save(update_fields=['file', 'status'])
            else:
                EmployeeDocument.objects.create(employee=emp, document_type=d['document_type'].strip(), file=d['file'],
                                                status='submitted')
            return 'Document uploaded. HR will review it.'
        if kind == 'tax_eligibility':
            from apps.payroll.models import TaxDeclaration, TaxDeclarationItem
            from apps.payroll.services.policy import financial_year_for
            fy = financial_year_for(timezone.localdate())
            dec, _ = TaxDeclaration.objects.select_for_update().get_or_create(employee=emp, financial_year=fy)
            dec.regime, dec.is_metro = d['regime'], d['is_metro']
            dec.previous_employer_income = d.get('previous_employer_income') or 0
            dec.previous_employer_tds = d.get('previous_employer_tds') or 0
            if d.get('submit'):
                dec.status = 'submitted'
            dec.save()
            dec.items.filter(status='declared').delete()
            kept = {it.section for it in dec.items.all()}
            for code, _label in TAX_SECTIONS:
                amount = d.get(f'sec_{code}')
                if amount and code not in kept:
                    TaxDeclarationItem.objects.create(declaration=dec, section=code, declared_amount=amount)
            return 'Tax declaration ' + ('submitted to HR.' if d.get('submit') else 'saved.')
        if kind == 'password':
            user.set_password(d['new_password'])
            user.password_changed_at = timezone.now()
            user.save(update_fields=['password', 'password_changed_at'])
            return 'Password changed. Use the new password next time you sign in.'
        return 'Saved.'


# ── actions ──────────────────────────────────────────────────────────────────

class ActionView(MobileView):
    def post(self, request):
        from apps.attendance.models import ODApplication, OvertimeRequest, ShortTimeOff
        from apps.leave_management.models import CompOffRequest, LeaveApplication, LeaveCancellation
        from apps.leave_management.views import adjust_leave_balance
        from apps.shifts.models import ShiftChangeRequest
        emp = self.employee(request)
        if request.data.get('action') != 'cancel':
            return Response({'error': 'Unknown action'}, status=400)
        kind, pk = request.data.get('kind'), request.data.get('id')
        reason = str(request.data.get('reason', '')).strip()
        if kind == 'leave':
            today = timezone.localdate()
            with transaction.atomic():
                app = LeaveApplication.objects.select_for_update().filter(employee=emp, pk=pk, status__in=('pending', 'approved')).first()
                if app is None:
                    return Response({'error': 'That leave cannot be cancelled.'}, status=409)
                if app.status == 'approved' and app.from_date <= today:
                    if not reason:
                        return Response({'error': 'Give a reason; leave that has started is cancelled by HR.'}, status=400)
                    if LeaveCancellation.objects.filter(leave_application=app, status='pending').exists():
                        return Response({'error': 'A cancellation request is already waiting for HR.'}, status=409)
                    LeaveCancellation.objects.create(leave_application=app, reason=reason)
                    _notify(_hr_users(), 'Leave cancellation request',
                            f'{emp.get_full_name()} asked to cancel leave {app.application_number}.',
                            '/manage/requests/?kind=leave_cancellation')
                    return Response({'message': 'This leave has started, so your cancellation was sent to HR.'})
                if app.status == 'approved':
                    adjust_leave_balance(app, -app.total_days)
                app.status, app.cancelled_at, app.cancellation_reason = 'cancelled', timezone.now(), reason
                app.save(update_fields=['status', 'cancelled_at', 'cancellation_reason', 'updated_at'])
            return Response({'message': 'Leave cancelled and the days returned to your balance.'})
        model = {'od': ODApplication, 'sto': ShortTimeOff, 'comp_off': CompOffRequest, 'overtime': OvertimeRequest,
                 'shift_change': ShiftChangeRequest, 'reimbursement': ReimbursementClaim}.get(kind)
        obj = model.objects.filter(employee=emp, pk=pk, status='pending').first() if model else None
        if obj is None:
            return Response({'error': 'Only your own pending requests can be cancelled.'}, status=409)
        obj.status = 'cancelled'
        obj.save(update_fields=['status'])
        return Response({'message': 'Request cancelled.'})
