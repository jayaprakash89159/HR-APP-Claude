"""
WorkSphere HR - Complete Custom Admin Views
No Django Admin redirects. Everything is a proper custom page.
Author: Senior Dev (20yr)
"""
import csv, io, json, uuid
from decimal import Decimal, InvalidOperation
from functools import wraps
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction, IntegrityError
from django.db.models import Q, Count, Sum
from django.http import JsonResponse, HttpResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_exempt

from apps.authentication.models import User
from apps.employees.models import (
    Employee, Department, Designation, EmployeeDocument, EmployeeExit,
    EmployeeFinalSettlement, EmployeeKYCCheck, EmployeeMovement, EmployeeOffer,
    EmployeeOnboarding,
)
from apps.workflow.models import ApprovalModule, ApprovalRule, ApprovalAssignment


@login_required
def admin_dashboard(request):
    if not getattr(request.user, 'is_admin_portal', False):
        raise PermissionDenied('Admin access required.')

    from apps.attendance.models import Attendance
    from apps.leave_management.models import LeaveApplication

    modules = ApprovalModule.objects.prefetch_related('rules__assignments').all()
    stats = {
        'employees': Employee.objects.filter(status='active').count(),
        'pending_leaves': LeaveApplication.objects.filter(status='pending').count(),
        'pending_attendance': Attendance.objects.filter(approval_status='pending').count(),
        'approval_modules': modules.count(),
    }

    return render(request, 'hr_admin/dashboard.html', {
        'stats': stats,
        'modules': modules,
    })


@login_required
def employee_lifecycle(request):
    if not getattr(request.user, 'is_admin_portal', False):
        raise PermissionDenied('Admin access required.')
    employee_id = request.GET.get('employee', '')
    search = request.GET.get('q', '').strip()
    employees = Employee.objects.select_related('department', 'designation').order_by('first_name', 'last_name')
    if search:
        employees = employees.filter(
            Q(first_name__icontains=search) | Q(last_name__icontains=search) |
            Q(employee_code__icontains=search) | Q(official_email__icontains=search)
        )
    selected = Employee.objects.select_related('department', 'designation').filter(id=employee_id).first() if employee_id else None

    if request.method == 'POST':
        selected = get_object_or_404(Employee, id=request.POST.get('employee'))
        action = request.POST.get('action')
        if not request.user.can_manage_employees or selected.user_id == request.user.id:
            messages.error(request, 'Only HR can process lifecycle actions, and not on their own record.')
            return redirect(f'{reverse("hr_admin:employee_lifecycle")}?employee={selected.id}')
        if action == 'offer':
            EmployeeOffer.objects.create(
                employee=selected, offer_number=request.POST.get('offer_number') or f'OFF-{uuid.uuid4().hex[:10].upper()}',
                position_title=request.POST.get('position_title') or selected.designation.name,
                offered_ctc=request.POST.get('offered_ctc') or 0, joining_date=request.POST.get('joining_date') or None,
                status=request.POST.get('status', 'sent'), sent_at=timezone.now(), created_by=request.user,
            )
            messages.success(request, 'Offer created successfully.')
        elif action == 'onboarding':
            onboarding, _ = EmployeeOnboarding.objects.get_or_create(employee=selected)
            onboarding.status = request.POST.get('status', 'in_progress')
            onboarding.target_completion_date = request.POST.get('target_completion_date') or None
            onboarding.owner = request.user
            onboarding.checklist = {'identity': request.POST.get('identity') == 'on', 'bank': request.POST.get('bank') == 'on', 'policy': request.POST.get('policy') == 'on'}
            if onboarding.status == 'completed': onboarding.completed_at = timezone.now()
            onboarding.save()
            messages.success(request, 'Onboarding updated successfully.')
        elif action == 'kyc':
            status_value = request.POST.get('status', 'submitted')
            EmployeeKYCCheck.objects.update_or_create(
                employee=selected, document_type=request.POST.get('document_type', 'other'),
                defaults={'document_reference': request.POST.get('document_reference', ''), 'status': status_value,
                          'verified_by': request.user if status_value == 'verified' else None,
                          'verified_at': timezone.now() if status_value == 'verified' else None,
                          'rejection_reason': request.POST.get('rejection_reason', '')},
            )
            messages.success(request, 'KYC check saved successfully.')
        elif action == 'document':
            EmployeeDocument.objects.create(
                employee=selected, document_type=request.POST.get('document_type', 'other'),
                file=request.FILES.get('file'), required=request.POST.get('required') == 'on',
                due_date=request.POST.get('due_date') or None,
                status='submitted' if request.FILES.get('file') else 'requested',
            )
            messages.success(request, 'Employee document saved successfully.')
        elif action == 'movement':
            movement = EmployeeMovement.objects.create(
                employee=selected, movement_type=request.POST.get('movement_type', 'promotion'),
                effective_date=request.POST.get('effective_date'), from_department=selected.department,
                to_department=Department.objects.filter(id=request.POST.get('to_department')).first() or selected.department,
                from_designation=selected.designation,
                to_designation=Designation.objects.filter(id=request.POST.get('to_designation')).first() or selected.designation,
                reason=request.POST.get('reason', ''), status='pending_approval', created_by=request.user,
            )
            messages.success(request, f'{movement.get_movement_type_display()} submitted for approval.')
        elif action == 'exit':
            EmployeeExit.objects.update_or_create(
                employee=selected,
                defaults={'resignation_date': request.POST.get('resignation_date') or timezone.now().date(),
                          'requested_last_working_day': request.POST.get('requested_last_working_day') or None,
                          'exit_type': request.POST.get('exit_type', 'resignation'), 'reason': request.POST.get('reason', '')},
            )
            messages.success(request, 'Exit case created successfully.')
        elif action == 'settlement':
            exit_case = getattr(selected, 'exit_case', None)
            if exit_case:
                amount_keys = ('payable_salary', 'leave_encashment', 'gratuity', 'notice_recovery', 'loan_recovery', 'other_adjustments')
                if not any(request.POST.get(key, '').strip() for key in amount_keys):
                    # No amounts entered: calculate the settlement automatically.
                    from apps.payroll.services.settlement import compute_final_settlement
                    try:
                        values, _ = compute_final_settlement(exit_case)
                    except ValueError as exc:
                        messages.error(request, str(exc))
                        return redirect(f'{reverse("hr_admin:employee_lifecycle")}?employee={selected.id}')
                else:
                    try:
                        values = {key: Decimal(request.POST.get(key, '0') or '0') for key in amount_keys}
                    except InvalidOperation:
                        messages.error(request, 'Settlement amounts must be numbers.')
                        return redirect(f'{reverse("hr_admin:employee_lifecycle")}?employee={selected.id}')
                values['net_payable'] = values['payable_salary'] + values['leave_encashment'] + values['gratuity'] - values['notice_recovery'] - values['loan_recovery'] + values['other_adjustments']
                EmployeeFinalSettlement.objects.update_or_create(exit_case=exit_case, defaults={**values, 'status': 'pending_approval'})
                messages.success(request, 'Final settlement saved for approval.')
            else:
                messages.error(request, 'Create an exit case before preparing final settlement.')
        return redirect(f'{reverse("hr_admin:employee_lifecycle")}?employee={selected.id}')

    context = {
        'employees': employees[:300], 'selected': selected, 'departments': Department.objects.filter(is_active=True),
        'designations': Designation.objects.filter(is_active=True).select_related('department'), 'search': search,
        'counts': {'offers': EmployeeOffer.objects.count(), 'onboarding': EmployeeOnboarding.objects.filter(status__in=['in_progress', 'blocked']).count(),
                   'kyc': EmployeeKYCCheck.objects.filter(status__in=['pending', 'submitted']).count(), 'documents': EmployeeDocument.objects.filter(status__in=['requested', 'submitted']).count(),
                   'movements': EmployeeMovement.objects.filter(status='pending_approval').count(), 'exits': EmployeeExit.objects.exclude(status='closed').count(),
                   'settlements': EmployeeFinalSettlement.objects.filter(status='pending_approval').count()},
        'offers': selected.offers.all()[:20] if selected else [], 'onboarding': getattr(selected, 'onboarding', None) if selected else None,
        'kyc_checks': selected.kyc_checks.all()[:20] if selected else [], 'documents': selected.lifecycle_documents.all()[:20] if selected else [],
        'movements': selected.movements.all()[:20] if selected else [], 'exit_case': getattr(selected, 'exit_case', None) if selected else None,
        'settlement': getattr(getattr(selected, 'exit_case', None), 'final_settlement', None) if selected and getattr(selected, 'exit_case', None) else None,
    }
    return render(request, 'hr_admin/employee_lifecycle.html', context)


@login_required
def approval_flow_dashboard(request):
    if not getattr(request.user, 'is_admin_portal', False):
        raise PermissionDenied('Admin access required.')

    from apps.authentication.models import User

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'add_module':
            label = (request.POST.get('label') or '').strip()
            name = (request.POST.get('name') or '').strip()
            if label and name:
                ApprovalModule.objects.update_or_create(name=name, defaults={'label': label, 'is_active': True})
                messages.success(request, 'Approval module saved successfully.')
        elif action == 'add_rule':
            module_id = request.POST.get('module')
            name = (request.POST.get('name') or '').strip()
            level_number = request.POST.get('level_number')
            approver_role = request.POST.get('approver_role')
            if module_id and name and level_number and approver_role:
                module = ApprovalModule.objects.get(id=module_id)
                ApprovalRule.objects.update_or_create(
                    module=module,
                    level_number=int(level_number),
                    name=name,
                    defaults={'approver_role': approver_role, 'is_required': True, 'is_active': True},
                )
                messages.success(request, 'Approval rule saved successfully.')
        elif action == 'add_assignment':
            module_id = request.POST.get('module')
            rule_id = request.POST.get('rule')
            user_id = request.POST.get('user')
            department_id = request.POST.get('department')
            designation_id = request.POST.get('designation')
            employee_id = request.POST.get('employee')
            if module_id and rule_id:
                module = ApprovalModule.objects.get(id=module_id)
                rule = ApprovalRule.objects.get(id=rule_id)
                if user_id or department_id or designation_id or employee_id:
                    ApprovalAssignment.objects.create(
                        module=module,
                        rule=rule,
                        user=User.objects.filter(id=user_id).first() if user_id else None,
                        department=Department.objects.filter(id=department_id).first() if department_id else None,
                        designation=Designation.objects.filter(id=designation_id).first() if designation_id else None,
                        employee=Employee.objects.filter(id=employee_id).first() if employee_id else None,
                        is_active=True,
                    )
                    messages.success(request, 'Approval assignment created successfully.')

        return redirect('hr_admin:approval_flow_dashboard')

    modules = ApprovalModule.objects.prefetch_related('rules__assignments').all()
    rules = ApprovalRule.objects.select_related('module').order_by('module__label', 'level_number', 'name')
    employees = Employee.objects.select_related('user', 'department', 'designation').order_by('first_name', 'last_name')

    return render(request, 'hr_admin/approval_flow.html', {
        'modules': modules,
        'rules': rules,
        'users': User.objects.filter(is_active=True).order_by('email'),
        'departments': Department.objects.filter(is_active=True).order_by('name'),
        'designations': Designation.objects.filter(is_active=True).order_by('name'),
        'employees': employees,
        'approver_roles': ApprovalRule.APPROVER_ROLE_CHOICES,
    })


# ─────────────────────────────────────────────
# Guard decorator
# ─────────────────────────────────────────────
def admin_required(view_func):
    @wraps(view_func)
    @login_required
    def wrapper(request, *args, **kwargs):
        if not getattr(request.user, 'is_admin_portal', False):
            raise PermissionDenied("Admin access required.")
        return view_func(request, *args, **kwargs)
    return wrapper


def api_admin_required(view_func):
    @wraps(view_func)
    @login_required
    def wrapper(request, *args, **kwargs):
        if not getattr(request.user, 'is_admin_portal', False):
            return JsonResponse({'error': 'Admin access required'}, status=403)
        return view_func(request, *args, **kwargs)
    return wrapper


@admin_required
def payroll_management(request):
    from apps.payroll.models import SalaryComponent, SalaryStructure, EmployeeSalary, PayrollPeriod
    stats = {
        'components': SalaryComponent.objects.filter(is_active=True).count(),
        'structures': SalaryStructure.objects.filter(is_active=True).count(),
        'employee_salaries': EmployeeSalary.objects.filter(is_active=True).count(),
        'periods': PayrollPeriod.objects.count(),
    }
    return render(request, 'hr_admin/payroll/dashboard.html', {'stats': stats})


@admin_required
def payroll_components(request):
    from apps.payroll.models import SalaryComponent
    rows = []
    for component in SalaryComponent.objects.order_by('component_type', 'display_order', 'name'):
        rows.append({
            'name': component.name,
            'code': component.code,
            'type': component.get_component_type_display(),
            'calc': component.get_calculation_type_display(),
            'status': 'Active' if component.is_active else 'Inactive',
            'edit_url': reverse('hr_admin:payroll_component_edit', args=[component.id]),
        })
    return render(request, 'hr_admin/payroll/list.html', {
        'title': 'Salary Components',
        'subtitle': 'Manage earning and deduction components used across salary structures.',
        'columns': ['Name', 'Code', 'Type', 'Calculation', 'Status', 'Actions'],
        'rows': rows,
        'add_url': reverse('hr_admin:payroll_component_add'),
        'add_label': 'Add Salary Component',
        'entity_name': 'Salary Component',
    })


@admin_required
def payroll_component_add(request):
    from apps.payroll.models import SalaryComponent
    if request.method == 'POST':
        data = request.POST
        obj, created = SalaryComponent.objects.update_or_create(
            code=(data.get('code') or '').strip().upper(),
            defaults={
                'name': (data.get('name') or '').strip(),
                'component_type': data.get('component_type', 'earning'),
                'calculation_type': data.get('calculation_type', 'fixed'),
                'fixed_amount': data.get('fixed_amount') or 0,
                'percentage': data.get('percentage') or 0,
                'formula': (data.get('formula') or '').strip(),
                'is_taxable': data.get('is_taxable') == 'on',
                'is_statutory': data.get('is_statutory') == 'on',
                'is_pf_applicable': data.get('is_pf_applicable') == 'on',
                'is_esi_applicable': data.get('is_esi_applicable') == 'on',
                'display_order': data.get('display_order') or 0,
                'is_active': data.get('is_active') != 'off',
            }
        )
        messages.success(request, f"Salary component '{obj.name}' {'created' if created else 'updated'}.")
        return redirect('hr_admin:payroll_components')
    return render(request, 'hr_admin/payroll/form.html', {
        'title': 'Add Salary Component',
        'action': 'Add',
        'entity_name': 'Salary Component',
        'back_url': reverse('hr_admin:payroll_components'),
        'form_type': 'component',
    })


@admin_required
def payroll_component_edit(request, pk):
    from apps.payroll.models import SalaryComponent
    obj = get_object_or_404(SalaryComponent, id=pk)
    if request.method == 'POST':
        data = request.POST
        obj.name = (data.get('name') or obj.name).strip()
        obj.code = (data.get('code') or obj.code).strip().upper()
        obj.component_type = data.get('component_type', obj.component_type)
        obj.calculation_type = data.get('calculation_type', obj.calculation_type)
        obj.fixed_amount = data.get('fixed_amount') or 0
        obj.percentage = data.get('percentage') or 0
        obj.formula = (data.get('formula') or '').strip()
        obj.is_taxable = data.get('is_taxable') == 'on'
        obj.is_statutory = data.get('is_statutory') == 'on'
        obj.is_pf_applicable = data.get('is_pf_applicable') == 'on'
        obj.is_esi_applicable = data.get('is_esi_applicable') == 'on'
        obj.display_order = data.get('display_order') or 0
        obj.is_active = data.get('is_active') != 'off'
        obj.save()
        messages.success(request, f"Salary component '{obj.name}' updated.")
        return redirect('hr_admin:payroll_components')
    return render(request, 'hr_admin/payroll/form.html', {
        'title': 'Edit Salary Component',
        'action': 'Edit',
        'entity_name': 'Salary Component',
        'back_url': reverse('hr_admin:payroll_components'),
        'form_type': 'component',
        'instance': obj,
    })


@admin_required
def payroll_structures(request):
    from apps.payroll.models import SalaryStructure
    rows = []
    for structure in SalaryStructure.objects.order_by('name'):
        rows.append({
            'name': structure.name,
            'code': structure.code,
            'description': structure.description or '—',
            'components': structure.components.count(),
            'status': 'Active' if structure.is_active else 'Inactive',
            'edit_url': reverse('hr_admin:payroll_structure_edit', args=[structure.id]),
        })
    return render(request, 'hr_admin/payroll/list.html', {
        'title': 'Salary Structures',
        'subtitle': 'Create and manage the salary structure used for payroll calculations.',
        'columns': ['Name', 'Code', 'Description', 'Components', 'Status', 'Actions'],
        'rows': rows,
        'add_url': reverse('hr_admin:payroll_structure_add'),
        'add_label': 'Add Salary Structure',
        'entity_name': 'Salary Structure',
    })


@admin_required
def payroll_structure_add(request):
    from apps.payroll.models import SalaryComponent, SalaryStructure
    if request.method == 'POST':
        data = request.POST
        structure = SalaryStructure.objects.create(
            name=(data.get('name') or '').strip(),
            code=(data.get('code') or '').strip().upper(),
            description=(data.get('description') or '').strip(),
            is_active=data.get('is_active') != 'off',
        )
        selected = request.POST.getlist('component_ids')
        if selected:
            for idx, component_id in enumerate(selected):
                structure.components.create(component_id=component_id, display_order=idx)
        messages.success(request, f"Salary structure '{structure.name}' created.")
        return redirect('hr_admin:payroll_structures')
    return render(request, 'hr_admin/payroll/form.html', {
        'title': 'Add Salary Structure',
        'action': 'Add',
        'entity_name': 'Salary Structure',
        'back_url': reverse('hr_admin:payroll_structures'),
        'form_type': 'structure',
        'components': SalaryComponent.objects.filter(is_active=True).order_by('component_type', 'name'),
    })


@admin_required
def payroll_structure_edit(request, pk):
    from apps.payroll.models import SalaryComponent, SalaryStructure
    structure = get_object_or_404(SalaryStructure, id=pk)
    if request.method == 'POST':
        data = request.POST
        structure.name = (data.get('name') or structure.name).strip()
        structure.code = (data.get('code') or structure.code).strip().upper()
        structure.description = (data.get('description') or '').strip()
        structure.is_active = data.get('is_active') != 'off'
        structure.save()
        selected = request.POST.getlist('component_ids')
        structure.components.all().delete()
        for idx, component_id in enumerate(selected):
            structure.components.create(component_id=component_id, display_order=idx)
        messages.success(request, f"Salary structure '{structure.name}' updated.")
        return redirect('hr_admin:payroll_structures')
    return render(request, 'hr_admin/payroll/form.html', {
        'title': 'Edit Salary Structure',
        'action': 'Edit',
        'entity_name': 'Salary Structure',
        'back_url': reverse('hr_admin:payroll_structures'),
        'form_type': 'structure',
        'instance': structure,
        'components': SalaryComponent.objects.filter(is_active=True).order_by('component_type', 'name'),
        'selected_component_ids': list(structure.components.values_list('component_id', flat=True)),
    })


@admin_required
def payroll_employee_salaries(request):
    from apps.payroll.models import EmployeeSalary
    rows = []
    for record in EmployeeSalary.objects.select_related('employee', 'salary_structure').order_by('-effective_from')[:200]:
        rows.append({
            'name': record.employee.get_full_name() if hasattr(record.employee, 'get_full_name') else str(record.employee),
            'structure': record.salary_structure.name,
            'monthly_ctc': f"₹{record.monthly_ctc:,.2f}",
            'effective_from': record.effective_from,
            'status': 'Active' if record.is_active else 'Inactive',
            'edit_url': reverse('hr_admin:payroll_employee_salary_edit', args=[record.id]),
        })
    return render(request, 'hr_admin/payroll/list.html', {
        'title': 'Employee Salaries',
        'subtitle': 'Review employee salary assignments, revisions, and effective dates.',
        'columns': ['Employee', 'Structure', 'Monthly CTC', 'Effective From', 'Status', 'Actions'],
        'rows': rows,
        'add_url': reverse('hr_admin:payroll_employee_salary_add'),
        'add_label': 'Add Employee Salary',
        'entity_name': 'Employee Salary',
    })


@admin_required
def payroll_employee_salary_add(request):
    from apps.payroll.models import EmployeeSalary, SalaryStructure
    from apps.employees.models import Employee
    if request.method == 'POST':
        data = request.POST
        employee = Employee.objects.filter(id=data.get('employee')).first()
        structure = SalaryStructure.objects.filter(id=data.get('salary_structure')).first()
        if not employee or not structure:
            messages.error(request, 'Please select a valid employee and salary structure.')
        else:
            obj = EmployeeSalary.objects.create(
                employee=employee,
                salary_structure=structure,
                ctc=data.get('ctc') or 0,
                monthly_ctc=data.get('monthly_ctc') or 0,
                basic=data.get('basic') or 0,
                hra=data.get('hra') or 0,
                special_allowance=data.get('special_allowance') or 0,
                medical_allowance=data.get('medical_allowance') or 0,
                conveyance_allowance=data.get('conveyance_allowance') or 0,
                other_allowances=data.get('other_allowances') or 0,
                gross_salary=data.get('gross_salary') or 0,
                effective_from=data.get('effective_from') or timezone.now().date(),
                effective_to=data.get('effective_to') or None,
                salary_type=data.get('salary_type', 'monthly'),
                revision_reason=(data.get('revision_reason') or '').strip(),
                is_active=data.get('is_active') != 'off',
                revised_by=request.user,
            )
            messages.success(request, f"Salary record for {employee.get_full_name()} created.")
            return redirect('hr_admin:payroll_employee_salaries')
    return render(request, 'hr_admin/payroll/form.html', {
        'title': 'Add Employee Salary',
        'action': 'Add',
        'entity_name': 'Employee Salary',
        'back_url': reverse('hr_admin:payroll_employee_salaries'),
        'form_type': 'employee_salary',
        'employees': Employee.objects.select_related('department', 'designation').order_by('first_name', 'last_name'),
        'salary_structures': SalaryStructure.objects.filter(is_active=True).order_by('name'),
    })


@admin_required
def payroll_employee_salary_edit(request, pk):
    from apps.payroll.models import EmployeeSalary, SalaryStructure
    from apps.employees.models import Employee
    obj = get_object_or_404(EmployeeSalary, id=pk)
    if request.method == 'POST':
        data = request.POST
        obj.employee_id = data.get('employee') or obj.employee_id
        obj.salary_structure_id = data.get('salary_structure') or obj.salary_structure_id
        obj.ctc = data.get('ctc') or obj.ctc
        obj.monthly_ctc = data.get('monthly_ctc') or obj.monthly_ctc
        obj.basic = data.get('basic') or obj.basic
        obj.hra = data.get('hra') or obj.hra
        obj.special_allowance = data.get('special_allowance') or obj.special_allowance
        obj.medical_allowance = data.get('medical_allowance') or obj.medical_allowance
        obj.conveyance_allowance = data.get('conveyance_allowance') or obj.conveyance_allowance
        obj.other_allowances = data.get('other_allowances') or obj.other_allowances
        obj.gross_salary = data.get('gross_salary') or obj.gross_salary
        obj.effective_from = data.get('effective_from') or obj.effective_from
        obj.effective_to = data.get('effective_to') or None
        obj.salary_type = data.get('salary_type', obj.salary_type)
        obj.revision_reason = (data.get('revision_reason') or '').strip()
        obj.is_active = data.get('is_active') != 'off'
        obj.revised_by = request.user
        obj.save()
        messages.success(request, f"Salary record for {obj.employee.get_full_name()} updated.")
        return redirect('hr_admin:payroll_employee_salaries')
    return render(request, 'hr_admin/payroll/form.html', {
        'title': 'Edit Employee Salary',
        'action': 'Edit',
        'entity_name': 'Employee Salary',
        'back_url': reverse('hr_admin:payroll_employee_salaries'),
        'form_type': 'employee_salary',
        'instance': obj,
        'employees': Employee.objects.select_related('department', 'designation').order_by('first_name', 'last_name'),
        'salary_structures': SalaryStructure.objects.filter(is_active=True).order_by('name'),
    })


@admin_required
def payroll_periods(request):
    from apps.payroll.models import PayrollPeriod
    rows = []
    for period in PayrollPeriod.objects.order_by('-year', '-month')[:200]:
        rows.append({
            'name': period.name,
            'period': f"{period.month}/{period.year}",
            'status': period.get_status_display(),
            'employees': period.total_employees,
            'net': f"₹{period.total_net:,.2f}",
            'downloads': [
                ('PF ECR', reverse('payroll_pf_ecr', args=[period.id])),
                ('ESI return', reverse('payroll_esi_return', args=[period.id])),
            ] if period.status in ('approved', 'released', 'paid', 'locked') else [],
            'edit_url': reverse('hr_admin:payroll_period_edit', args=[period.id]),
        })
    from apps.payroll.services.policy import financial_year_for
    fy = financial_year_for(timezone.localdate())
    return render(request, 'hr_admin/payroll/list.html', {
        'title': 'Payroll Periods',
        'subtitle': 'Track payroll cycle creation, processing, approval, and payment status.',
        'columns': ['Name', 'Month / Year', 'Status', 'Employees', 'Net Amount', 'Statutory Returns', 'Actions'],
        'header_links': [(f'24Q Q{q} FY {fy}', f"{reverse('payroll_24q')}?financial_year={fy}&quarter={q}") for q in (1, 2, 3, 4)]
                        + [(f'24Q Annexure II FY {fy}', f"{reverse('payroll_24q')}?financial_year={fy}&quarter=4&annexure=2")],
        'rows': rows,
        'add_url': reverse('hr_admin:payroll_period_add'),
        'add_label': 'Add Payroll Period',
        'entity_name': 'Payroll Period',
    })


@admin_required
def payroll_period_add(request):
    from apps.payroll.models import PayrollPeriod
    if request.method == 'POST':
        data = request.POST
        period = PayrollPeriod.objects.create(
            name=(data.get('name') or f"Payroll {data.get('month')}/{data.get('year')}").strip(),
            month=data.get('month') or 1,
            year=data.get('year') or timezone.now().year,
            from_date=data.get('from_date') or timezone.now().date(),
            to_date=data.get('to_date') or timezone.now().date(),
            status=data.get('status', 'draft'),
            total_employees=data.get('total_employees') or 0,
            total_gross=data.get('total_gross') or 0,
            total_deductions=data.get('total_deductions') or 0,
            total_net=data.get('total_net') or 0,
        )
        messages.success(request, f"Payroll period '{period.name}' created.")
        return redirect('hr_admin:payroll_periods')
    return render(request, 'hr_admin/payroll/form.html', {
        'title': 'Add Payroll Period',
        'action': 'Add',
        'entity_name': 'Payroll Period',
        'back_url': reverse('hr_admin:payroll_periods'),
        'form_type': 'period',
    })


@admin_required
def payroll_period_edit(request, pk):
    from apps.payroll.models import PayrollPeriod
    obj = get_object_or_404(PayrollPeriod, id=pk)
    if request.method == 'POST':
        data = request.POST
        obj.name = (data.get('name') or obj.name).strip()
        obj.month = data.get('month') or obj.month
        obj.year = data.get('year') or obj.year
        obj.from_date = data.get('from_date') or obj.from_date
        obj.to_date = data.get('to_date') or obj.to_date
        obj.status = data.get('status', obj.status)
        obj.total_employees = data.get('total_employees') or obj.total_employees
        obj.total_gross = data.get('total_gross') or obj.total_gross
        obj.total_deductions = data.get('total_deductions') or obj.total_deductions
        obj.total_net = data.get('total_net') or obj.total_net
        obj.save()
        messages.success(request, f"Payroll period '{obj.name}' updated.")
        return redirect('hr_admin:payroll_periods')
    return render(request, 'hr_admin/payroll/form.html', {
        'title': 'Edit Payroll Period',
        'action': 'Edit',
        'entity_name': 'Payroll Period',
        'back_url': reverse('hr_admin:payroll_periods'),
        'form_type': 'period',
        'instance': obj,
    })


# ─────────────────────────────────────────────
# EMPLOYEE MANAGEMENT
# ─────────────────────────────────────────────
@admin_required
def employee_list(request):
    from apps.employees.models import Employee, Department, Designation, Location
    qs = Employee.objects.select_related('department', 'designation', 'location', 'user').order_by('first_name', 'last_name')
    search = request.GET.get('q', '').strip()
    dept_id = request.GET.get('dept', '')
    status_filter = request.GET.get('status', 'active')
    if search:
        qs = qs.filter(Q(first_name__icontains=search) | Q(last_name__icontains=search) |
                       Q(employee_code__icontains=search) | Q(official_email__icontains=search))
    if dept_id:
        qs = qs.filter(department_id=dept_id)
    if status_filter:
        qs = qs.filter(status=status_filter)
    return render(request, 'hr_admin/employees/list.html', {
        'employees': qs[:300],
        'total': qs.count(),
        'departments': Department.objects.filter(is_active=True).order_by('name'),
        'search': search, 'dept_id': dept_id, 'status_filter': status_filter,
    })


@admin_required
def employee_add(request):
    from apps.employees.models import Employee, Department, Designation, Location
    from apps.authentication.models import User
    if request.method == 'POST':
        try:
            with transaction.atomic():
                data = request.POST
                # Create user account
                email = data.get('official_email', '').strip().lower()
                if not email:
                    messages.error(request, 'Official email is required.')
                    raise ValueError('email required')
                if User.objects.filter(email=email).exists():
                    messages.error(request, f'User with email {email} already exists.')
                    raise ValueError('email exists')

                user = User.objects.create_user(
                    email=email,
                    password='Welcome@123',  # temp password
                    role='employee',
                )

                dept = Department.objects.get(id=data['department'])
                desig = Designation.objects.get(id=data['designation'])
                loc = Location.objects.get(id=data['location'])

                # Auto-generate employee_code
                last = Employee.objects.order_by('-created_at').first()
                next_num = 1001
                if last and last.employee_code:
                    try:
                        next_num = int(last.employee_code.replace('EMP','')) + 1
                    except:
                        pass
                emp_code = f'EMP{next_num:04d}'

                emp = Employee.objects.create(
                    user=user,
                    employee_id=emp_code,
                    employee_code=emp_code,
                    first_name=data.get('first_name','').strip(),
                    middle_name=data.get('middle_name','').strip(),
                    last_name=data.get('last_name','').strip(),
                    official_email=email,
                    personal_email=data.get('personal_email','').strip(),
                    mobile=data.get('mobile','').strip(),
                    gender=data.get('gender','M'),
                    date_of_birth=data.get('date_of_birth') or None,
                    blood_group=data.get('blood_group',''),
                    marital_status=data.get('marital_status','single'),
                    nationality=data.get('nationality','Indian'),
                    department=dept,
                    designation=desig,
                    location=loc,
                    joining_date=data.get('joining_date') or timezone.now().date(),
                    employment_type=data.get('employment_type','permanent'),
                    status='active',
                    current_address=data.get('current_address',''),
                    permanent_address=data.get('permanent_address',''),
                    created_by=request.user,
                )
                messages.success(request, f'Employee {emp.get_full_name()} (Code: {emp_code}) created. Temp password: Welcome@123')
                return redirect('hr_admin:employee_detail', pk=emp.id)
        except (ValueError, Department.DoesNotExist, Designation.DoesNotExist, Location.DoesNotExist) as e:
            pass
        except Exception as e:
            messages.error(request, f'Error creating employee: {str(e)}')

    from apps.employees.models import Department, Designation, Location
    return render(request, 'hr_admin/employees/add.html', {
        'departments': Department.objects.filter(is_active=True).order_by('name'),
        'designations': Designation.objects.filter(is_active=True).order_by('name'),
        'locations': Location.objects.order_by('name'),
        'gender_choices': [('M','Male'),('F','Female'),('O','Other')],
        'blood_groups': ['A+','A-','B+','B-','O+','O-','AB+','AB-'],
        'employment_types': [('permanent','Permanent'),('contract','Contract'),('intern','Intern'),('probation','Probation')],
        'marital_choices': [('single','Single'),('married','Married'),('divorced','Divorced')],
    })


@admin_required
def employee_detail(request, pk):
    from apps.employees.models import Employee, EmergencyContact, EmployeeBank
    emp = get_object_or_404(Employee, id=pk)
    bank = emp.bank_accounts.filter(is_primary=True, is_verified=True).first()
    pending_bank = emp.bank_accounts.filter(is_verified=False).order_by('-id').first()
    emergency = emp.emergency_contacts.order_by('-is_primary').first()
    return render(request, 'hr_admin/employees/detail.html', {
        'emp': emp, 'bank': bank, 'pending_bank': pending_bank, 'emergency': emergency,
        'can_verify_bank': request.user.can_manage_employees and emp.user_id != request.user.id,
    })


@admin_required
@require_http_methods(["POST"])
def employee_bank_verify(request, pk, bank_id):
    from apps.employees.models import EmployeeBank
    from apps.employees.views import verify_bank_account
    if not request.user.can_manage_employees:
        raise PermissionDenied('HR access required.')
    with transaction.atomic():
        bank = get_object_or_404(EmployeeBank.objects.select_for_update(of=('self',)).select_related('employee'), id=bank_id, employee_id=pk)
        if bank.employee.user_id == request.user.id:
            raise PermissionDenied('You cannot verify your own bank account.')
        if request.POST.get('decision') == 'rejected':
            bank.delete()
            messages.success(request, 'Bank change rejected.')
        else:
            verify_bank_account(bank)
            messages.success(request, 'Bank account verified and set as the salary account.')
    return redirect('hr_admin:employee_detail', pk=pk)


@admin_required
def employee_edit(request, pk):
    from apps.employees.models import Employee, Department, Designation, Location
    emp = get_object_or_404(Employee, id=pk)
    if request.method == 'POST':
        try:
            data = request.POST
            emp.first_name = data.get('first_name', emp.first_name).strip()
            emp.middle_name = data.get('middle_name', emp.middle_name).strip()
            emp.last_name = data.get('last_name', emp.last_name).strip()
            emp.mobile = data.get('mobile', emp.mobile).strip()
            emp.personal_email = data.get('personal_email', emp.personal_email).strip()
            emp.gender = data.get('gender', emp.gender)
            emp.blood_group = data.get('blood_group', emp.blood_group)
            emp.marital_status = data.get('marital_status', emp.marital_status)
            emp.nationality = data.get('nationality', emp.nationality)
            emp.current_address = data.get('current_address', emp.current_address)
            emp.permanent_address = data.get('permanent_address', emp.permanent_address)
            emp.city = data.get('city', emp.city)
            emp.state = data.get('state', emp.state)
            emp.pincode = data.get('pincode', emp.pincode)
            emp.employment_type = data.get('employment_type', emp.employment_type)
            emp.status = data.get('status', emp.status)
            if data.get('department'):
                emp.department = Department.objects.get(id=data['department'])
            if data.get('designation'):
                emp.designation = Designation.objects.get(id=data['designation'])
            if data.get('location'):
                emp.location = Location.objects.get(id=data['location'])
            if data.get('date_of_birth'):
                emp.date_of_birth = data['date_of_birth']
            if data.get('joining_date'):
                emp.joining_date = data['joining_date']
            emp.save()
            messages.success(request, f'Employee {emp.get_full_name()} updated successfully.')
            return redirect('hr_admin:employee_detail', pk=pk)
        except Exception as e:
            messages.error(request, f'Error: {str(e)}')

    return render(request, 'hr_admin/employees/edit.html', {
        'emp': emp,
        'departments': Department.objects.filter(is_active=True).order_by('name'),
        'designations': Designation.objects.filter(is_active=True).order_by('name'),
        'locations': Location.objects.order_by('name'),
        'gender_choices': [('M','Male'),('F','Female'),('O','Other')],
        'blood_groups': ['A+','A-','B+','B-','O+','O-','AB+','AB-'],
        'employment_types': [('permanent','Permanent'),('contract','Contract'),('intern','Intern'),('probation','Probation')],
        'status_choices': [('active','Active'),('inactive','Inactive'),('on_leave','On Leave'),('resigned','Resigned'),('terminated','Terminated')],
        'marital_choices': [('single','Single'),('married','Married'),('divorced','Divorced')],
    })


@admin_required
@require_http_methods(["POST"])
def employee_bulk_upload(request):
    """CSV bulk upload with full validation and error reporting"""
    from apps.employees.models import Employee, Department, Designation, Location
    from apps.authentication.models import User
    if 'csv_file' not in request.FILES:
        messages.error(request, 'Please select a CSV file.')
        return redirect('hr_admin:employee_list')

    f = request.FILES['csv_file']
    if not f.name.endswith('.csv'):
        messages.error(request, 'Only CSV files are allowed.')
        return redirect('hr_admin:employee_list')

    decoded = f.read().decode('utf-8-sig')
    reader = csv.DictReader(io.StringIO(decoded))

    REQUIRED = ['first_name','last_name','official_email','mobile','gender',
                'date_of_birth','joining_date','department_code','designation_name','location_code']

    # Validate headers
    headers = [h.strip().lower() for h in (reader.fieldnames or [])]
    missing = [r for r in REQUIRED if r not in headers]
    if missing:
        messages.error(request, f'Missing required columns: {", ".join(missing)}')
        return redirect('hr_admin:employee_bulk_upload_page')

    success_count, error_rows = 0, []

    for row_num, row in enumerate(reader, start=2):
        row = {k.strip().lower(): v.strip() for k, v in row.items()}
        row_errors = []

        # Validate required
        for field in REQUIRED:
            if not row.get(field):
                row_errors.append(f'{field} is required')

        if row_errors:
            error_rows.append({'row': row_num, 'errors': row_errors, 'data': row.get('official_email','')})
            continue

        try:
            with transaction.atomic():
                email = row['official_email'].lower()
                if User.objects.filter(email=email).exists():
                    error_rows.append({'row': row_num, 'errors': ['Email already exists'], 'data': email})
                    continue

                dept = Department.objects.filter(code__iexact=row['department_code']).first()
                if not dept:
                    error_rows.append({'row': row_num, 'errors': [f"Department '{row['department_code']}' not found"], 'data': email})
                    continue

                desig = Designation.objects.filter(name__iexact=row['designation_name']).first()
                if not desig:
                    error_rows.append({'row': row_num, 'errors': [f"Designation '{row['designation_name']}' not found"], 'data': email})
                    continue

                loc = Location.objects.filter(code__iexact=row['location_code']).first()
                if not loc:
                    error_rows.append({'row': row_num, 'errors': [f"Location '{row['location_code']}' not found"], 'data': email})
                    continue

                user = User.objects.create_user(
                    email=email, password='Welcome@123', role='employee',
                )

                last = Employee.objects.order_by('-created_at').first()
                next_num = 1001
                if last and last.employee_code:
                    try: next_num = int(last.employee_code.replace('EMP','')) + 1
                    except: pass
                emp_code = f'EMP{next_num:04d}'

                Employee.objects.create(
                    user=user, employee_id=emp_code, employee_code=emp_code,
                    first_name=row['first_name'], last_name=row['last_name'],
                    middle_name=row.get('middle_name',''),
                    official_email=email, personal_email=row.get('personal_email',''),
                    mobile=row['mobile'],
                    gender=row['gender'].upper()[:1] or 'M',
                    date_of_birth=row['date_of_birth'],
                    blood_group=row.get('blood_group',''),
                    marital_status=row.get('marital_status','single'),
                    nationality=row.get('nationality','Indian'),
                    department=dept, designation=desig, location=loc,
                    joining_date=row['joining_date'],
                    employment_type=row.get('employment_type','permanent'),
                    current_address=row.get('current_address',''),
                    permanent_address=row.get('permanent_address',''),
                    status='active', created_by=request.user,
                )
                success_count += 1
        except Exception as e:
            error_rows.append({'row': row_num, 'errors': [str(e)], 'data': row.get('official_email','')})

    return render(request, 'hr_admin/employees/bulk_upload_result.html', {
        'success_count': success_count,
        'error_rows': error_rows,
        'total': success_count + len(error_rows),
    })


@admin_required
def employee_bulk_upload_page(request):
    from apps.employees.models import Department, Designation, Location
    columns = [
        {'col':'first_name',       'req':True,  'ex':'Rahul',                     'note':'Employee first name'},
        {'col':'middle_name',      'req':False, 'ex':'Kumar',                     'note':'Middle name (optional)'},
        {'col':'last_name',        'req':True,  'ex':'Sharma',                    'note':'Employee last name'},
        {'col':'official_email',   'req':True,  'ex':'rahul@company.com',         'note':'Must be unique — becomes login email'},
        {'col':'personal_email',   'req':False, 'ex':'rahul@gmail.com',           'note':'Personal email (optional)'},
        {'col':'mobile',           'req':True,  'ex':'9876543210',                'note':'10-digit mobile number'},
        {'col':'gender',           'req':True,  'ex':'M',                         'note':'M / F / O'},
        {'col':'date_of_birth',    'req':True,  'ex':'1990-05-15',                'note':'Format: YYYY-MM-DD'},
        {'col':'blood_group',      'req':False, 'ex':'B+',                        'note':'A+/A-/B+/B-/O+/O-/AB+/AB-'},
        {'col':'marital_status',   'req':False, 'ex':'married',                   'note':'single/married/divorced/widowed'},
        {'col':'nationality',      'req':False, 'ex':'Indian',                    'note':'Default: Indian'},
        {'col':'department_code',  'req':True,  'ex':'TECH',                      'note':'Must match existing department code'},
        {'col':'designation_name', 'req':True,  'ex':'Software Engineer',         'note':'Must match existing designation name'},
        {'col':'location_code',    'req':True,  'ex':'HYD',                       'note':'Must match existing location code'},
        {'col':'joining_date',     'req':True,  'ex':'2024-01-10',                'note':'Format: YYYY-MM-DD'},
        {'col':'employment_type',  'req':False, 'ex':'permanent',                 'note':'permanent/contract/intern/probation'},
        {'col':'current_address',  'req':False, 'ex':'Plot 12 HITEC City, Hyd',  'note':'Current residential address'},
        {'col':'permanent_address','req':False, 'ex':'Same as above',             'note':'Permanent address'},
    ]
    return render(request, 'hr_admin/employees/bulk_upload.html', {
        'departments': Department.objects.filter(is_active=True).order_by('name'),
        'designations': Designation.objects.filter(is_active=True).order_by('name'),
        'locations': Location.objects.order_by('name'),
        'columns': columns,
    })


@admin_required
def employee_csv_template(request):
    """Download CSV template with headers and sample row"""
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="employee_bulk_upload_template.csv"'
    writer = csv.writer(response)
    writer.writerow([
        'first_name','middle_name','last_name','official_email','personal_email',
        'mobile','gender','date_of_birth','blood_group','marital_status','nationality',
        'department_code','designation_name','location_code','joining_date',
        'employment_type','current_address','permanent_address',
    ])
    writer.writerow([
        'Rahul','Kumar','Sharma','rahul.sharma@company.com','rahul@gmail.com',
        '9876543210','M','1990-05-15','B+','married','Indian',
        'TECH','Software Engineer','HYD','2024-01-10',
        'permanent','Plot 12 Banjara Hills Hyderabad','Plot 12 Banjara Hills Hyderabad',
    ])
    return response


# ─────────────────────────────────────────────
# DEPARTMENT MANAGEMENT
# ─────────────────────────────────────────────
@admin_required
def department_list(request):
    from apps.employees.models import Department
    depts = Department.objects.annotate(emp_count=Count('employees')).order_by('name')
    return render(request, 'hr_admin/departments/list.html', {'departments': depts})


@admin_required
def department_add(request):
    from apps.employees.models import Department
    if request.method == 'POST':
        try:
            d = request.POST
            if Department.objects.filter(code=d.get('code','')).exists():
                messages.error(request, 'Department code already exists.')
            else:
                dept = Department.objects.create(
                    name=d['name'].strip(), code=d['code'].strip().upper(),
                    description=d.get('description','').strip(), is_active=True,
                )
                messages.success(request, f'Department "{dept.name}" created.')
                return redirect('hr_admin:department_list')
        except Exception as e:
            messages.error(request, str(e))
    return render(request, 'hr_admin/departments/form.html', {'action': 'Add', 'dept': None})


@admin_required
def department_edit(request, pk):
    from apps.employees.models import Department
    dept = get_object_or_404(Department, id=pk)
    if request.method == 'POST':
        d = request.POST
        dept.name = d.get('name', dept.name).strip()
        dept.code = d.get('code', dept.code).strip().upper()
        dept.description = d.get('description', dept.description).strip()
        dept.is_active = d.get('is_active') == 'on'
        dept.save()
        messages.success(request, f'Department "{dept.name}" updated.')
        return redirect('hr_admin:department_list')
    return render(request, 'hr_admin/departments/form.html', {'action': 'Edit', 'dept': dept})


@admin_required
def department_bulk_upload(request):
    from apps.employees.models import Department
    if request.method == 'POST' and 'csv_file' in request.FILES:
        f = request.FILES['csv_file']
        reader = csv.DictReader(io.StringIO(f.read().decode('utf-8-sig')))
        ok, errors = 0, []
        for i, row in enumerate(reader, 2):
            name = row.get('name','').strip()
            code = row.get('code','').strip().upper()
            if not name or not code:
                errors.append(f'Row {i}: name and code required')
                continue
            obj, created = Department.objects.get_or_create(code=code, defaults={'name':name,'is_active':True})
            if created: ok += 1
            else: errors.append(f'Row {i}: code {code} already exists')
        messages.success(request, f'{ok} departments imported. {len(errors)} errors.')
    return render(request, 'hr_admin/departments/bulk_upload.html')


@admin_required
def department_csv_template(request):
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="department_template.csv"'
    w = csv.writer(response)
    w.writerow(['name','code','description'])
    w.writerow(['Technology','TECH','Software and IT team'])
    w.writerow(['Human Resources','HR','HR department'])
    w.writerow(['Finance','FIN','Finance and accounts'])
    return response


# ─────────────────────────────────────────────
# DESIGNATION MANAGEMENT
# ─────────────────────────────────────────────
@admin_required
def designation_list(request):
    from apps.employees.models import Designation
    desigs = Designation.objects.select_related('department').annotate(emp_count=Count('employees')).order_by('department__name','name')
    return render(request, 'hr_admin/designations/list.html', {'designations': desigs})


@admin_required
def designation_add(request):
    from apps.employees.models import Department, Designation
    if request.method == 'POST':
        d = request.POST
        try:
            dept = Department.objects.get(id=d['department'])
            Designation.objects.create(
                name=d['name'].strip(), code=d.get('code','').strip().upper(),
                department=dept, grade=d.get('grade',''), level=int(d.get('level',1) or 1),
                is_active=True,
            )
            messages.success(request, 'Designation created.')
            return redirect('hr_admin:designation_list')
        except Exception as e:
            messages.error(request, str(e))
    return render(request, 'hr_admin/designations/form.html', {
        'action':'Add', 'desig':None,
        'departments': __import__('apps.employees.models', fromlist=['Department']).Department.objects.filter(is_active=True).order_by('name')
    })


@admin_required
def designation_edit(request, pk):
    from apps.employees.models import Designation, Department
    desig = get_object_or_404(Designation, id=pk)
    if request.method == 'POST':
        d = request.POST
        desig.name = d.get('name', desig.name).strip()
        desig.code = d.get('code', desig.code).strip().upper()
        desig.grade = d.get('grade', desig.grade)
        desig.level = int(d.get('level', desig.level) or 1)
        desig.is_active = d.get('is_active') == 'on'
        if d.get('department'):
            desig.department = Department.objects.get(id=d['department'])
        desig.save()
        messages.success(request, 'Designation updated.')
        return redirect('hr_admin:designation_list')
    return render(request, 'hr_admin/designations/form.html', {
        'action':'Edit', 'desig':desig,
        'departments': Department.objects.filter(is_active=True).order_by('name'),
    })


@admin_required
def designation_csv_template(request):
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="designation_template.csv"'
    w = csv.writer(response)
    w.writerow(['name','code','department_code','grade','level'])
    w.writerow(['Software Engineer','SE','TECH','L2','Junior'])
    w.writerow(['Senior Engineer','SSE','TECH','L3','Mid'])
    w.writerow(['HR Manager','HRM','HR','M1','Manager'])
    return response


@admin_required
def designation_bulk_upload(request):
    from apps.employees.models import Designation, Department
    if request.method == 'POST' and 'csv_file' in request.FILES:
        f = request.FILES['csv_file']
        reader = csv.DictReader(io.StringIO(f.read().decode('utf-8-sig')))
        ok, errors = 0, []
        for i, row in enumerate(reader, 2):
            name = row.get('name','').strip()
            dept_code = row.get('department_code','').strip()
            if not name or not dept_code:
                errors.append(f'Row {i}: name and department_code required'); continue
            dept = Department.objects.filter(code__iexact=dept_code).first()
            if not dept:
                errors.append(f'Row {i}: department {dept_code} not found'); continue
            obj, created = Designation.objects.get_or_create(
                name=name, department=dept,
                defaults={'grade':row.get('grade',''),'level':int(row.get('level',1) or 1),'is_active':True}
            )
            if created: ok += 1
            else: errors.append(f'Row {i}: {name} in {dept_code} already exists')
        messages.success(request, f'{ok} designations imported. {len(errors)} errors.')
    return render(request, 'hr_admin/designations/bulk_upload.html')


# ─────────────────────────────────────────────
# LOCATION MANAGEMENT
# ─────────────────────────────────────────────
@admin_required
def location_list(request):
    from apps.employees.models import Location
    locs = Location.objects.annotate(emp_count=Count('employees')).order_by('name')
    return render(request, 'hr_admin/locations/list.html', {'locations': locs})


@admin_required
def location_add(request):
    from apps.employees.models import Location
    if request.method == 'POST':
        d = request.POST
        try:
            Location.objects.create(
                name=d['name'].strip(), code=d['code'].strip().upper(),
                city=d.get('city',''), state=d.get('state',''),
                country=d.get('country','India'), pincode=d.get('pincode',''),
                address=d.get('address',''),
                latitude=d.get('latitude') or None, longitude=d.get('longitude') or None,
                geo_fence_radius=int(d.get('geo_fence_radius',100)),
            )
            messages.success(request, 'Location created.')
            return redirect('hr_admin:location_list')
        except Exception as e:
            messages.error(request, str(e))
    return render(request, 'hr_admin/locations/form.html', {'action':'Add','loc':None})


@admin_required
def location_edit(request, pk):
    from apps.employees.models import Location
    loc = get_object_or_404(Location, id=pk)
    if request.method == 'POST':
        d = request.POST
        loc.name=d.get('name',loc.name).strip(); loc.code=d.get('code',loc.code).strip().upper()
        loc.city=d.get('city',loc.city); loc.state=d.get('state',loc.state)
        loc.country=d.get('country',loc.country); loc.pincode=d.get('pincode',loc.pincode)
        loc.address=d.get('address',loc.address)
        if d.get('latitude'): loc.latitude=float(d['latitude'])
        if d.get('longitude'): loc.longitude=float(d['longitude'])
        loc.geo_fence_radius=int(d.get('geo_fence_radius',loc.geo_fence_radius))
        loc.save()
        messages.success(request, 'Location updated.')
        return redirect('hr_admin:location_list')
    return render(request, 'hr_admin/locations/form.html', {'action':'Edit','loc':loc})


@admin_required
def location_csv_template(request):
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="location_template.csv"'
    w = csv.writer(response)
    w.writerow(['name','code','city','state','country','pincode','address','latitude','longitude','geo_fence_radius'])
    w.writerow(['Hyderabad HQ','HYD','Hyderabad','Telangana','India','500081','Plot 1 HITEC City','17.4474','78.3762','100'])
    return response


@admin_required
def location_bulk_upload(request):
    from apps.employees.models import Location
    if request.method == 'POST' and 'csv_file' in request.FILES:
        f = request.FILES['csv_file']
        reader = csv.DictReader(io.StringIO(f.read().decode('utf-8-sig')))
        ok, errors = 0, []
        for i, row in enumerate(reader, 2):
            name = row.get('name','').strip(); code = row.get('code','').strip().upper()
            if not name or not code:
                errors.append(f'Row {i}: name and code required'); continue
            obj, created = Location.objects.get_or_create(
                code=code, defaults={
                    'name':name,'city':row.get('city',''),'state':row.get('state',''),
                    'country':row.get('country','India'),'pincode':row.get('pincode',''),
                    'address':row.get('address',''),
                    'geo_fence_radius':int(row.get('geo_fence_radius',100) or 100),
                }
            )
            if created: ok += 1
            else: errors.append(f'Row {i}: code {code} already exists')
        messages.success(request, f'{ok} locations imported.')
    return render(request, 'hr_admin/locations/bulk_upload.html')


# ─────────────────────────────────────────────
# USER MANAGEMENT
# ─────────────────────────────────────────────
@admin_required
def user_list(request):
    from apps.authentication.models import User
    qs = User.objects.order_by('-date_joined')
    q = request.GET.get('q','').strip()
    role = request.GET.get('role','')
    if q:
        qs = qs.filter(
            Q(email__icontains=q) |
            Q(employee_profile__first_name__icontains=q) |
            Q(employee_profile__last_name__icontains=q)
        ).distinct()
    if role: qs = qs.filter(role=role)
    from apps.authentication.models import User as U
    return render(request, 'hr_admin/users/list.html', {
        'users': qs[:200], 'search': q, 'role_filter': role,
        'role_choices': U.ROLE_CHOICES,
    })


@admin_required
def user_add(request):
    from apps.authentication.models import User
    if request.method == 'POST':
        d = request.POST
        email = d.get('email','').strip().lower()
        if User.objects.filter(email=email).exists():
            messages.error(request, 'User with this email already exists.')
        else:
            try:
                user = User.objects.create_user(
                    email=email, password=d.get('password','Welcome@123'),
                    role=d.get('role','employee'),
                    is_active=d.get('is_active')=='on',
                    is_staff=d.get('role') in ('super_admin','hr_admin'),
                )
                messages.success(request, f'User {email} created.')
                return redirect('hr_admin:user_list')
            except Exception as e:
                messages.error(request, str(e))
    from apps.authentication.models import User as U
    return render(request, 'hr_admin/users/form.html', {'action':'Add','u':None,'role_choices':U.ROLE_CHOICES})


@admin_required
def user_edit(request, pk):
    from apps.authentication.models import User
    u = get_object_or_404(User, id=pk)
    if request.method == 'POST':
        d = request.POST
        try:
            employee = u.employee_profile
            employee.first_name = d.get('first_name', employee.first_name)
            employee.last_name = d.get('last_name', employee.last_name)
            employee.save(update_fields=['first_name', 'last_name', 'updated_at'])
        except Exception:
            pass
        u.role=d.get('role',u.role)
        u.is_active=d.get('is_active')=='on'
        u.is_staff=u.role in ('super_admin','hr_admin')
        if d.get('new_password'):
            u.set_password(d['new_password'])
        u.save()
        messages.success(request, f'User {u.email} updated.')
        return redirect('hr_admin:user_list')
    return render(request, 'hr_admin/users/form.html', {'action':'Edit','u':u,'role_choices':User.ROLE_CHOICES})


# ─────────────────────────────────────────────
# LEAVE TYPE MANAGEMENT
# ─────────────────────────────────────────────
@admin_required
def leave_type_list(request):
    from apps.leave_management.models import LeaveType
    lts = LeaveType.objects.order_by('name')
    return render(request, 'hr_admin/leave_types/list.html', {'leave_types': lts})


@admin_required
def leave_type_add(request):
    from apps.leave_management.models import LeaveType
    if request.method == 'POST':
        d = request.POST
        try:
            lt = LeaveType.objects.create(
                name=d['name'].strip(), code=d['code'].strip().upper(),
                category=d.get('category','casual'),
                days_allowed_per_year=float(d.get('days_allowed_per_year',12)),
                max_carry_forward=float(d.get('max_carry_forward',0)),
                is_paid=d.get('is_paid')=='on',
                allow_half_day=d.get('allow_half_day')=='on',
                requires_document=d.get('requires_document')=='on',
                color=d.get('color','#3B82F6'),
                is_active=True,
            )
            messages.success(request, f'Leave type "{lt.name}" created.')
            return redirect('hr_admin:leave_type_list')
        except Exception as e:
            messages.error(request, str(e))
    return render(request, 'hr_admin/leave_types/form.html', {'action':'Add','lt':None})


@admin_required
def leave_type_edit(request, pk):
    from apps.leave_management.models import LeaveType
    lt = get_object_or_404(LeaveType, id=pk)
    if request.method == 'POST':
        d = request.POST
        lt.name=d.get('name',lt.name).strip(); lt.code=d.get('code',lt.code).strip().upper()
        lt.category=d.get('category',lt.category)
        lt.days_allowed_per_year=float(d.get('days_allowed_per_year',lt.days_allowed_per_year))
        lt.max_carry_forward=float(d.get('max_carry_forward',lt.max_carry_forward))
        lt.is_paid=d.get('is_paid')=='on'; lt.allow_half_day=d.get('allow_half_day')=='on'
        lt.requires_document=d.get('requires_document')=='on'
        lt.color=d.get('color',lt.color); lt.is_active=d.get('is_active')=='on'
        lt.save()
        messages.success(request, 'Leave type updated.')
        return redirect('hr_admin:leave_type_list')
    return render(request, 'hr_admin/leave_types/form.html', {'action':'Edit','lt':lt})


# ─────────────────────────────────────────────
# ATTENDANCE MANAGEMENT
# ─────────────────────────────────────────────
@admin_required
def attendance_list(request):
    from apps.attendance.models import Attendance
    from apps.employees.models import Department, Employee
    from datetime import date, timedelta
    today = timezone.now().date()
    date_from = request.GET.get('date_from', (today - timezone.timedelta(days=6)).isoformat())
    date_to = request.GET.get('date_to', today.isoformat())
    dept_id = request.GET.get('dept','')
    status_f = request.GET.get('status','')
    search = request.GET.get('q','')

    qs = Attendance.objects.select_related('employee','employee__department').order_by('-date','employee__first_name')
    if date_from: qs = qs.filter(date__gte=date_from)
    if date_to: qs = qs.filter(date__lte=date_to)
    if dept_id: qs = qs.filter(employee__department_id=dept_id)
    if status_f: qs = qs.filter(status=status_f)
    if search: qs = qs.filter(Q(employee__first_name__icontains=search)|Q(employee__last_name__icontains=search))

    records = list(qs[:500])
    # Missing weekdays are displayed as absent, but are never saved as rows.
    try:
        first_date = date.fromisoformat(date_from)
        last_date = date.fromisoformat(date_to)
    except (TypeError, ValueError):
        first_date, last_date = today - timedelta(days=6), today

    employees = Employee.objects.filter(status='active')
    if dept_id:
        employees = employees.filter(department_id=dept_id)
    if search:
        employees = employees.filter(Q(first_name__icontains=search) | Q(last_name__icontains=search))
    existing = {(record.employee_id, record.date) for record in records}
    if not status_f or status_f == 'absent':
        for current_date in (first_date + timedelta(days=offset)
                             for offset in range((last_date - first_date).days + 1)):
            if current_date > today or current_date.weekday() >= 5:
                continue
            for employee in employees.select_related('department'):
                if (employee.id, current_date) in existing:
                    continue
                records.append(type('MissingAttendance', (), {
                    'employee': employee,
                    'date': current_date,
                    'clock_in': None,
                    'clock_out': None,
                    'effective_working_minutes': 0,
                    'status': 'absent',
                    'get_status_display': lambda self: 'Absent',
                })())
    records.sort(key=lambda record: (record.date, record.employee.first_name), reverse=True)
    return render(request, 'hr_admin/attendance/list.html', {
        'records': records[:500], 'total': len(records),
        'departments': Department.objects.filter(is_active=True).order_by('name'),
        'date_from': date_from, 'date_to': date_to,
        'dept_id': dept_id, 'status_f': status_f, 'search': search,
    })


@admin_required
def attendance_approvals(request):
    """Pending attendance punches awaiting admin/HR approval."""
    from apps.attendance.models import Attendance
    status_f = request.GET.get('status', 'pending')
    qs = Attendance.objects.select_related('employee', 'employee__department', 'approved_by').order_by('-date', '-clock_in')
    if status_f:
        qs = qs.filter(approval_status=status_f)
    return render(request, 'hr_admin/attendance/approvals.html', {
        'records': qs[:300],
        'status_f': status_f,
        'pending_count': Attendance.objects.filter(approval_status='pending').count(),
    })


@admin_required
@require_http_methods(["POST"])
def attendance_approve_action(request, pk):
    """HR/Admin approves or rejects one attendance punch from the web UI."""
    from apps.attendance.models import Attendance
    attendance = get_object_or_404(Attendance.objects.select_related('employee'), id=pk)
    if request.user.has_role('auditor') or attendance.employee.user_id == request.user.id:
        raise PermissionDenied('You cannot approve this attendance record.')
    decision = request.POST.get('decision')
    if decision not in ('approved', 'rejected'):
        messages.error(request, 'Invalid decision.')
        return redirect('hr_admin:attendance_approvals')

    attendance.approval_status = decision
    attendance.approved_by = request.user
    attendance.approved_at = timezone.now()
    attendance.approval_remarks = request.POST.get('remarks', '')
    if decision == 'approved' and attendance.clock_in and attendance.clock_out:
        attendance.status = 'present'
    if decision == 'rejected':
        attendance.admin_remarks = (attendance.admin_remarks + '\n' if attendance.admin_remarks else '') + \
            f"Rejected by {request.user.email} on {timezone.now().strftime('%Y-%m-%d %H:%M')}: {attendance.approval_remarks}"
    attendance.save(update_fields=['status', 'approval_status', 'approved_by', 'approved_at', 'approval_remarks', 'admin_remarks'])

    messages.success(request, f"Attendance for {attendance.employee.get_full_name()} on {attendance.date} {decision}.")
    return redirect('hr_admin:attendance_approvals')


@admin_required
def attendance_bulk_upload(request):
    from apps.attendance.models import Attendance
    from apps.employees.models import Employee
    if request.method == 'POST' and 'csv_file' in request.FILES:
        f = request.FILES['csv_file']
        reader = csv.DictReader(io.StringIO(f.read().decode('utf-8-sig')))
        ok, errors = 0, []
        for i, row in enumerate(reader, 2):
            emp_code = row.get('employee_code','').strip()
            date_str = row.get('date','').strip()
            if not emp_code or not date_str:
                errors.append(f'Row {i}: employee_code and date required'); continue
            emp = Employee.objects.filter(employee_code=emp_code).first()
            if not emp:
                errors.append(f'Row {i}: Employee {emp_code} not found'); continue
            try:
                from datetime import date, time as dtime, datetime
                att_date = date.fromisoformat(date_str)
                cin_str = row.get('clock_in','').strip()
                cout_str = row.get('clock_out','').strip()
                ci = dtime.fromisoformat(cin_str) if cin_str else None
                co = dtime.fromisoformat(cout_str) if cout_str else None
                obj, created = Attendance.objects.get_or_create(
                    employee=emp, date=att_date,
                    defaults={
                        'clock_in': datetime.combine(att_date, ci) if ci else None,
                        'clock_out': datetime.combine(att_date, co) if co else None,
                        'status': row.get('status','present'),
                        'clock_in_source': 'admin',
                        'clock_out_source': 'admin',
                        # HR/Admin entering attendance directly is itself
                        # the approval — no separate review needed.
                        'approval_status': 'approved',
                        'approved_by': request.user,
                        'approved_at': timezone.now(),
                    }
                )
                if created: ok += 1
                else: errors.append(f'Row {i}: Attendance for {emp_code} on {date_str} already exists')
            except Exception as e:
                errors.append(f'Row {i}: {str(e)}')
        messages.success(request, f'{ok} records uploaded. {len(errors)} errors.')
    return render(request, 'hr_admin/attendance/bulk_upload.html')


@admin_required
def attendance_csv_template(request):
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="attendance_template.csv"'
    w = csv.writer(response)
    w.writerow(['employee_code','date','clock_in','clock_out','status'])
    w.writerow(['EMP1001','2025-06-01','09:00','18:00','present'])
    w.writerow(['EMP1002','2025-06-01','09:30','18:00','late_mark'])
    w.writerow(['EMP1003','2025-06-01','','','absent'])
    return response


# ─────────────────────────────────────────────
# LEAVE MANAGEMENT (ADMIN)
# ─────────────────────────────────────────────
@admin_required
def leave_list(request):
    from apps.leave_management.models import LeaveApplication
    from apps.employees.models import Department
    qs = LeaveApplication.objects.select_related('employee','employee__department','leave_type').order_by('-from_date')
    dept_id = request.GET.get('dept',''); status_f = request.GET.get('status','')
    if dept_id: qs = qs.filter(employee__department_id=dept_id)
    if status_f: qs = qs.filter(status=status_f)
    return render(request, 'hr_admin/leaves/list.html', {
        'applications': qs[:300],
        'departments': Department.objects.filter(is_active=True).order_by('name'),
        'dept_id': dept_id, 'status_f': status_f,
    })


@admin_required
def leave_bulk_upload(request):
    from apps.leave_management.models import LeaveApplication, LeaveType
    from apps.employees.models import Employee
    if request.method == 'POST' and 'csv_file' in request.FILES:
        f = request.FILES['csv_file']
        reader = csv.DictReader(io.StringIO(f.read().decode('utf-8-sig')))
        ok, errors = 0, []
        for i, row in enumerate(reader, 2):
            emp_code = row.get('employee_code','').strip()
            lt_code = row.get('leave_type_code','').strip()
            from_date = row.get('from_date','').strip()
            to_date = row.get('to_date','').strip()
            if not all([emp_code, lt_code, from_date, to_date]):
                errors.append(f'Row {i}: employee_code, leave_type_code, from_date, to_date required'); continue
            emp = Employee.objects.filter(employee_code=emp_code).first()
            if not emp: errors.append(f'Row {i}: Employee {emp_code} not found'); continue
            lt = LeaveType.objects.filter(code__iexact=lt_code).first()
            if not lt: errors.append(f'Row {i}: Leave type {lt_code} not found'); continue
            try:
                from datetime import date
                fd = date.fromisoformat(from_date); td = date.fromisoformat(to_date)
                days = (td - fd).days + 1
                import datetime
                app = LeaveApplication.objects.create(
                    employee=emp, leave_type=lt,
                    from_date=fd, to_date=td, total_days=days,
                    reason=row.get('reason','Bulk imported'),
                    status=row.get('status','approved'),
                )
                ok += 1
            except Exception as e:
                errors.append(f'Row {i}: {str(e)}')
        messages.success(request, f'{ok} leave records imported.')
    return render(request, 'hr_admin/leaves/bulk_upload.html')


@admin_required
def leave_csv_template(request):
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="leave_template.csv"'
    w = csv.writer(response)
    w.writerow(['employee_code','leave_type_code','from_date','to_date','reason','status'])
    w.writerow(['EMP1001','CL','2025-06-10','2025-06-11','Personal work','approved'])
    w.writerow(['EMP1002','SL','2025-06-15','2025-06-15','Sick','approved'])
    return response
