"""Complete employee upload: one CSV/Excel row creates a fully usable employee.

Per row it creates the login user, the employee record and, when their columns are filled:
statutory details, bank account, salary record, tax regime, emergency contact, shift assignment
and opening leave balances.

Rules
- Header cells ending in * are mandatory. The Employee and Job sections are always mandatory.
  Every other section is optional, but once any of its columns is filled, its * columns are required.
- All or nothing: the whole file is checked first; nothing is saved unless every row is correct.
"""
import csv
import io
import re
import secrets
import string
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

MAX_ROWS = 2000
DATE_FORMATS = ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y', '%d.%m.%Y', '%d-%b-%Y', '%d %b %Y')
YES = {'y', 'yes', 'true', '1'}
NO = {'n', 'no', 'false', '0'}
ALWAYS = ('employee', 'job')


@dataclass(frozen=True)
class Column:
    key: str
    section: str
    required: bool = False
    help: str = ''
    example: str = ''
    choices: tuple = ()          # allowed values (shown in the template and checked)

    @property
    def header(self):
        return f'{self.key}*' if self.required else self.key


SECTION_TITLES = {
    'employee': 'Employee (mandatory)', 'job': 'Job (mandatory)', 'login': 'Login (optional)',
    'bank': 'Bank (optional section)', 'salary': 'Salary (optional section)', 'statutory': 'Statutory & tax (optional section)',
    'emergency': 'Emergency contact (optional section)', 'shift': 'Shift (optional)', 'leave': 'Opening leave balances (optional)',
}

GENDERS = ('M', 'F', 'O')
BLOOD_GROUPS = ('A+', 'A-', 'B+', 'B-', 'O+', 'O-', 'AB+', 'AB-')
MARITAL = ('single', 'married', 'divorced', 'widowed')
EMPLOYMENT_TYPES = ('permanent', 'contract', 'intern', 'consultant', 'probation')
ACCOUNT_TYPES = ('savings', 'current')
RELATIONSHIPS = ('spouse', 'parent', 'sibling', 'child', 'friend', 'other')
REGIMES = ('new', 'old')
YES_NO = ('Y', 'N')

COLUMNS = [
    Column('employee_code', 'employee', help='Leave blank to auto-number (EMP1001, EMP1002 …). Must be unique.', example='EMP2001'),
    Column('first_name', 'employee', True, example='Ravi'),
    Column('middle_name', 'employee'),
    Column('last_name', 'employee', True, example='Kumar'),
    Column('gender', 'employee', True, 'M = male, F = female, O = other', 'M', GENDERS),
    Column('date_of_birth', 'employee', True, 'YYYY-MM-DD or DD-MM-YYYY', '1992-05-14'),
    Column('mobile', 'employee', True, '10-digit mobile number', '9876543210'),
    Column('official_email', 'employee', True, 'Also the login email. Must be unique.', 'ravi.kumar@company.com'),
    Column('personal_email', 'employee'),
    Column('alternate_mobile', 'employee'),
    Column('blood_group', 'employee', choices=BLOOD_GROUPS),
    Column('marital_status', 'employee', choices=MARITAL),
    Column('religion', 'employee'),
    Column('nationality', 'employee', help='Default Indian'),
    Column('current_address', 'employee'),
    Column('permanent_address', 'employee'),
    Column('city', 'employee'),
    Column('state', 'employee'),
    Column('pincode', 'employee', help='6 digits'),

    Column('joining_date', 'job', True, 'YYYY-MM-DD or DD-MM-YYYY', '2026-12-01'),
    Column('department_code', 'job', True, 'Code from the Departments master', 'ENG'),
    Column('designation_name', 'job', True, 'Designation name within that department', 'Site Engineer'),
    Column('location_code', 'job', True, 'Code from the Locations master', 'HYD'),
    Column('employment_type', 'job', help='Default permanent', choices=EMPLOYMENT_TYPES),
    Column('reporting_manager_code', 'job', help='Employee code of the manager: an existing employee or another row in this file'),
    Column('cost_center_code', 'job', help='Code from the Cost centres master'),
    Column('probation_end_date', 'job'),
    Column('confirmation_date', 'job'),

    Column('role', 'login', help='Default employee. Admin roles can be uploaded only by a super admin.'),
    Column('temp_password', 'login', help='Leave blank to generate one. The employee must change it at first login.'),

    Column('bank_name', 'bank', True, example='State Bank of India'),
    Column('account_number', 'bank', True, '6 to 18 digits', '12345678901'),
    Column('ifsc_code', 'bank', True, '11 characters, e.g. SBIN0001234', 'SBIN0001234'),
    Column('account_type', 'bank', help='Default savings', choices=ACCOUNT_TYPES),
    Column('branch_name', 'bank'),
    Column('bank_verified', 'bank', help='Y = verified and used for salary payment. Default N (verify later in the portal).', choices=YES_NO),

    Column('salary_structure_code', 'salary', True, 'Code from the Salary structures master', 'STD'),
    Column('annual_ctc', 'salary', True, 'Yearly CTC in rupees', '600000'),
    Column('monthly_basic', 'salary', True, 'Monthly amount', '25000'),
    Column('monthly_hra', 'salary', help='Monthly amount', example='10000'),
    Column('monthly_special_allowance', 'salary', example='12000'),
    Column('monthly_medical_allowance', 'salary'),
    Column('monthly_conveyance_allowance', 'salary'),
    Column('monthly_other_allowances', 'salary'),
    Column('salary_effective_from', 'salary', help='Default = joining date'),

    Column('pan_number', 'statutory', help='e.g. ABCPK1234F'),
    Column('aadhaar_number', 'statutory', help='12 digits'),
    Column('uan_number', 'statutory', help='12 digits'),
    Column('pf_number', 'statutory'),
    Column('esi_number', 'statutory'),
    Column('pf_applicable', 'statutory', help='Default Y', choices=YES_NO),
    Column('esi_applicable', 'statutory', help='Default Y', choices=YES_NO),
    Column('pt_applicable', 'statutory', help='Default Y', choices=YES_NO),
    Column('tax_regime', 'statutory', help='new or old (income tax regime for the current financial year)', choices=REGIMES),

    Column('emergency_contact_name', 'emergency', True),
    Column('emergency_contact_relationship', 'emergency', True, choices=RELATIONSHIPS),
    Column('emergency_contact_phone', 'emergency', True),

    Column('shift_code', 'shift', help='Code from the Shifts master; assigned from the joining date'),
]

SALARY_AMOUNTS = {
    'monthly_basic': 'basic', 'monthly_hra': 'hra', 'monthly_special_allowance': 'special_allowance',
    'monthly_medical_allowance': 'medical_allowance', 'monthly_conveyance_allowance': 'conveyance_allowance',
    'monthly_other_allowances': 'other_allowances',
}

PATTERNS = {
    'pan_number': (re.compile(r'^[A-Z]{5}[0-9]{4}[A-Z]$'), 'is not a valid PAN (5 letters, 4 digits, 1 letter, e.g. ABCPK1234F)'),
    'ifsc_code': (re.compile(r'^[A-Z]{4}0[A-Z0-9]{6}$'), 'is not a valid IFSC (11 characters, 5th is 0, e.g. SBIN0001234)'),
    'aadhaar_number': (re.compile(r'^[0-9]{12}$'), 'must be 12 digits'),
    'uan_number': (re.compile(r'^[0-9]{12}$'), 'must be 12 digits'),
    'pincode': (re.compile(r'^[0-9]{6}$'), 'must be 6 digits'),
    'account_number': (re.compile(r'^[0-9]{6,18}$'), 'must be 6 to 18 digits'),
}


# ---------------------------------------------------------------- masters and columns

def leave_columns():
    from apps.leave_management.models import LeaveType
    return [Column(f'leave_{header_key(code)}', 'leave', help=f'Opening balance of {name} ({code}) in days for {timezone.localdate().year}')
            for code, name in LeaveType.objects.filter(is_active=True).order_by('code').values_list('code', 'name')]


def all_columns():
    return COLUMNS + leave_columns()


def header_key(text):
    return re.sub(r'[^a-z0-9_]', '', str(text or '').strip().rstrip('*').strip().lower().replace(' ', '_'))


@dataclass
class Masters:
    departments: dict = field(default_factory=dict)
    designations: dict = field(default_factory=dict)   # (department_id, name lower) -> Designation
    locations: dict = field(default_factory=dict)
    cost_centers: dict = field(default_factory=dict)
    shifts: dict = field(default_factory=dict)
    structures: dict = field(default_factory=dict)
    leave_types: dict = field(default_factory=dict)

    @classmethod
    def load(cls):
        from apps.employees.models import CostCenter, Department, Designation, Location
        from apps.leave_management.models import LeaveType
        from apps.payroll.models import SalaryStructure
        from apps.shifts.models import Shift

        def by_code(queryset):
            return {item.code.upper(): item for item in queryset}

        designations = {}
        for item in Designation.objects.filter(is_active=True).select_related('department'):
            designations.setdefault((item.department_id, item.name.strip().lower()), item)
        return cls(
            departments=by_code(Department.objects.filter(is_active=True)),
            designations=designations,
            locations=by_code(Location.objects.filter(is_active=True)),
            cost_centers=by_code(CostCenter.objects.filter(is_active=True)),
            shifts=by_code(Shift.objects.filter(is_active=True)) if hasattr(Shift, 'is_active') else by_code(Shift.objects.all()),
            structures=by_code(SalaryStructure.objects.filter(is_active=True)),
            leave_types={header_key(item.code): item for item in LeaveType.objects.filter(is_active=True)},
        )


# ---------------------------------------------------------------- templates

def csv_template():
    output = io.StringIO()
    csv.writer(output).writerow([column.header for column in all_columns()])
    return '﻿' + output.getvalue()  # BOM so Excel opens it as UTF-8


def xlsx_template():
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    masters = Masters.load()
    columns = all_columns()
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Employees'
    required_fill, optional_fill = PatternFill('solid', fgColor='FDE68A'), PatternFill('solid', fgColor='E5E7EB')
    sheet.append([column.header for column in columns])
    for index, column in enumerate(columns, start=1):
        cell = sheet.cell(row=1, column=index)
        cell.font = Font(bold=True, color='7C2D12' if column.required else '111827')
        cell.fill = required_fill if column.required else optional_fill
        cell.alignment = Alignment(wrap_text=True, vertical='center')
        note = SECTION_TITLES[column.section] + (f'\n{column.help}' if column.help else '')
        if column.choices:
            note += f'\nAllowed: {", ".join(column.choices)}'
        cell.comment = Comment(note, 'WorkSphere')
        sheet.column_dimensions[cell.column_letter].width = max(14, min(32, len(column.header) + 4))
        for row in range(2, MAX_ROWS + 2):
            sheet.cell(row=row, column=index).number_format = '@'  # keep codes, phones, accounts as text
    sheet.freeze_panes = 'C2'
    sheet.row_dimensions[1].height = 30

    lists = workbook.create_sheet('Lists')
    list_values = {
        'department_code': sorted(masters.departments), 'location_code': sorted(masters.locations),
        'designation_name': sorted({d.name for d in masters.designations.values()}),
        'cost_center_code': sorted(masters.cost_centers), 'shift_code': sorted(masters.shifts),
        'salary_structure_code': sorted(masters.structures),
    }
    list_values.update({column.key: list(column.choices) for column in columns if column.choices})
    positions = {column.key: index for index, column in enumerate(columns, start=1)}
    for list_index, (key, values) in enumerate(list_values.items(), start=1):
        lists.cell(row=1, column=list_index, value=key).font = Font(bold=True)
        for row, value in enumerate(values, start=2):
            lists.cell(row=row, column=list_index, value=value)
        if values and key in positions:
            letter = lists.cell(row=1, column=list_index).column_letter
            target = sheet.cell(row=2, column=positions[key]).column_letter
            rule = DataValidation(type='list', formula1=f'=Lists!${letter}$2:${letter}${len(values) + 1}', allow_blank=True)
            rule.error, rule.errorTitle = 'Choose a value from the list.', 'Not in the list'
            rule.add(f'{target}2:{target}{MAX_ROWS + 1}')
            sheet.add_data_validation(rule)
    lists.sheet_state = 'hidden'

    guide = workbook.create_sheet('Instructions')
    guide.append(['Complete employee upload — how to fill this file'])
    guide['A1'].font = Font(bold=True, size=13)
    for line in (
        'One row = one employee. Fill the Employees sheet; do not rename or reorder the header row.',
        'Yellow headers ending in * are mandatory. Employee and Job sections are always mandatory.',
        'Bank, Salary, Statutory, Emergency contact are optional sections: leave the whole section empty, or fill all its * columns.',
        'Dates: YYYY-MM-DD (2026-12-01) or DD-MM-YYYY (01-12-2026). Amounts in rupees, no commas needed.',
        'The file is checked first; nothing is imported unless every row is correct.',
        'Codes (department, location, shift, salary structure) must match the masters — use the dropdowns.',
        '',
    ):
        guide.append([line])
    guide.append(['Column', 'Section', 'Mandatory', 'Description', 'Example'])
    for cell in guide[guide.max_row]:
        cell.font = Font(bold=True)
    for column in columns:
        description = column.help + (f' Allowed: {", ".join(column.choices)}.' if column.choices else '')
        guide.append([column.header, SECTION_TITLES[column.section], 'Yes' if column.required else '', description.strip(), column.example])
    for letter, width in zip('ABCDE', (32, 34, 11, 80, 24)):
        guide.column_dimensions[letter].width = width
    workbook.move_sheet('Instructions', offset=-2)
    workbook.active = workbook.sheetnames.index('Employees')

    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


# ---------------------------------------------------------------- reading the file

class UploadError(Exception):
    pass


def _cell_text(value):
    if value is None:
        return ''
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def read_rows(uploaded):
    """[(excel_row_number, {column_key: text})] from a .csv or .xlsx upload."""
    name = (uploaded.name or '').lower()
    if name.endswith('.xlsx'):
        from openpyxl import load_workbook
        try:
            workbook = load_workbook(uploaded, read_only=True, data_only=True)
        except Exception as exc:
            raise UploadError(f'This file could not be opened as an Excel workbook (.xlsx): {exc}')
        sheet = workbook['Employees'] if 'Employees' in workbook.sheetnames else workbook.worksheets[0]
        rows = sheet.iter_rows(values_only=True)
        header = next(rows, None)
        table = [[_cell_text(value) for value in row] for row in rows]
    elif name.endswith('.csv'):
        try:
            text = uploaded.read().decode('utf-8-sig')
        except UnicodeDecodeError:
            raise UploadError('The CSV file is not UTF-8. In Excel use “Save as → CSV UTF-8 (Comma delimited)”.')
        reader = csv.reader(io.StringIO(text))
        header = next(reader, None)
        table = [[cell.strip() for cell in row] for row in reader]
    else:
        raise UploadError('Upload a .csv or .xlsx file (use one of the templates).')
    if not header:
        raise UploadError('The file is empty. Row 1 must hold the column headings from the template.')
    keys = [header_key(cell) for cell in header]
    known = {column.key for column in all_columns()}
    unknown = [str(cell) for cell, key in zip(header, keys) if key and key not in known]
    if unknown:
        raise UploadError(f'Unknown column(s): {", ".join(unknown)}. Download the latest template and keep its header row.')
    repeated = sorted({key for key in keys if key and keys.count(key) > 1})
    if repeated:
        raise UploadError(f'These columns appear more than once: {", ".join(repeated)}.')
    missing = [column.header for column in COLUMNS if column.section in ALWAYS and column.required and column.key not in keys]
    if missing:
        raise UploadError(f'Mandatory column(s) missing from the header row: {", ".join(missing)}.')
    rows = []
    for number, cells in enumerate(table, start=2):
        values = {key: (cells[index] if index < len(cells) else '') for index, key in enumerate(keys) if key}
        if any(values.values()):
            rows.append((number, values))
    if not rows:
        raise UploadError('The file has a header row but no employee rows below it.')
    if len(rows) > MAX_ROWS:
        raise UploadError(f'Up to {MAX_ROWS} employees per file; this one has {len(rows)}. Split it into smaller files.')
    return rows


# ---------------------------------------------------------------- checking

@dataclass
class Problem:
    row: int
    column: str
    message: str
    name: str = ''


def _date(text):
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _amount(text):
    try:
        value = Decimal(str(text).replace(',', '').strip())
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def _yes_no(text, default=True):
    text = text.strip().lower()
    if not text:
        return default
    if text in YES:
        return True
    if text in NO:
        return False
    return None


def _mobile(text):
    digits = re.sub(r'\D', '', text)
    if len(digits) == 12 and digits.startswith('91'):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith('0'):
        digits = digits[1:]
    return digits if len(digits) == 10 else None


def check(rows, uploader):
    """Validate every row. Returns (plans, problems); plans are ready-to-save dicts, one per row."""
    from apps.authentication.models import User
    from apps.employees.models import Employee

    masters = Masters.load()
    columns = {column.key: column for column in all_columns()}
    problems, plans = [], []
    allowed_roles = User.EMPLOYEE_ROLES if uploader.role != 'super_admin' else {value for value, _ in User.ROLE_CHOICES}
    existing_emails = set(User.objects.values_list('email', flat=True)) | set(Employee.objects.values_list('official_email', flat=True))
    existing_codes = {code.upper() for code in Employee.objects.values_list('employee_code', flat=True)}
    existing_codes |= {code.upper() for code in Employee.objects.values_list('employee_id', flat=True)}
    file_emails, file_codes = {}, {}
    today = timezone.localdate()

    for number, values in rows:
        name = f'{values.get("first_name", "")} {values.get("last_name", "")}'.strip()
        row_problems = []

        def bad(column, message):
            row_problems.append(Problem(number, columns[column].header if column in columns else column, message, name))

        def text(column):
            return values.get(column, '').strip()

        filled_sections = {columns[key].section for key, value in values.items() if value and key in columns}
        for column in columns.values():
            needed = column.section in ALWAYS or column.section in filled_sections
            if column.required and needed and not text(column.key):
                if column.section in ALWAYS:
                    bad(column.key, 'is mandatory but empty.')
                else:
                    bad(column.key, f'is required because other {SECTION_TITLES[column.section].split(" (")[0].lower()} columns are filled.')
            if column.choices and text(column.key):
                allowed = {choice.lower() for choice in column.choices}
                if text(column.key).lower() not in allowed:
                    bad(column.key, f'“{text(column.key)}” is not allowed. Use one of: {", ".join(column.choices)}.')
        for key, (pattern, message) in PATTERNS.items():
            value = re.sub(r'\s', '', text(key)).upper()
            if value and not pattern.match(value):
                bad(key, f'“{text(key)}” {message}.')

        plan = {'row': number, 'name': name, 'values': values}
        # Employee
        email = text('official_email').lower()
        if email:
            try:
                validate_email(email)
            except ValidationError:
                bad('official_email', f'“{email}” is not a valid email address.')
            if email in existing_emails:
                bad('official_email', f'{email} already has a WorkSphere login or employee record.')
            elif email in file_emails:
                bad('official_email', f'{email} is also used on row {file_emails[email]} of this file.')
            file_emails.setdefault(email, number)
        if text('personal_email'):
            try:
                validate_email(text('personal_email'))
            except ValidationError:
                bad('personal_email', f'“{text("personal_email")}” is not a valid email address.')
        code = text('employee_code').upper()
        if code:
            if len(code) > 20:
                bad('employee_code', 'is longer than 20 characters.')
            if code in existing_codes:
                bad('employee_code', f'{code} already belongs to an existing employee.')
            elif code in file_codes:
                bad('employee_code', f'{code} is also used on row {file_codes[code]} of this file.')
            file_codes.setdefault(code, number)
        plan['code'] = code
        for key in ('mobile', 'alternate_mobile', 'emergency_contact_phone'):
            if text(key):
                plan[key] = _mobile(text(key))
                if plan[key] is None:
                    bad(key, f'“{text(key)}” is not a 10-digit mobile number.')
        dates = {}
        for key in ('date_of_birth', 'joining_date', 'probation_end_date', 'confirmation_date', 'salary_effective_from'):
            if text(key):
                dates[key] = _date(text(key))
                if dates[key] is None:
                    bad(key, f'“{text(key)}” is not a date. Use YYYY-MM-DD or DD-MM-YYYY.')
        if dates.get('date_of_birth') and dates['date_of_birth'] > today.replace(year=today.year - 14):
            bad('date_of_birth', 'means the employee is under 14 years old. Check the year.')
        plan['dates'] = dates

        # Job masters
        department = masters.departments.get(text('department_code').upper())
        if text('department_code') and not department:
            bad('department_code', f'“{text("department_code")}” is not an active department code.')
        designation = masters.designations.get((department.pk, text('designation_name').lower())) if department else None
        if department and text('designation_name') and not designation:
            bad('designation_name', f'“{text("designation_name")}” is not a designation in department {department.code}.')
        location = masters.locations.get(text('location_code').upper())
        if text('location_code') and not location:
            bad('location_code', f'“{text("location_code")}” is not an active location code.')
        cost_center = masters.cost_centers.get(text('cost_center_code').upper())
        if text('cost_center_code') and not cost_center:
            bad('cost_center_code', f'“{text("cost_center_code")}” is not an active cost centre code.')
        plan.update(department=department, designation=designation, location=location, cost_center=cost_center)
        plan['manager_code'] = text('reporting_manager_code').upper()

        # Login
        role = text('role').lower() or 'employee'
        if role not in {value for value, _ in User.ROLE_CHOICES}:
            bad('role', f'“{role}” is not a WorkSphere role.')
        elif role not in allowed_roles:
            bad('role', f'only a super admin can upload users with the “{role}” role.')
        plan['role'] = role
        if text('temp_password'):
            try:
                validate_password(text('temp_password'))
            except ValidationError as exc:
                bad('temp_password', ' '.join(exc.messages))

        # Bank
        plan['bank_verified'] = _yes_no(text('bank_verified'), default=False)
        # Salary
        if 'salary' in filled_sections:
            structure = masters.structures.get(text('salary_structure_code').upper())
            if text('salary_structure_code') and not structure:
                bad('salary_structure_code', f'“{text("salary_structure_code")}” is not an active salary structure code.')
            amounts = {}
            for key in ('annual_ctc', *SALARY_AMOUNTS):
                if text(key):
                    amounts[key] = _amount(text(key))
                    if amounts[key] is None or amounts[key] < 0:
                        bad(key, f'“{text(key)}” is not a valid amount.')
            if all(value is not None for value in amounts.values()) and amounts.get('annual_ctc') is not None:
                monthly_ctc = (amounts['annual_ctc'] / 12).quantize(Decimal('0.01'))
                gross = sum((amounts.get(key) or Decimal('0')) for key in SALARY_AMOUNTS)
                if amounts['annual_ctc'] <= 0:
                    bad('annual_ctc', 'must be more than 0.')
                elif gross > monthly_ctc + Decimal('1'):
                    bad('monthly_basic', f'the monthly components add up to ₹{gross:,.2f}, more than the monthly CTC ₹{monthly_ctc:,.2f}.')
                plan['salary'] = {'structure': structure, 'amounts': amounts, 'monthly_ctc': monthly_ctc, 'gross': gross}
        # Statutory flags
        for key in ('pf_applicable', 'esi_applicable', 'pt_applicable'):
            plan[key] = _yes_no(text(key), default=True)
        # Shift and leave
        shift = masters.shifts.get(text('shift_code').upper())
        if text('shift_code') and not shift:
            bad('shift_code', f'“{text("shift_code")}” is not a shift code.')
        plan['shift'] = shift
        plan['leave'] = {}
        for key, value in values.items():
            if key.startswith('leave_') and value:
                days = _amount(value)
                if days is None or days < 0 or days > 365:
                    bad(key, f'“{value}” is not a number of days.')
                else:
                    plan['leave'][masters.leave_types[key[6:]]] = days
        plan['filled_sections'] = filled_sections
        problems.extend(row_problems)
        plans.append(plan)

    # Reporting managers: an existing employee, or another row of this file.
    known_codes = existing_codes | set(file_codes)
    for plan in plans:
        manager = plan['manager_code']
        if manager and manager not in known_codes:
            problems.append(Problem(plan['row'], 'reporting_manager_code', f'“{manager}” is not an existing employee code or a code in this file.', plan['name']))
        if manager and manager == plan['code']:
            problems.append(Problem(plan['row'], 'reporting_manager_code', 'an employee cannot report to themselves.', plan['name']))
    return plans, problems


# ---------------------------------------------------------------- saving

def _next_codes(count, taken):
    from apps.employees.models import Employee

    numbers = [int(code[3:]) for code in Employee.objects.values_list('employee_code', flat=True) if code and code.upper().startswith('EMP') and code[3:].isdigit()]
    numbers += [int(code[3:]) for code in taken if code.startswith('EMP') and code[3:].isdigit()]
    start = max(numbers, default=1000) + 1
    codes = []
    while len(codes) < count:
        code = f'EMP{start:04d}'
        if code not in taken:
            codes.append(code)
        start += 1
    return codes


def _password():
    alphabet = ''.join(ch for ch in string.ascii_letters + string.digits if ch not in 'O0Il1')
    while True:
        password = ''.join(secrets.choice(alphabet) for _ in range(10)) + '@' + secrets.choice('23456789')
        if any(c.isupper() for c in password) and any(c.islower() for c in password):
            return password


@transaction.atomic
def save(plans, uploader):
    """Create everything for every row. Raises on any failure so the whole upload rolls back."""
    from apps.authentication.models import User
    from apps.employees.models import EmergencyContact, Employee, EmployeeBank, EmployeeStatutory
    from apps.employees.views import verify_bank_account
    from apps.leave_management.models import LeaveBalance
    from apps.payroll.models import TaxDeclaration
    from apps.payroll.services.policy import financial_year_for
    from apps.payroll.services.salary_revisions import create_revision
    from apps.shifts.models import EmployeeShiftAssignment

    auto_codes = iter(_next_codes(sum(1 for plan in plans if not plan['code']), {plan['code'] for plan in plans if plan['code']}))
    created, by_code = [], {}
    year = timezone.localdate().year
    used_usernames = {name.lower() for name in User.objects.values_list('username', flat=True)}
    for plan in plans:
        v = plan['values']
        get = lambda key: v.get(key, '').strip()  # noqa: E731
        dates = plan['dates']
        code = plan['code'] or next(auto_codes)
        password = get('temp_password') or _password()
        email = get('official_email').lower()
        # Usernames default to the part before @, which can clash (ravi@a.com, ravi@b.com): make them unique.
        base = re.sub(r'[^a-z0-9._-]', '', email.split('@')[0]) or 'user'
        username, suffix = base, 2
        while username in used_usernames:
            username, suffix = f'{base}{suffix}', suffix + 1
        used_usernames.add(username)
        user = User.objects.create_user(email=email, password=password, role=plan['role'], username=username,
                                        must_change_password=True)
        employee = Employee.objects.create(
            user=user, employee_id=code, employee_code=code, created_by=uploader,
            first_name=get('first_name'), middle_name=get('middle_name'), last_name=get('last_name'),
            official_email=email, personal_email=get('personal_email').lower(), mobile=plan['mobile'],
            alternate_mobile=plan.get('alternate_mobile') or '', gender=get('gender').upper(),
            date_of_birth=dates['date_of_birth'], joining_date=dates['joining_date'],
            blood_group=get('blood_group').upper(), marital_status=get('marital_status').lower() or 'single',
            religion=get('religion'), nationality=get('nationality') or 'Indian',
            current_address=get('current_address'), permanent_address=get('permanent_address'),
            city=get('city'), state=get('state'), pincode=re.sub(r'\s', '', get('pincode')),
            department=plan['department'], designation=plan['designation'], location=plan['location'],
            cost_center=plan['cost_center'], employment_type=get('employment_type').lower() or 'permanent',
            probation_end_date=dates.get('probation_end_date'), confirmation_date=dates.get('confirmation_date'),
        )
        sections = plan['filled_sections']
        if 'statutory' in sections:
            EmployeeStatutory.objects.create(
                employee=employee, pan_number=re.sub(r'\s', '', get('pan_number')).upper(),
                aadhaar_number=re.sub(r'\D', '', get('aadhaar_number')), uan_number=re.sub(r'\D', '', get('uan_number')),
                pf_number=get('pf_number'), esi_number=get('esi_number'),
                is_pf_applicable=plan['pf_applicable'], is_esi_applicable=plan['esi_applicable'], is_pt_applicable=plan['pt_applicable'],
            )
            if get('tax_regime'):
                TaxDeclaration.objects.create(employee=employee, financial_year=financial_year_for(timezone.localdate()), regime=get('tax_regime').lower())
        if 'bank' in sections:
            bank = EmployeeBank.objects.create(
                employee=employee, bank_name=get('bank_name'), account_number=re.sub(r'\s', '', get('account_number')),
                ifsc_code=re.sub(r'\s', '', get('ifsc_code')).upper(), account_type=get('account_type').lower() or 'savings',
                branch_name=get('branch_name'), is_primary=True,
            )
            if plan['bank_verified']:
                verify_bank_account(bank)
        if plan.get('salary'):
            salary = plan['salary']
            amounts = salary['amounts']
            values = {
                'ctc': amounts['annual_ctc'], 'monthly_ctc': salary['monthly_ctc'], 'gross_salary': salary['gross'],
                **{model_field: amounts.get(column) or Decimal('0') for column, model_field in SALARY_AMOUNTS.items()},
                'effective_from': dates.get('salary_effective_from') or dates['joining_date'], 'effective_to': None,
                'salary_structure_id': salary['structure'].pk, 'salary_type': 'monthly',
                'revision_reason': 'Initial salary (complete employee upload)', 'is_active': True,
            }
            create_revision(employee, values, uploader)
        if 'emergency' in sections:
            EmergencyContact.objects.create(
                employee=employee, name=get('emergency_contact_name'), phone=plan['emergency_contact_phone'],
                relationship=get('emergency_contact_relationship').lower(), is_primary=True,
            )
        if plan['shift']:
            EmployeeShiftAssignment.objects.create(employee=employee, shift=plan['shift'], effective_from=dates['joining_date'], assigned_by=uploader)
        for leave_type, days in plan['leave'].items():
            LeaveBalance.objects.create(employee=employee, leave_type=leave_type, year=year, entitled_days=days)
        by_code[code] = employee
        created.append({'employee': employee, 'password': password, 'row': plan['row'],
                        'sections': sorted(section for section in sections if section not in ALWAYS)})

    # Second pass: reporting managers (they may be later rows of the same file).
    existing = {}
    codes = {plan['manager_code'] for plan in plans if plan['manager_code']} - set(by_code)
    if codes:
        for employee in Employee.objects.all().only('pk', 'employee_code', 'employee_id'):
            for value in (employee.employee_code, employee.employee_id):
                if value and value.upper() in codes:
                    existing[value.upper()] = employee
    for plan, item in zip(plans, created):
        if plan['manager_code']:
            item['employee'].reporting_manager = by_code.get(plan['manager_code']) or existing[plan['manager_code']]
            item['employee'].save(update_fields=['reporting_manager'])
    return created
