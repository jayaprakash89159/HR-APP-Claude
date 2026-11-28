"""Admin "Approvers" page: set who approves leave, attendance and missed-punch
requests for each employee, one person or many at a time.

The rules for how a chain is used live in apps.workflow.approvers.
"""
import csv
import json

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from apps.employees.models import Department, Employee
from apps.workflow import approval_policy, approvers
from apps.workflow.models import EmployeeApprover

HR_TEAM = 'hr'


def _require_hr(request):
    if not getattr(request.user, 'can_manage_employees', False):
        raise PermissionDenied('HR or super admin access required.')


def _employee_queryset():
    return (Employee.objects.exclude(status__in=('resigned', 'terminated', 'absconding'))
            .select_related('department', 'designation', 'reporting_manager', 'reporting_manager__designation',
                            'reporting_manager__reporting_manager')
            .order_by('first_name', 'last_name'))


def _custom_rows_by_employee(employee_ids=None):
    rows = EmployeeApprover.objects.select_related('approver', 'approver__designation')
    if employee_ids is not None:
        rows = rows.filter(employee_id__in=employee_ids)
    grouped = {}
    for row in rows:
        grouped.setdefault((row.employee_id, row.module), []).append(row)
    return grouped


def _serialize_employee(emp, grouped):
    chains = {}
    issues = []
    for module in approvers.MODULE_KEYS:
        stages = approvers.chain(emp, module, custom_rows=grouped.get((emp.id, module), []))
        chains[module] = {
            'custom': (emp.id, module) in grouped,
            'stages': [s.as_dict() for s in stages],
        }
        label = dict(approvers.MODULES)[module]
        for s in stages:
            if s.unavailable:
                issues.append(f'{label}: {s.approver.get_full_name()} has left or has no login - HR is covering')
    if not emp.reporting_manager_id and not any(c['custom'] for c in chains.values()):
        issues.append('No reporting manager - every request goes to HR')
    manager = emp.reporting_manager
    return {
        'id': str(emp.id),
        'name': emp.get_full_name(),
        'code': emp.employee_code,
        'department': emp.department.name if emp.department_id else '',
        'department_id': str(emp.department_id) if emp.department_id else '',
        'designation': emp.designation.name if emp.designation_id else '',
        'has_login': bool(emp.user_id),
        'manager_id': str(manager.id) if manager else None,
        'manager_name': manager.get_full_name() if manager else None,
        'manager_manager_id': str(manager.reporting_manager_id) if manager and manager.reporting_manager_id else None,
        'chains': chains,
        'issues': issues,
    }


@login_required
def approvers_page(request):
    _require_hr(request)
    return render(request, 'hr_admin/approvers.html', {
        'modules_json': json.dumps([{'key': k, 'label': v} for k, v in approvers.MODULES]),
        'departments': Department.objects.filter(is_active=True).order_by('name'),
        'leave_levels': approval_policy.leave_approval_levels(),
        'manager_only': approval_policy.manager_only(),
    })


@login_required
def approvers_data(request):
    _require_hr(request)
    employees = list(_employee_queryset())
    grouped = _custom_rows_by_employee()
    return JsonResponse({
        'modules': [{'key': k, 'label': v} for k, v in approvers.MODULES],
        'max_stages': approvers.MAX_STAGES,
        'employees': [_serialize_employee(e, grouped) for e in employees],
    })


def _parse_stages(raw):
    """[ 'hr' | '<employee uuid>' | '' ...] -> list of Employee-or-None, trailing blanks dropped."""
    values = [str(v or '').strip() for v in (raw or [])][:approvers.MAX_STAGES]
    while values and not values[-1]:
        values.pop()
    if not values:
        raise ValueError('Choose at least the stage 1 approver.')
    if '' in values:
        raise ValueError('Stage 1 cannot be empty when stage 2 is set.')
    ids = [v for v in values if v != HR_TEAM]
    found = {str(e.id): e for e in Employee.objects.filter(id__in=ids).select_related('designation')}
    stages = []
    for v in values:
        if v == HR_TEAM:
            stages.append(None)
            continue
        emp = found.get(v)
        if not emp:
            raise ValueError('One of the chosen approvers was not found.')
        if not emp.user_id:
            raise ValueError(f'{emp.get_full_name()} has no login, so they could not approve anything.')
        if emp.status in approvers.INACTIVE_STATUSES:
            raise ValueError(f'{emp.get_full_name()} is {emp.status}, so they cannot be an approver.')
        stages.append(emp)
    named = [s.id for s in stages if s is not None]
    if len(named) != len(set(named)):
        raise ValueError('The same person cannot approve at both stages.')
    return stages


@login_required
@require_http_methods(['POST'])
def approvers_save(request):
    """Body: {employee_ids: [...], modules: [...], stages: ['<id>'|'hr', ...]}
    or {employee_ids, modules, reset: true} to go back to the default chain."""
    _require_hr(request)
    try:
        body = json.loads(request.body or '{}')
    except ValueError:
        return JsonResponse({'error': 'Invalid request'}, status=400)
    modules = [m for m in body.get('modules') or [] if m in approvers.MODULE_KEYS]
    employees = list(Employee.objects.filter(id__in=body.get('employee_ids') or []))
    if not modules or not employees:
        return JsonResponse({'error': 'Choose at least one employee and one module.'}, status=400)

    reset = bool(body.get('reset'))
    stages = []
    if not reset:
        try:
            stages = _parse_stages(body.get('stages'))
        except ValueError as exc:
            return JsonResponse({'error': str(exc)}, status=400)
        clash = [e.get_full_name() for e in employees if any(s is not None and s.id == e.id for s in stages)]
        if clash:
            return JsonResponse({'error': f'{", ".join(clash[:3])} cannot approve their own requests. '
                                          'Unselect them or pick a different approver.'}, status=400)

    with transaction.atomic():
        EmployeeApprover.objects.filter(employee__in=employees, module__in=modules).delete()
        if not reset:
            EmployeeApprover.objects.bulk_create([
                EmployeeApprover(employee=e, module=m, stage=i, approver=a, updated_by=request.user)
                for e in employees for m in modules for i, a in enumerate(stages, start=1)
            ])

    grouped = _custom_rows_by_employee([e.id for e in employees])
    fresh = _employee_queryset().filter(id__in=[e.id for e in employees])
    return JsonResponse({'updated': len(employees), 'employees': [_serialize_employee(e, grouped) for e in fresh]})


@login_required
@require_http_methods(['POST'])
def approvers_replace(request):
    """Hand over everything one approver does to another person (e.g. a manager
    leaves). Body: {from_id, to_id, include_reportees: bool}."""
    _require_hr(request)
    try:
        body = json.loads(request.body or '{}')
        to_stage = _parse_stages([body.get('to_id')])[0]
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    old = Employee.objects.filter(id=body.get('from_id')).first()
    if not old or to_stage is None or old.id == to_stage.id:
        return JsonResponse({'error': 'Choose two different people.'}, status=400)

    affected = set()
    with transaction.atomic():
        rows = list(EmployeeApprover.objects.filter(approver=old).select_related('employee'))
        for row in rows:
            if row.employee_id == to_stage.id:
                row.approver = None  # cannot approve themselves: their own requests go to HR
            else:
                row.approver = to_stage
            row.updated_by = request.user
            affected.add(row.employee_id)
        EmployeeApprover.objects.bulk_update(rows, ['approver', 'updated_by'])
        # Rows now naming the new approver twice in one chain collapse to one stage.
        _dedupe_chains(affected)

        if body.get('include_reportees'):
            reportees = Employee.objects.filter(reporting_manager=old).exclude(id=to_stage.id)
            custom = set(EmployeeApprover.objects.filter(employee__in=reportees).values_list('employee_id', 'module'))
            new_rows = []
            for emp in reportees:
                for module in approvers.MODULE_KEYS:
                    if (emp.id, module) in custom:
                        continue
                    for s in approvers.default_chain(emp, module):
                        new_rows.append(EmployeeApprover(employee=emp, module=module, stage=s.number,
                                                         approver=to_stage if s.approver else None,
                                                         updated_by=request.user))
                    affected.add(emp.id)
            EmployeeApprover.objects.bulk_create(new_rows)
    return JsonResponse({'updated': len(affected)})


def _dedupe_chains(employee_ids):
    rows = EmployeeApprover.objects.filter(employee_id__in=employee_ids).order_by('employee_id', 'module', 'stage')
    grouped = {}
    for r in rows:
        grouped.setdefault((r.employee_id, r.module), []).append(r)
    for chain_rows in grouped.values():
        seen, keep = set(), []
        for r in chain_rows:
            key = r.approver_id or 'hr'
            if r.approver_id and key in seen:
                r.delete()
                continue
            seen.add(key)
            keep.append(r)
        for i, r in enumerate(keep, start=1):
            if r.stage != i:
                r.stage = i
                r.save(update_fields=['stage'])


@login_required
def approvers_export(request):
    _require_hr(request)
    grouped = _custom_rows_by_employee()
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="approvers.csv"'
    writer = csv.writer(response)
    writer.writerow(['Employee Code', 'Employee', 'Department', 'Module', 'Stage', 'Approver Code', 'Approver',
                     'Source'])
    for emp in _employee_queryset():
        for module, label in approvers.MODULES:
            for s in approvers.chain(emp, module, custom_rows=grouped.get((emp.id, module), [])):
                d = s.as_dict()
                writer.writerow([emp.employee_code, emp.get_full_name(),
                                 emp.department.name if emp.department_id else '', label, s.number,
                                 d['approver_code'], d['approver_name'] + (' (left - HR covering)' if s.unavailable else ''),
                                 {'custom': 'Set by admin', 'reporting_manager': 'Reporting manager',
                                  'hr': 'HR team (default)'}[s.source]])
    return response
