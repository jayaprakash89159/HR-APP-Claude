"""WorkSphere HR - Leave Management API Views"""
from apps.workflow import approval_policy
from rest_framework import viewsets, permissions, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView
from django.utils import timezone
from django.db import transaction
from django.db.models import Q
from drf_spectacular.utils import extend_schema

from .models import LeaveType, LeaveBalance, LeaveApplication, HolidayCalendar
from apps.employees.models import Employee


class LeaveTypeSerializer:
    """Inline serializer"""
    @staticmethod
    def serialize(lt):
        return {
            'id': str(lt.id), 'name': lt.name, 'code': lt.code,
            'category': lt.category, 'days_allowed_per_year': float(lt.days_allowed_per_year),
            'allow_half_day': lt.allow_half_day, 'is_paid': lt.is_paid,
            'requires_document': lt.requires_document, 'color': lt.color,
        }


class LeaveBalanceSerializer:
    @staticmethod
    def serialize(b):
        return {
            'id': str(b.id), 'leave_type': LeaveTypeSerializer.serialize(b.leave_type),
            'year': b.year, 'entitled_days': float(b.entitled_days),
            'carried_forward': float(b.carried_forward), 'accrued': float(b.accrued),
            'availed': float(b.availed), 'lapsed': float(b.lapsed),
            'encashed': float(b.encashed), 'available_days': float(b.available_days),
        }


class LeaveApplicationSerializer:
    @staticmethod
    def serialize(app):
        return {
            'id': str(app.id), 'application_number': app.application_number,
            'leave_type': LeaveTypeSerializer.serialize(app.leave_type),
            'from_date': app.from_date.isoformat(), 'to_date': app.to_date.isoformat(),
            'total_days': float(app.total_days), 'reason': app.reason,
            'status': app.status, 'status_display': app.get_status_display(),
            'created_at': app.created_at.isoformat(),
            'number_of_days': float(app.total_days),
        }


@extend_schema(request=None, responses=None)
class LeaveTypesAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        types = LeaveType.objects.filter(is_active=True).order_by('name')
        return Response([LeaveTypeSerializer.serialize(lt) for lt in types])


@extend_schema(request=None, responses=None)
class LeaveBalancesAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        try:
            employee = request.user.employee_profile
        except Exception:
            return Response([])
        year = int(request.query_params.get('year', timezone.now().year))
        balances = LeaveBalance.objects.filter(employee=employee, year=year).select_related('leave_type')
        return Response([LeaveBalanceSerializer.serialize(b) for b in balances])


@extend_schema(request=None, responses=None)
class LeaveApplicationsAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        user = request.user
        if user.is_admin_portal:
            # Admin can see all or filtered
            qs = LeaveApplication.objects.select_related('employee', 'leave_type').order_by('-from_date')
            emp_id = request.query_params.get('employee_id')
            status_filter = request.query_params.get('status')
            if emp_id:
                qs = qs.filter(employee_id=emp_id)
            if status_filter:
                qs = qs.filter(status=status_filter)
        else:
            try:
                employee = user.employee_profile
            except Exception:
                return Response([])
            qs = LeaveApplication.objects.filter(employee=employee).select_related('leave_type').order_by('-from_date')
        return Response([LeaveApplicationSerializer.serialize(a) for a in qs[:100]])

    def post(self, request):
        try:
            employee = request.user.employee_profile
        except Exception:
            return Response({'error': 'Employee profile not found'}, status=400)

        data = request.data
        try:
            lt = LeaveType.objects.get(id=data.get('leave_type_id'))
        except LeaveType.DoesNotExist:
            return Response({'error': 'Invalid leave type'}, status=400)

        from_date = data.get('from_date')
        to_date = data.get('to_date')
        reason = data.get('reason', '').strip()

        if not from_date or not to_date or not reason:
            return Response({'error': 'from_date, to_date, and reason are required'}, status=400)

        from datetime import date
        try:
            fd = date.fromisoformat(str(from_date))
            td = date.fromisoformat(str(to_date))
        except ValueError:
            return Response({'error': 'Invalid date format'}, status=400)

        if fd > td:
            return Response({'error': 'from_date must be before to_date'}, status=400)

        # Calculate business days
        days = (td - fd).days + 1

        overlapping = LeaveApplication.objects.filter(
            employee=employee, status__in=('pending', 'approved'), from_date__lte=td, to_date__gte=fd,
        ).exists()
        if overlapping:
            return Response({'error': 'You already have a pending or approved leave on these dates'}, status=400)

        if requires_balance(lt):
            balance = LeaveBalance.objects.filter(employee=employee, leave_type=lt, year=fd.year).first()
            available = balance.available_days if balance else 0
            if available < days:
                return Response({'error': f'Insufficient {lt.name} balance: {available} day(s) available, {days} requested'}, status=400)

        app = LeaveApplication.objects.create(
            employee=employee,
            leave_type=lt,
            from_date=fd,
            to_date=td,
            total_days=days,
            reason=reason,
            status='pending',
        )
        return Response(LeaveApplicationSerializer.serialize(app), status=201)


@extend_schema(request=None, responses=None)
class LeaveApplicationDetailAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get_object(self, pk, user):
        try:
            app = LeaveApplication.objects.select_related('employee__reporting_manager', 'leave_type').get(id=pk)
        except LeaveApplication.DoesNotExist:
            return None
        if user.is_admin_portal or app.employee.user_id == user.id or is_reporting_manager(user, app.employee):
            return app
        return None

    def patch(self, request, pk):
        """Approve, reject or cancel a leave application.

        The approval stage is taken from the application itself, not from the
        request: stage 1 is the reporting manager, stage 2 is HR.
        """
        user = request.user
        new_status = request.data.get('status')
        remarks = request.data.get('remarks', '')
        if new_status not in ('approved', 'rejected', 'cancelled'):
            return Response({'error': 'Invalid status'}, status=400)

        with transaction.atomic():
            app = self.get_object(pk, user)
            if not app:
                return Response({'error': 'Not found'}, status=404)
            app = LeaveApplication.objects.select_for_update(of=('self',)).select_related(
                'employee__reporting_manager', 'leave_type').get(id=app.id)
            is_applicant = app.employee.user_id == user.id
            is_hr = getattr(user, 'can_manage_employees', False)

            if new_status == 'cancelled':
                if not (is_applicant or is_hr):
                    return Response({'error': 'Permission denied'}, status=403)
                if app.status not in ('pending', 'approved'):
                    return Response({'error': f'Cannot cancel a {app.status} application'}, status=409)
                if is_applicant and not is_hr and app.status == 'approved' and app.from_date <= timezone.localdate():
                    return Response({'error': 'Leave that has started can only be cancelled by HR'}, status=403)
                if app.status == 'approved':
                    adjust_leave_balance(app, -app.total_days)
                app.status = 'cancelled'
                app.cancelled_at = timezone.now()
                app.cancellation_reason = remarks
                app.save()
                return Response(LeaveApplicationSerializer.serialize(app))

            if is_applicant:
                return Response({'error': 'You cannot approve or reject your own leave'}, status=403)
            if app.status != 'pending':
                return Response({'error': f'Application is already {app.status}'}, status=409)

            manager = app.employee.reporting_manager
            has_manager = bool(manager and manager.user_id)
            stage = 2 if (app.manager_status == 'approved' or not has_manager) else 1
            now = timezone.now()

            if stage == 1:
                if not approval_policy.can_approve(user, app.employee, hr_allowed=is_hr):
                    if approval_policy.manager_only():
                        return Response({'error': 'Only the reporting manager can approve this leave'}, status=403)
                    return Response({'error': 'Only the reporting manager or HR can act at the manager stage'}, status=403)
                app.manager_status = new_status
                app.manager_reviewed_by = user
                app.manager_reviewed_at = now
                app.manager_remarks = remarks
                if new_status != 'approved':
                    app.status = 'rejected'
                elif approval_policy.leave_approval_levels() == 1:
                    # Single-level policy: the manager's approval is final.
                    error = _finalise_approval(app)
                    if error:
                        return error
                else:
                    app.current_approval_level = 2
            else:
                if not is_hr:
                    return Response({'error': 'Only HR can give final approval'}, status=403)
                app.hr_status = new_status
                app.hr_reviewed_by = user
                app.hr_reviewed_at = now
                app.hr_remarks = remarks
                if not has_manager and not app.manager_status:
                    app.manager_status = 'approved' if new_status == 'approved' else 'rejected'
                app.status = new_status
                if new_status == 'approved':
                    error = _finalise_approval(app)
                    if error:
                        return error
            app.save()
        return Response(LeaveApplicationSerializer.serialize(app))


def _finalise_approval(app):
    """Mark the leave approved and deduct the balance; returns an error response
    instead when the balance is insufficient."""
    if requires_balance(app.leave_type):
        balance = LeaveBalance.objects.select_for_update().filter(
            employee=app.employee, leave_type=app.leave_type, year=app.from_date.year).first()
        if not balance or balance.available_days < app.total_days:
            return Response({'error': 'Insufficient leave balance to approve this application'}, status=400)
    app.status = 'approved'
    adjust_leave_balance(app, app.total_days)
    return None


def is_reporting_manager(user, employee):
    manager = employee.reporting_manager
    return bool(manager and manager.user_id and manager.user_id == user.id)


def requires_balance(leave_type):
    return leave_type.is_paid and leave_type.category != 'loss_of_pay'


def adjust_leave_balance(app, days):
    """Add (or with a negative value, give back) availed days for an approved leave."""
    if not requires_balance(app.leave_type):
        return
    balance = LeaveBalance.objects.select_for_update().filter(
        employee=app.employee, leave_type=app.leave_type, year=app.from_date.year).first()
    if balance:
        balance.availed = max(balance.availed + days, 0)
        balance.save(update_fields=['availed'])


@extend_schema(request=None, responses=None)
class HolidaysAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        year = int(request.query_params.get('year', timezone.now().year))
        holidays = HolidayCalendar.objects.filter(date__year=year, is_active=True).order_by('date')
        data = [{
            'id': str(h.id), 'name': h.name, 'date': h.date.isoformat(),
            'holiday_type': h.holiday_type, 'description': h.description,
        } for h in holidays]
        return Response(data)


@extend_schema(request=None, responses=None)
class LeavePendingApprovalsAPIView(APIView):
    """Leave applications for an approver.

    ?status=pending (default) is the approval queue; approved / rejected /
    cancelled / all return history for the tabs on the approvals page.
    Managers see their team; HR/admin see everyone, except that pending items
    routed to another person's manager stay out of their queue.
    """
    permission_classes = [permissions.IsAuthenticated]
    STATUSES = ('pending', 'approved', 'rejected', 'cancelled')

    def get(self, request):
        if not getattr(request.user, 'can_approve_leaves', False):
            return Response({'error': 'Permission denied'}, status=403)
        user = request.user
        wanted = request.query_params.get('status', 'pending')
        if wanted != 'all' and wanted not in self.STATUSES:
            return Response({'error': 'status must be pending, approved, rejected, cancelled or all'}, status=400)

        qs = LeaveApplication.objects.select_related('employee', 'employee__department', 'employee__reporting_manager',
                                                     'leave_type').order_by('-created_at')
        if wanted != 'all':
            qs = qs.filter(status=wanted)
        if user.is_admin_portal:
            # Hide only pending items that belong to another approver's queue.
            qs = qs.filter(~Q(status='pending') | approval_policy.hr_queue_filter(user))
        else:
            try:
                manager_emp = user.employee_profile
            except Exception:
                return Response([])
            qs = qs.filter(employee__reporting_manager=manager_emp)
            if approval_policy.leave_approval_levels() == 2:
                # With two levels, items the manager already approved wait for HR.
                qs = qs.filter(~Q(status='pending') | Q(current_approval_level=1))

        is_hr = getattr(user, 'can_manage_employees', False)
        result = []
        for app in qs[:200]:
            d = LeaveApplicationSerializer.serialize(app)
            d['employee_name'] = app.employee.get_full_name()
            d['department'] = app.employee.department.name if app.employee.department else '—'
            d['can_review'] = (app.status == 'pending'
                               and approval_policy.can_approve(user, app.employee, hr_allowed=is_hr))
            result.append(d)
        return Response(result)
