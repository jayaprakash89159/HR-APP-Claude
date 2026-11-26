"""Automatic full & final settlement: unpaid salary, leave encashment, gratuity,
notice-period recovery and outstanding loans. HR can still override any amount."""
from calendar import monthrange
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Sum

from .policy import statutory_setting
from .statutory import statutory_wages

ZERO = Decimal('0')
FIXED_FIELDS = ('basic', 'hra', 'special_allowance', 'medical_allowance', 'conveyance_allowance')
FIXED_TERM_TYPES = ('contract',)
NO_MINIMUM_SERVICE_EXITS = ('death', 'disablement', 'disability')


def compute_final_settlement(exit_case):
    from apps.leave_management.models import LeaveBalance
    from ..models import EmployeeSalary, LoanRecord, PayslipRecord

    employee = exit_case.employee
    last_day = exit_case.approved_last_working_day or exit_case.requested_last_working_day or employee.last_working_day
    if last_day is None:
        raise ValueError('Set the last working day on the exit case before calculating the settlement.')
    setting = statutory_setting(last_day)
    if setting is None:
        raise ValueError('Statutory settings are not configured.')
    salary = EmployeeSalary.objects.filter(employee=employee, is_active=True, effective_from__lte=last_day) \
        .order_by('-effective_from').first()
    if salary is None:
        raise ValueError('No salary record found for the employee.')

    monthly_fixed = sum((Decimal(getattr(salary, f)) for f in FIXED_FIELDS), ZERO)
    monthly_basic = Decimal(salary.basic)
    details = {'last_working_day': last_day.isoformat(), 'monthly_basic': str(monthly_basic),
               'monthly_fixed_gross': str(monthly_fixed)}

    # 1. Salary for the final month when no payroll payslip covers it.
    covered = PayslipRecord.objects.filter(
        employee=employee, payroll_period__from_date__lte=last_day, payroll_period__to_date__gte=last_day,
    ).exists()
    days_in_month = monthrange(last_day.year, last_day.month)[1]
    payable_salary = ZERO if covered else _money(monthly_fixed * Decimal(last_day.day) / days_in_month)
    details['final_month'] = 'covered by payroll' if covered else f'{last_day.day}/{days_in_month} days'

    # 2. Leave encashment on encashable leave balances.
    daily_basic = monthly_basic / Decimal(setting.leave_encashment_divisor)
    encash_days = ZERO
    for balance in LeaveBalance.objects.filter(employee=employee, year=last_day.year, leave_type__is_encashable=True):
        encash_days += max(Decimal(balance.available_days), ZERO)
    leave_encashment = _money(daily_basic * encash_days)
    details['encashable_days'] = str(encash_days)

    # 3. Gratuity: 15/26 x last drawn wages x completed years (part-year over 6 months counts).
    years, months = _service(employee.joining_date, last_day)
    counted_years = years + (1 if months >= 6 else 0)
    is_fixed_term = employee.employment_type in FIXED_TERM_TYPES
    minimum = setting.gratuity_min_years_fixed_term if is_fixed_term else setting.gratuity_min_years
    exempt_minimum = (exit_case.exit_type or '').lower() in NO_MINIMUM_SERVICE_EXITS
    eligible = exempt_minimum or (years + Decimal(months) / 12) >= minimum
    wages = statutory_wages(setting, monthly_basic, monthly_fixed)
    gratuity = ZERO
    if eligible:
        gratuity = wages * Decimal(setting.gratuity_days_per_year) / Decimal(setting.gratuity_divisor) * counted_years
        gratuity = _money(min(gratuity, Decimal(setting.gratuity_cap)))
    details['gratuity'] = {'service': f'{years}y {months}m', 'counted_years': counted_years, 'eligible': eligible,
                           'wages': str(_money(wages)), 'fixed_term': is_fixed_term}

    # 4. Notice-period shortfall recovery for resignations.
    notice_recovery = ZERO
    if (exit_case.exit_type or 'resignation').lower() == 'resignation' and exit_case.resignation_date:
        served = (last_day - exit_case.resignation_date).days + 1
        shortfall = max(setting.default_notice_period_days - served, 0)
        notice_recovery = _money(monthly_fixed / 30 * shortfall)
        details['notice'] = {'required_days': setting.default_notice_period_days, 'served_days': served,
                             'shortfall_days': shortfall}

    # 5. Outstanding loans and advances.
    loan_recovery = _money(LoanRecord.objects.filter(
        employee=employee, status__in=('approved', 'active'),
    ).aggregate(total=Sum('outstanding_amount'))['total'] or ZERO)

    values = {
        'payable_salary': payable_salary, 'leave_encashment': leave_encashment, 'gratuity': gratuity,
        'notice_recovery': notice_recovery, 'loan_recovery': loan_recovery, 'other_adjustments': ZERO,
    }
    values['net_payable'] = _money(payable_salary + leave_encashment + gratuity - notice_recovery - loan_recovery)
    return values, details


def _service(joined, last_day):
    months = (last_day.year - joined.year) * 12 + (last_day.month - joined.month)
    if last_day.day < joined.day:
        months -= 1
    months = max(months, 0)
    return months // 12, months % 12


def _money(value):
    return Decimal(value).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
