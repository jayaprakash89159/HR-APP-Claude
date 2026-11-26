"""Statutory configuration, tax declarations, adjustments, loans, return files and F&F APIs."""
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import generics, permissions, serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.employees.models import Employee, EmployeeExit, EmployeeFinalSettlement

from .models import (
    IncomeTaxRegime, LabourWelfareFundRule, LoanRecord, PayrollAdjustment, PayrollPeriod,
    ProfessionalTaxSlab, StatutorySetting, TaxDeclaration, TaxDeclarationItem,
)
from .permissions import CanManagePayroll
from .services.compliance_exports import generate_24q, generate_esi_return, generate_form16_pdf, generate_pf_ecr
from .services.policy import financial_year_for
from .services.settlement import compute_final_settlement
from .services.tax import regime_config, tax_on_income, taxable_income

EDITABLE_PERIOD_STATUSES = ('draft', 'processing', 'processed')


# ── Serializers ──────────────────────────────────────────────

class StatutorySettingSerializer(serializers.ModelSerializer):
    class Meta:
        model = StatutorySetting
        exclude = ('updated_at',)


class ProfessionalTaxSlabSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProfessionalTaxSlab
        fields = '__all__'


class LabourWelfareFundRuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = LabourWelfareFundRule
        fields = '__all__'


class IncomeTaxRegimeSerializer(serializers.ModelSerializer):
    class Meta:
        model = IncomeTaxRegime
        fields = '__all__'


class PayrollAdjustmentSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source='employee.get_full_name', read_only=True)

    class Meta:
        model = PayrollAdjustment
        fields = ('id', 'employee', 'employee_name', 'payroll_period', 'adjustment_type', 'amount', 'is_taxable',
                  'description', 'reference_period', 'is_auto', 'status', 'created_at')
        read_only_fields = ('is_auto', 'created_at')

    def validate(self, attrs):
        period = attrs.get('payroll_period') or getattr(self.instance, 'payroll_period', None)
        if period and period.status not in EDITABLE_PERIOD_STATUSES:
            raise serializers.ValidationError('Adjustments can only change while the period is draft or processed.')
        if attrs.get('amount') is not None and attrs['amount'] <= 0:
            raise serializers.ValidationError({'amount': 'Amount must be positive.'})
        if attrs.get('adjustment_type') == 'reimbursement':
            attrs['is_taxable'] = False
        return attrs


class LoanRecordSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source='employee.get_full_name', read_only=True)

    class Meta:
        model = LoanRecord
        fields = ('id', 'employee', 'employee_name', 'loan_type', 'loan_amount', 'outstanding_amount',
                  'monthly_installment', 'disbursed_date', 'start_deduction_month', 'interest_rate', 'reason',
                  'status', 'approved_by', 'created_at')
        read_only_fields = ('approved_by', 'created_at')

    def validate(self, attrs):
        if attrs.get('monthly_installment') is not None and attrs['monthly_installment'] <= 0:
            raise serializers.ValidationError({'monthly_installment': 'Instalment must be positive.'})
        if self.instance is None and 'outstanding_amount' not in attrs and 'loan_amount' in attrs:
            attrs['outstanding_amount'] = attrs['loan_amount']
        return attrs


class TaxDeclarationItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaxDeclarationItem
        fields = ('id', 'section', 'description', 'declared_amount', 'approved_amount', 'status', 'remarks', 'proof')
        read_only_fields = ('approved_amount', 'status', 'remarks', 'proof')


class TaxDeclarationSerializer(serializers.ModelSerializer):
    items = TaxDeclarationItemSerializer(many=True, read_only=True)
    employee_name = serializers.CharField(source='employee.get_full_name', read_only=True)

    class Meta:
        model = TaxDeclaration
        fields = ('id', 'employee', 'employee_name', 'financial_year', 'regime', 'is_metro',
                  'previous_employer_income', 'previous_employer_tds', 'status', 'items', 'reviewed_at')
        read_only_fields = ('employee', 'status', 'reviewed_at')


# ── Configuration ────────────────────────────────────────────

class StatutorySettingListCreateView(generics.ListCreateAPIView):
    """Rates are effective-dated: add a new row for a new effective date instead of editing history."""
    permission_classes = [CanManagePayroll]
    queryset = StatutorySetting.objects.all()
    serializer_class = StatutorySettingSerializer


class StatutorySettingDetailView(generics.RetrieveUpdateAPIView):
    permission_classes = [CanManagePayroll]
    queryset = StatutorySetting.objects.all()
    serializer_class = StatutorySettingSerializer


class ProfessionalTaxSlabListCreateView(generics.ListCreateAPIView):
    permission_classes = [CanManagePayroll]
    queryset = ProfessionalTaxSlab.objects.all()
    serializer_class = ProfessionalTaxSlabSerializer
    filterset_fields = ('state', 'is_active')


class ProfessionalTaxSlabDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [CanManagePayroll]
    queryset = ProfessionalTaxSlab.objects.all()
    serializer_class = ProfessionalTaxSlabSerializer


class LabourWelfareFundRuleListCreateView(generics.ListCreateAPIView):
    permission_classes = [CanManagePayroll]
    queryset = LabourWelfareFundRule.objects.all()
    serializer_class = LabourWelfareFundRuleSerializer


class IncomeTaxRegimeListCreateView(generics.ListCreateAPIView):
    permission_classes = [CanManagePayroll]
    queryset = IncomeTaxRegime.objects.all()
    serializer_class = IncomeTaxRegimeSerializer


class IncomeTaxRegimeDetailView(generics.RetrieveUpdateAPIView):
    permission_classes = [CanManagePayroll]
    queryset = IncomeTaxRegime.objects.all()
    serializer_class = IncomeTaxRegimeSerializer


# ── Adjustments and loans ────────────────────────────────────

class PayrollAdjustmentListCreateView(generics.ListCreateAPIView):
    permission_classes = [CanManagePayroll]
    serializer_class = PayrollAdjustmentSerializer

    def get_queryset(self):
        qs = PayrollAdjustment.objects.select_related('employee', 'payroll_period')
        period = self.request.query_params.get('period')
        return qs.filter(payroll_period_id=period) if period else qs

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user, is_auto=False)


class PayrollAdjustmentDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [CanManagePayroll]
    queryset = PayrollAdjustment.objects.all()
    serializer_class = PayrollAdjustmentSerializer

    def perform_destroy(self, instance):
        if instance.payroll_period.status not in EDITABLE_PERIOD_STATUSES:
            raise serializers.ValidationError('The period is already approved.')
        instance.delete()


class LoanRecordListCreateView(generics.ListCreateAPIView):
    permission_classes = [CanManagePayroll]
    serializer_class = LoanRecordSerializer

    def get_queryset(self):
        qs = LoanRecord.objects.select_related('employee').order_by('-created_at')
        employee = self.request.query_params.get('employee')
        return qs.filter(employee_id=employee) if employee else qs

    def perform_create(self, serializer):
        loan = serializer.save()
        if loan.status in ('approved', 'active'):
            loan.approved_by = self.request.user
            loan.save(update_fields=['approved_by'])


class LoanRecordDetailView(generics.RetrieveUpdateAPIView):
    permission_classes = [CanManagePayroll]
    queryset = LoanRecord.objects.all()
    serializer_class = LoanRecordSerializer

    def perform_update(self, serializer):
        loan = serializer.save()
        if loan.status in ('approved', 'active') and loan.approved_by_id is None:
            loan.approved_by = self.request.user
            loan.save(update_fields=['approved_by'])


# ── Tax declarations ─────────────────────────────────────────

def _employee_for(user):
    try:
        return user.employee_profile
    except Exception:
        return None


class MyTaxDeclarationView(APIView):
    """Employee picks a regime and declares investments for a financial year."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        employee = _employee_for(request.user)
        if employee is None:
            return Response({'error': 'Employee profile not found'}, status=404)
        fy = request.query_params.get('financial_year') or financial_year_for(timezone.localdate())
        declaration, _ = TaxDeclaration.objects.get_or_create(employee=employee, financial_year=fy)
        return Response(TaxDeclarationSerializer(declaration).data)

    @transaction.atomic
    def post(self, request):
        employee = _employee_for(request.user)
        if employee is None:
            return Response({'error': 'Employee profile not found'}, status=404)
        fy = request.data.get('financial_year') or financial_year_for(timezone.localdate())
        declaration, _ = TaxDeclaration.objects.select_for_update().get_or_create(employee=employee, financial_year=fy)
        if declaration.status in ('approved', 'locked'):
            return Response({'error': 'This declaration has been approved and can no longer be changed.'}, status=409)
        serializer = TaxDeclarationSerializer(declaration, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        if 'items' in request.data:
            items = request.data['items'] or []
            valid_sections = dict(TaxDeclarationItem.SECTION_CHOICES)
            # Replace declared items; items that already carry a proof are kept.
            declaration.items.filter(status='declared').delete()
            for item in items:
                if item.get('section') not in valid_sections:
                    return Response({'error': f"Unknown section {item.get('section')}"}, status=400)
                try:
                    amount = Decimal(str(item.get('declared_amount', 0)))
                except InvalidOperation:
                    return Response({'error': 'declared_amount must be a number'}, status=400)
                if amount < 0:
                    return Response({'error': 'declared_amount cannot be negative'}, status=400)
                TaxDeclarationItem.objects.create(declaration=declaration, section=item['section'],
                                                  description=str(item.get('description', ''))[:200],
                                                  declared_amount=amount)
        if request.data.get('submit'):
            declaration.status = 'submitted'
            declaration.save(update_fields=['status', 'updated_at'])
        return Response(TaxDeclarationSerializer(declaration).data)


class MyTaxProofUploadView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        from apps.api.media_views import validate_upload
        employee = _employee_for(request.user)
        item = TaxDeclarationItem.objects.select_related('declaration').filter(
            id=pk, declaration__employee=employee).first()
        if item is None:
            return Response({'error': 'Not found'}, status=404)
        if item.declaration.status == 'locked':
            return Response({'error': 'Declaration is locked'}, status=409)
        upload = request.FILES.get('proof')
        error = validate_upload(upload)
        if error:
            return Response({'error': error}, status=400)
        item.proof = upload
        item.status = 'proof_submitted'
        item.save(update_fields=['proof', 'status'])
        return Response(TaxDeclarationItemSerializer(item).data)


class TaxRegimeComparisonView(APIView):
    """Annual tax under both regimes from the current salary and declaration, to help choose."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from .services.adjustments import FIXED_FIELDS
        from .models import EmployeeSalary
        employee = _employee_for(request.user)
        if employee is None:
            return Response({'error': 'Employee profile not found'}, status=404)
        fy = request.query_params.get('financial_year') or financial_year_for(timezone.localdate())
        salary = EmployeeSalary.objects.filter(employee=employee, is_active=True).order_by('-effective_from').first()
        if salary is None:
            return Response({'error': 'No salary record found'}, status=404)
        declaration = TaxDeclaration.objects.filter(employee=employee, financial_year=fy).first()
        annual_gross = sum((Decimal(getattr(salary, f)) for f in FIXED_FIELDS), Decimal('0')) * 12
        result = {'financial_year': fy, 'annual_gross': str(annual_gross)}
        for regime in ('new', 'old'):
            config = regime_config(fy, regime)
            if config is None:
                continue
            income = taxable_income(config, declaration, gross=annual_gross, basic=Decimal(salary.basic) * 12,
                                    hra=Decimal(salary.hra) * 12, professional_tax=Decimal('2500'))
            tax = tax_on_income(config, income['taxable_income'])
            result[regime] = {'taxable_income': str(income['taxable_income']), 'tax': str(tax['total'])}
        return Response(result)


class TaxDeclarationReviewListView(generics.ListAPIView):
    permission_classes = [CanManagePayroll]
    serializer_class = TaxDeclarationSerializer

    def get_queryset(self):
        qs = TaxDeclaration.objects.select_related('employee').prefetch_related('items')
        fy = self.request.query_params.get('financial_year')
        status_value = self.request.query_params.get('status')
        if fy:
            qs = qs.filter(financial_year=fy)
        if status_value:
            qs = qs.filter(status=status_value)
        return qs.order_by('employee__employee_code')


class TaxDeclarationReviewView(APIView):
    """Payroll verifies proofs: set approved amounts per item and approve or lock the declaration."""
    permission_classes = [CanManagePayroll]

    @transaction.atomic
    def post(self, request, pk):
        declaration = TaxDeclaration.objects.select_for_update(of=('self',)).filter(id=pk).select_related('employee').first()
        if declaration is None:
            return Response({'error': 'Not found'}, status=404)
        if declaration.employee.user_id == request.user.id:
            return Response({'error': 'You cannot review your own declaration'}, status=403)
        for entry in request.data.get('items', []):
            item = declaration.items.filter(id=entry.get('id')).first()
            if item is None:
                continue
            if 'approved_amount' in entry:
                try:
                    item.approved_amount = Decimal(str(entry['approved_amount']))
                except InvalidOperation:
                    return Response({'error': 'approved_amount must be a number'}, status=400)
            if entry.get('status') in ('verified', 'rejected'):
                item.status = entry['status']
            item.remarks = entry.get('remarks', item.remarks)
            item.save()
        new_status = request.data.get('status')
        if new_status in ('approved', 'locked', 'submitted'):
            declaration.status = new_status
            declaration.reviewed_by = request.user
            declaration.reviewed_at = timezone.now()
            declaration.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'updated_at'])
        return Response(TaxDeclarationSerializer(declaration).data)


# ── Statutory return files ───────────────────────────────────

def _download(content, filename, content_type):
    response = HttpResponse(content, content_type=content_type)
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


def _period_or_404(pk):
    return PayrollPeriod.objects.filter(pk=pk).first()


class PfEcrExportView(APIView):
    permission_classes = [CanManagePayroll]

    def get(self, request, pk):
        period = _period_or_404(pk)
        if period is None:
            return Response({'error': 'Payroll period not found'}, status=404)
        content, skipped = generate_pf_ecr(period)
        response = _download(content, f'ECR_{period.year}_{period.month:02d}.txt', 'text/plain; charset=utf-8')
        response['X-Skipped-Without-UAN'] = ','.join(skipped)
        return response


class EsiReturnExportView(APIView):
    permission_classes = [CanManagePayroll]

    def get(self, request, pk):
        period = _period_or_404(pk)
        if period is None:
            return Response({'error': 'Payroll period not found'}, status=404)
        content, skipped = generate_esi_return(period)
        response = _download(content, f'ESI_{period.year}_{period.month:02d}.xlsx',
                             'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['X-Skipped-Without-IP-Number'] = ','.join(skipped)
        return response


class Form24QExportView(APIView):
    permission_classes = [CanManagePayroll]

    def get(self, request):
        fy = request.query_params.get('financial_year') or financial_year_for(timezone.localdate())
        try:
            quarter = int(request.query_params.get('quarter', 1))
            annexure = int(request.query_params.get('annexure', 1))
        except ValueError:
            return Response({'error': 'quarter and annexure must be numbers'}, status=400)
        if quarter not in (1, 2, 3, 4) or annexure not in (1, 2):
            return Response({'error': 'quarter must be 1-4 and annexure 1 or 2'}, status=400)
        if annexure == 2 and quarter != 4:
            return Response({'error': 'Annexure II is filed with the Q4 return only'}, status=400)
        content = generate_24q(fy, quarter, annexure)
        return _download(content, f'24Q_{fy}_Q{quarter}_Annexure{annexure}.csv', 'text/csv')


class Form16View(APIView):
    """Payroll can download any employee's Form 16 Part B; employees only their own."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, employee_id=None):
        from django.conf import settings
        if employee_id is None:
            employee = _employee_for(request.user)
        elif request.user.can_manage_payroll:
            employee = Employee.objects.filter(id=employee_id).first()
        else:
            return Response({'error': 'Permission denied'}, status=403)
        if employee is None:
            return Response({'error': 'Employee not found'}, status=404)
        fy = request.query_params.get('financial_year') or financial_year_for(timezone.localdate())
        pdf = generate_form16_pdf(employee, fy, settings.WORKSPHERE.get('COMPANY_NAME', 'WorkSphere HR'))
        return _download(pdf, f'Form16_PartB_{employee.employee_code}_{fy}.pdf', 'application/pdf')


# ── Full & final settlement ──────────────────────────────────

class FinalSettlementCalculateView(APIView):
    """Calculate (or recalculate) F&F for an exit case and save it for approval."""
    permission_classes = [permissions.IsAuthenticated]

    @transaction.atomic
    def post(self, request, pk):
        if not (request.user.can_manage_payroll or request.user.can_manage_employees):
            return Response({'error': 'HR or payroll access required'}, status=403)
        exit_case = EmployeeExit.objects.select_related('employee').filter(id=pk).first()
        if exit_case is None:
            return Response({'error': 'Exit case not found'}, status=404)
        if exit_case.employee.user_id == request.user.id:
            return Response({'error': 'You cannot process your own settlement'}, status=403)
        existing = EmployeeFinalSettlement.objects.filter(exit_case=exit_case).first()
        if existing and existing.status in ('approved', 'paid'):
            return Response({'error': f'Settlement is already {existing.status}'}, status=409)
        try:
            values, details = compute_final_settlement(exit_case)
        except ValueError as exc:
            return Response({'error': str(exc)}, status=400)
        settlement, _ = EmployeeFinalSettlement.objects.update_or_create(
            exit_case=exit_case, defaults={**values, 'status': 'pending_approval'})
        return Response({'id': str(settlement.id), 'status': settlement.status,
                         **{key: str(value) for key, value in values.items()}, 'details': details},
                        status=status.HTTP_200_OK)
