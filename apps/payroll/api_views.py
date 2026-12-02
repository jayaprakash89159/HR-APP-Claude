"""WorkSphere HR - Payroll API Views"""
from decimal import Decimal

from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import PayslipRecord, PayrollPeriod
from .services.bank_export import generate_bank_export_csv


MONEY_FIELDS = (
    'basic', 'hra', 'special_allowance', 'medical_allowance', 'conveyance_allowance', 'other_earnings',
    'overtime_amount', 'arrears', 'bonus', 'pf_employee', 'esi_employee', 'professional_tax', 'tds',
    'lwf_employee', 'loan_deduction', 'advance_deduction', 'other_deductions', 'lop_amount',
)


def money(value):
    """Money goes over the API as an exact decimal string ("12345.60"), never a float."""
    return f'{Decimal(value or 0):.2f}'


def serialize_payslip(ps, detail=False):
    period = ps.payroll_period
    base = {
        'id': str(ps.id),
        'payslip_number': ps.payslip_number,
        'period': {'year': period.year, 'month': period.month, 'month_name': period.get_month_display() if hasattr(period, 'get_month_display') else str(period.month)},
        'gross_earnings': money(ps.gross_earnings),
        'total_deductions': money(ps.total_deductions),
        'net_salary': money(ps.net_salary),
        'days_present': str(ps.days_present),
        'days_absent': str(ps.days_absent),
        'status': ps.status,
        'payment_date': ps.payment_date.isoformat() if ps.payment_date else None,
        'has_pdf': bool(ps.payslip_pdf),
    }
    if detail:
        base.update({field: money(getattr(ps, field)) for field in MONEY_FIELDS})
        base.update({
            'days_on_leave': str(ps.days_on_leave),
            'days_lop': str(ps.days_lop),
            'total_working_days': ps.total_working_days,
            'calculation_details': ps.calculation_details,
        })
    return base


@extend_schema(request=None, responses=None)
class MyPayslipsAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        try:
            emp = request.user.employee_profile
        except Exception:
            return Response([])
        year = request.query_params.get('year')
        qs = PayslipRecord.objects.filter(
            employee=emp, status__in=('released', 'paid')
        ).select_related('payroll_period').order_by('-payroll_period__year', '-payroll_period__month')
        if year:
            qs = qs.filter(payroll_period__year=int(year))
        return Response([serialize_payslip(ps) for ps in qs[:24]])


@extend_schema(request=None, responses=None)
class PayslipDetailAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk):
        try:
            ps = PayslipRecord.objects.select_related('payroll_period', 'employee').get(id=pk)
        except PayslipRecord.DoesNotExist:
            return Response({'error': 'Not found'}, status=404)
        if not request.user.is_admin_portal:
            try:
                if ps.employee != request.user.employee_profile:
                    return Response({'error': 'Permission denied'}, status=403)
            except Exception:
                return Response({'error': 'Permission denied'}, status=403)
            if ps.status not in ('released', 'paid'):
                return Response({'error': 'This payslip has not been released.'}, status=403)
        return Response(serialize_payslip(ps, detail=True))


@extend_schema(request=None, responses=None)
class PayslipPDFAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk):
        try:
            payslip = PayslipRecord.objects.select_related(
                'payroll_period', 'employee', 'employee__department', 'employee__designation'
            ).get(pk=pk)
        except PayslipRecord.DoesNotExist:
            return Response({'error': 'Not found'}, status=404)

        is_payroll_user = getattr(request.user, 'can_manage_payroll', False)
        is_owner = False
        if not is_payroll_user:
            try:
                is_owner = payslip.employee == request.user.employee_profile
            except Exception:
                is_owner = False
            if not is_owner or payslip.status not in ('released', 'paid'):
                return Response({'error': 'This payslip is not available.'}, status=403)
        if payslip.status == 'draft':
            return Response({'error': 'Draft payslips cannot be downloaded.'}, status=409)

        content = None
        if payslip.status in ('released', 'paid') and payslip.payslip_pdf:
            # Released payslips are final: serve the stored PDF instead of rebuilding it.
            try:
                with payslip.payslip_pdf.open('rb') as stored:
                    content = stored.read()
            except (FileNotFoundError, OSError, ValueError):
                content = None
        if content is None:
            from .pdf_service import generate_payslip_pdf
            content = generate_payslip_pdf(payslip)
        response = HttpResponse(content, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{payslip.payslip_number}.pdf"'
        return response


@extend_schema(request=None, responses=None)
class PayrollSummaryAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        if not getattr(request.user, 'can_manage_payroll', False):
            return Response({'error': 'Permission denied'}, status=403)
        today = timezone.now()
        from django.db.models import Sum, Count
        periods = PayrollPeriod.objects.order_by('-year', '-month')[:12]
        return Response([{
            'year': p.year,
            'month': p.month,
            'total_payslips': p.payslips.count(),
            'total_net': money(p.payslips.aggregate(s=Sum('net_salary'))['s'] or 0),
            'status': p.status,
        } for p in periods])


@extend_schema(request=None, responses=None)
class PayrollReleaseAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    @transaction.atomic
    def post(self, request, pk):
        if not getattr(request.user, 'can_manage_payroll', False):
            return Response({'error': 'Permission denied'}, status=403)
        period = PayrollPeriod.objects.select_for_update().filter(pk=pk).first()
        if period is None:
            return Response({'error': 'Payroll period not found.'}, status=404)
        # Same rule as the period workflow: payslips go out only after approval.
        if period.status != 'approved':
            return Response({'error': f'Cannot release a period in {period.status} status. Approve it first.'}, status=409)
        if not period.payslips.exists():
            return Response({'error': 'The period has no payslips.'}, status=400)
        if period.payslips.exclude(status='approved').exists():
            return Response({'error': 'Every payslip must be approved before release.'}, status=409)

        period.status = 'released'
        period.released_at = timezone.now()
        period.released_by = request.user
        period.remarks = request.data.get('remarks', period.remarks)
        period.save(update_fields=['status', 'released_at', 'released_by', 'remarks'])

        period.payslips.filter(status='approved').update(
            status='released',
            released_at=period.released_at,
            released_by=request.user,
            payment_date=request.data.get('payment_date') or timezone.localdate(),
            payment_mode=request.data.get('payment_mode', 'bank_transfer'),
            bank_reference=request.data.get('bank_reference', ''),
            payslip_pdf='',  # rebuild the final PDF on first download after release
        )
        return Response({
            'status': period.status,
            'released_at': period.released_at.isoformat(),
            'released_by': str(request.user.id),
            'released_payslips': period.payslips.filter(status='released').count(),
        })


@extend_schema(request=None, responses=None)
class PayrollBankExportAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk):
        if not getattr(request.user, 'can_manage_payroll', False):
            return Response({'error': 'Permission denied'}, status=403)
        try:
            period = PayrollPeriod.objects.get(pk=pk)
        except PayrollPeriod.DoesNotExist:
            return Response({'error': 'Payroll period not found.'}, status=404)
        payslips = period.payslips.filter(status__in=('released', 'paid')).select_related('employee')
        missing_bank = payslips.exclude(
            employee__bank_accounts__is_primary=True, employee__bank_accounts__is_verified=True,
        ).values_list('employee__employee_code', flat=True)
        payload = {
            'employees_without_verified_bank': list(missing_bank),
            'period': {'id': str(period.id), 'name': period.name, 'month': period.month, 'year': period.year},
            'rows': list(payslips.values('id', 'payslip_number', 'net_salary', 'status', 'employee__employee_code', 'employee__first_name', 'employee__last_name')),
            'csv': generate_bank_export_csv(period, payslips, payment_mode='bank_transfer'),
        }
        return Response(payload)
