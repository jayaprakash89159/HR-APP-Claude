"""Employee salary records: create, correct and revise without rewriting history.

A salary record that has already been paid through an approved payroll is
history. Changing its amounts in place would silently change what past
payslips are measured against (arrears, F&F, audits), so such a change is
saved as a new revision effective from a later date and the old record is
closed the day before. Records not yet used in approved payroll can still be
corrected in place.
"""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction

AMOUNT_FIELDS = {
    'ctc': 'Annual CTC', 'monthly_ctc': 'Monthly CTC', 'basic': 'Basic', 'hra': 'HRA',
    'special_allowance': 'Special allowance', 'medical_allowance': 'Medical allowance',
    'conveyance_allowance': 'Conveyance allowance', 'other_allowances': 'Other allowances',
    'gross_salary': 'Gross salary',
}
PAY_FIELDS = (*AMOUNT_FIELDS, 'salary_structure_id', 'salary_type')
FINAL_PAYSLIP_STATUSES = ('approved', 'released', 'paid')


class SalaryRevisionError(ValueError):
    pass


def parse_salary_form(data, instance=None):
    """Read the form. A blank amount means 0 (so a component can be removed);
    a field missing from the form keeps the current value when editing."""
    values = {}
    for field, label in AMOUNT_FIELDS.items():
        raw = data.get(field)
        if raw is None and instance is not None:
            values[field] = getattr(instance, field)
            continue
        try:
            amount = Decimal(str(raw or '').strip() or '0')
        except InvalidOperation:
            raise SalaryRevisionError(f'{label} must be a number.')
        if amount < 0:
            raise SalaryRevisionError(f'{label} cannot be negative.')
        values[field] = amount
    values['effective_from'] = _date(data.get('effective_from'), 'Effective from',
                                     default=instance.effective_from if instance else None, required=True)
    values['effective_to'] = _date(data.get('effective_to'), 'Effective to', default=None, required=False)
    if values['effective_to'] and values['effective_to'] < values['effective_from']:
        raise SalaryRevisionError('Effective to cannot be before effective from.')
    values['salary_structure_id'] = data.get('salary_structure') or (instance.salary_structure_id if instance else None)
    if not values['salary_structure_id']:
        raise SalaryRevisionError('Select a salary structure.')
    values['salary_type'] = data.get('salary_type') or (instance.salary_type if instance else 'monthly')
    values['revision_reason'] = (data.get('revision_reason') or '').strip()
    values['is_active'] = data.get('is_active') != 'off'
    return values


def used_in_payroll(record):
    """True when an approved/released/paid payslip falls inside this record's dates."""
    from ..models import PayslipRecord
    payslips = PayslipRecord.objects.filter(
        employee_id=record.employee_id, status__in=FINAL_PAYSLIP_STATUSES,
        payroll_period__to_date__gte=record.effective_from)
    if record.effective_to:
        payslips = payslips.filter(payroll_period__from_date__lte=record.effective_to)
    return payslips.exists()


@transaction.atomic
def create_revision(employee, values, user):
    """Add a salary record. An open-ended earlier record is closed the day
    before the new one starts; any other overlap is refused."""
    from ..models import EmployeeSalary
    start, end = values['effective_from'], values['effective_to']
    others = list(EmployeeSalary.objects.select_for_update().filter(employee=employee, is_active=True))
    to_close = [o for o in others if o.effective_to is None and o.effective_from < start]
    _check_overlap(start, end, [o for o in others if o not in to_close])
    for record in to_close:
        record.effective_to = start - timedelta(days=1)
        record.save(update_fields=['effective_to'])
    record = EmployeeSalary.objects.create(employee=employee, revised_by=user, **values)
    return record, to_close


@transaction.atomic
def update_salary(record, values, user, employee_id=None):
    """Save an edit. Returns (record, mode) where mode is 'updated' (corrected in
    place) or 'revised' (a new revision was created because the record had
    already been paid through approved payroll)."""
    from ..models import EmployeeSalary
    record = EmployeeSalary.objects.select_for_update().get(pk=record.pk)
    if not used_in_payroll(record):
        if employee_id and str(employee_id) != str(record.employee_id):
            record.employee_id = employee_id
        others = EmployeeSalary.objects.filter(employee_id=record.employee_id, is_active=True).exclude(pk=record.pk)
        if values['is_active']:
            _check_overlap(values['effective_from'], values['effective_to'], list(others))
        for field, value in values.items():
            setattr(record, field, value)
        record.revised_by = user
        record.save()
        return record, 'updated'

    if employee_id and str(employee_id) != str(record.employee_id):
        raise SalaryRevisionError('This salary has been paid through payroll and cannot be moved to another employee.')
    if not values['is_active']:
        raise SalaryRevisionError('This salary has been paid through payroll and cannot be deactivated. '
                                  'Add a new revision instead.')
    pay_changed = any(_differs(getattr(record, field), values[field]) for field in PAY_FIELDS)
    if not pay_changed:
        # Only the end date or note changed: safe to save on the record itself.
        if values['effective_from'] != record.effective_from:
            raise SalaryRevisionError('The start date of a salary already paid through payroll cannot change.')
        others = EmployeeSalary.objects.filter(employee_id=record.employee_id, is_active=True).exclude(pk=record.pk)
        _check_overlap(record.effective_from, values['effective_to'], list(others))
        record.effective_to = values['effective_to']
        record.revision_reason = values['revision_reason']
        record.revised_by = user
        record.save(update_fields=['effective_to', 'revision_reason', 'revised_by'])
        return record, 'updated'

    if values['effective_from'] <= record.effective_from:
        raise SalaryRevisionError(
            f'This salary (from {record.effective_from:%d %b %Y}) has already been paid through payroll, so it '
            'cannot be changed in place. Set "Effective from" to the date the new salary starts; it will be saved '
            'as a new revision and any back-dated difference is paid as arrears.')
    if record.effective_to and record.effective_to >= values['effective_from']:
        record.effective_to = None  # reopened so create_revision closes it at the new start date
        record.save(update_fields=['effective_to'])
    new_record, _ = create_revision(record.employee, values, user)
    return new_record, 'revised'


def _check_overlap(start, end, others):
    far = date.max
    for other in others:
        if other.effective_from <= (end or far) and (other.effective_to or far) >= start:
            until = f'{other.effective_to:%d %b %Y}' if other.effective_to else 'open-ended'
            raise SalaryRevisionError(
                f'These dates overlap another salary record ({other.effective_from:%d %b %Y} to {until}). '
                'Adjust the dates or edit that record.')


def _differs(current, new):
    if isinstance(current, Decimal) or isinstance(new, Decimal):
        return Decimal(str(current or 0)) != Decimal(str(new or 0))
    return str(current or '') != str(new or '')


def _date(raw, label, default, required):
    raw = (str(raw).strip() if raw is not None else '')
    if not raw:
        if required and default is None:
            raise SalaryRevisionError(f'{label} is required.')
        return default
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise SalaryRevisionError(f'{label} must be a valid date.')
