import json

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import EmployeeSalary, PayrollPeriod
from .period_serializers import PayrollPeriodSerializer
from .permissions import CanManagePayroll
from .services import PayrollCalculationError, process_payroll_period
from .services.adjustments import apply_loan_repayments
from .services.calculator import payroll_employees


class PayrollPeriodListCreateView(generics.ListCreateAPIView):
    permission_classes = [CanManagePayroll]
    queryset = PayrollPeriod.objects.select_related(
        'processed_by', 'approved_by', 'released_by', 'paid_by', 'locked_by'
    ).all()
    serializer_class = PayrollPeriodSerializer

    def perform_create(self, serializer):
        data = serializer.validated_data
        serializer.save(name=data.get('name') or f"Payroll {data['year']}-{data['month']:02d}")


class PayrollPeriodDetailView(generics.RetrieveUpdateAPIView):
    permission_classes = [CanManagePayroll]
    queryset = PayrollPeriod.objects.all()
    serializer_class = PayrollPeriodSerializer


class PayrollPeriodTransitionView(APIView):
    permission_classes = [CanManagePayroll]

    transitions = {
        'process': ('draft', 'processing'),
        'approve': ('processed', 'approved'),
        'release': ('approved', 'released'),
        'mark_paid': ('released', 'paid'),
        'lock': ('paid', 'locked'),
    }

    def _log_transition(self, request, period, action, response_status, details=None):
        try:
            from apps.audit.models import AuditLog
            payload = {
                'period_id': str(period.pk),
                'action': action,
                'status': period.status,
                'details': details or {},
            }
            AuditLog.objects.create(
                user=request.user,
                action=action[:10],
                path=request.path[:500],
                ip_address=request.META.get('REMOTE_ADDR', '')[:45],
                user_agent=request.META.get('HTTP_USER_AGENT', '')[:500],
                request_body=json.dumps(payload)[:1000],
                response_status=response_status,
            )
        except Exception:
            pass

    def post(self, request, pk):
        action = request.data.get('action')
        if action not in self.transitions:
            response = Response({'error': 'Unsupported payroll action.'}, status=status.HTTP_400_BAD_REQUEST)
            self._log_transition(request, PayrollPeriod.objects.filter(pk=pk).first(), action or 'invalid', response.status_code, {'reason': 'unsupported_action'})
            return response

        with transaction.atomic():
            try:
                period = PayrollPeriod.objects.select_for_update().get(pk=pk)
            except PayrollPeriod.DoesNotExist:
                response = Response({'error': 'Payroll period not found.'}, status=status.HTTP_404_NOT_FOUND)
                self._log_transition(request, None, action, response.status_code, {'reason': 'period_not_found'})
                return response

            expected, target = self.transitions[action]
            if period.status != expected:
                response = Response(
                    {'error': f'Cannot {action} a period in {period.status} status.'},
                    status=status.HTTP_409_CONFLICT,
                )
                self._log_transition(request, period, action, response.status_code, {'reason': 'status_guard_failed', 'expected': expected, 'actual': period.status})
                return response

            if action == 'process':
                active_employees = set(payroll_employees(period).values_list('id', flat=True))
                configured_employees = set(
                    EmployeeSalary.objects.filter(
                        employee_id__in=active_employees,
                        is_active=True,
                        effective_from__lte=period.to_date,
                    ).filter(
                        Q(effective_to__isnull=True) | Q(effective_to__gte=period.from_date)
                    ).values_list('employee_id', flat=True)
                )
                missing = active_employees - configured_employees
                if missing:
                    response = Response(
                        {'error': 'Every active employee needs an effective salary record.', 'missing_employee_ids': [str(employee_id) for employee_id in missing]},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                    self._log_transition(request, period, action, response.status_code, {'reason': 'missing_salary', 'missing_employee_ids': [str(employee_id) for employee_id in missing]})
                    return response
                period.status = 'processing'
                period.save(update_fields=['status'])
                try:
                    period = process_payroll_period(period.pk, request.user)
                except PayrollCalculationError as exc:
                    # Return the period to draft so it can be fixed and processed again.
                    period.status = 'draft'
                    period.save(update_fields=['status'])
                    response = Response({'error': str(exc), 'details': exc.details}, status=status.HTTP_400_BAD_REQUEST)
                    self._log_transition(request, period, action, response.status_code, {'reason': 'payroll_calculation_failed', 'details': exc.details})
                    return response

            if action in ('approve', 'release', 'mark_paid', 'lock') and not period.payslips.exists():
                response = Response({'error': 'The period has no payslips.'}, status=status.HTTP_400_BAD_REQUEST)
                self._log_transition(request, period, action, response.status_code, {'reason': 'no_payslips'})
                return response

            now = timezone.now()
            period.status = target
            if action == 'approve':
                period.approved_at, period.approved_by = now, request.user
                period.payslips.filter(status='generated').update(status='approved')
                apply_loan_repayments(period)
            elif action == 'release':
                period.released_at, period.released_by = now, request.user
                period.payslips.filter(status='approved').update(
                    status='released', released_at=now, released_by=request.user, payslip_pdf='')
            elif action == 'mark_paid':
                period.paid_at, period.paid_by = now, request.user
                period.payslips.filter(status__in=('approved', 'released')).update(status='paid')
            elif action == 'lock':
                period.locked_at, period.locked_by = now, request.user
            period.remarks = request.data.get('remarks', period.remarks)
            period.save()

        response = Response(PayrollPeriodSerializer(period).data)
        self._log_transition(request, period, action, response.status_code, {'remarks': request.data.get('remarks', '')})
        return response
