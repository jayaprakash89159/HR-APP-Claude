"""Employee Self Service: the hover menus (Self Service, Leave, Time, PMS) and
every page behind them, scoped to the signed-in employee's own records."""
import re
from datetime import timedelta
from decimal import Decimal
from functools import wraps

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone

from .models import (EmergencyContact, Employee, EmployeeBank, EmployeeDocument, EmployeeEducation, EmployeeExit,
                     EmployeeExperience, EmployeeFamily, EmployeeSkill, EmployeeStatutory, SelfServiceRequest)

HR_ROLES = ('super_admin', 'hr_admin', 'hr_executive')


def fmt_days(v, signed=False):
    """1.0 -> '1', 0.5 -> '0.5', -2.0 -> '-2' (with signed=True: '+2')."""
    from decimal import Decimal
    d = Decimal(v).normalize()
    text = format(d.quantize(Decimal(1)) if d == d.to_integral() else d, 'f')
    return ('+' + text) if signed and d > 0 else text


# ── Menus ────────────────────────────────────────────────────────────────────

def _fy(today):
    start = today.year if today.month >= 4 else today.year - 1
    return f'{start}-{str(start + 1)[-2:]}'


def menus_for(user):
    """Hover menus for the employee portal sidebar."""
    fy = _fy(timezone.localdate())
    L = lambda label, url: {'label': label, 'url': url}
    self_service = [
        {'title': 'View', 'icon': 'fa-eye', 'links': [
            L('Employment', '/me/employment/'), L('Contact', '/me/contact/'), L('Personal', '/me/personal/'),
            L('Statutory', '/me/statutory/'), L('Bank', '/me/bank/'), L('Family', '/me/family/'),
            L('Nominees', '/me/nominees/'), L('Emergency Contacts', '/me/emergency/'), L('Skills', '/me/skills/'),
            L('Qualifications', '/me/qualifications/'), L('Previous Experience', '/me/experience/'),
            L('Documents', '/me/documents/')]},
        {'title': 'Edit', 'icon': 'fa-pen-to-square', 'links': [
            L('Contact', '/me/contact/edit/'), L('Personal', '/me/personal/edit/'),
            L('Passport & Driving Licence', '/me/statutory/edit/'), L('Add Family Member', '/me/family/add/'),
            L('Nominees', '/me/family/'), L('Add Emergency Contact', '/me/emergency/add/'),
            L('Add Skill', '/me/skills/add/'), L('Add Qualification', '/me/qualifications/add/'),
            L('Add Previous Experience', '/me/experience/add/'), L('Change Bank Account', '/me/bank/change/'),
            L('Upload Document', '/me/documents/#upload')]},
        {'title': 'Salary', 'icon': 'fa-money-bill-wave', 'links': [
            L('CTC', '/me/ctc/'), L('Payslips', '/payroll/my-payslips/'), L('Download Payslip', '/payroll/my-payslips/')]},
        {'title': 'Taxation', 'icon': 'fa-receipt', 'links': [
            L('Tax Declaration', '/payroll/my-tax/'), L('Tax Projection (old vs new regime)', '/payroll/my-tax/'),
            L('Investment Proofs', '/payroll/my-tax/'), L(f'Download Form 16 ({fy})', f'/api/v1/payroll/form16/?financial_year={fy}')]},
        {'title': 'Quick Info', 'icon': 'fa-bolt', 'links': [
            L('Leave Balances', '/leave/balance/'), L('Holiday List', '/leave/holidays/'), L('My Documents', '/me/documents/')]},
        {'title': 'Workflow', 'icon': 'fa-sitemap', 'links': [
            L('My Approvers', '/workflow/my-approvers/'), L('My Requests', '/me/requests/'),
            L('Organisation Chart', '/me/org-chart/'), L('Company Org Chart', '/me/org-chart/?view=company')]},
        {'title': 'Confirmation', 'icon': 'fa-user-check', 'links': [L('Request Confirmation', '/me/confirmation/')]},
        {'title': 'Resignation', 'icon': 'fa-door-open', 'links': [L('Resignation Request', '/me/resignation/')]},
    ]
    leave = [
        {'title': 'My Info', 'icon': 'fa-circle-info', 'links': [
            L('My Leave Register', '/me/leave/register/'), L('Leave Rules', '/me/leave/rules/'),
            L('Leave Balances', '/leave/balance/'), L('Holiday List', '/leave/holidays/')]},
        {'title': 'Leave Planner', 'icon': 'fa-umbrella-beach', 'links': [
            L('Add Leave Planned', '/me/leave/planner/add/'), L('View Planner', '/me/leave/planner/')]},
        {'title': 'Leave', 'icon': 'fa-file-pen', 'links': [
            L('Apply', '/leave/apply/'), L('Cancellation', '/me/leave/cancel/'), L('My Applications', '/leave/my-leaves/')]},
        {'title': 'Outdoor Duty', 'icon': 'fa-person-walking-luggage', 'links': [
            L('Apply', '/me/time/on-duty/'), L('Cancellation', '/me/leave/od-cancel/')]},
        {'title': 'Comp. Off', 'icon': 'fa-right-left', 'links': [
            L('Apply', '/me/leave/comp-off/'), L('Cancellation', '/me/leave/comp-off/#mine')]},
        {'title': 'Leave Encashment', 'icon': 'fa-money-bill-transfer', 'links': [L('Apply', '/me/leave/encashment/')]},
        {'title': 'Leave Adjustment', 'icon': 'fa-scale-balanced', 'links': [L('Request', '/me/leave/adjustment/')]},
    ]
    if getattr(user, 'can_approve_leaves', False):
        leave.append({'title': 'Approvals', 'icon': 'fa-check-double', 'links': [L('Leave Requests', '/leave/requests/')]})
    time = [
        {'title': 'Attendance', 'icon': 'fa-calendar-check', 'links': [L('My Attendance', '/attendance/'), L('Clock In / Out', '/attendance/clock/')]},
        {'title': 'Swipe', 'icon': 'fa-fingerprint', 'links': [L('Apply', '/me/time/missed-punch/')]},
        {'title': 'Short Time Off', 'icon': 'fa-person-walking-arrow-right', 'links': [L('Apply', '/me/time/short-time-off/')]},
        {'title': 'OT', 'icon': 'fa-business-time', 'links': [L('Apply', '/me/time/overtime/')]},
        {'title': 'Shift Change', 'icon': 'fa-arrows-rotate', 'links': [L('Request', '/me/time/shift-change/')]},
        {'title': 'My Requests', 'icon': 'fa-list-check', 'links': [L('All my requests', '/me/requests/')]},
    ]
    team = []
    if getattr(user, 'can_view_team_attendance', False):
        team.append(L('Team Attendance', '/attendance/team/'))
    if getattr(user, 'can_view_team_attendance', False) or getattr(user, 'is_approver', False):
        team.append(L('Approve Punches', '/attendance/team/approvals/'))
    if team:
        time.append({'title': 'My Team', 'icon': 'fa-users', 'links': team})
    pms = [{'title': 'Performance', 'icon': 'fa-trophy', 'links': [],
            'note': 'Goals and appraisals are not set up in WorkSphere yet. Ask HR when the appraisal cycle opens.'}]
    return [
        {'key': 'self', 'title': 'Self Service', 'icon': 'fa-house-user', 'groups': self_service, 'home': '/me/'},
        {'key': 'leave', 'title': 'Leave', 'icon': 'fa-calendar-check', 'groups': leave, 'home': '/leave/'},
        {'key': 'time', 'title': 'Time', 'icon': 'fa-user-clock', 'groups': time, 'home': '/attendance/'},
        {'key': 'pms', 'title': 'PMS', 'icon': 'fa-trophy', 'groups': pms, 'home': ''},
    ]


# ── Helpers ──────────────────────────────────────────────────────────────────

def self_required(view):
    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        emp = Employee.objects.select_related('department', 'designation', 'location', 'reporting_manager',
                                              'cost_center').filter(user=request.user).first()
        if emp is None:
            return render(request, 'self_service/no_profile.html', status=200)
        request.employee = emp
        return view(request, *args, **kwargs)
    return wrapper


def _style_form(form):
    from apps.hr_admin.records import formfield_callback  # noqa: F401  (widget conventions)
    for f in form.fields.values():
        w = f.widget
        if isinstance(w, forms.CheckboxInput):
            w.attrs['class'] = 'ws-check'
        elif not isinstance(w, (forms.ClearableFileInput, forms.FileInput)):
            w.attrs['class'] = 'ws-input'
        if isinstance(w, forms.Textarea):
            w.attrs['rows'] = 3
    return form


def _model_form(model, fields):
    from apps.hr_admin.records import formfield_callback
    return forms.models.modelform_factory(model, fields=fields, formfield_callback=formfield_callback)


def _mask(value, keep=4):
    value = (value or '').strip()
    if not value:
        return ''
    return '•' * max(len(value) - keep, 0) + value[-keep:]


def _display(obj, name):
    field = obj._meta.get_field(name)
    value = getattr(obj, name)
    if getattr(field, 'choices', None):
        value = getattr(obj, f'get_{name}_display')()
    if isinstance(value, bool):
        return 'Yes' if value else 'No'
    if value in (None, ''):
        return '—'
    if hasattr(value, 'strftime'):
        return value.strftime('%d %b %Y')
    return str(value)


def _notify(users, title, message, link=''):
    try:
        from apps.notifications.models import Notification
        Notification.objects.bulk_create([
            Notification(user=u, notification_type='general', title=title[:200], message=message, link=link[:500])
            for u in users if u is not None])
    except Exception:
        pass


def _hr_users():
    from apps.authentication.models import User
    return list(User.objects.filter(role__in=HR_ROLES, is_active=True))


def _section(request, template, **ctx):
    return render(request, template, {'emp': request.employee, **ctx})


# ── Home (the Self Service menu as a page, for phones and bookmarks) ────────

@self_required
def home(request):
    return _section(request, 'self_service/home.html', menu=menus_for(request.user)[0])


# ── Single-record pages ──────────────────────────────────────────────────────

EMPLOYMENT_ROWS = [
    ('Employee code', lambda e: e.employee_code), ('Employee ID', lambda e: e.employee_id),
    ('Designation', lambda e: e.designation.name if e.designation_id else '—'),
    ('Department', lambda e: e.department.name if e.department_id else '—'),
    ('Location', lambda e: e.location.name if e.location_id else '—'),
    ('Reporting manager', lambda e: e.reporting_manager.get_full_name() if e.reporting_manager_id else 'Not assigned'),
    ('Cost centre', lambda e: str(e.cost_center) if e.cost_center_id else '—'),
    ('Employment type', lambda e: e.get_employment_type_display()), ('Status', lambda e: e.get_status_display()),
    ('Date of joining', lambda e: e.joining_date.strftime('%d %b %Y') if e.joining_date else '—'),
    ('Probation ends', lambda e: e.probation_end_date.strftime('%d %b %Y') if e.probation_end_date else '—'),
    ('Confirmation date', lambda e: e.confirmation_date.strftime('%d %b %Y') if e.confirmation_date else 'Not confirmed yet'),
    ('Official email', lambda e: e.official_email),
]

SINGLES = {
    'employment': {'title': 'Employment', 'view': None, 'edit': []},
    'contact': {'title': 'Contact', 'view': ['official_email', 'personal_email', 'mobile', 'alternate_mobile',
                                             'current_address', 'permanent_address', 'city', 'state', 'country', 'pincode'],
                'edit': ['personal_email', 'mobile', 'alternate_mobile', 'current_address', 'permanent_address',
                         'city', 'state', 'country', 'pincode']},
    'personal': {'title': 'Personal', 'view': ['first_name', 'middle_name', 'last_name', 'gender', 'date_of_birth',
                                               'blood_group', 'marital_status', 'nationality', 'religion'],
                 'edit': ['blood_group', 'marital_status', 'nationality', 'religion']},
}


@self_required
def single_view(request, section):
    spec = SINGLES.get(section)
    if not spec:
        raise Http404
    emp = request.employee
    if section == 'employment':
        rows = [(label, fn(emp)) for label, fn in EMPLOYMENT_ROWS]
    else:
        rows = [(str(emp._meta.get_field(n).verbose_name).capitalize(), _display(emp, n)) for n in spec['view']]
    note = 'Name, gender and date of birth can only be corrected by HR.' if section == 'personal' else \
        ('Your official email is managed by HR.' if section == 'contact' else
         'Employment details are maintained by HR. Use My Requests to ask for a correction.')
    return _section(request, 'self_service/single.html', section=section, title=spec['title'], rows=rows,
                    can_edit=bool(spec['edit']), note=note)


@self_required
def single_edit(request, section):
    spec = SINGLES.get(section)
    if not spec or not spec['edit']:
        raise Http404
    emp = request.employee
    Form = _model_form(Employee, spec['edit'])
    form = _style_form(Form(request.POST or None, instance=emp))
    if request.method == 'POST' and form.is_valid():
        if 'mobile' in form.cleaned_data and not re.fullmatch(r'[0-9+\- ]{7,15}', form.cleaned_data['mobile'] or ''):
            form.add_error('mobile', 'Enter a valid phone number.')
        else:
            form.save()
            messages.success(request, f'{spec["title"]} details updated.')
            return redirect(f'/me/{section}/')
    return _section(request, 'self_service/form.html', title=f'Edit {spec["title"].lower()} details', form=form,
                    back=f'/me/{section}/', crumb=spec['title'])


STATUTORY_VIEW = [('PAN', 'pan_number', 6), ('Aadhaar', 'aadhaar_number', 4), ('UAN', 'uan_number', 0),
                  ('PF number', 'pf_number', 0), ('ESI number', 'esi_number', 0), ('PT number', 'pt_number', 0)]
STATUTORY_EDIT = ['passport_number', 'passport_expiry', 'driving_license_number', 'driving_license_expiry']


@self_required
def statutory_view(request):
    st = EmployeeStatutory.objects.filter(employee=request.employee).first()
    rows = []
    for label, name, keep in STATUTORY_VIEW:
        value = getattr(st, name, '') if st else ''
        rows.append((label, (_mask(value, 4) if keep else value) or '—'))
    for name in STATUTORY_EDIT:
        rows.append((str(EmployeeStatutory._meta.get_field(name).verbose_name).capitalize(),
                     _display(st, name) if st else '—'))
    if st:
        rows += [('PF applicable', 'Yes' if st.is_pf_applicable else 'No'),
                 ('ESI applicable', 'Yes' if st.is_esi_applicable else 'No')]
    return _section(request, 'self_service/single.html', section='statutory', title='Statutory & ID details',
                    rows=rows, can_edit=True, edit_label='Edit passport & driving licence',
                    note='PAN, Aadhaar, UAN, PF and ESI numbers are kept by HR because payroll and statutory returns use them.')


@self_required
def statutory_edit(request):
    st = EmployeeStatutory.objects.filter(employee=request.employee).first() or EmployeeStatutory(employee=request.employee)
    Form = _model_form(EmployeeStatutory, STATUTORY_EDIT)
    form = _style_form(Form(request.POST or None, instance=st))
    if request.method == 'POST' and form.is_valid():
        obj = form.save(commit=False)
        obj.employee = request.employee
        obj.save()
        messages.success(request, 'Passport and driving licence details updated.')
        return redirect('/me/statutory/')
    return _section(request, 'self_service/form.html', title='Edit passport & driving licence', form=form,
                    back='/me/statutory/', crumb='Statutory')


# ── Lists the employee maintains (family, skills, …) ────────────────────────

LISTS = {
    'family': (EmployeeFamily, 'Family Members', 'fa-people-roof',
               ['name', 'relationship', 'date_of_birth', 'is_nominee', 'nominee_percentage', 'is_dependent']),
    'emergency': (EmergencyContact, 'Emergency Contacts', 'fa-phone',
                  ['name', 'relationship', 'phone', 'alternate_phone', 'address', 'is_primary']),
    'skills': (EmployeeSkill, 'Skills', 'fa-star', ['skill_name', 'proficiency', 'years_of_experience']),
    'qualifications': (EmployeeEducation, 'Qualifications', 'fa-graduation-cap',
                       ['degree', 'institution', 'field_of_study', 'start_year', 'end_year', 'grade', 'is_highest']),
    'experience': (EmployeeExperience, 'Previous Experience', 'fa-briefcase',
                   ['company_name', 'designation', 'start_date', 'end_date', 'is_current', 'reason_for_leaving']),
}


def _rows(model, fields, qs):
    return [{'pk': o.pk, 'cells': [_display(o, f) for f in fields]} for o in qs]


@self_required
def list_view(request, section):
    if section not in LISTS:
        raise Http404
    model, title, icon, fields = LISTS[section]
    qs = model.objects.filter(employee=request.employee)
    headers = [str(model._meta.get_field(f).verbose_name).capitalize() for f in fields]
    return _section(request, 'self_service/list.html', section=section, title=title, icon=icon,
                    headers=headers, rows=_rows(model, fields, qs), editable=True)


@self_required
def nominees_view(request):
    fields = ['name', 'relationship', 'date_of_birth', 'nominee_percentage']
    qs = EmployeeFamily.objects.filter(employee=request.employee, is_nominee=True)
    total = sum((o.nominee_percentage or Decimal('0')) for o in qs)
    headers = [str(EmployeeFamily._meta.get_field(f).verbose_name).capitalize() for f in fields]
    note = f'Nomination total: {fmt_days(total)}%.' + ('' if total == 100 or not qs else ' It should add up to 100%.')
    return _section(request, 'self_service/list.html', section='family', title='Nominees', icon='fa-hand-holding-heart',
                    headers=headers, rows=_rows(EmployeeFamily, fields, qs), editable=False, note=note,
                    edit_hint='Nominees are family members marked "Is nominee". Edit them under Family.')


def _nominee_total_ok(emp, form, instance):
    if not form.cleaned_data.get('is_nominee'):
        return True
    others = EmployeeFamily.objects.filter(employee=emp, is_nominee=True)
    if instance is not None and instance.pk:
        others = others.exclude(pk=instance.pk)
    total = sum((o.nominee_percentage or Decimal('0')) for o in others) + (form.cleaned_data.get('nominee_percentage') or 0)
    if total > 100:
        form.add_error('nominee_percentage', f'Nominee shares would add up to {fmt_days(total)}%. The total cannot exceed 100%.')
        return False
    return True


@self_required
def list_edit(request, section, pk=None):
    if section not in LISTS:
        raise Http404
    model, title, icon, fields = LISTS[section]
    instance = None
    if pk is not None:
        instance = model.objects.filter(employee=request.employee, pk=pk).first()
        if instance is None:
            raise Http404
    Form = _model_form(model, fields)
    form = _style_form(Form(request.POST or None, instance=instance))
    if request.method == 'POST' and 'delete' in request.POST and instance is not None:
        instance.delete()
        messages.success(request, f'Removed from {title.lower()}.')
        return redirect(f'/me/{section}/')
    if request.method == 'POST' and form.is_valid():
        ok = True
        if section == 'family':
            ok = _nominee_total_ok(request.employee, form, instance)
        if ok:
            obj = form.save(commit=False)
            obj.employee = request.employee
            obj.save()
            messages.success(request, f'{title[:-1] if title.endswith("s") else title} saved.')
            return redirect(f'/me/{section}/')
    singular = {'family': 'family member', 'emergency': 'emergency contact', 'skills': 'skill',
                'qualifications': 'qualification', 'experience': 'previous job'}[section]
    return _section(request, 'self_service/form.html', title=('Edit ' if instance else 'Add ') + singular,
                    form=form, back=f'/me/{section}/', crumb=title, can_delete=instance is not None)


# ── Bank ─────────────────────────────────────────────────────────────────────

class BankChangeForm(forms.Form):
    bank_name = forms.CharField(max_length=100)
    account_number = forms.CharField(max_length=30, label='Account number')
    confirm_account_number = forms.CharField(max_length=30, label='Re-enter account number')
    ifsc_code = forms.CharField(max_length=11, label='IFSC code')
    branch_name = forms.CharField(max_length=100, required=False)
    account_type = forms.ChoiceField(choices=EmployeeBank.ACCOUNT_TYPE_CHOICES)

    def clean(self):
        data = super().clean()
        acc = re.sub(r'\s', '', data.get('account_number') or '')
        if acc and not acc.isdigit():
            self.add_error('account_number', 'Use digits only.')
        if acc and acc != re.sub(r'\s', '', data.get('confirm_account_number') or ''):
            self.add_error('confirm_account_number', 'The account numbers do not match.')
        ifsc = (data.get('ifsc_code') or '').upper().strip()
        if ifsc and not re.fullmatch(r'[A-Z]{4}0[A-Z0-9]{6}', ifsc):
            self.add_error('ifsc_code', 'IFSC is 11 characters, like HDFC0001234.')
        data['account_number'], data['ifsc_code'] = acc, ifsc
        return data


@self_required
def bank_view(request):
    accounts = list(EmployeeBank.objects.filter(employee=request.employee).order_by('-is_primary', '-is_verified'))
    rows = [{'bank': a.bank_name, 'account': _mask(a.account_number, 4), 'ifsc': a.ifsc_code,
             'branch': a.branch_name or '—', 'type': a.get_account_type_display(),
             'state': 'Salary account' if a.is_primary and a.is_verified else ('Waiting for HR verification' if not a.is_verified else 'Verified')}
            for a in accounts]
    return _section(request, 'self_service/bank.html', rows=rows)


@self_required
def bank_change(request):
    form = _style_form(BankChangeForm(request.POST or None))
    if request.method == 'POST' and form.is_valid():
        d = form.cleaned_data
        with transaction.atomic():
            EmployeeBank.objects.filter(employee=request.employee, is_verified=False).delete()
            EmployeeBank.objects.create(employee=request.employee, bank_name=d['bank_name'], account_number=d['account_number'],
                                        ifsc_code=d['ifsc_code'], branch_name=d.get('branch_name', ''),
                                        account_type=d['account_type'], is_primary=False, is_verified=False)
        _notify(_hr_users(), 'Bank account change to verify',
                f'{request.employee.get_full_name()} ({request.employee.employee_code}) asked to change their salary account.',
                f'/manage/employees/{request.employee.id}/')
        messages.success(request, 'Bank change submitted. Salary keeps going to your current account until HR verifies the new one.')
        return redirect('/me/bank/')
    return _section(request, 'self_service/form.html', title='Change bank account', form=form, back='/me/bank/',
                    crumb='Bank', note='The new account is used for salary only after HR verifies it.')


# ── Documents ────────────────────────────────────────────────────────────────

ALLOWED_DOC_EXT = ('.pdf', '.jpg', '.jpeg', '.png')


class DocumentForm(forms.Form):
    document_type = forms.CharField(max_length=50, label='Document', help_text='e.g. PAN card, Degree certificate')
    file = forms.FileField(help_text='PDF, JPG or PNG, up to 5 MB.')

    def clean_file(self):
        f = self.cleaned_data['file']
        if not f.name.lower().endswith(ALLOWED_DOC_EXT):
            raise forms.ValidationError('Upload a PDF, JPG or PNG file.')
        if f.size > 5 * 1024 * 1024:
            raise forms.ValidationError('The file is larger than 5 MB.')
        return f


@self_required
def documents(request):
    emp = request.employee
    form = _style_form(DocumentForm(request.POST or None, request.FILES or None))
    if request.method == 'POST':
        fulfil = request.POST.get('fulfil')
        if fulfil:
            doc = EmployeeDocument.objects.filter(employee=emp, pk=fulfil, status__in=('requested', 'rejected')).first()
            upload = request.FILES.get('file')
            if doc and upload and upload.name.lower().endswith(ALLOWED_DOC_EXT) and upload.size <= 5 * 1024 * 1024:
                doc.file, doc.status = upload, 'submitted'
                doc.save(update_fields=['file', 'status'])
                messages.success(request, f'{doc.document_type} uploaded. HR will review it.')
            else:
                messages.error(request, 'Choose a PDF, JPG or PNG file up to 5 MB.')
            return redirect('/me/documents/')
        if form.is_valid():
            EmployeeDocument.objects.create(employee=emp, document_type=form.cleaned_data['document_type'],
                                            file=form.cleaned_data['file'], status='submitted')
            messages.success(request, 'Document uploaded. HR will review it.')
            return redirect('/me/documents/')
    docs = EmployeeDocument.objects.filter(employee=emp).order_by('-created_at')
    return _section(request, 'self_service/documents.html', docs=docs, form=form)


# ── Salary ───────────────────────────────────────────────────────────────────

@self_required
def ctc(request):
    from apps.payroll.models import EmployeeSalary
    today = timezone.localdate()
    salaries = list(EmployeeSalary.objects.filter(employee=request.employee).select_related('salary_structure')
                    .order_by('-effective_from'))
    current = next((s for s in salaries if s.is_active and s.effective_from <= today
                    and (s.effective_to is None or s.effective_to >= today)), salaries[0] if salaries else None)
    lines = []
    if current:
        for label, name in (('Basic', 'basic'), ('HRA', 'hra'), ('Special allowance', 'special_allowance'),
                            ('Medical allowance', 'medical_allowance'), ('Conveyance', 'conveyance_allowance'),
                            ('Other allowances', 'other_allowances')):
            v = getattr(current, name) or Decimal('0')
            if v:
                lines.append({'label': label, 'monthly': v, 'annual': v * 12})
    return _section(request, 'self_service/ctc.html', current=current, lines=lines, history=salaries)


# ── Workflow: my requests, org chart ─────────────────────────────────────────

@self_required
def my_requests(request):
    from apps.attendance.models import Attendance, ODApplication, ShortTimeOff
    from apps.leave_management.models import LeaveApplication
    from apps.workflow import approvers
    from apps.workflow.models import SwipeRequest
    emp = request.employee
    if request.method == 'POST':
        kind, pk = request.POST.get('kind'), request.POST.get('pk')
        from apps.attendance.models import OvertimeRequest
        from apps.leave_management.models import CompOffRequest, LeaveAdjustmentRequest, LeaveEncashmentRequest
        from apps.shifts.models import ShiftChangeRequest
        model = {'od': ODApplication, 'sto': ShortTimeOff, 'ss': SelfServiceRequest, 'co': CompOffRequest,
                 'enc': LeaveEncashmentRequest, 'adj': LeaveAdjustmentRequest, 'ot': OvertimeRequest,
                 'shift': ShiftChangeRequest}.get(kind)
        obj = model.objects.filter(employee=emp, pk=pk, status='pending').first() if model else None
        if obj:
            obj.status = 'cancelled'
            obj.save(update_fields=['status'])
            messages.success(request, 'Request cancelled.')
        else:
            messages.error(request, 'Only your own pending requests can be cancelled.')
        return redirect('/me/requests/')

    def waiting_on(module, level):
        try:
            stage, total = approvers.stage_at(emp, module, level)
            return stage.as_dict()['approver_name'] + (f' (stage {stage.number} of {total})' if total > 1 else '')
        except Exception:
            return ''

    rows = []
    for a in LeaveApplication.objects.filter(employee=emp).select_related('leave_type')[:50]:
        rows.append({'type': 'Leave', 'when': a.created_at, 'detail': f'{a.leave_type.name} · {a.from_date:%d %b} – {a.to_date:%d %b} · {fmt_days(a.total_days)} day(s)',
                     'status': a.status, 'waiting': waiting_on('leave', a.current_approval_level) if a.status == 'pending' else ''})
    for s in SwipeRequest.objects.filter(employee=emp).select_related('attendance')[:50]:
        day = s.attendance.date if s.attendance else s.created_at.date()
        rows.append({'type': 'Missed punch', 'when': s.created_at, 'detail': f'{day:%d %b %Y} · {s.get_request_type_display()}',
                     'status': s.status, 'waiting': waiting_on('swipe_request', s.current_level) if s.status == 'pending' else ''})
    for att in Attendance.objects.filter(employee=emp, approval_status__in=('pending', 'rejected')).order_by('-date')[:30]:
        rows.append({'type': 'Attendance punch', 'when': att.created_at, 'detail': f'{att.date:%d %b %Y}',
                     'status': att.approval_status, 'waiting': waiting_on('attendance', att.approval_level) if att.approval_status == 'pending' else ''})
    for o in ODApplication.objects.filter(employee=emp)[:50]:
        rows.append({'type': 'On duty', 'when': o.created_at, 'detail': f'{o.from_date:%d %b} – {o.to_date:%d %b} · {o.get_od_type_display()}',
                     'status': o.status, 'waiting': 'HR' if o.status == 'pending' else '', 'cancel': ('od', o.pk) if o.status == 'pending' else None})
    for t in ShortTimeOff.objects.filter(employee=emp)[:50]:
        rows.append({'type': 'Short time off', 'when': t.created_at, 'detail': f'{t.date:%d %b %Y} · {t.from_time:%H:%M}–{t.to_time:%H:%M}',
                     'status': t.status, 'waiting': 'HR' if t.status == 'pending' else '', 'cancel': ('sto', t.pk) if t.status == 'pending' else None})
    for r in SelfServiceRequest.objects.filter(employee=emp)[:50]:
        rows.append({'type': r.get_request_type_display() + ' request', 'when': r.created_at, 'detail': (r.message or '')[:80],
                     'status': r.status, 'waiting': 'HR' if r.status == 'pending' else '', 'cancel': ('ss', r.pk) if r.status == 'pending' else None})
    from apps.attendance.models import OvertimeRequest
    from apps.leave_management.models import CompOffRequest, LeaveAdjustmentRequest, LeaveEncashmentRequest
    from apps.shifts.models import ShiftChangeRequest
    extra = [
        ('Comp off', 'co', CompOffRequest.objects.filter(employee=emp), lambda o: f'Worked {o.worked_date:%d %b %Y} · {fmt_days(o.days)} day(s)'),
        ('Leave encashment', 'enc', LeaveEncashmentRequest.objects.filter(employee=emp).select_related('leave_type'), lambda o: f'{fmt_days(o.days)} day(s) {o.leave_type.name}'),
        ('Leave adjustment', 'adj', LeaveAdjustmentRequest.objects.filter(employee=emp).select_related('leave_type'), lambda o: f'{o.leave_type.name} {fmt_days(o.days, True)} day(s)'),
        ('Overtime', 'ot', OvertimeRequest.objects.filter(employee=emp), lambda o: f'{o.date:%d %b %Y} · {o.minutes / 60:g} hour(s)'),
        ('Shift change', 'shift', ShiftChangeRequest.objects.filter(employee=emp).select_related('requested_shift'), lambda o: f'{o.requested_shift.name} from {o.from_date:%d %b}'),
    ]
    for label, key, qs, describe in extra:
        for o in qs[:50]:
            rows.append({'type': label, 'when': o.created_at, 'detail': describe(o), 'status': o.status,
                         'waiting': 'HR' if o.status == 'pending' else '', 'cancel': (key, o.pk) if o.status == 'pending' else None})
    exit_case = EmployeeExit.objects.filter(employee=emp).first()
    if exit_case:
        rows.append({'type': 'Resignation', 'when': exit_case.created_at, 'detail': f'Last day requested {exit_case.requested_last_working_day or "—"}',
                     'status': exit_case.get_status_display(), 'waiting': 'HR' if exit_case.status == 'initiated' else ''})
    rows.sort(key=lambda r: r['when'], reverse=True)
    status_filter = request.GET.get('status', '')
    if status_filter:
        rows = [r for r in rows if str(r['status']).lower() == status_filter]
    return _section(request, 'self_service/requests.html', rows=rows, status_filter=status_filter)


@self_required
def org_chart(request):
    emp = request.employee
    if request.GET.get('view') == 'company':
        people = list(Employee.objects.filter(status='active').select_related('designation', 'department')
                      .order_by('first_name'))
        children = {}
        ids = {p.id for p in people}
        for p in people:
            parent = p.reporting_manager_id if p.reporting_manager_id in ids else None
            children.setdefault(parent, []).append(p)

        def build(parent, depth=0):
            return [{'p': p, 'me': p.id == emp.id, 'kids': build(p.id, depth + 1) if depth < 12 else []}
                    for p in children.get(parent, [])]
        return _section(request, 'self_service/org_company.html', tree=build(None), count=len(people))
    chain = []
    node, seen = emp.reporting_manager, set()
    while node is not None and node.id not in seen and len(chain) < 10:
        seen.add(node.id)
        chain.insert(0, node)
        node = node.reporting_manager
    peers = (Employee.objects.filter(reporting_manager_id=emp.reporting_manager_id, status='active').exclude(id=emp.id)
             .select_related('designation') if emp.reporting_manager_id else Employee.objects.none())
    reports = Employee.objects.filter(reporting_manager=emp, status='active').select_related('designation')
    return _section(request, 'self_service/org_chart.html', chain=chain, peers=peers, reports=reports)


# ── Confirmation and resignation ─────────────────────────────────────────────

@self_required
def confirmation(request):
    emp = request.employee
    pending = SelfServiceRequest.objects.filter(employee=emp, request_type='confirmation', status='pending').first()
    if request.method == 'POST' and not emp.confirmation_date and not pending:
        SelfServiceRequest.objects.create(employee=emp, request_type='confirmation',
                                          message=request.POST.get('message', '').strip()[:2000])
        users = _hr_users() + ([emp.reporting_manager.user] if emp.reporting_manager_id and emp.reporting_manager.user_id else [])
        _notify(users, 'Confirmation request', f'{emp.get_full_name()} ({emp.employee_code}) asked to be confirmed.',
                '/manage/records/employees/selfservicerequest/')
        messages.success(request, 'Confirmation request sent to HR.')
        return redirect('/me/confirmation/')
    history = SelfServiceRequest.objects.filter(employee=emp, request_type='confirmation')
    return _section(request, 'self_service/confirmation.html', pending=pending, history=history)


class ResignationForm(forms.Form):
    requested_last_working_day = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}),
                                                 label='Requested last working day')
    reason = forms.CharField(widget=forms.Textarea, max_length=3000)

    def clean_requested_last_working_day(self):
        d = self.cleaned_data['requested_last_working_day']
        if d < timezone.localdate():
            raise forms.ValidationError('Choose today or a later date.')
        return d


@self_required
def resignation(request):
    emp = request.employee
    exit_case = EmployeeExit.objects.filter(employee=emp).first()
    active = exit_case if exit_case and exit_case.status not in ('cancelled',) else None
    if request.method == 'POST' and request.POST.get('action') == 'withdraw':
        if active and active.status == 'initiated':
            active.status = 'cancelled'
            active.save(update_fields=['status', 'updated_at'])
            _notify(_hr_users(), 'Resignation withdrawn', f'{emp.get_full_name()} withdrew their resignation.',
                    f'/manage/employee-lifecycle/?employee={emp.id}')
            messages.success(request, 'Your resignation has been withdrawn.')
        else:
            messages.error(request, 'HR has already started processing your exit. Please speak to HR.')
        return redirect('/me/resignation/')
    notice = 30
    try:
        from apps.payroll.services.policy import statutory_setting
        notice = statutory_setting(timezone.localdate()).default_notice_period_days or 30
    except Exception:
        pass
    initial = {'requested_last_working_day': timezone.localdate() + timedelta(days=notice)}
    form = _style_form(ResignationForm(request.POST or None, initial=initial))
    if request.method == 'POST' and not active and form.is_valid():
        d = form.cleaned_data
        values = {'resignation_date': timezone.localdate(), 'requested_last_working_day': d['requested_last_working_day'],
                  'exit_type': 'resignation', 'reason': d['reason'], 'status': 'initiated',
                  'approved_last_working_day': None, 'approved_by': None}
        EmployeeExit.objects.update_or_create(employee=emp, defaults=values)
        users = _hr_users() + ([emp.reporting_manager.user] if emp.reporting_manager_id and emp.reporting_manager.user_id else [])
        _notify(users, 'Resignation submitted',
                f'{emp.get_full_name()} ({emp.employee_code}) resigned. Requested last day: {d["requested_last_working_day"]:%d %b %Y}.',
                f'/manage/employee-lifecycle/?employee={emp.id}')
        messages.success(request, 'Resignation submitted to HR and your manager.')
        return redirect('/me/resignation/')
    return _section(request, 'self_service/resignation.html', exit_case=active, form=form, notice=notice)


# ── Time requests: on duty, short time off, missed punch ────────────────────

class ODForm(forms.Form):
    od_type = forms.ChoiceField(label='Type', choices=[])
    from_date = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}))
    to_date = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}))
    client_name = forms.CharField(max_length=200, required=False, label='Client / place')
    location = forms.CharField(max_length=300, required=False)
    reason = forms.CharField(widget=forms.Textarea, label='Purpose')

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        from apps.attendance.models import ODApplication
        self.fields['od_type'].choices = ODApplication.OD_TYPE_CHOICES

    def clean(self):
        d = super().clean()
        if d.get('from_date') and d.get('to_date') and d['from_date'] > d['to_date']:
            self.add_error('to_date', 'To date must be on or after the from date.')
        return d


class STOForm(forms.Form):
    date = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}))
    from_time = forms.TimeField(widget=forms.TimeInput(attrs={'type': 'time'}))
    to_time = forms.TimeField(widget=forms.TimeInput(attrs={'type': 'time'}))
    reason = forms.CharField(widget=forms.Textarea)

    def clean(self):
        d = super().clean()
        if d.get('from_time') and d.get('to_time') and d['from_time'] >= d['to_time']:
            self.add_error('to_time', 'End time must be after the start time.')
        return d


@self_required
def time_request(request, kind):
    from apps.attendance.models import ODApplication, ShortTimeOff
    emp = request.employee
    if kind == 'on-duty':
        form = _style_form(ODForm(request.POST or None))
        if request.method == 'POST' and form.is_valid():
            d = form.cleaned_data
            ODApplication.objects.create(employee=emp, od_type=d['od_type'], from_date=d['from_date'], to_date=d['to_date'],
                                         total_days=(d['to_date'] - d['from_date']).days + 1, client_name=d['client_name'],
                                         location=d['location'], reason=d['reason'])
            _notify(_hr_users(), 'On-duty request', f'{emp.get_full_name()} applied for on duty {d["from_date"]:%d %b}–{d["to_date"]:%d %b}.',
                    '/manage/records/attendance/odapplication/')
            messages.success(request, 'On-duty request submitted.')
            return redirect('/me/time/on-duty/')
        items = [{'detail': f'{o.from_date:%d %b} – {o.to_date:%d %b} · {o.get_od_type_display()}', 'status': o.status,
                  'when': o.created_at} for o in ODApplication.objects.filter(employee=emp)[:30]]
        return _section(request, 'self_service/time_request.html', title='On Duty', form=form, items=items,
                        intro='Apply when you work away from your office: client visits, travel, training.')
    if kind == 'short-time-off':
        form = _style_form(STOForm(request.POST or None))
        if request.method == 'POST' and form.is_valid():
            d = form.cleaned_data
            from datetime import datetime as dt
            minutes = int((dt.combine(d['date'], d['to_time']) - dt.combine(d['date'], d['from_time'])).total_seconds() // 60)
            ShortTimeOff.objects.create(employee=emp, date=d['date'], from_time=d['from_time'], to_time=d['to_time'],
                                        duration_minutes=minutes, reason=d['reason'])
            _notify(_hr_users(), 'Short time off request', f'{emp.get_full_name()} asked for {minutes} minutes off on {d["date"]:%d %b}.',
                    '/manage/records/attendance/shorttimeoff/')
            messages.success(request, 'Short time off request submitted.')
            return redirect('/me/time/short-time-off/')
        items = [{'detail': f'{t.date:%d %b %Y} · {t.from_time:%H:%M}–{t.to_time:%H:%M} ({t.duration_minutes} min)',
                  'status': t.status, 'when': t.created_at} for t in ShortTimeOff.objects.filter(employee=emp)[:30]]
        return _section(request, 'self_service/time_request.html', title='Short Time Off', form=form, items=items,
                        intro='Ask for a few hours off: late arrival, early leaving or a long break.')
    if kind == 'missed-punch':
        return _section(request, 'self_service/missed_punch.html')
    if kind in ('overtime', 'shift-change'):
        from .self_service_leave import simple_request
        return simple_request.__wrapped__(request, kind)
    raise Http404


def single_or_list(request, section):
    if section in SINGLES:
        return single_view(request, section)
    if section in LISTS:
        return list_view(request, section)
    raise Http404


def employee_menus(request):
    """Context processor: hover menus for the employee portal sidebar."""
    user = getattr(request, 'user', None)
    if not (user and user.is_authenticated) or getattr(user, 'is_admin_portal', False):
        return {}
    try:
        return {'employee_menus': menus_for(user)}
    except Exception:
        return {}
