from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.db.models import Q

from apps.attendance.models import Attendance
from apps.employees.models import Employee
from apps.leave_management.models import LeaveApplication

from ..models import PayslipRecord, PayrollPeriod
from .adjustments import (
    FIXED_FIELDS, fixed_monthly, loan_deductions, period_adjustments, refresh_revision_arrears, salary_for,
    salary_timeline,
)
from .formula import UnsafeFormulaError, evaluate_formula
from .policy import employee_working_dates, statutory_setting
from .statutory import calculate_statutory, statutory_wages
from .tax import monthly_tds


CENT = Decimal('0.01')
ZERO = Decimal('0')
HALF = Decimal('0.5')
ONE = Decimal('1')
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
        employees = list(payroll_employees(period))

        pending = pending_approvals(period, employees)
        if pending:
            attendance_count = sum(item['pending_attendance'] for item in pending)
            leave_count = sum(item['pending_leave'] for item in pending)
            raise PayrollCalculationError(
                f'{attendance_count} attendance record(s) and {leave_count} leave application(s) in this period are '
                'still pending approval. Payroll pays only approved attendance and leave, so pending days would be '
                'treated as loss of pay. Approve or reject them, then process again.',
                {'pending_approvals': pending})

        for employee in employees:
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
    leave_parts = {}
    for application in leave:
        current = max(application.from_date, period.from_date)
        end = min(application.to_date, period.to_date)
        while current <= end:
            leave_parts.setdefault(current, []).append(
                (application.leave_type.category, _leave_fraction(application, current)))
            current += timedelta(days=1)

    present = ZERO
    half_days = ZERO
    paid_leave = ZERO
    lop_leave = ZERO
    absent = ZERO
    overtime_minutes = 0
    day_payable = {}
    day_unpaid = {}
    for current in employed_dates:
        record = attendance_by_date.get(current)
        worked = ZERO
        if record and record.status == 'half_day':
            worked = HALF
            half_days += HALF
        elif record and record.status in PRESENT_STATUSES:
            worked = ONE
            present += ONE
        # Whatever part of the day was not worked is covered by leave (a
        # half-day leave covers 0.5); anything still uncovered is absence.
        remaining = ONE - worked
        paid_part = lop_part = ZERO
        for category, fraction in leave_parts.get(current, ()):
            take = min(fraction, remaining - paid_part - lop_part)
            if take <= 0:
                break
            if category == 'loss_of_pay':
                lop_part += take
            else:
                paid_part += take
        absent_part = remaining - paid_part - lop_part
        paid_leave += paid_part
        lop_leave += lop_part
        absent += absent_part
        day_payable[current] = worked + paid_part
        day_unpaid[current] = lop_part + absent_part
    for record in attendance_by_date.values():
        if first_day <= record.date <= last_day:
            overtime_minutes += record.overtime_minutes or 0

    payable_days = present + half_days + paid_leave
    lop_days = lop_leave + absent
    working_days = Decimal(len(working_dates))
    not_employed_days = working_days - Decimal(len(employed_dates))
    monthly_factor = payable_days / working_days if working_days else ZERO

    # Each day is paid at the salary in force that day, so a mid-month
    # revision only changes pay from its effective date.
    timeline = salary_timeline(employee, period.from_date, period.to_date, fallback=salary)
    primary = timeline(last_day) or salary
    earned = {field: ZERO for field in FIXED_FIELDS}
    lop_amount = ZERO
    segments = {}
    for day in employed_dates:
        day_salary = timeline(day) or salary
        if working_days:
            share = day_payable[day] / working_days
            for field in FIXED_FIELDS:
                earned[field] += Decimal(getattr(day_salary, field)) * share
            # Earnings are already prorated by payable days, so LOP is reported
            # for transparency only and must not be deducted a second time.
            lop_amount += fixed_monthly(day_salary) * day_unpaid[day] / working_days
        segment = segments.setdefault(str(day_salary.id), {
            'salary_id': str(day_salary.id), 'from': day.isoformat(), 'to': day.isoformat(),
            'monthly_fixed': str(fixed_monthly(day_salary)), 'payable_days': ZERO})
        segment['to'] = day.isoformat()
        segment['payable_days'] += day_payable[day]

    monthly_ctc = Decimal(primary.monthly_ctc)
    basic = _money(earned['basic'])
    hra = _money(earned['hra'])
    special = _money(earned['special_allowance'])
    medical = _money(earned['medical_allowance'])
    conveyance = _money(earned['conveyance_allowance'])
    fixed_earned = _money(basic + hra + special + medical + conveyance)
    structure_earnings, structure_deductions, structure_details = _calculate_structure_components(
        primary, basic, monthly_ctc, fixed_earned
    )
    structure_earnings = _money(structure_earnings)
    full_month_fixed = fixed_monthly(primary)
    lop_amount = _money(lop_amount)

    overtime_amount = ZERO
    if setting and setting.overtime_enabled and overtime_minutes and working_days:
        rate_base = full_month_fixed if setting.overtime_on_gross else Decimal(primary.basic)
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
    esi_eligibility = _esi_eligibility_wage(employee, period, primary)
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
            future_monthly={'taxable': future_taxable, 'basic': Decimal(primary.basic), 'hra': Decimal(primary.hra),
                            'pt': statutory['professional_tax']},
        )
        tds = _money(tds)

    other_deductions = _money(structure_deductions + adjustments['other_deductions'])
    mandatory = _money(statutory['pf_employee'] + statutory['esi_employee'] + statutory['professional_tax']
                       + tds + statutory['lwf_employee'])

    # Net pay must never be negative. Voluntary recoveries (advance, loan,
    # other deductions) are reduced first; what is not recovered stays
    # outstanding for a later month. If statutory deductions alone exceed
    # gross, the payslip needs a human decision, so the run stops.
    deferred = {}
    shortfall = mandatory + other_deductions + loan_amount + advance_amount - gross
    if shortfall > 0:
        cut = min(shortfall, advance_amount)
        if cut:
            advance_amount -= cut
            shortfall -= cut
            loan_entries = _trim_loan_entries(loan_entries, cut, advance=True)
            deferred['advance'] = str(_money(cut))
        cut = min(shortfall, loan_amount)
        if cut:
            loan_amount -= cut
            shortfall -= cut
            loan_entries = _trim_loan_entries(loan_entries, cut, advance=False)
            deferred['loan'] = str(_money(cut))
        cut = min(shortfall, other_deductions)
        if cut:
            other_deductions -= cut
            shortfall -= cut
            deferred['other_deductions_not_recovered'] = str(_money(cut))
        if shortfall > 0:
            raise ValueError(
                f'Statutory deductions ({mandatory}) exceed gross pay ({gross}), so net pay would be negative. '
                'Review attendance, adjustments and statutory settings for this employee.')
    total_deductions = _money(mandatory + other_deductions + loan_amount + advance_amount)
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
        'loan_deduction': _money(loan_amount),
        'advance_deduction': _money(advance_amount),
        'other_deductions': _money(other_deductions),
        'lop_amount': lop_amount,
        'total_deductions': total_deductions,
        'net_salary': net,
        'calculation_details': {
            'source': 'approved_attendance_and_leave',
            'salary_id': str(primary.id),
            'salary_segments': [{**seg, 'payable_days': str(seg['payable_days'])} for seg in segments.values()],
            'working_days': len(working_dates),
            'employed_from': first_day.isoformat(),
            'employed_to': last_day.isoformat(),
            'not_employed_days': str(not_employed_days),
            'present_days': str(present),
            'half_days': str(half_days),
            'paid_leave_days': str(paid_leave),
            'lop_days': str(lop_days),
            'payable_days': str(payable_days),
            'payable_by_date': {day.isoformat(): str(value) for day, value in day_payable.items() if value},
            'overtime_minutes': overtime_minutes,
            'monthly_factor': str(monthly_factor),
            'taxable_earnings': str(taxable_earnings),
            'esi_wages': str(esi_wages),
            'statutory_rules': 'Database statutory settings' if setting else 'Not configured; no statutory deductions were applied.',
            'statutory': statutory['details'],
            'tds': tds_details,
            'adjustments': adjustment_items,
            'loans': loan_entries,
            'deferred_recoveries': deferred,
            'salary_structure_components': structure_details,
        },
    }


def _leave_fraction(application, day):
    """A leave day counts 0.5 when that end of the application is a half day."""
    if day == application.from_date and application.from_day_type != 'full_day':
        return HALF
    if day == application.to_date and application.to_day_type != 'full_day':
        return HALF
    return ONE


def _trim_loan_entries(entries, cut, advance):
    """Reduce this month's instalments by `cut` (latest first) so the loan
    repayment recorded on approval matches what was actually deducted."""
    trimmed = []
    for entry in reversed(entries):
        is_advance = entry['type'] == 'advance'
        amount = Decimal(entry['amount'])
        if cut > 0 and is_advance == advance:
            take = min(cut, amount)
            amount -= take
            cut -= take
        if amount > 0:
            trimmed.append({**entry, 'amount': str(_money(amount))})
    return list(reversed(trimmed))


def pending_approvals(period, employees):
    """Attendance and leave in the period still waiting for approval.

    Payroll pays only approved attendance and leave; anything pending would be
    treated as absence (loss of pay), so the run is blocked until it is decided.
    """
    from django.db.models import Count
    ids = [employee.id for employee in employees]
    pending = {}

    def row(code):
        return pending.setdefault(code, {'employee_code': code, 'pending_attendance': 0, 'pending_leave': 0})

    from django.db.models import Q
    # Also undecided days: approved in-punch with no approved out-punch, and
    # late arrivals waiting for HR to choose half day or full day.
    undecided = Q(approval_status='pending') | Q(approval_status='approved', status='pending') | \
        Q(approval_status='approved', late_penalty='review')
    for item in (Attendance.objects.filter(
            undecided, employee_id__in=ids, date__range=(period.from_date, period.to_date))
            .values('employee__employee_code').annotate(count=Count('id'))):
        row(item['employee__employee_code'])['pending_attendance'] = item['count']
    for item in (LeaveApplication.objects.filter(
            employee_id__in=ids, status='pending', from_date__lte=period.to_date, to_date__gte=period.from_date)
            .values('employee__employee_code').annotate(count=Count('id'))):
        row(item['employee__employee_code'])['pending_leave'] = item['count']
    return sorted(pending.values(), key=lambda item: item['employee_code'])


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
