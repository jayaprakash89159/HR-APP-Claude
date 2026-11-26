from datetime import timedelta
from django.db.models import Q
from django.db import transaction
from django.utils import timezone
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.attendance.models import Attendance
from apps.employees.models import Employee
from apps.workflow.models import ApprovalAction, ApprovalAssignment, ApprovalDelegation, ApprovalModule, ApprovalRule, ApprovalStep, ApprovalWorkflow, SwipeRequest


def _is_admin(user):
    return getattr(user, 'is_admin_portal', False)


def _step_approver(assignment):
    return assignment.user or (assignment.employee.user if assignment.employee and assignment.employee.user else None)


def create_governed_workflow(*, module, employee, workflow_type, amount=0, actor=None):
    rules = list(module.rules.filter(is_active=True).order_by('level_number'))
    workflow = ApprovalWorkflow.objects.create(
        module=module, employee=employee, workflow_type=workflow_type, amount=amount,
        current_level=rules[0].level_number if rules else 1,
        due_at=timezone.now() + timedelta(hours=rules[0].sla_hours if rules else 48),
    )
    for rule in rules:
        if rule.threshold_amount is not None and amount < rule.threshold_amount:
            continue
        assignments = rule.assignments.filter(is_active=True).select_related('user', 'employee__user')
        for assignment in assignments:
            approver = _step_approver(assignment)
            if approver:
                ApprovalStep.objects.create(workflow=workflow, rule=rule, approver=approver, level_number=rule.level_number)
    if actor:
        ApprovalAction.objects.create(workflow=workflow, actor=actor, action='delegate', remarks='Workflow created')
    return workflow


class GovernanceRuleAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        if not _is_admin(request.user):
            return Response({'error': 'Admin access required'}, status=403)
        rules = ApprovalRule.objects.select_related('module').prefetch_related('assignments').order_by('module__label', 'level_number')
        return Response([{
            'id': str(rule.id), 'module': rule.module.name, 'module_label': rule.module.label,
            'name': rule.name, 'level_number': rule.level_number, 'approver_role': rule.approver_role,
            'approval_mode': rule.approval_mode, 'required_approvals': rule.required_approvals,
            'threshold_amount': str(rule.threshold_amount) if rule.threshold_amount is not None else None,
            'sla_hours': rule.sla_hours, 'escalation_after_hours': rule.escalation_after_hours,
            'escalation_role': rule.escalation_role, 'allow_return_for_correction': rule.allow_return_for_correction,
        } for rule in rules])

    def post(self, request):
        if not _is_admin(request.user):
            return Response({'error': 'Admin access required'}, status=403)
        data = request.data
        module, _ = ApprovalModule.objects.get_or_create(name=data.get('module'), defaults={'label': data.get('module_label', data.get('module'))})
        rule = ApprovalRule.objects.create(
            module=module, name=data.get('name', 'Approval rule'), level_number=int(data.get('level_number', 1)),
            approver_role=data.get('approver_role', 'manager'), approval_mode=data.get('approval_mode', 'sequential'),
            required_approvals=max(1, int(data.get('required_approvals', 1))), threshold_amount=data.get('threshold_amount') or None,
            sla_hours=int(data.get('sla_hours', 48)), escalation_after_hours=int(data.get('escalation_after_hours', 24)),
            escalation_role=data.get('escalation_role', ''), allow_return_for_correction=data.get('allow_return_for_correction', True),
        )
        return Response({'id': str(rule.id), 'module': module.name, 'status': 'created'}, status=201)


class ApprovalDelegationAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        qs = ApprovalDelegation.objects.filter(delegator=request.user).select_related('delegate', 'module')
        return Response([{'id': str(item.id), 'delegate': item.delegate.email, 'module': item.module.name if item.module else None,
                         'starts_at': item.starts_at.isoformat(), 'ends_at': item.ends_at.isoformat(), 'is_active': item.is_active} for item in qs])

    def post(self, request):
        if not _is_admin(request.user) and request.data.get('delegator') not in (None, str(request.user.id)):
            return Response({'error': 'Admin access required to create a delegation for another user'}, status=403)
        from apps.authentication.models import User
        delegate = User.objects.filter(id=request.data.get('delegate')).first()
        if not delegate:
            return Response({'error': 'delegate is required'}, status=400)
        module = ApprovalModule.objects.filter(name=request.data.get('module')).first() if request.data.get('module') else None
        delegation = ApprovalDelegation.objects.create(
            delegator=User.objects.filter(id=request.data.get('delegator')).first() if request.data.get('delegator') else request.user,
            delegate=delegate, module=module, starts_at=request.data.get('starts_at'), ends_at=request.data.get('ends_at'),
            reason=request.data.get('reason', ''),
        )
        return Response({'id': str(delegation.id), 'status': 'created'}, status=201)


class ApprovalWorkflowAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        qs = ApprovalWorkflow.objects.select_related('module', 'employee').prefetch_related('steps__approver').order_by('-created_at')
        if not _is_admin(request.user):
            qs = qs.filter(employee__user=request.user)
        return Response([{'id': str(item.id), 'workflow_type': item.workflow_type, 'module': item.module.name,
                          'employee': item.employee.get_full_name(), 'status': item.status, 'current_level': item.current_level,
                          'due_at': item.due_at.isoformat() if item.due_at else None,
                          'steps': [{'id': str(step.id), 'level': step.level_number, 'approver': step.approver.email if step.approver else None, 'status': step.status} for step in item.steps.all()]} for item in qs[:200]])

    def post(self, request):
        from apps.employees.models import Employee
        employee = Employee.objects.filter(id=request.data.get('employee')).first()
        module = ApprovalModule.objects.filter(name=request.data.get('module')).first()
        if not employee or not module:
            return Response({'error': 'employee and module are required'}, status=400)
        if not _is_admin(request.user) and employee.user != request.user:
            return Response({'error': 'Permission denied'}, status=403)
        workflow = create_governed_workflow(module=module, employee=employee, workflow_type=request.data.get('workflow_type', module.name), amount=request.data.get('amount', 0), actor=request.user)
        return Response({'id': str(workflow.id), 'status': workflow.status, 'due_at': workflow.due_at.isoformat() if workflow.due_at else None}, status=201)


class ApprovalWorkflowDecisionAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    @transaction.atomic
    def post(self, request, pk):
        try:
            workflow = ApprovalWorkflow.objects.select_for_update().prefetch_related('steps__rule').get(id=pk)
        except ApprovalWorkflow.DoesNotExist:
            return Response({'error': 'Workflow not found'}, status=404)
        action = request.data.get('action')
        remarks = request.data.get('remarks', '')
        if action not in ('approve', 'reject', 'return', 'escalate'):
            return Response({'error': 'action must be approve, reject, return, or escalate'}, status=400)
        if action == 'escalate':
            is_participant = workflow.employee.user_id == request.user.id or workflow.steps.filter(approver=request.user).exists()
            if not (_is_admin(request.user) or is_participant):
                return Response({'error': 'Permission denied'}, status=403)
            workflow.status = 'escalated'
            workflow.escalated_at = timezone.now()
            workflow.save(update_fields=['status', 'escalated_at', 'updated_at'])
            ApprovalAction.objects.create(workflow=workflow, actor=request.user, action=action, remarks=remarks)
            return Response({'id': str(workflow.id), 'status': workflow.status})
        if workflow.employee.user_id == request.user.id:
            return Response({'error': 'You cannot decide your own request'}, status=403)
        step = workflow.steps.filter(status='pending', approver=request.user, level_number=workflow.current_level).first()
        if not step:
            delegation = ApprovalDelegation.objects.filter(delegator__approval_steps__workflow=workflow, delegate=request.user, is_active=True).first()
            if delegation and delegation.is_valid():
                step = workflow.steps.filter(status='pending', approver=delegation.delegator, level_number=workflow.current_level).first()
                if step:
                    step.delegated_from = step.approver
        if not step:
            return Response({'error': 'You are not an approver for the current step'}, status=403)
        step.status = {'approve': 'approved', 'reject': 'rejected', 'return': 'correction_required'}[action]
        step.acted_at = timezone.now()
        step.remarks = remarks
        step.save(update_fields=['status', 'acted_at', 'remarks', 'delegated_from'])
        ApprovalAction.objects.create(workflow=workflow, actor=request.user, action=action, remarks=remarks)
        if action == 'reject':
            workflow.status = 'rejected'
        elif action == 'return':
            workflow.request_correction(request.user, remarks)
        else:
            current_steps = workflow.steps.filter(level_number=workflow.current_level)
            required = max(step.rule.required_approvals, 1)
            if current_steps.filter(status='approved').count() >= required:
                next_level = workflow.steps.filter(status='pending', level_number__gt=workflow.current_level).order_by('level_number').values_list('level_number', flat=True).first()
                if next_level:
                    workflow.current_level = next_level
                else:
                    workflow.status = 'approved'
                    workflow.completed_at = timezone.now()
            workflow.save(update_fields=['status', 'current_level', 'completed_at', 'updated_at'])
        return Response({'id': str(workflow.id), 'status': workflow.status, 'current_level': workflow.current_level})


class SwipeRequestAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        user = request.user
        if getattr(user, 'is_employee_portal', False):
            try:
                employee = user.employee_profile
            except Exception:
                return Response([])
            # Own requests, plus the team's requests for reporting managers.
            qs = SwipeRequest.objects.filter(
                Q(employee=employee) | Q(employee__reporting_manager=employee)
            ).select_related('employee', 'attendance').order_by('-created_at')
        else:
            if not getattr(user, 'can_approve_leaves', False):
                return Response({'error': 'Permission denied'}, status=403)
            from .approval_policy import hr_queue_filter
            qs = SwipeRequest.objects.filter(hr_queue_filter(user)).select_related(
                'employee', 'attendance').order_by('-created_at')
        data = []
        for item in qs[:100]:
            data.append({
                'id': str(item.id),
                'employee_id': str(item.employee.id),
                'employee_name': item.employee.get_full_name(),
                'attendance_date': item.attendance.date.isoformat() if item.attendance else None,
                'request_type': item.request_type,
                'requested_in': timezone.localtime(item.requested_in).isoformat() if item.requested_in else None,
                'requested_out': timezone.localtime(item.requested_out).isoformat() if item.requested_out else None,
                'reason': item.reason,
                'status': item.status,
                'current_level': item.current_level,
                'reviewer_remarks': item.reviewer_remarks,
                'created_at': item.created_at.isoformat(),
            })
        return Response(data)

    def post(self, request):
        if not getattr(request.user, 'is_employee_portal', False):
            return Response({'error': 'Permission denied'}, status=403)
        try:
            employee = request.user.employee_profile
        except Exception:
            return Response({'error': 'Employee profile not found'}, status=400)

        request_type = request.data.get('request_type')
        attendance_date = request.data.get('attendance_date')
        reason = request.data.get('reason', '').strip()
        if request_type not in ('in', 'out', 'both'):
            return Response({'error': 'Invalid request_type'}, status=400)
        if not attendance_date or not reason:
            return Response({'error': 'attendance_date and reason are required'}, status=400)

        from datetime import datetime
        try:
            d = datetime.fromisoformat(attendance_date).date()
        except ValueError:
            return Response({'error': 'Invalid attendance_date format'}, status=400)

        attendance, _ = Attendance.objects.get_or_create(
            employee=employee,
            date=d,
            defaults={'status': 'absent', 'approval_status': 'pending'}
        )

        if request_type == 'in':
            requested_in = request.data.get('requested_in') or timezone.now()
            requested_out = None
        elif request_type == 'out':
            requested_in = None
            requested_out = request.data.get('requested_out') or timezone.now()
        else:
            requested_in = request.data.get('requested_in') or timezone.now()
            requested_out = request.data.get('requested_out') or timezone.now()

        swipe_request = SwipeRequest.objects.create(
            employee=employee,
            attendance=attendance,
            request_type=request_type,
            requested_in=requested_in,
            requested_out=requested_out,
            reason=reason,
            status='pending',
            current_level=1,
        )

        from .approval_policy import manager_only, manager_user_id
        module = ApprovalModule.objects.filter(name='swipe_request').first()
        if manager_only() and manager_user_id(employee):
            # Manager-only policy: the reporting manager is the one approver.
            swipe_request.current_approver_id = manager_user_id(employee)
            swipe_request.save(update_fields=['current_approver'])
        elif module:
            rule = ApprovalRule.objects.filter(module=module, level_number=1, is_active=True).first()
            if rule:
                assignment = ApprovalAssignment.objects.filter(module=module, rule=rule, is_active=True).first()
                if assignment:
                    swipe_request.current_approver = assignment.user or (assignment.employee.user if assignment.employee else None)
                    swipe_request.save(update_fields=['current_approver'])

        return Response({
            'success': True,
            'message': 'Swipe request submitted for approval',
            'id': str(swipe_request.id),
            'status': swipe_request.status,
        }, status=201)


def can_decide_swipe_request(user, swipe_request):
    """Only the assigned approver, the reporting manager, or HR may decide; never the requester."""
    employee = swipe_request.employee
    if employee.user_id == user.id:
        return False
    from .approval_policy import is_manager_of, manager_only, manager_user_id
    if manager_only() and manager_user_id(employee):
        return is_manager_of(user, employee)
    if swipe_request.current_approver_id and swipe_request.current_approver_id == user.id:
        return True
    manager = employee.reporting_manager
    if manager and manager.user_id == user.id:
        return True
    return getattr(user, 'can_manage_employees', False)


class SwipeRequestDecisionAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    @transaction.atomic
    def post(self, request, pk):
        try:
            swipe_request = SwipeRequest.objects.select_for_update(of=('self',)).select_related('employee__reporting_manager').get(id=pk)
        except SwipeRequest.DoesNotExist:
            return Response({'error': 'Swipe request not found'}, status=404)

        if not can_decide_swipe_request(request.user, swipe_request):
            return Response({'error': 'You are not allowed to decide this request'}, status=403)
        if swipe_request.status != 'pending':
            return Response({'error': f'Request is already {swipe_request.status}'}, status=409)

        decision = request.data.get('decision')
        remarks = request.data.get('remarks', '')
        if decision not in ('approved', 'rejected'):
            return Response({'error': "decision must be 'approved' or 'rejected'"}, status=400)

        if decision == 'approved':
            swipe_request.approve(request.user)
        else:
            swipe_request.reject(request.user, remarks)

        return Response({
            'success': True,
            'status': swipe_request.status,
            'decision': decision,
            'remarks': remarks,
        })
