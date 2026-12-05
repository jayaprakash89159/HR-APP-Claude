"""Records manager: every model Django admin offers (plus the project models it
does not register), managed from the WorkSphere admin portal.

Each screen reads the model's Django admin configuration (list_display,
search_fields, list_filter, fieldsets, readonly_fields, inlines), so the portal
offers what /admin/ offers, styled like the rest of the app.

Who may see or change what is decided here (SECTIONS), by role.
"""
from dataclasses import dataclass, field
from datetime import timedelta

from django import forms
from django.apps import apps
from django.contrib import admin
from django.contrib.admin.utils import (display_for_field, display_for_value, flatten_fieldsets,
                                        get_fields_from_path, label_for_field, lookup_field)
from django.db import models
from django.forms.models import inlineformset_factory, modelform_factory
from django.utils import timezone
from django.utils.html import strip_tags
from django.utils.text import capfirst

HR = {'super_admin', 'hr_admin', 'hr_executive'}
PAYROLL = {'super_admin', 'payroll_admin', 'finance'}
ADMIN_VIEW = HR | PAYROLL | {'auditor'}
SUPER = {'super_admin'}
SUPER_VIEW = {'super_admin', 'hr_admin', 'auditor'}


@dataclass
class Entry:
    label: str                    # "app_label.ModelName"
    title: str
    icon: str = 'fa-table'
    readonly: bool = False        # nobody adds, changes or deletes here
    note: str = ''                # shown above the list and the form
    sidebar: bool = True
    section: 'Section' = None
    extra_editors: frozenset = frozenset()   # roles that may edit this entry besides the section's editors

    @property
    def model(self):
        return apps.get_model(self.label)

    @property
    def app_label(self):
        return self.model._meta.app_label

    @property
    def model_name(self):
        return self.model._meta.model_name


@dataclass
class Section:
    key: str
    title: str
    nav: str                      # sidebar module the links go under
    view: set
    edit: set
    entries: list = field(default_factory=list)


WORKFLOW_NOTE = ('Editing here changes the record directly. To approve or reject requests, '
                 'use the approval pages so balances and notifications are handled.')

SECTIONS = [
    Section('organisation', 'Employee Master', 'Employee Master', ADMIN_VIEW, HR, [
        Entry('employees.Employee', 'Employee Master (all fields)', 'fa-id-card'),
        Entry('employees.EmergencyContact', 'Emergency Contacts', 'fa-phone'),
        Entry('employees.EmployeeBank', 'Bank Accounts', 'fa-building-columns'),
        Entry('employees.EmployeeStatutory', 'Statutory Details (PF, ESI, PAN)', 'fa-scale-balanced'),
        Entry('employees.CostCenter', 'Cost Centres', 'fa-coins'),
        Entry('employees.Department', 'Departments', 'fa-sitemap', sidebar=False),
        Entry('employees.Designation', 'Designations', 'fa-id-badge', sidebar=False),
        Entry('employees.Location', 'Locations', 'fa-location-dot', sidebar=False),
    ]),
    Section('employee_records', 'Employee Records', 'Employee Records', ADMIN_VIEW, HR, [
        Entry('employees.EmployeeFamily', 'Family Members', 'fa-people-roof'),
        Entry('employees.EmployeeEducation', 'Education', 'fa-graduation-cap'),
        Entry('employees.EmployeeExperience', 'Work Experience', 'fa-briefcase'),
        Entry('employees.EmployeeSkill', 'Skills', 'fa-star'),
        Entry('employees.EmployeeLanguage', 'Languages', 'fa-language'),
        Entry('employees.EmployeeSocialProfile', 'Social Profiles', 'fa-share-nodes'),
        Entry('employees.EmployeeImmigration', 'Immigration (visa / permits)', 'fa-passport'),
        Entry('employees.EmployeeAsset', 'Assets Issued', 'fa-laptop'),
        Entry('employees.CompanyPolicy', 'Company Policies', 'fa-shield-halved'),
        Entry('employees.ReimbursementClaim', 'Reimbursement Claims', 'fa-receipt',
              note='Approve claims in the Request Inbox; approval adds them to the next payroll.'),
        Entry('employees.EmployeeDocument', 'Documents', 'fa-file-lines'),
        Entry('employees.EmployeeKYCCheck', 'KYC Checks', 'fa-user-shield'),
        Entry('employees.EmployeeOffer', 'Offers', 'fa-file-signature'),
        Entry('employees.EmployeeOnboarding', 'Onboarding', 'fa-person-walking-arrow-right'),
        Entry('employees.EmployeeMovement', 'Promotions and Transfers', 'fa-arrow-trend-up'),
        Entry('employees.EmployeeExit', 'Exits', 'fa-door-open'),
        Entry('employees.EmployeeFinalSettlement', 'Final Settlements', 'fa-file-invoice-dollar'),
        Entry('employees.SelfServiceRequest', 'Employee Requests (confirmation etc.)', 'fa-inbox'),
    ]),
    Section('attendance', 'Attendance', 'Attendance', ADMIN_VIEW, HR, [
        Entry('attendance.Attendance', 'Attendance Records', 'fa-table-list', note=WORKFLOW_NOTE),
        Entry('attendance.AttendanceRegularization', 'Regularizations', 'fa-pen-to-square'),
        Entry('attendance.ODApplication', 'On-Duty Applications', 'fa-person-walking-luggage'),
        Entry('attendance.ShortTimeOff', 'Short Time Off', 'fa-hourglass-half'),
        Entry('workflow.SwipeRequest', 'Missed Punch Requests', 'fa-fingerprint', note=WORKFLOW_NOTE),
        Entry('attendance.SwipeLog', 'Swipe Logs (device)', 'fa-wave-square'),
        Entry('attendance.OvertimeRequest', 'Overtime Requests', 'fa-business-time'),
        Entry('attendance.AttendancePolicy', 'Attendance Rules', 'fa-sliders',
              note='Easier to edit on Attendance → Attendance Rules.'),
    ]),
    Section('shifts', 'Shifts', 'Shifts', ADMIN_VIEW, HR, [
        Entry('shifts.Shift', 'Shifts', 'fa-business-time'),
        Entry('shifts.EmployeeShiftAssignment', 'Shift Assignments', 'fa-user-clock'),
        Entry('shifts.ShiftChangeRequest', 'Shift Change Requests', 'fa-right-left'),
    ]),
    Section('leave', 'Leave', 'Leave Management', ADMIN_VIEW, HR, [
        Entry('leave_management.LeaveApplication', 'Leave Applications (records)', 'fa-table-list', note=WORKFLOW_NOTE),
        Entry('leave_management.LeaveBalance', 'Leave Balances', 'fa-scale-unbalanced'),
        Entry('leave_management.LeaveCancellation', 'Leave Cancellations', 'fa-ban'),
        Entry('leave_management.HolidayCalendar', 'Holiday Calendar', 'fa-umbrella-beach'),
        Entry('leave_management.LeavePlan', 'Leave Plans', 'fa-calendar-plus'),
        Entry('leave_management.CompOffRequest', 'Comp Off Requests', 'fa-right-left'),
        Entry('leave_management.LeaveEncashmentRequest', 'Leave Encashment Requests', 'fa-money-bill-transfer'),
        Entry('leave_management.LeaveAdjustmentRequest', 'Leave Adjustment Requests', 'fa-scale-balanced'),
        Entry('leave_management.LeaveType', 'Leave Types', 'fa-list-check', sidebar=False),
    ]),
    Section('payroll', 'Payroll', 'Payroll', ADMIN_VIEW, PAYROLL, [
        Entry('payroll.PayrollAdjustment', 'Adjustments (bonus, arrears, deductions)', 'fa-plus-minus'),
        Entry('payroll.LoanRecord', 'Loans and Advances', 'fa-hand-holding-dollar'),
        Entry('payroll.LoanRepayment', 'Loan Repayments', 'fa-money-bill-transfer'),
        Entry('payroll.PayslipRecord', 'Payslip Records', 'fa-receipt'),
        Entry('payroll.TaxDeclaration', 'Tax Declarations', 'fa-file-invoice'),
        Entry('payroll.TaxDeclarationItem', 'Tax Declaration Items', 'fa-list-ol'),
        Entry('payroll.SalaryStructureComponent', 'Structure Components', 'fa-puzzle-piece'),
        Entry('payroll.IncomeTaxRegime', 'Income Tax Regimes', 'fa-landmark'),
        Entry('payroll.ProfessionalTaxSlab', 'Professional Tax Slabs', 'fa-stairs'),
        Entry('payroll.LabourWelfareFundRule', 'Labour Welfare Fund Rules', 'fa-hands-holding'),
        Entry('payroll.StatutorySetting', 'Statutory Settings (PF, ESI)', 'fa-sliders',
              extra_editors=frozenset({'hr_admin'}),
              note='HR and payroll set the PF/ESI percentages and the monthly deduction limits here.'),
        Entry('payroll.PayrollPeriod', 'Payroll Periods', 'fa-calendar-alt', sidebar=False),
        Entry('payroll.SalaryComponent', 'Salary Components', 'fa-sliders-h', sidebar=False),
        Entry('payroll.SalaryStructure', 'Salary Structures', 'fa-layer-group', sidebar=False),
        Entry('payroll.EmployeeSalary', 'Employee Salaries', 'fa-user-tag', sidebar=False),
    ]),
    Section('approvals', 'Approvals', 'Approval Setup', SUPER_VIEW, {'super_admin', 'hr_admin'}, [
        Entry('workflow.EmployeeApprover', 'Approver Chains (raw)', 'fa-user-check'),
        Entry('workflow.ApprovalModule', 'Approval Modules', 'fa-cubes'),
        Entry('workflow.ApprovalRule', 'Approval Rules', 'fa-ruler'),
        Entry('workflow.ApprovalAssignment', 'Approval Assignments', 'fa-user-tag'),
        Entry('workflow.ApprovalDelegation', 'Delegations', 'fa-user-group'),
        Entry('workflow.ApprovalWorkflow', 'Workflow Records', 'fa-diagram-project'),
        Entry('workflow.ApprovalStep', 'Workflow Steps', 'fa-shoe-prints'),
        Entry('workflow.ApprovalAction', 'Workflow Actions', 'fa-bolt'),
    ]),
    Section('administration', 'Administration', 'Administration', SUPER_VIEW, SUPER, [
        Entry('authentication.User', 'Users (all fields)', 'fa-users-gear'),
        Entry('auth.Group', 'Permission Groups', 'fa-user-lock'),
        Entry('notifications.Notification', 'Notifications', 'fa-bell'),
        Entry('authentication.DeviceToken', 'Device Tokens', 'fa-mobile-screen'),
        Entry('authentication.LoginHistory', 'Login History', 'fa-clock-rotate-left', readonly=True),
        Entry('audit.AuditLog', 'Audit Log (all fields)', 'fa-shield-halved', readonly=True),
    ]),
    Section('system', 'System', 'System', {'super_admin', 'auditor'}, SUPER, [
        Entry('django_celery_beat.PeriodicTask', 'Scheduled Tasks', 'fa-calendar-check'),
        Entry('django_celery_beat.IntervalSchedule', 'Interval Schedules', 'fa-repeat'),
        Entry('django_celery_beat.CrontabSchedule', 'Crontab Schedules', 'fa-clock'),
        Entry('django_celery_beat.ClockedSchedule', 'One-off Schedules', 'fa-stopwatch'),
        Entry('django_celery_beat.SolarSchedule', 'Solar Schedules', 'fa-sun'),
        Entry('django_celery_results.TaskResult', 'Task Results', 'fa-list-check', readonly=True),
        Entry('django_celery_results.GroupResult', 'Group Results', 'fa-layer-group', readonly=True),
        Entry('token_blacklist.OutstandingToken', 'Issued Login Tokens', 'fa-key', readonly=True),
        Entry('token_blacklist.BlacklistedToken', 'Revoked Login Tokens', 'fa-ban'),
    ]),
]

# Records a person must not change for themselves (salary, bank, payouts).
SELF_LOCKED = {'payroll.employeesalary', 'payroll.paysliprecord', 'payroll.payrolladjustment', 'payroll.loanrecord',
               'payroll.loanrepayment', 'employees.employeebank', 'employees.employeefinalsettlement',
               'leave_management.leavebalance'}

_BY_KEY = {}
for _section in SECTIONS:
    for _entry in _section.entries:
        _entry.section = _section


def _index():
    if not _BY_KEY:
        for section in SECTIONS:
            for entry in section.entries:
                try:
                    m = entry.model
                except LookupError:
                    continue
                _BY_KEY[(m._meta.app_label, m._meta.model_name)] = entry
    return _BY_KEY


def get_entry(app_label, model_name):
    return _index().get((app_label, model_name))


def all_entries():
    _index()
    return [e for s in SECTIONS for e in s.entries if (e.app_label, e.model_name) in _BY_KEY]


# ── Permissions ──────────────────────────────────────────────────────────────

def model_admin(model):
    return admin.site._registry.get(model) or admin.ModelAdmin(model, admin.site)


def _overridden(ma, name):
    return getattr(type(ma), name) is not getattr(admin.ModelAdmin, name)


def permissions(request, entry, obj=None):
    role = getattr(request.user, 'role', None)
    section = entry.section
    can_view = role in section.view or role in section.edit or role in entry.extra_editors
    can_edit = (role in section.edit or role in entry.extra_editors) and not entry.readonly
    if entry.label == 'authentication.User':
        can_edit = can_edit and role == 'super_admin'
    perms = {'view': can_view, 'add': can_edit, 'change': can_edit, 'delete': can_edit}
    ma = model_admin(entry.model)
    for action in ('add', 'change', 'delete'):
        name = f'has_{action}_permission'
        if perms[action] and _overridden(ma, name):
            try:
                allowed = getattr(ma, name)(request) if action == 'add' else getattr(ma, name)(request, obj)
            except TypeError:
                allowed = True
            perms[action] = bool(allowed)
    if obj is not None and is_self_locked(request, entry, obj):
        perms['change'] = perms['delete'] = False
    return perms


def is_self_locked(request, entry, obj):
    if f'{entry.app_label}.{entry.model_name}' not in SELF_LOCKED:
        return False
    employee = getattr(obj, 'employee', None)
    return bool(employee and employee.user_id == request.user.id)


def nav_for(user):
    """Sidebar links per section key, filtered by role."""
    role = getattr(user, 'role', None)
    out = {}
    for section in SECTIONS:
        if role not in section.view and role not in section.edit:
            continue
        for entry in section.entries:
            if entry.sidebar:
                try:
                    url = f'/manage/records/{entry.app_label}/{entry.model_name}/'
                except LookupError:
                    continue
                out.setdefault(section.key, []).append({'title': entry.title, 'url': url, 'icon': entry.icon})
    return out


# ── Lists ────────────────────────────────────────────────────────────────────

SKIP_LIST_TYPES = (models.TextField, models.JSONField, models.BinaryField, models.FileField)


def list_columns(ma, model):
    cols = [c for c in ma.get_list_display(_FakeRequest()) if c != 'action_checkbox']
    if cols in (['__str__'], ('__str__',)) or list(cols) == ['__str__']:
        auto = [f.name for f in model._meta.concrete_fields
                if not f.primary_key and not isinstance(f, SKIP_LIST_TYPES) and f.name not in ('password',)]
        cols = ['__str__'] + auto[:6]
    return list(cols)


class _FakeRequest:
    GET = {}
    user = None


def column_label(name, model, ma):
    if name == '__str__':
        return capfirst(model._meta.verbose_name)
    try:
        return capfirst(str(label_for_field(name, model, ma)))
    except Exception:
        return capfirst(name.replace('_', ' '))


def column_order_field(name, model, ma):
    try:
        f = model._meta.get_field(name)
        return f.name if f.concrete else None
    except Exception:
        attr = getattr(ma, name, None) or getattr(model, name, None)
        return getattr(attr, 'admin_order_field', None)


def cell(obj, name, ma):
    if name == '__str__':
        return str(obj)
    try:
        f, attr, value = lookup_field(name, obj, ma)
    except Exception:
        return ''
    if isinstance(value, bool) or (f is None and getattr(attr, 'boolean', False)):
        return 'Yes' if value else ('No' if value is not None else '—')
    if f is None:
        text = display_for_value(value, '—')
    elif isinstance(f, models.ForeignKey):
        text = str(value) if value is not None else '—'
    else:
        text = display_for_field(value, f, '—')
    text = strip_tags(str(text))
    return text if len(text) <= 70 else text[:67] + '…'


def search(request, ma, model, qs, term):
    if not term:
        return qs
    if ma.search_fields:
        qs, may_dup = ma.get_search_results(request, qs, term)
        return qs.distinct() if may_dup else qs
    from django.db.models import Q
    q = Q()
    fields = [f.name for f in model._meta.concrete_fields
              if isinstance(f, (models.CharField, models.EmailField)) and not f.choices][:5]
    for name in fields:
        q |= Q(**{f'{name}__icontains': term})
    for fk in ('employee', 'user'):
        try:
            rel = model._meta.get_field(fk)
        except Exception:
            continue
        if fk == 'employee':
            q |= Q(employee__first_name__icontains=term) | Q(employee__last_name__icontains=term) | \
                Q(employee__employee_code__icontains=term)
        elif rel.related_model._meta.model_name == 'user':
            q |= Q(user__email__icontains=term)
    return qs.filter(q) if q else qs


def _filter_specs(ma, model):
    specs = list(ma.list_filter or ())
    if not specs:
        for f in model._meta.concrete_fields:
            if (f.choices or isinstance(f, models.BooleanField)) and len(specs) < 4:
                specs.append(f.name)
    return specs


DATE_PRESETS = [('today', 'Today'), ('7d', 'Past 7 days'), ('month', 'This month'), ('year', 'This year')]


def filters(request, ma, model, qs):
    """Returns (filtered queryset, filter widgets for the template)."""
    widgets = []
    for spec in _filter_specs(ma, model):
        if isinstance(spec, (list, tuple)):
            spec = spec[0]
        if isinstance(spec, type) and issubclass(spec, admin.SimpleListFilter):
            params = {k: [v] for k, v in request.GET.items()}
            try:
                flt = spec(request, params, model, ma)
                options = list(flt.lookups(request, ma) or [])
            except Exception:
                continue
            key = flt.parameter_name
            value = request.GET.get(key, '')
            if value:
                qs = flt.queryset(request, qs) or qs
            widgets.append({'key': key, 'label': flt.title, 'value': value,
                            'options': [(str(k), str(v)) for k, v in options]})
            continue
        if not isinstance(spec, str):
            continue
        try:
            path = get_fields_from_path(model, spec)
        except Exception:
            continue
        f = path[-1]
        key = f'f_{spec}'
        value = request.GET.get(key, '')
        label = capfirst(str(getattr(f, 'verbose_name', spec)))
        if isinstance(f, models.BooleanField):
            options = [('1', 'Yes'), ('0', 'No')]
            if value in ('1', '0'):
                qs = qs.filter(**{spec: value == '1'})
        elif getattr(f, 'choices', None):
            options = [(str(k), str(v)) for k, v in f.flatchoices]
            if value:
                qs = qs.filter(**{spec: value})
        elif f.is_relation and f.related_model is not None:
            rel_qs = f.related_model._default_manager.all()
            if rel_qs.count() > 300:
                continue
            options = [(str(o.pk), str(o)) for o in rel_qs]
            if value:
                qs = qs.filter(**{spec: value})
        elif isinstance(f, (models.DateField, models.DateTimeField)):
            options = DATE_PRESETS
            if value:
                today = timezone.localdate()
                start = {'today': today, '7d': today - timedelta(days=6), 'month': today.replace(day=1),
                         'year': today.replace(month=1, day=1)}.get(value)
                if start:
                    lookup = f'{spec}__date__gte' if isinstance(f, models.DateTimeField) else f'{spec}__gte'
                    qs = qs.filter(**{lookup: start})
        else:
            continue
        widgets.append({'key': key, 'label': label, 'value': value, 'options': options})
    return qs, widgets


def default_ordering(request, ma, model):
    order = ma.get_ordering(request) or model._meta.ordering or ['-pk']
    return list(order)


# ── Forms ────────────────────────────────────────────────────────────────────

def formfield_callback(db_field, **kwargs):
    field = db_field.formfield(**kwargs)
    if field is None:
        return None
    w = field.widget
    if isinstance(db_field, models.DateTimeField):
        field.widget = forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M')
        field.input_formats = ['%Y-%m-%dT%H:%M', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M']
    elif isinstance(db_field, models.DateField):
        field.widget = forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')
    elif isinstance(db_field, models.TimeField):
        field.widget = forms.TimeInput(attrs={'type': 'time'}, format='%H:%M')
    elif isinstance(w, forms.Textarea):
        w.attrs['rows'] = 3
    w = field.widget
    if isinstance(w, forms.CheckboxInput):
        w.attrs['class'] = 'ws-check'
    elif isinstance(w, forms.SelectMultiple):
        w.attrs.update({'class': 'ws-input', 'size': 6})
    elif not isinstance(w, (forms.ClearableFileInput, forms.FileInput)):
        w.attrs['class'] = 'ws-input'
    return field


def _editable_names(model):
    names = set()
    for f in model._meta.get_fields():
        if getattr(f, 'auto_created', False) and not f.concrete:
            continue
        if (getattr(f, 'concrete', False) or f.many_to_many) and getattr(f, 'editable', False) and not f.primary_key:
            names.add(f.name)
    return names


def _has_password(model):
    return hasattr(model, 'set_password') and any(f.name == 'password' for f in model._meta.concrete_fields)


def fieldsets(request, ma, model, obj):
    """[(title, [field names])] following the Django admin layout."""
    if _has_password(model) and getattr(ma, 'fieldsets', None):
        raw = ma.fieldsets          # the change layout (UserAdmin's add layout uses password1/2)
    else:
        try:
            raw = ma.get_fieldsets(request, obj)
        except Exception:
            raw = [(None, {'fields': sorted(_editable_names(model))})]
    out = []
    for title, opts in raw:
        names = []
        for n in opts.get('fields', ()):
            names.extend(n if isinstance(n, (list, tuple)) else [n])
        names = [n for n in names if n != 'password']
        if names:
            out.append((title, names))
    return out


def form_class(request, ma, model, obj, layout):
    readonly = set(ma.get_readonly_fields(request, obj) or ())
    editable = _editable_names(model)
    names = [n for _, ns in layout for n in ns if n in editable and n not in readonly]
    attrs = {}
    if _has_password(model):
        attrs['new_password'] = forms.CharField(
            required=obj is None, widget=forms.PasswordInput(attrs={'class': 'ws-input', 'autocomplete': 'new-password'}),
            label='Password' if obj is None else 'New password',
            help_text='' if obj is None else 'Leave blank to keep the current password.')
    base = type('RecordForm', (DefaultsForm,), attrs)
    FormClass = modelform_factory(model, form=base, fields=names, formfield_callback=formfield_callback)
    FormClass.model_defaults = {n: model._meta.get_field(n) for n in names
                                if getattr(model._meta.get_field(n), 'has_default', lambda: False)()}
    return FormClass, names


class DefaultsForm(forms.ModelForm):
    """Fields with a model default are optional: left blank, they get the default."""
    model_defaults = {}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, db_field in self.model_defaults.items():
            f = self.fields.get(name)
            if f is not None and not isinstance(f.widget, forms.CheckboxInput):
                f.required = False
                if not f.help_text and not isinstance(f.widget, forms.Select):
                    f.help_text = 'Leave blank to use the default.'

    def clean(self):
        data = super().clean()
        for name, db_field in self.model_defaults.items():
            if name in data and data[name] in (None, '') and not db_field.null:
                data[name] = db_field.get_default()
        return data


def readonly_values(request, ma, model, obj, layout, form_names):
    """{name: (label, display)} for layout fields that are shown but not edited."""
    out = {}
    if obj is None:
        return out
    for _, ns in layout:
        for n in ns:
            if n in form_names:
                continue
            try:
                f, attr, value = lookup_field(n, obj, ma)
                if isinstance(value, bool):
                    text = 'Yes' if value else 'No'
                else:
                    text = display_for_field(value, f, '—') if f is not None else display_for_value(value, '—')
            except Exception:
                continue
            out[n] = (column_label(n, model, ma), strip_tags(str(text)))
    return out


def inline_formsets(request, ma, model, obj, data=None, files=None, readonly=False):
    sets = []
    for inline_cls in getattr(ma, 'inlines', ()) or ():
        inline = inline_cls(model, admin.site)
        child = inline.model
        fk_name = getattr(inline, 'fk_name', None)
        try:
            fk = forms.models._get_foreign_key(model, child, fk_name=fk_name)
        except Exception:
            continue
        ro = set(inline.get_readonly_fields(request, obj) or ())
        names = [n for n in (inline.fields or sorted(_editable_names(child))) if n != fk.name and n not in ro
                 and n in _editable_names(child)]
        FormSet = inlineformset_factory(model, child, fk_name=fk.name, fields=names, can_delete=not readonly,
                                        extra=0 if readonly else max(getattr(inline, 'extra', 1), 1),
                                        formfield_callback=formfield_callback)
        prefix = f'{child._meta.model_name}_set'
        fs = FormSet(data, files, instance=obj or model(), prefix=prefix)
        sets.append({'title': capfirst(str(child._meta.verbose_name_plural)), 'formset': fs, 'fields': names})
    return sets


def csv_fields(model):
    return [f for f in model._meta.concrete_fields if f.name != 'password']
