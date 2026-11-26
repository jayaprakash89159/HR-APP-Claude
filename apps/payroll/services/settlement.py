"""Automatic full & final settlement: unpaid salary, leave encashment, gratuity,
notice-period recovery and outstanding loans. HR can still override any amount."""
from calendar import monthrange
from decimal import Decimal, ROUND_HALF_UP

from .adjustments import pending_loan_instalments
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

    # 1. Salary for the final month when no payroll payslip covers it. It goes
    # through the payroll engine, so attendance, LOP and PF/ESI/PT/LWF/TDS are
    # applied exactly as in a monthly run. Loans are excluded here because the
    # full outstanding balance is recovered in step 5.
    covered = PayslipRecord.objects.filter(
        employee=employee, payroll_period__from_date__lte=last_day, payroll_period__to_date__gte=last_day,
    ).exclude(status='draft').exists()
    payable_salary = ZERO
    statutory_deductions = ZERO
    if covered:
        details['final_month'] = 'covered by payroll'
    else:
        final = _final_month_pay(employee, salary, last_day, setting)
        payable_salary = final['gross_earnings']
        statutory_deductions = _money(final['total_deductions'] - final['loan_deduction'] - final['advance_deduction'])
        details['final_month'] = {
            'working_days': final['total_working_days'], 'present_days': str(final['days_present']),
            'paid_leave_days': str(final['days_on_leave']), 'lop_days': str(final['days_lop']),
            'gross': str(payable_salary), 'pf': str(final['pf_employee']), 'esi': str(final['esi_employee']),
            'professional_tax': str(final['professional_tax']), 'lwf': str(final['lwf_employee']),
            'tds': str(final['tds']), 'other_deductions': str(final['other_deductions']),
        }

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

    # 5. Outstanding loans and advances. Instalments already included in a
    # payslip that is not yet approved will be recovered by that payroll run,
    # so they are not recovered a second time here.
    pending = pending_loan_instalments(employee)
    loan_recovery = ZERO
    loans = []
    for loan in LoanRecord.objects.filter(employee=employee, status__in=('approved', 'active'), outstanding_amount__gt=0):
        in_payroll = pending.get(str(loan.id), ZERO)
        amount = max(Decimal(loan.outstanding_amount) - in_payroll, ZERO)
        loan_recovery += amount
        loans.append({'loan_id': str(loan.id), 'outstanding': str(loan.outstanding_amount),
                      'pending_in_payroll': str(in_payroll), 'recovered_here': str(_money(amount))})
    loan_recovery = _money(loan_recovery)
    details['loans'] = loans
    details['tax_note'] = ('Leave encashment and gratuity are shown gross; they are exempt up to the '
                           'Section 10(10AA) / 10(10) limits. Review TDS for amounts above those limits.')

    values = {
        'payable_salary': payable_salary, 'leave_encashment': leave_encashment, 'gratuity': gratuity,
        'statutory_deductions': statutory_deductions, 'notice_recovery': notice_recovery,
        'loan_recovery': loan_recovery, 'other_adjustments': ZERO,
    }
    values['net_payable'] = settlement_net(values)
    return values, details


def settlement_net(values):
    """Net F&F: earnings minus statutory deductions and recoveries, plus manual adjustments."""
    get = lambda key: Decimal(str(values.get(key) or 0))
    return _money(get('payable_salary') + get('leave_encashment') + get('gratuity') + get('other_adjustments')
                  - get('statutory_deductions') - get('notice_recovery') - get('loan_recovery'))


def _final_month_pay(employee, salary, last_day, setting):
    from ..models import PayrollPeriod
    from .calculator import _calculate_employee, pending_approvals

    month_start = last_day.replace(day=1)
    month_end = last_day.replace(day=monthrange(last_day.year, last_day.month)[1])
    period = (PayrollPeriod.objects.filter(from_date__lte=last_day, to_date__gte=last_day).first()
              or PayrollPeriod(name=f'F&F {last_day:%Y-%m}', month=last_day.month, year=last_day.year,
                               from_date=month_start, to_date=month_end))
    employee.last_working_day = last_day  # in memory only: prorate up to the exit date
    if pending_approvals(period, [employee]):
        raise ValueError('Attendance or leave in the final month is still pending approval. '
                         'Approve or reject it before calculating the settlement.')
    return _calculate_employee(employee, salary, period, setting=setting)


def _service(joined, last_day):
    months = (last_day.year - joined.year) * 12 + (last_day.month - joined.month)
    if last_day.day < joined.day:
        months -= 1
    months = max(months, 0)
    return months // 12, months % 12


def _money(value):
    return Decimal(value).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
