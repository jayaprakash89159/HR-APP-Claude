"""Arrears from back-dated salary revisions, manual adjustments and loan recoveries."""
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Q, Sum

ZERO = Decimal('0')
FIXED_FIELDS = ('basic', 'hra', 'special_allowance', 'medical_allowance', 'conveyance_allowance')
ARREAR_LOOKBACK_DAYS = 400
EARNING_TYPES = ('arrear', 'bonus', 'incentive', 'reimbursement', 'other_earning')


def salary_for(employee, period):
    from ..models import EmployeeSalary
    return EmployeeSalary.objects.filter(
        employee=employee, is_active=True, effective_from__lte=period.to_date,
    ).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=period.from_date)).order_by('-effective_from').first()


def refresh_revision_arrears(employee, period):
    """Recreate this period's automatic arrears for earlier months that were paid on an old salary.

    For each earlier finalised payslip, the fixed earnings the employee should have
    received under the salary now effective for that month (same payable-day factor)
    are compared with what was paid plus arrears already paid for that month.
    """
    from ..models import PayrollAdjustment, PayslipRecord

    PayrollAdjustment.objects.filter(employee=employee, payroll_period=period, adjustment_type='arrear', is_auto=True).delete()
    earlier = PayslipRecord.objects.filter(
        employee=employee, status__in=('approved', 'released', 'paid'),
        payroll_period__from_date__lt=period.from_date,
        payroll_period__from_date__gte=period.from_date - timedelta(days=ARREAR_LOOKBACK_DAYS),
    ).select_related('payroll_period')
    created = []
    for payslip in earlier:
        salary = salary_for(employee, payslip.payroll_period)
        if salary is None:
            continue
        factor = _factor(payslip)
        expected = {field: Decimal(getattr(salary, field)) * factor for field in FIXED_FIELDS}
        paid = sum((Decimal(getattr(payslip, field)) for field in FIXED_FIELDS), ZERO)
        already = PayrollAdjustment.objects.filter(
            employee=employee, adjustment_type='arrear', reference_period=payslip.payroll_period, status='approved',
        ).exclude(payroll_period=period).aggregate(total=Sum('amount'))['total'] or ZERO
        difference = _money(sum(expected.values(), ZERO) - paid - already)
        if difference < 1:
            continue
        basic_share = _money(max(expected['basic'] - Decimal(payslip.basic), ZERO))
        created.append(PayrollAdjustment.objects.create(
            employee=employee, payroll_period=period, adjustment_type='arrear', amount=difference,
            reference_period=payslip.payroll_period, is_auto=True, status='approved',
            description=f'Salary revision arrears for {payslip.payroll_period.name}',
            meta={'basic_portion': str(basic_share), 'salary_id': str(salary.id)},
        ))
    return created


def period_adjustments(employee, period):
    """Approved adjustments for the period, grouped for the payslip."""
    from ..models import PayrollAdjustment
    totals = {'arrears': ZERO, 'arrears_basic': ZERO, 'bonus': ZERO, 'other_earnings': ZERO,
              'reimbursements': ZERO, 'other_deductions': ZERO, 'non_taxable': ZERO}
    items = []
    for adjustment in PayrollAdjustment.objects.filter(employee=employee, payroll_period=period, status='approved'):
        amount = Decimal(adjustment.amount)
        kind = adjustment.adjustment_type
        if kind == 'arrear':
            totals['arrears'] += amount
            totals['arrears_basic'] += Decimal(str((adjustment.meta or {}).get('basic_portion', 0)))
        elif kind == 'bonus':
            totals['bonus'] += amount
        elif kind == 'reimbursement':
            totals['reimbursements'] += amount
        elif kind == 'other_deduction':
            totals['other_deductions'] += amount
        else:
            totals['other_earnings'] += amount
        if kind in EARNING_TYPES and (kind == 'reimbursement' or not adjustment.is_taxable):
            totals['non_taxable'] += amount
        items.append({'type': kind, 'amount': str(amount), 'description': adjustment.description})
    return totals, items


def loan_deductions(employee, period):
    """Instalments due this month: never more than what is outstanding."""
    from ..models import LoanRecord
    loans = LoanRecord.objects.filter(
        employee=employee, status__in=('approved', 'active'), outstanding_amount__gt=0,
        start_deduction_month__lte=period.to_date,
    ).order_by('start_deduction_month')
    loan_total, advance_total, entries = ZERO, ZERO, []
    for loan in loans:
        amount = min(Decimal(loan.monthly_installment), Decimal(loan.outstanding_amount))
        if amount <= 0:
            continue
        if loan.loan_type == 'advance':
            advance_total += amount
        else:
            loan_total += amount
        entries.append({'loan_id': str(loan.id), 'type': loan.loan_type, 'amount': str(amount)})
    return _money(loan_total), _money(advance_total), entries


def apply_loan_repayments(period):
    """Record recoveries once a period is approved (idempotent per loan and payslip)."""
    from ..models import LoanRecord, LoanRepayment
    for payslip in period.payslips.all():
        for entry in (payslip.calculation_details or {}).get('loans', []):
            loan = LoanRecord.objects.select_for_update().filter(id=entry['loan_id']).first()
            if loan is None:
                continue
            _, created = LoanRepayment.objects.get_or_create(
                loan=loan, payslip=payslip, defaults={'amount': Decimal(entry['amount'])})
            if not created:
                continue
            loan.outstanding_amount = max(Decimal(loan.outstanding_amount) - Decimal(entry['amount']), ZERO)
            loan.status = 'closed' if loan.outstanding_amount == 0 else 'active'
            loan.save(update_fields=['outstanding_amount', 'status'])


def _factor(payslip):
    stored = (payslip.calculation_details or {}).get('monthly_factor')
    if stored is not None:
        return Decimal(str(stored))
    if payslip.total_working_days:
        return (Decimal(payslip.days_present) + Decimal(payslip.days_on_leave)) / Decimal(payslip.total_working_days)
    return ZERO


def _money(value):
    return Decimal(value).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
