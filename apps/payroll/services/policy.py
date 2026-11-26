"""Lookups for database-backed payroll policy and per-employee working calendars."""
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Q

DEFAULT_WEEK_OFFS = (5, 6)  # Saturday, Sunday when no shift is assigned


def statutory_setting(on_date):
    """Return the statutory settings in force on a date (None when none configured)."""
    from ..models import StatutorySetting
    return StatutorySetting.objects.filter(effective_from__lte=on_date).order_by('-effective_from').first()


def financial_year_for(on_date):
    start = on_date.year if on_date.month >= 4 else on_date.year - 1
    return f'{start}-{str(start + 1)[-2:]}'


def financial_year_bounds(fy):
    start = int(fy[:4])
    return date(start, 4, 1), date(start + 1, 3, 31)


def months_remaining_after(month):
    """Payroll months left in the financial year after this one (April=11 ... March=0)."""
    return (15 - month) % 12


def employee_state(employee):
    location = getattr(employee, 'location', None)
    return (getattr(location, 'state', '') or '').strip()


def professional_tax(state, gender, monthly_gross, month, on_date):
    from ..models import ProfessionalTaxSlab
    if not state:
        return Decimal('0'), None
    slabs = ProfessionalTaxSlab.objects.filter(
        state__iexact=state, is_active=True, effective_from__lte=on_date, gender__in=('A', gender or 'A'),
    ).order_by('-effective_from')
    if not slabs.exists():
        return Decimal('0'), None
    latest = slabs.first().effective_from
    slabs = slabs.filter(effective_from=latest)
    # Gender-specific slabs win over "All" slabs for the same state.
    if slabs.filter(gender=gender).exists():
        slabs = slabs.filter(gender=gender)
    slab = slabs.filter(min_monthly_gross__lte=monthly_gross).filter(
        Q(max_monthly_gross__isnull=True) | Q(max_monthly_gross__gte=monthly_gross)
    ).order_by('-min_monthly_gross').first()
    if not slab:
        return Decimal('0'), None
    amount = slab.february_amount if month == 2 and slab.february_amount is not None else slab.monthly_amount
    return Decimal(amount), str(slab)


def labour_welfare_fund(state, month, on_date):
    from ..models import LabourWelfareFundRule
    if not state:
        return Decimal('0'), Decimal('0')
    rule = LabourWelfareFundRule.objects.filter(
        state__iexact=state, is_active=True, effective_from__lte=on_date,
    ).order_by('-effective_from').first()
    if not rule or month not in (rule.deduction_months or []):
        return Decimal('0'), Decimal('0')
    return Decimal(rule.employee_amount), Decimal(rule.employer_amount)


def _week_offs_for(shift):
    if shift is None:
        return set(DEFAULT_WEEK_OFFS), None
    week_offs = set(shift.week_off_days or [])
    if not week_offs and shift.working_days:
        week_offs = set(range(7)) - set(shift.working_days)
    return (week_offs if week_offs or shift.working_days else set(DEFAULT_WEEK_OFFS)), shift


def employee_working_dates(employee, start, end):
    """Working dates for one employee: honours the assigned shift's week-offs
    (Sat/Sun when no shift) and holidays for all locations or the employee's own."""
    from apps.leave_management.models import HolidayCalendar
    from apps.shifts.models import EmployeeShiftAssignment

    holidays = set(HolidayCalendar.objects.filter(
        date__range=(start, end), is_active=True, is_optional=False,
    ).filter(Q(location__isnull=True) | Q(location_id=employee.location_id)).values_list('date', flat=True))
    assignments = list(EmployeeShiftAssignment.objects.filter(
        employee=employee, is_active=True, effective_from__lte=end,
    ).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=start)).select_related('shift').order_by('-effective_from'))

    dates = []
    daily_hours = None
    current = start
    while current <= end:
        shift = next((a.shift for a in assignments
                      if a.effective_from <= current and (a.effective_to is None or a.effective_to >= current)), None)
        week_offs, active_shift = _week_offs_for(shift)
        if active_shift is not None and daily_hours is None:
            daily_hours = Decimal(active_shift.full_day_hours)
        if current.weekday() not in week_offs and current not in holidays:
            dates.append(current)
        current += timedelta(days=1)
    return dates, daily_hours


def age_on(dob, on_date):
    if not dob:
        return 0
    return on_date.year - dob.year - ((on_date.month, on_date.day) < (dob.month, dob.day))
