import os
import sys
from pathlib import Path
from datetime import date, timedelta, datetime, time
from decimal import Decimal

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import django

django.setup()

from django.utils import timezone
from django.db.models import Q

from apps.authentication.models import User
from apps.employees.models import Department, Designation, Location, Employee, EmployeeStatutory
from apps.leave_management.models import LeaveType, LeaveApplication
from apps.attendance.models import Attendance
from apps.payroll.models import (
    SalaryStructure,
    SalaryComponent,
    SalaryStructureComponent,
    EmployeeSalary,
    PayrollPeriod,
)
from apps.payroll.services.calculator import process_payroll_period

admin_user = User.objects.get(email='admin@worksphere.hr')
email = 'ashok@worksphere.hr'
password = 'Ashok@123'

user, created = User.objects.get_or_create(email=email, defaults={'role': 'employee', 'is_active': True})
if created:
    user.set_password(password)
    user.save()

loc = Location.objects.get(code='HO')
dep = Department.objects.get(code='ENG')
desig = Designation.objects.get(name='Software Engineer')
manager = Employee.objects.filter(status='active').exclude(employee_code='EMP101').order_by('employee_code').first()

emp, _ = Employee.objects.update_or_create(
    employee_code='EMP101',
    defaults={
        'user': user,
        'employee_id': 'WS-101',
        'first_name': 'Ashok',
        'middle_name': '',
        'last_name': 'Kumar',
        'official_email': email,
        'personal_email': 'ashok.personal@gmail.com',
        'mobile': '9876543210',
        'alternate_mobile': '',
        'gender': 'M',
        'date_of_birth': date(1992, 4, 10),
        'joining_date': date(2024, 6, 1),
        'department': dep,
        'designation': desig,
        'reporting_manager': manager,
        'location': loc,
        'city': 'Bangalore',
        'state': 'Karnataka',
        'country': 'India',
        'pincode': '560068',
        'current_address': '12, 3rd Cross, Whitefield, Bangalore',
        'permanent_address': '12, 3rd Cross, Whitefield, Bangalore',
        'status': 'active',
        'employment_type': 'permanent',
    }
)
EmployeeStatutory.objects.update_or_create(
    employee=emp,
    defaults={
        'pan_number': 'ABCDE1234F',
        'aadhaar_number': '123456789012',
        'uan_number': '100012345678',
        'is_pf_applicable': True,
        'is_esi_applicable': False,
        'is_pt_applicable': True,
    },
)

structure, _ = SalaryStructure.objects.get_or_create(
    code='STD-ASHOK',
    defaults={'name': 'Ashok Standard Salary', 'description': 'Sample monthly pay structure'},
)

components = [
    ('BASIC', 'Basic Salary', 'earning', 'fixed', Decimal('20000')),
    ('HRA', 'House Rent Allowance', 'earning', 'fixed', Decimal('8000')),
    ('SPEC', 'Special Allowance', 'earning', 'fixed', Decimal('5000')),
    ('MED', 'Medical Allowance', 'earning', 'fixed', Decimal('2000')),
    ('CONV', 'Conveyance Allowance', 'earning', 'fixed', Decimal('2000')),
]
for idx, (code, name, ctype, calc, amount) in enumerate(components, start=1):
    comp, _ = SalaryComponent.objects.get_or_create(
        code=code,
        defaults={
            'name': name,
            'component_type': ctype,
            'calculation_type': calc,
            'fixed_amount': amount,
            'is_taxable': True,
            'is_active': True,
            'display_order': idx,
        },
    )
    SalaryStructureComponent.objects.get_or_create(
        salary_structure=structure,
        component=comp,
        defaults={'display_order': idx, 'is_active': True},
    )

base_structure, _ = SalaryStructure.objects.get_or_create(
    code='STD-BASE',
    defaults={'name': 'Standard Monthly Salary', 'description': 'Base monthly salary template'},
)
for idx, (code, name, ctype, calc, amount) in enumerate(components, start=1):
    comp, _ = SalaryComponent.objects.get_or_create(
        code=code,
        defaults={
            'name': name,
            'component_type': ctype,
            'calculation_type': calc,
            'fixed_amount': amount,
            'is_taxable': True,
            'is_active': True,
            'display_order': idx,
        },
    )
    SalaryStructureComponent.objects.get_or_create(
        salary_structure=base_structure,
        component=comp,
        defaults={'display_order': idx, 'is_active': True},
    )

current_month = date.today().replace(day=1)
last_month = current_month - timedelta(days=1)
month_start = date(last_month.year, last_month.month, 1)
month_end = last_month

for employee in Employee.objects.filter(status='active'):
    base_amount = Decimal('40000.00') if employee.employee_code != 'EMP101' else Decimal('50000.00')
    salary_structure = base_structure if employee.employee_code != 'EMP101' else structure

    EmployeeSalary.objects.update_or_create(
        employee=employee,
        effective_from=month_start,
        defaults={
            'salary_structure': salary_structure,
            'ctc': base_amount * Decimal('12'),
            'monthly_ctc': base_amount,
            'basic': base_amount * Decimal('0.40'),
            'hra': base_amount * Decimal('0.20'),
            'special_allowance': base_amount * Decimal('0.15'),
            'medical_allowance': base_amount * Decimal('0.05'),
            'conveyance_allowance': base_amount * Decimal('0.05'),
            'other_allowances': Decimal('0.00'),
            'gross_salary': base_amount,
            'salary_type': 'monthly',
            'revision_reason': 'Auto-created base salary for active employee',
            'is_active': True,
            'revised_by': admin_user,
        },
    )

EmployeeSalary.objects.update_or_create(
    employee=emp,
    effective_from=month_start,
    defaults={
        'salary_structure': structure,
        'ctc': Decimal('600000.00'),
        'monthly_ctc': Decimal('50000.00'),
        'basic': Decimal('20000.00'),
        'hra': Decimal('8000.00'),
        'special_allowance': Decimal('5000.00'),
        'medical_allowance': Decimal('2000.00'),
        'conveyance_allowance': Decimal('2000.00'),
        'other_allowances': Decimal('0.00'),
        'gross_salary': Decimal('35000.00'),
        'salary_type': 'monthly',
        'revision_reason': 'Initial salary setup for Ashok',
        'is_active': True,
        'revised_by': admin_user,
    },
)
workdays = []
for i in range((month_end - month_start).days + 1):
    d = month_start + timedelta(days=i)
    if d.weekday() < 5:
        workdays.append(d)

present_dates = workdays[:20]
sick_dates = workdays[20:22]

for d in present_dates:
    Attendance.objects.update_or_create(
        employee=emp,
        date=d,
        defaults={
            'status': 'present',
            'clock_in': timezone.make_aware(datetime.combine(d, time(9, 0))),
            'clock_out': timezone.make_aware(datetime.combine(d, time(18, 0))),
            'total_working_minutes': 540,
            'effective_working_minutes': 540,
            'approval_status': 'approved',
            'approved_by': admin_user,
            'approved_at': timezone.now(),
            'clock_in_source': 'mobile',
            'clock_out_source': 'mobile',
        },
    )

for d in sick_dates:
    Attendance.objects.update_or_create(
        employee=emp,
        date=d,
        defaults={
            'status': 'leave',
            'approval_status': 'approved',
            'approved_by': admin_user,
            'approved_at': timezone.now(),
        },
    )

leave_type = LeaveType.objects.get(code='SL')
LeaveApplication.objects.update_or_create(
    employee=emp,
    from_date=sick_dates[0],
    to_date=sick_dates[-1],
    defaults={
        'application_number': 'LA' + month_start.strftime('%Y%m') + emp.employee_code,
        'leave_type': leave_type,
        'total_days': Decimal('2.0'),
        'reason': 'Sick leave for recovery',
        'status': 'approved',
        'manager_status': 'approved',
        'manager_reviewed_by': admin_user,
        'manager_reviewed_at': timezone.now(),
        'manager_remarks': 'Approved',
        'hr_status': 'approved',
        'hr_reviewed_by': admin_user,
        'hr_reviewed_at': timezone.now(),
        'hr_remarks': 'Approved',
        'current_approval_level': 2,
    },
)

period, _ = PayrollPeriod.objects.get_or_create(
    month=month_start.month,
    year=month_start.year,
    defaults={
        'name': 'Payroll ' + str(month_start.year) + '-' + str(month_start.month).zfill(2),
        'from_date': month_start,
        'to_date': month_end,
        'status': 'processing',
    },
)
if period.status != 'processing':
    period.status = 'processing'
    period.save(update_fields=['status'])

period = process_payroll_period(period.pk, admin_user)
ps = emp.payslips.filter(payroll_period=period).first()
if not ps:
    raise RuntimeError('Payslip was not generated for Ashok.')

ps.status = 'released'
ps.released_at = timezone.now()
ps.released_by = admin_user
ps.payment_date = month_end
ps.payment_mode = 'bank_transfer'
ps.bank_reference = 'AXIS-INV-0001'
ps.save(update_fields=['status', 'released_at', 'released_by', 'payment_date', 'payment_mode', 'bank_reference'])

period.status = 'released'
period.released_at = timezone.now()
period.released_by = admin_user
period.save(update_fields=['status', 'released_at', 'released_by'])

print('USER_EMAIL=' + email)
print('USER_PASSWORD=' + password)
print('EMPLOYEE_CODE=' + emp.employee_code)
print('PAYSIP_NUMBER=' + ps.payslip_number)
print('NET_SALARY=' + str(ps.net_salary))
print('DAYS_PRESENT=' + str(ps.days_present))
print('DAYS_LEAVE=' + str(ps.days_on_leave))
print('WORKING_DAYS=' + str(ps.total_working_days))
print('PAYROLL_PERIOD=' + period.name)
