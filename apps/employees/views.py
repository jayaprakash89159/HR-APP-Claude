"""WorkSphere HR - Employee API Views"""
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import permissions, status
from drf_spectacular.utils import extend_schema
from django.db.models import Q
from django.utils import timezone
from decimal import Decimal, InvalidOperation
import uuid

from .models import (
    Employee, Department, Designation, Location, EmployeeDocument, EmployeeExit,
    EmployeeFinalSettlement, EmployeeKYCCheck, EmployeeMovement, EmployeeOffer,
    EmployeeOnboarding,
)


def mask_account_number(value):
    value = value or ''
    return f"{'X' * max(len(value) - 4, 0)}{value[-4:]}" if value else ''


def serialize_employee(emp, detail=False):
    base = {
        'id': str(emp.id),
        'employee_id': emp.employee_id,
        'first_name': emp.first_name,
        'last_name': emp.last_name,
        'full_name': emp.get_full_name(),
        'email': emp.user.email if emp.user else emp.official_email,
        'department': {'id': str(emp.department.id), 'name': emp.department.name} if emp.department else None,
        'designation': {'id': str(emp.designation.id), 'name': emp.designation.name} if emp.designation else None,
        'location': {'id': str(emp.location.id), 'name': emp.location.name} if emp.location else None,
        'status': emp.status,
        'date_of_joining': emp.joining_date.isoformat() if emp.joining_date else None,
    }
    if detail:
        emergency = emp.emergency_contacts.order_by('-is_primary').first()
        bank = emp.bank_accounts.filter(is_primary=True, is_verified=True).first()
        pending_bank = emp.bank_accounts.filter(is_verified=False).order_by('-id').first()
        base.update({
            'gender': emp.gender,
            'phone': emp.mobile,
            'alternate_phone': emp.alternate_mobile,
            'date_of_birth': emp.date_of_birth.isoformat() if emp.date_of_birth else None,
            'address': emp.permanent_address,
            'current_address': emp.current_address,
            'emergency_contact_name': emergency.name if emergency else '',
            'emergency_contact_phone': emergency.phone if emergency else '',
            'bank_account_number': mask_account_number(bank.account_number) if bank else '',
            'bank_name': bank.bank_name if bank else '',
            'ifsc_code': bank.ifsc_code if bank else '',
            'bank_change_pending': pending_bank is not None,
        })
    return base


@extend_schema(request=None, responses=None)
class EmployeeListAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        if not getattr(request.user, 'can_manage_employees', False) and not getattr(request.user, 'is_admin_portal', False):
            return Response({'error': 'Permission denied'}, status=403)
        qs = Employee.objects.select_related('department', 'designation', 'location', 'user').order_by('first_name', 'last_name')
        search = request.query_params.get('search', '').strip()
        dept = request.query_params.get('department', '')
        emp_status = request.query_params.get('status', 'active')
        if search:
            qs = qs.filter(Q(first_name__icontains=search) | Q(last_name__icontains=search) | Q(employee_id__icontains=search) | Q(user__email__icontains=search))
        if dept:
            qs = qs.filter(department_id=dept)
        if emp_status:
            qs = qs.filter(status=emp_status)
        return Response({'count': qs.count(), 'results': [serialize_employee(e) for e in qs[:200]]})


@extend_schema(request=None, responses=None)
class EmployeeDetailAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk):
        try:
            emp = Employee.objects.select_related('department', 'designation', 'location', 'user').get(id=pk)
        except Employee.DoesNotExist:
            return Response({'error': 'Not found'}, status=404)
        # Employee can only see their own profile
        if not request.user.is_admin_portal:
            try:
                if emp != request.user.employee_profile:
                    return Response({'error': 'Permission denied'}, status=403)
            except Exception:
                return Response({'error': 'Permission denied'}, status=403)
        return Response(serialize_employee(emp, detail=True))


@extend_schema(request=None, responses=None)
class DepartmentListAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        depts = Department.objects.filter(is_active=True).order_by('name')
        return Response([{'id': str(d.id), 'name': d.name, 'code': d.code} for d in depts])


@extend_schema(request=None, responses=None)
class DesignationListAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        desigs = Designation.objects.filter(is_active=True).select_related('department').order_by('department__name', 'name')
        dept_id = request.query_params.get('department')
        if dept_id:
            desigs = desigs.filter(department_id=dept_id)
        return Response([{'id': str(d.id), 'name': d.name, 'department': d.department.name} for d in desigs])


@extend_schema(request=None, responses=None)
class MyProfileAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        try:
            emp = request.user.employee_profile
        except Exception:
            return Response({'error': 'No employee profile found'}, status=404)
        return Response(serialize_employee(emp, detail=True))

    def patch(self, request):
        from django.db import transaction
        from .models import EmergencyContact, EmployeeBank
        try:
            emp = request.user.employee_profile
        except Exception:
            return Response({'error': 'No employee profile found'}, status=404)
        data = request.data
        bank_keys = ('bank_account_number', 'bank_name', 'ifsc_code')
        if any(key in data for key in bank_keys) and not all(str(data.get(key, '')).strip() for key in bank_keys):
            return Response({'error': 'bank_account_number, bank_name and ifsc_code are all required'}, status=400)
        with transaction.atomic():
            # Only safe self-service contact fields are written directly.
            field_map = {'phone': 'mobile', 'alternate_phone': 'alternate_mobile',
                         'permanent_address': 'permanent_address', 'current_address': 'current_address'}
            changed = []
            for key, model_field in field_map.items():
                if key in data:
                    setattr(emp, model_field, str(data[key]).strip())
                    changed.append(model_field)
            if changed:
                emp.save(update_fields=changed + ['updated_at'])

            if 'emergency_contact_name' in data or 'emergency_contact_phone' in data:
                contact = emp.emergency_contacts.order_by('-is_primary').first() or EmergencyContact(
                    employee=emp, relationship='other', is_primary=True)
                contact.name = str(data.get('emergency_contact_name', contact.name or '')).strip()
                contact.phone = str(data.get('emergency_contact_phone', contact.phone or '')).strip()
                contact.save()

            # Bank details decide where salary is paid, so a change is stored as an
            # unverified account and only becomes the salary account after HR verifies it.
            if any(key in data for key in bank_keys):
                emp.bank_accounts.filter(is_verified=False).delete()
                EmployeeBank.objects.create(
                    employee=emp,
                    account_number=str(data['bank_account_number']).strip(),
                    bank_name=str(data['bank_name']).strip(),
                    ifsc_code=str(data['ifsc_code']).strip().upper(),
                    is_primary=False, is_verified=False,
                )
        return Response(serialize_employee(emp, detail=True))


class EmployeeBankVerifyAPIView(APIView):
    """HR verifies (or rejects) a pending bank account; a verified one becomes the salary account."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        from django.db import transaction
        from .models import EmployeeBank
        if not getattr(request.user, 'can_manage_employees', False):
            return Response({'error': 'HR access required'}, status=403)
        with transaction.atomic():
            bank = EmployeeBank.objects.select_for_update(of=('self',)).select_related('employee').filter(id=pk).first()
            if not bank:
                return Response({'error': 'Bank account not found'}, status=404)
            if bank.employee.user_id == request.user.id:
                return Response({'error': 'You cannot verify your own bank account'}, status=403)
            if request.data.get('decision', 'approved') == 'rejected':
                bank.delete()
                return Response({'status': 'rejected'})
            verify_bank_account(bank)
        return Response({'status': 'verified', 'id': bank.id})


def verify_bank_account(bank):
    bank.employee.bank_accounts.exclude(id=bank.id).update(is_primary=False)
    bank.is_verified = True
    bank.is_primary = True
    bank.save(update_fields=['is_verified', 'is_primary'])


class EmployeeLifecycleAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    # Actions an employee may start for themselves; everything else is HR-only.
    SELF_SERVICE_ACTIONS = {'document', 'exit'}

    def _allowed(self, request, employee):
        return getattr(request.user, 'is_admin_portal', False) or employee.user == request.user

    def _can_perform(self, request, employee, action):
        is_self = employee.user_id == request.user.id
        if action in self.SELF_SERVICE_ACTIONS and is_self:
            return True
        # HR must not process their own offer, KYC, onboarding, movement or settlement.
        return getattr(request.user, 'can_manage_employees', False) and not is_self

    def get(self, request, pk=None):
        if pk:
            employee = Employee.objects.filter(id=pk).first()
            if not employee:
                return Response({'error': 'Not found'}, status=404)
            if not self._allowed(request, employee):
                return Response({'error': 'Permission denied'}, status=403)
            return Response(self._serialize(employee))
        if not getattr(request.user, 'is_admin_portal', False):
            return Response({'error': 'Admin access required'}, status=403)
        return Response([self._serialize(employee) for employee in Employee.objects.order_by('first_name')[:200]])

    def post(self, request):
        action = request.data.get('action')
        employee = Employee.objects.filter(id=request.data.get('employee')).first()
        if not employee:
            return Response({'error': 'Valid employee is required'}, status=400)
        if not self._can_perform(request, employee, action):
            return Response({'error': 'Permission denied for this lifecycle action'}, status=403)

        if action == 'offer':
            status_value = request.data.get('status', 'sent')
            offer = EmployeeOffer.objects.create(
                employee=employee, offer_number=request.data.get('offer_number', f'OFF-{uuid.uuid4().hex[:10].upper()}'),
                position_title=request.data.get('position_title', employee.designation.name), offered_ctc=request.data.get('offered_ctc', 0),
                joining_date=request.data.get('joining_date'), status=status_value,
                sent_at=timezone.now() if status_value == 'sent' else None, created_by=request.user,
            )
            return Response({'id': str(offer.id), 'status': offer.status, 'offer_number': offer.offer_number}, status=201)

        if action == 'onboarding':
            onboarding, _ = EmployeeOnboarding.objects.get_or_create(employee=employee)
            onboarding.status = request.data.get('status', onboarding.status)
            onboarding.owner = request.user
            onboarding.target_completion_date = request.data.get('target_completion_date') or onboarding.target_completion_date
            onboarding.checklist = request.data.get('checklist', onboarding.checklist)
            if onboarding.status == 'completed':
                onboarding.completed_at = timezone.now()
            onboarding.save()
            return Response({'id': str(onboarding.id), 'status': onboarding.status})

        if action == 'kyc':
            status_value = request.data.get('status', 'submitted')
            kyc, _ = EmployeeKYCCheck.objects.update_or_create(
                employee=employee, document_type=request.data.get('document_type', 'other'),
                defaults={'document_reference': request.data.get('document_reference', ''), 'status': status_value,
                          'verified_by': request.user if status_value == 'verified' else None,
                          'verified_at': timezone.now() if status_value == 'verified' else None,
                          'rejection_reason': request.data.get('rejection_reason', '')},
            )
            return Response({'id': str(kyc.id), 'status': kyc.status})

        if action == 'document':
            document = EmployeeDocument.objects.create(
                employee=employee, document_type=request.data.get('document_type', 'other'), required=request.data.get('required', True),
                due_date=request.data.get('due_date'), file=request.FILES.get('file'),
                status='submitted' if request.FILES.get('file') else 'requested',
            )
            return Response({'id': str(document.id), 'status': document.status}, status=201)

        if action == 'movement':
            movement = EmployeeMovement.objects.create(
                employee=employee, movement_type=request.data.get('movement_type', 'promotion'), effective_date=request.data.get('effective_date'),
                from_department=employee.department,
                to_department=Department.objects.filter(id=request.data.get('to_department')).first() or employee.department,
                from_designation=employee.designation,
                to_designation=Designation.objects.filter(id=request.data.get('to_designation')).first() or employee.designation,
                reason=request.data.get('reason', ''), status='pending_approval', created_by=request.user,
            )
            workflow = self._create_workflow(employee, 'employee_movement', movement.id, request.user)
            return Response({'id': str(movement.id), 'status': movement.status, 'workflow_id': str(workflow.id)}, status=201)

        if action == 'exit':
            exit_case, _ = EmployeeExit.objects.get_or_create(
                employee=employee,
                defaults={'resignation_date': request.data.get('resignation_date') or timezone.now().date(),
                          'requested_last_working_day': request.data.get('requested_last_working_day'),
                          'exit_type': request.data.get('exit_type', 'resignation'), 'reason': request.data.get('reason', '')},
            )
            workflow = self._create_workflow(employee, 'employee_exit', exit_case.id, request.user)
            return Response({'id': str(exit_case.id), 'status': exit_case.status, 'workflow_id': str(workflow.id)}, status=201)

        if action == 'settlement':
            exit_case = getattr(employee, 'exit_case', None)
            if not exit_case:
                return Response({'error': 'Create an exit case first'}, status=400)
            amount_keys = ('payable_salary', 'leave_encashment', 'gratuity', 'notice_recovery', 'loan_recovery', 'other_adjustments')
            if not any(str(request.data.get(key, '')).strip() for key in amount_keys):
                # No amounts entered: calculate salary, encashment, gratuity, notice and loan recovery.
                from apps.payroll.services.settlement import compute_final_settlement
                try:
                    values, _ = compute_final_settlement(exit_case)
                except ValueError as exc:
                    return Response({'error': str(exc)}, status=400)
            else:
                try:
                    values = {key: Decimal(str(request.data.get(key, 0) or 0)) for key in amount_keys}
                except InvalidOperation:
                    return Response({'error': 'Settlement amounts must be numbers'}, status=400)
            values.pop('net_payable', None)
            net = values['payable_salary'] + values['leave_encashment'] + values['gratuity'] - values['notice_recovery'] - values['loan_recovery'] + values['other_adjustments']
            settlement, _ = EmployeeFinalSettlement.objects.update_or_create(exit_case=exit_case, defaults={**values, 'net_payable': net, 'status': 'pending_approval'})
            workflow = self._create_workflow(employee, 'employee_final_settlement', settlement.id, request.user, net)
            return Response({'id': str(settlement.id), 'status': settlement.status, 'net_payable': str(settlement.net_payable), 'workflow_id': str(workflow.id)}, status=201)

        return Response({'error': 'Unsupported lifecycle action'}, status=400)

    def _create_workflow(self, employee, workflow_type, object_id, actor, amount=0):
        from apps.workflow.models import ApprovalModule
        from apps.workflow.views import create_governed_workflow
        module, _ = ApprovalModule.objects.get_or_create(name=workflow_type, defaults={'label': workflow_type.replace('_', ' ').title()})
        return create_governed_workflow(module=module, employee=employee, workflow_type=workflow_type, amount=amount, actor=actor)

    def _serialize(self, employee):
        onboarding = getattr(employee, 'onboarding', None)
        exit_case = getattr(employee, 'exit_case', None)
        return {
            'employee_id': str(employee.id), 'name': employee.get_full_name(), 'status': employee.status,
            'offer_count': employee.offers.count(),
            'onboarding': {'id': str(onboarding.id), 'status': onboarding.status} if onboarding else None,
            'kyc': [{'id': str(item.id), 'document_type': item.document_type, 'status': item.status} for item in employee.kyc_checks.all()],
            'documents': [{'id': str(item.id), 'document_type': item.document_type, 'status': item.status} for item in employee.lifecycle_documents.all()],
            'movements': [{'id': str(item.id), 'type': item.movement_type, 'status': item.status, 'effective_date': item.effective_date.isoformat()} for item in employee.movements.all()[:50]],
            'exit': {'id': str(exit_case.id), 'status': exit_case.status} if exit_case else None,
        }
