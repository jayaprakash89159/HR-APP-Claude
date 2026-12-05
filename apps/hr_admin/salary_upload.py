"""Bulk upload of employee salaries (new salaries and revisions) from CSV or Excel.

One row = one salary record for one employee. Each row is saved exactly like
"Add Employee Salary": an earlier open-ended salary is closed the day before the
new one starts, and dates overlapping any other salary are refused.

All or nothing: the whole file is checked first and nothing is saved unless
every row is correct.
"""
import csv
import io
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models.functions import Upper

from .complete_upload import UploadError, _amount, _cell_text, _date, header_key

MAX_ROWS = 2000
TOLERANCE = Decimal('1')
SALARY_TYPES = ('monthly', 'daily', 'hourly')
COMPONENTS = ('basic', 'hra', 'special_allowance', 'medical_allowance', 'conveyance_allowance', 'other_allowances')


@dataclass
class Column:
    key: str
    header: str
    required: bool = False
    help: str = ''
    example: str = ''


COLUMNS = [
    Column('employee_code', 'employee_code*', True, 'Employee code as in Employee Master.', 'EMP101'),
    Column('employee_name', 'employee_name', False, 'For your reference only; not imported.', 'Ravi Kumar'),
    Column('salary_structure_code', 'salary_structure_code*', True, 'Code of an active salary structure.', 'STD'),
    Column('effective_from', 'effective_from*', True,
           'Date the salary starts. An earlier open salary is closed the day before.', '2026-12-01'),
    Column('gross_salary', 'gross_salary*', True, 'Monthly gross salary in rupees.', '30000'),
    Column('basic', 'basic*', True, 'Monthly basic.', '15000'),
    Column('hra', 'hra', False, 'Monthly HRA.', '6000'),
    Column('special_allowance', 'special_allowance', False,
           'Leave blank to fill it automatically as gross minus all other components.', '7400'),
    Column('medical_allowance', 'medical_allowance', False, 'Monthly medical allowance.', ''),
    Column('conveyance_allowance', 'conveyance_allowance', False, 'Monthly conveyance allowance.', '1600'),
    Column('other_allowances', 'other_allowances', False, 'Monthly other allowances.', ''),
    Column('monthly_ctc', 'monthly_ctc', False, 'Defaults to annual CTC ÷ 12, or gross when CTC is blank.', '32000'),
    Column('annual_ctc', 'annual_ctc', False, 'Defaults to monthly CTC × 12.', '384000'),
    Column('salary_type', 'salary_type', False, 'monthly (default), daily or hourly.', 'monthly'),
    Column('revision_reason', 'revision_reason', False, 'Note saved with the record.', 'Annual increment 2026'),
]
KNOWN = {column.key for column in COLUMNS}


@dataclass
class Problem:
    row: int
    column: str
    message: str
    name: str = ''


# ---------------------------------------------------------------- templates

def csv_template():
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([column.header for column in COLUMNS])
    writer.writerow([column.example for column in COLUMNS])
    return '﻿' + output.getvalue()


def xlsx_template():
    """Excel template pre-filled with every active employee and their current salary."""
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    from apps.employees.models import Employee
    from apps.payroll.models import EmployeeSalary, SalaryStructure

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Salaries'
    sheet.append([column.header for column in COLUMNS])
    for index, column in enumerate(COLUMNS, start=1):
        cell = sheet.cell(row=1, column=index)
        cell.font = Font(bold=True, color='7C2D12' if column.required else '111827')
        cell.fill = PatternFill('solid', fgColor='FDE68A' if column.required else 'E5E7EB')
        cell.alignment = Alignment(wrap_text=True, vertical='center')
        cell.comment = Comment(column.help + (f'\ne.g. {column.example}' if column.example else ''), 'WorkSphere')
        sheet.column_dimensions[cell.column_letter].width = max(14, len(column.header) + 4)
    sheet.freeze_panes = 'C2'
    sheet.row_dimensions[1].height = 30

    today = date.today()
    current = {}
    for record in (EmployeeSalary.objects.filter(is_active=True, effective_from__lte=today)
                   .select_related('salary_structure').order_by('employee_id', 'effective_from')):
        if record.effective_to is None or record.effective_to >= today:
            current[record.employee_id] = record
    for employee in Employee.objects.filter(status__in=('active', 'on_leave')).order_by('employee_code'):
        record = current.get(employee.id)
        row = {'employee_code': employee.employee_code, 'employee_name': employee.get_full_name()}
        if record:
            row.update(salary_structure_code=record.salary_structure.code, gross_salary=record.gross_salary,
                       monthly_ctc=record.monthly_ctc, annual_ctc=record.ctc, salary_type=record.salary_type,
                       **{field: getattr(record, field) for field in COMPONENTS})
        sheet.append([_excel_value(row.get(column.key)) for column in COLUMNS])

    codes = list(SalaryStructure.objects.filter(is_active=True).order_by('code').values_list('code', flat=True))
    lists = workbook.create_sheet('Lists')
    for row, value in enumerate(codes, start=1):
        lists.cell(row=row, column=1, value=value)
    for row, value in enumerate(SALARY_TYPES, start=1):
        lists.cell(row=row, column=2, value=value)
    positions = {column.key: index for index, column in enumerate(COLUMNS, start=1)}
    for key, letter, count in (('salary_structure_code', 'A', len(codes)), ('salary_type', 'B', len(SALARY_TYPES))):
        if count:
            target = sheet.cell(row=2, column=positions[key]).column_letter
            rule = DataValidation(type='list', formula1=f'=Lists!${letter}$1:${letter}${count}', allow_blank=True)
            rule.add(f'{target}2:{target}{MAX_ROWS + 1}')
            sheet.add_data_validation(rule)
    lists.sheet_state = 'hidden'

    guide = workbook.create_sheet('Instructions')
    for line in (
        'Employee salary upload',
        'One row = one salary record. Rows are pre-filled with your active employees and their current salary.',
        'Fill effective_from and change the amounts. Delete the rows of employees you do not want to change.',
        'Yellow headers ending in * are mandatory. Dates: YYYY-MM-DD or DD-MM-YYYY. Amounts are monthly rupees.',
        'special_allowance left blank = gross minus the other components. Otherwise components must add up to gross.',
        'An earlier open salary is closed the day before effective_from. A back-dated revision is paid as arrears '
        'in the next payroll.',
        'The whole file is checked first; nothing is saved unless every row is correct.',
    ):
        guide.append([line])
    guide['A1'].font = Font(bold=True, size=13)
    guide.column_dimensions['A'].width = 120
    workbook.move_sheet('Instructions', offset=-2)
    workbook.active = workbook.sheetnames.index('Salaries')

    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def _excel_value(value):
    if isinstance(value, Decimal):
        return float(value)
    return value


# ---------------------------------------------------------------- reading

def read_rows(uploaded):
    """[(excel_row_number, {column_key: text})] from a .csv or .xlsx upload."""
    name = (uploaded.name or '').lower()
    if name.endswith('.xlsx'):
        from openpyxl import load_workbook
        try:
            workbook = load_workbook(uploaded, read_only=True, data_only=True)
        except Exception as exc:
            raise UploadError(f'This file could not be opened as an Excel workbook (.xlsx): {exc}')
        sheet = workbook['Salaries'] if 'Salaries' in workbook.sheetnames else workbook.worksheets[0]
        rows = sheet.iter_rows(values_only=True)
        header = next(rows, None)
        table = [[_cell_text(value) for value in row] for row in rows]
    elif name.endswith('.csv'):
        try:
            text = uploaded.read().decode('utf-8-sig')
        except UnicodeDecodeError:
            raise UploadError('The CSV file is not UTF-8. In Excel use "Save as → CSV UTF-8 (Comma delimited)".')
        reader = csv.reader(io.StringIO(text))
        header = next(reader, None)
        table = [[cell.strip() for cell in row] for row in reader]
    else:
        raise UploadError('Upload a .csv or .xlsx file (use one of the templates).')
    if not header:
        raise UploadError('The file is empty. Row 1 must hold the column headings from the template.')
    keys = [header_key(cell) for cell in header]
    unknown = [str(cell) for cell, key in zip(header, keys) if key and key not in KNOWN]
    if unknown:
        raise UploadError(f'Unknown column(s): {", ".join(unknown)}. Download the template and keep its header row.')
    repeated = sorted({key for key in keys if key and keys.count(key) > 1})
    if repeated:
        raise UploadError(f'These columns appear more than once: {", ".join(repeated)}.')
    missing = [column.header for column in COLUMNS if column.required and column.key not in keys]
    if missing:
        raise UploadError(f'Mandatory column(s) missing from the header row: {", ".join(missing)}.')
    rows = []
    for number, cells in enumerate(table, start=2):
        values = {key: (cells[index] if index < len(cells) else '') for index, key in enumerate(keys) if key}
        if any(value for key, value in values.items() if key != 'employee_name'):
            rows.append((number, values))
    if not rows:
        raise UploadError('The file has a header row but no salary rows below it.')
    if len(rows) > MAX_ROWS:
        raise UploadError(f'Up to {MAX_ROWS} rows per file; this one has {len(rows)}. Split it into smaller files.')
    return rows


# ---------------------------------------------------------------- checking

def check(rows, uploader):
    """Validate every row. Returns (plans, problems); plans are ready for save()."""
    from apps.employees.models import Employee
    from apps.payroll.models import EmployeeSalary, SalaryStructure

    codes = {row.get('employee_code', '').strip().upper() for _, row in rows} - {''}
    employees = {e.employee_code.upper(): e for e in
                 Employee.objects.annotate(code_upper=Upper('employee_code')).filter(code_upper__in=codes)}
    structures = {s.code.upper(): s for s in SalaryStructure.objects.filter(is_active=True)}
    existing = {}
    for record in EmployeeSalary.objects.filter(employee__in=list(employees.values()), is_active=True):
        existing.setdefault(record.employee_id, []).append(record)

    plans, problems, seen = [], [], {}
    for number, row in rows:
        def problem(column, message):
            problems.append(Problem(number, column, message, row.get('employee_name') or row.get('employee_code', '')))

        before = len(problems)
        code = row.get('employee_code', '').strip().upper()
        employee = employees.get(code)
        if not code:
            problem('employee_code', 'is required.')
        elif employee is None:
            problem('employee_code', f'"{row.get("employee_code")}" does not match any employee.')
        elif employee.user_id and employee.user_id == uploader.id:
            problem('employee_code', 'is your own employee record; you cannot set your own salary.')
        elif code in seen:
            problem('employee_code', f'appears again (also on row {seen[code]}). Upload one salary per employee per file.')
        if code:
            seen.setdefault(code, number)

        structure = structures.get(row.get('salary_structure_code', '').strip().upper())
        if not row.get('salary_structure_code', '').strip():
            problem('salary_structure_code', 'is required.')
        elif structure is None:
            problem('salary_structure_code', f'"{row.get("salary_structure_code")}" is not an active salary structure.')

        start = _date(row.get('effective_from', '')) if row.get('effective_from', '').strip() else None
        if not row.get('effective_from', '').strip():
            problem('effective_from', 'is required.')
        elif start is None:
            problem('effective_from', 'is not a valid date (use YYYY-MM-DD or DD-MM-YYYY).')

        amounts = {}
        for key in ('gross_salary', *COMPONENTS, 'monthly_ctc', 'annual_ctc'):
            text = row.get(key, '').strip()
            if not text:
                continue
            value = _amount(text)
            if value is None:
                problem(key, f'"{text}" is not a number.')
            elif value < 0:
                problem(key, 'cannot be negative.')
            else:
                amounts[key] = value.quantize(Decimal('0.01'))
        for key in ('gross_salary', 'basic'):
            if key not in amounts and not row.get(key, '').strip():
                problem(key, 'is required.')
        gross = amounts.get('gross_salary')
        if gross is not None and gross <= 0:
            problem('gross_salary', 'must be more than 0.')

        salary_type = (row.get('salary_type') or 'monthly').strip().lower()
        if salary_type not in SALARY_TYPES:
            problem('salary_type', f'must be one of {", ".join(SALARY_TYPES)}.')

        values = None
        if len(problems) == before:
            parts = {key: amounts.get(key, Decimal('0')) for key in COMPONENTS}
            others = sum(value for key, value in parts.items() if key != 'special_allowance')
            if 'special_allowance' not in amounts:
                parts['special_allowance'] = gross - others
                if parts['special_allowance'] < 0:
                    problem('basic', f'and the other components add up to {others}, more than gross {gross}.')
            elif abs(sum(parts.values()) - gross) > TOLERANCE:
                problem('gross_salary', f'is {gross} but the components add up to {sum(parts.values())}. '
                                        'Fix the amounts or leave special_allowance blank.')
            monthly_ctc = amounts.get('monthly_ctc')
            annual_ctc = amounts.get('annual_ctc')
            if monthly_ctc is None:
                monthly_ctc = (annual_ctc / 12).quantize(Decimal('0.01')) if annual_ctc else gross
            if annual_ctc is None:
                annual_ctc = monthly_ctc * 12
            if monthly_ctc < gross - TOLERANCE:
                problem('monthly_ctc', f'({monthly_ctc}) cannot be less than gross salary ({gross}).')
            values = {
                **parts, 'gross_salary': gross, 'monthly_ctc': monthly_ctc, 'ctc': annual_ctc,
                'effective_from': start, 'effective_to': None, 'salary_structure_id': structure.id,
                'salary_type': salary_type, 'revision_reason': (row.get('revision_reason') or 'Bulk upload').strip(),
                'is_active': True,
            }

        if len(problems) == before and values:
            # Same rules as create_revision: an open earlier salary is closed, any other overlap is refused.
            records = existing.get(employee.id, [])
            to_close = [r for r in records if r.effective_to is None and r.effective_from < start]
            for other in records:
                if other in to_close:
                    continue
                if other.effective_to is None or other.effective_to >= start:
                    until = f'{other.effective_to:%d %b %Y}' if other.effective_to else 'open-ended'
                    problem('effective_from', f'{start:%d %b %Y} overlaps the existing salary from '
                                              f'{other.effective_from:%d %b %Y} ({until}). Use a later date or edit '
                                              'that record.')
                    break
            else:
                plans.append({'row': number, 'employee': employee, 'values': values, 'structure': structure,
                              'closes': [r.effective_from for r in to_close],
                              'previous_gross': to_close[0].gross_salary if to_close else None})
    return plans, problems


@transaction.atomic
def save(plans, uploader):
    from apps.payroll.services.salary_revisions import create_revision
    saved = []
    for plan in plans:
        record, closed = create_revision(plan['employee'], dict(plan['values']), uploader)
        saved.append({'row': plan['row'], 'employee': plan['employee'], 'record': record,
                      'previous_gross': plan['previous_gross'],
                      'closed_on': closed[0].effective_to if closed else None})
    return saved
