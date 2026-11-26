from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.db.models import Q

from apps.attendance.models import Attendance
from apps.employees.models import Employee
from apps.leave_management.models import LeaveApplication

from ..models import PayslipRecord, PayrollPeriod
from .adjustments import loan_deductions, period_adjustments, refresh_revision_arrears, salary_for
from .formula import UnsafeFormulaError, evaluate_formula
from .policy import employee_working_dates, statutory_setting
from .statutory import calculate_statutory, statutory_wages
from .tax import monthly_tds


CENT = Decimal('0.01')
ZERO = Decimal('0')
PAYABLE_STATUSES = ('active', 'on_leave')
PRESENT_STATUSES = ('present', 'late_mark', 'on_duty', 'work_from_home', 'comp_off')


class PayrollCalculationError(Exception):
    def __init__(self, message, details=None):
        super().__init__(message)
        self.details = details or {}


def payroll_employees(period):
    """Everyone employed for at least one day of the period: active staff plus
    leavers whose last working day falls in or after the period start."""
    return Employee.objects.filter(joining_date__lte=period.to_date).filter(
        Q(status__in=PAYABLE_STATUSES, last_working_day__isnull=True)
        | Q(last_working_day__gte=period.from_date)
    ).select_related('location', 'statutory').order_by('employee_code')


def process_payroll_period(period_id, user):
    """Calculate a draft period from approved source records and create payslips."""
    with transaction.atomic():
        period = PayrollPeriod.objects.select_for_update().get(pk=period_id)
        if period.status != 'processing':
            raise PayrollCalculationError(f'Only processing periods can be calculated; current status is {period.status}.')

        setting = statutory_setting(period.to_date)
        errors = []
        calculated = []

        for employee in payroll_employees(period):
            salary = salary_for(employee, period)
            if salary is None:
                errors.append({'employee_id': str(employee.id), 'employee_code': employee.employee_code, 'error': 'No effective salary record.'})
                continue
            try:
                refresh_revision_arrears(employee, period)
                calculated.append(_calculate_employee(employee, salary, period, setting=setting))
            except (UnsafeFormulaError, ArithmeticError, SyntaxError, ValueError, TypeError) as exc:
                errors.append({'employee_id': str(employee.id), 'employee_code': employee.employee_code, 'error': f'Calculation failed: {exc}'})

        if errors:
            raise PayrollCalculationError('Payroll cannot be calculated; fix the listed employees and process again.', {'employees': errors})

        PayslipRecord.objects.filter(payroll_period=period, status__in=('draft', 'generated')).delete()
        for result in calculated:
            PayslipRecord.objects.create(payroll_period=period, employee=result.pop('employee'), status='generated', **result)

        from django.db.models import Sum
        totals = PayslipRecord.objects.filter(payroll_period=period).aggregate(
            gross=Sum('gross_earnings'), deductions=Sum('total_deductions'), net=Sum('net_salary'))
        period.total_employees = len(calculated)
        period.total_gross = totals['gross'] or ZERO
        period.total_deductions = totals['deductions'] or ZERO
        period.total_net = totals['net'] or ZERO
        period.status = 'processed'
        period.processed_by = user
        from django.utils import timezone
        period.processed_at = timezone.now()
        period.save(update_fields=['total_employees', 'total_gross', 'total_deductions', 'total_net', 'status', 'processed_by', 'processed_at'])
        return period


def _calculate_employee(employee, salary, period, working_dates=None, setting=None):
    setting = setting if setting is not None else statutory_setting(period.to_date)
    daily_hours = None
    if working_dates is None:
        working_dates, daily_hours = employee_working_dates(employee, period.from_date, period.to_date)
    daily_hours = daily_hours or (Decimal(setting.default_daily_hours) if setting else Decimal('8'))

    # Proration: days before joining or after the last working day are simply
    # not payable; they are not absences and not loss of pay.
    first_day = max(period.from_date, employee.joining_date)
    last_day = min(period.to_date, employee.last_working_day) if employee.last_working_day else period.to_date
    employed_dates = [d for d in working_dates if first_day <= d <= last_day]

    attendance = Attendance.objects.filter(
        employee=employee, date__range=(period.from_date, period.to_date), approval_status='approved'
    )
    attendance_by_date = {record.date: record for record in attendance}
    leave = LeaveApplication.objects.filter(
        employee=employee, status='approved', from_date__lte=period.to_date, to_date__gte=period.from_date
    ).select_related('leave_type')
    leave_dates = {}
    for application in leave:
        current = max(application.from_date, period.from_date)
        end = min(application.to_date, period.to_date)
        while current <= end:
            leave_dates[current] = application.leave_type.category
            current += timedelta(days=1)

    present = ZERO
    half_days = ZERO
    paid_leave = ZERO
    lop_leave = ZERO
    absent = ZERO
    overtime_minutes = 0
    for current in employed_dates:
        record = attendance_by_date.get(current)
        if record and record.status == 'half_day':
            half_days += Decimal('0.5')
        elif record and record.status in PRESENT_STATUSES:
            present += Decimal('1')
        elif current in leave_dates:
            if leave_dates[current] == 'loss_of_pay':
                lop_leave += Decimal('1')
            else:
                paid_leave += Decimal('1')
        else:
            absent += Decimal('1')
    for record in attendance_by_date.values():
        if first_day <= record.date <= last_day:
            overtime_minutes += record.overtime_minutes or 0

    payable_days = present + half_days + paid_leave
    # half_days already holds 0.5 per half-day, so the unpaid half is the same amount.
    lop_days = lop_leave + absent + half_days
    working_days = Decimal(len(working_dates))
    not_employed_days = working_days - Decimal(len(employed_dates))
    monthly_factor = payable_days / working_days if working_days else ZERO

    monthly_ctc = Decimal(salary.monthly_ctc)
    basic = _money(Decimal(salary.basic) * monthly_factor)
    hra = _money(Decimal(salary.hra) * monthly_factor)
    special = _money(Decimal(salary.special_allowance) * monthly_factor)
    medical = _money(Decimal(salary.medical_allowance) * monthly_factor)
    conveyance = _money(Decimal(salary.conveyance_allowance) * monthly_factor)
    fixed_earned = _money(basic + hra + special + medical + conveyance)
    structure_earnings, structure_deductions, structure_details = _calculate_structure_components(
        salary, basic, monthly_ctc, fixed_earned
    )
    structure_earnings = _money(structure_earnings)
    full_month_fixed = sum((Decimal(getattr(salary, field)) for field in
                            ('basic', 'hra', 'special_allowance', 'medical_allowance', 'conveyance_allowance')), ZERO)
    # Earnings are already prorated by payable days, so LOP is reported for
    # transparency only and must not be deducted a second time.
    lop_amount = _money(full_month_fixed * (lop_days / working_days)) if working_days else ZERO

    overtime_amount = ZERO
    if setting and setting.overtime_enabled and overtime_minutes and working_days:
        rate_base = full_month_fixed if setting.overtime_on_gross else Decimal(salary.basic)
        hourly = rate_base / (working_days * daily_hours)
        overtime_amount = _money(hourly * Decimal(overtime_minutes) / 60 * Decimal(setting.overtime_multiplier))

    adjustments, adjustment_items = period_adjustments(employee, period)
    arrears = _money(adjustments['arrears'])
    bonus = _money(adjustments['bonus'])
    other_earnings = _money(structure_earnings + adjustments['other_earnings'] + adjustments['reimbursements'])
    gross = _money(fixed_earned + other_earnings + overtime_amount + arrears + bonus)
    taxable_earnings = _money(gross - adjustments['non_taxable'])

    # Statutory wage bases.
    remuneration = fixed_earned + structure_earnings + overtime_amount
    esi_wages = _money(fixed_earned + structure_earnings + overtime_amount + arrears)
    esi_eligibility = _esi_eligibility_wage(employee, period, salary)
    statutory = calculate_statutory(
        employee, basic + Decimal(adjustments['arrears_basic']), esi_wages, on_date=period.to_date,
        month=period.month, remuneration=remuneration + arrears, esi_eligibility_gross=esi_eligibility, setting=setting,
    )
    statutory['professional_tax'] = _professional_tax_on_gross(employee, period, taxable_earnings, statutory, setting)

    loan_amount, advance_amount, loan_entries = loan_deductions(employee, period)

    tds = ZERO
    tds_details = {}
    if setting and setting.tds_enabled:
        profile = getattr(employee, 'statutory', None)
        future_taxable = full_month_fixed + structure_earnings
        tds, tds_details = monthly_tds(
            employee, period, setting=setting, has_pan=bool(profile and profile.pan_number),
            current={'taxable': taxable_earnings, 'basic': basic, 'hra': hra, 'pt': statutory['professional_tax']},
            future_monthly={'taxable': future_taxable, 'basic': Decimal(salary.basic), 'hra': Decimal(salary.hra),
                            'pt': statutory['professional_tax']},
        )
        tds = _money(tds)

    other_deductions = _money(structure_deductions + adjustments['other_deductions'])
    total_deductions = _money(
        other_deductions + statutory['pf_employee'] + statutory['esi_employee'] + statutory['professional_tax']
        + tds + statutory['lwf_employee'] + loan_amount + advance_amount
    )
    net = _money(gross - total_deductions)

    return {
        'employee': employee,
        'total_working_days': len(working_dates),
        'days_present': present + half_days,
        'days_absent': absent,
        'days_on_leave': paid_leave,
        'days_lop': lop_days,
        'overtime_hours': _money(Decimal(overtime_minutes) / Decimal('60')),
        'basic': basic,
        'hra': hra,
        'special_allowance': special,
        'medical_allowance': medical,
        'conveyance_allowance': conveyance,
        'bonus': bonus,
        'overtime_amount': overtime_amount,
        'arrears': arrears,
        'gross_earnings': gross,
        'other_earnings': other_earnings,
        'pf_employee': statutory['pf_employee'],
        'pf_employer': statutory['pf_employer'],
        'esi_employee': statutory['esi_employee'],
        'esi_employer': statutory['esi_employer'],
        'professional_tax': statutory['professional_tax'],
        'tds': tds,
        'lwf_employee': statutory['lwf_employee'],
        'lwf_employer': statutory['lwf_employer'],
        'loan_deduction': loan_amount,
        'advance_deduction': advance_amount,
        'other_deductions': other_deductions,
        'lop_amount': lop_amount,
        'total_deductions': total_deductions,
        'net_salary': net,
        'calculation_details': {
            'source': 'approved_attendance_and_leave',
            'salary_id': str(salary.id),
            'working_days': len(working_dates),
            'employed_from': first_day.isoformat(),
            'employed_to': last_day.isoformat(),
            'not_employed_days': str(not_employed_days),
            'present_days': str(present),
            'half_days': str(half_days),
            'paid_leave_days': str(paid_leave),
            'lop_days': str(lop_days),
            'payable_days': str(payable_days),
            'overtime_minutes': overtime_minutes,
            'monthly_factor': str(monthly_factor),
            'taxable_earnings': str(taxable_earnings),
            'esi_wages': str(esi_wages),
            'statutory_rules': 'Database statutory settings' if setting else 'Not configured; no statutory deductions were applied.',
            'statutory': statutory['details'],
            'tds': tds_details,
            'adjustments': adjustment_items,
            'loans': loan_entries,
            'salary_structure_components': structure_details,
        },
    }


def _esi_eligibility_wage(employee, period, salary):
    """ESI coverage is decided on the wage at the start of the contribution
    period (Apr-Sep / Oct-Mar) and holds for the whole period."""
    start_month = 4 if 4 <= period.month <= 9 else 10
    start_year = period.year if period.month >= start_month else period.year - 1
    contribution_start = period.from_date.replace(year=start_year, month=start_month, day=1)
    probe = max(contribution_start, employee.joining_date)
    probe_period = type('Probe', (), {'from_date': probe, 'to_date': probe})
    opening_salary = salary_for(employee, probe_period) or salary
    return Decimal(opening_salary.gross_salary)


def _professional_tax_on_gross(employee, period, gross, statutory, setting):
    """PT slabs apply to the month's taxable gross, recomputed after adjustments."""
    if not setting or not setting.pt_enabled:
        return ZERO
    profile = getattr(employee, 'statutory', None)
    if not profile or not profile.is_pt_applicable:
        return ZERO
    from .policy import employee_state, professional_tax
    amount, slab = professional_tax(employee_state(employee), employee.gender, gross, period.month, period.to_date)
    statutory['details']['professional_tax'] = {'state': employee_state(employee), 'slab': slab}
    return _money(amount)


def _salary_for_period(employee, period):
    return salary_for(employee, period)


def _calculate_structure_components(salary, basic, monthly_ctc, gross):
    earnings = ZERO
    deductions = ZERO
    details = []
    known_codes = {'BASIC', 'HRA', 'SPEC', 'MED', 'CONV'}
    context = {'basic': basic, 'monthly_ctc': monthly_ctc, 'gross': gross}
    for assignment in salary.salary_structure.components.select_related('component').filter(is_active=True):
        component = assignment.component
        if component.code.upper() in known_codes:
            continue
        if component.calculation_type == 'fixed':
            amount = Decimal(component.fixed_amount)
        elif component.calculation_type == 'percentage':
            amount = basic * Decimal(component.percentage) / Decimal('100')
        elif component.calculation_type == 'percentage_ctc':
            amount = monthly_ctc * Decimal(component.percentage) / Decimal('100')
        elif component.calculation_type == 'formula':
            amount = evaluate_formula(component.formula, context)
        else:
            amount = ZERO
        amount = _money(amount)
        if component.component_type == 'earning':
            earnings += amount
        else:
            deductions += amount
        details.append({'code': component.code, 'type': component.component_type, 'amount': str(amount)})
    return earnings, deductions, details


def _working_dates(start, end, holidays):
    dates = []
    current = start
    while current <= end:
        if current.weekday() < 5 and current not in holidays:
            dates.append(current)
        current += timedelta(days=1)
    return dates


def _money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)
