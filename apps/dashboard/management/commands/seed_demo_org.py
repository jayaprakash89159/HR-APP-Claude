"""Create a small, realistic demo organisation that exercises every main module.

    python manage.py seed_demo_org

Creates one reporting manager and one employee who reports to them, plus the
organisation setup, attendance and leave history, a salary advance, and a
processed -> approved -> released payroll for last month, so payslips exist.
It also leaves items waiting for the manager (attendance, a missed-punch
request and a leave application) to demonstrate single-level approvals.

Passwords are generated and printed once unless --manager-password /
--employee-password are given. The command refuses to run twice.
"""
import random
import secrets
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

MANAGER_EMAIL = 'manager@worksphere.hr'
EMPLOYEE_EMAIL = 'employee@worksphere.hr'


class Command(BaseCommand):
    help = 'Create a demo organisation with one manager (approver) and one employee.'

    def add_arguments(self, parser):
        parser.add_argument('--manager-password')
        parser.add_argument('--employee-password')

    def handle(self, *args, **options):
        from apps.authentication.models import User
        if User.objects.filter(email__in=(MANAGER_EMAIL, EMPLOYEE_EMAIL)).exists():
            raise CommandError('Demo users already exist; nothing was changed.')
        self.rng = random.Random(2026)
        self.today = timezone.localdate()
        self.admin = User.objects.filter(role='super_admin').order_by('date_joined').first()
        passwords = {
            MANAGER_EMAIL: options['manager_password'] or self._password(),
            EMPLOYEE_EMAIL: options['employee_password'] or self._password(),
        }
        with transaction.atomic():
            self._org()
            self._leave_setup()
            self._people(passwords)
            self._payroll_setup()
            self._history()
            self._pending_for_manager()
        payroll = self._run_last_month_payroll()

        line = '-' * 64
        self.stdout.write(self.style.SUCCESS('Demo organisation created.'))
        self.stdout.write(line)
        self.stdout.write(f'  Approver (manager): {MANAGER_EMAIL:<26} password: {passwords[MANAGER_EMAIL]}')
        self.stdout.write(f'  Employee          : {EMPLOYEE_EMAIL:<26} password: {passwords[EMPLOYEE_EMAIL]}')
        self.stdout.write(line)
        self.stdout.write(f'  Payroll {payroll}')
        self.stdout.write('  Waiting for the manager: 2 attendance days, 1 missed-punch request, 1 leave.')

    # ── setup ───────────────────────────────────────────────────────────
    def _password(self):
        return f'Demo-{secrets.token_urlsafe(9)}'

    def _org(self):
        from apps.employees.models import CostCenter, Department, Designation, Location
        from apps.shifts.models import Shift
        self.location, _ = Location.objects.get_or_create(code='HYD', defaults=dict(
            name='Hyderabad Office', address='HITEC City, Madhapur', city='Hyderabad', state='Telangana',
            country='India', pincode='500081', latitude=Decimal('17.4474'), longitude=Decimal('78.3762'),
            geo_fence_radius=300))
        self.depts = {}
        for code, name in (('ENG', 'Engineering'), ('HR', 'Human Resources'), ('FIN', 'Finance'), ('OPS', 'Operations')):
            self.depts[code], _ = Department.objects.get_or_create(code=code, defaults={'name': name})
        self.desig = {}
        for name, dept, grade, level in (('Engineering Manager', 'ENG', 'M1', 5), ('Software Engineer', 'ENG', 'E2', 2),
                                         ('HR Executive', 'HR', 'E2', 2), ('Accountant', 'FIN', 'E2', 2)):
            self.desig[name], _ = Designation.objects.get_or_create(
                name=name, department=self.depts[dept], defaults={'grade': grade, 'level': level})
        self.cost_center, _ = CostCenter.objects.get_or_create(
            code='CC-TECH', defaults={'name': 'Technology', 'department': self.depts['ENG']})
        self.shift, _ = Shift.objects.get_or_create(code='GEN', defaults=dict(
            name='General Shift', shift_type='general', start_time=time(9, 30), end_time=time(18, 30),
            working_days=[0, 1, 2, 3, 4], week_off_days=[5, 6], grace_period_minutes=15,
            full_day_hours=Decimal('8'), minimum_hours=Decimal('4')))

    def _leave_setup(self):
        from apps.leave_management.models import HolidayCalendar, LeaveType
        year = self.today.year
        for name, day in (('Republic Day', date(year, 1, 26)), ('Independence Day', date(year, 8, 15)),
                          ('Gandhi Jayanti', date(year, 10, 2)), ('Dussehra', date(year, 10, 20)),
                          ('Diwali', date(year, 11, 8)), ('Christmas', date(year, 12, 25))):
            HolidayCalendar.objects.get_or_create(date=day, defaults={'name': name, 'holiday_type': 'national', 'year': year})
        self.leave_types = {}
        for spec in (
            {'name': 'Casual Leave', 'code': 'CL', 'category': 'casual', 'days_allowed_per_year': 12, 'allow_half_day': True, 'is_paid': True},
            {'name': 'Sick Leave', 'code': 'SL', 'category': 'sick', 'days_allowed_per_year': 10, 'allow_half_day': True, 'is_paid': True},
            {'name': 'Earned Leave', 'code': 'EL', 'category': 'earned', 'days_allowed_per_year': 15, 'allow_half_day': False, 'is_paid': True, 'is_encashable': True},
            {'name': 'Loss Of Pay', 'code': 'LOP', 'category': 'loss_of_pay', 'days_allowed_per_year': 30, 'allow_half_day': True, 'is_paid': False},
        ):
            self.leave_types[spec['code']], _ = LeaveType.objects.get_or_create(code=spec['code'], defaults=spec)

    def _people(self, passwords):
        from apps.authentication.models import User
        from apps.employees.models import EmergencyContact, Employee, EmployeeBank, EmployeeStatutory
        from apps.leave_management.models import LeaveBalance
        from apps.shifts.models import EmployeeShiftAssignment

        def person(email, role, code, first, last, gender, dob, joined, designation, manager, pan, account):
            user = User.objects.create_user(email=email, password=passwords[email], role=role)
            employee = Employee.objects.create(
                user=user, employee_id=code, employee_code=code, first_name=first, last_name=last,
                official_email=email, mobile=f'98480{self.rng.randint(10000, 99999)}', gender=gender,
                date_of_birth=dob, joining_date=joined, department=self.depts['ENG'], designation=self.desig[designation],
                location=self.location, cost_center=self.cost_center, reporting_manager=manager, status='active')
            EmployeeStatutory.objects.create(employee=employee, pan_number=pan, uan_number=f'1002{self.rng.randint(10**7, 10**8 - 1)}',
                                             is_pf_applicable=True, is_esi_applicable=False, is_pt_applicable=True)
            EmployeeBank.objects.create(employee=employee, bank_name='HDFC Bank', account_number=account,
                                        ifsc_code='HDFC0001234', branch_name='HITEC City', is_primary=True, is_verified=True)
            EmergencyContact.objects.create(employee=employee, name=f'{first} {last} (family)',
                                            relationship='spouse' if role == 'manager' else 'parent', phone='9848000001')
            EmployeeShiftAssignment.objects.create(employee=employee, shift=self.shift, effective_from=joined,
                                                   assigned_by=self.admin)
            for code, days in (('CL', 12), ('SL', 10), ('EL', 15)):
                LeaveBalance.objects.create(employee=employee, leave_type=self.leave_types[code], year=self.today.year,
                                            entitled_days=Decimal(days))
            return employee

        self.manager = person(MANAGER_EMAIL, 'manager', 'EMP101', 'Priya', 'Nair', 'F', date(1988, 8, 20),
                              date(2021, 3, 15), 'Engineering Manager', None, 'ABCPN1234D', '50100123450001')
        self.employee = person(EMPLOYEE_EMAIL, 'employee', 'EMP102', 'Rahul', 'Kumar', 'M', date(1996, 11, 25),
                               date(2024, 6, 3), 'Software Engineer', self.manager, 'ABCPK5678E', '50100123450002')

    def _payroll_setup(self):
        from apps.payroll.models import EmployeeSalary, LoanRecord, SalaryComponent, SalaryStructure
        components = []
        for code, name in (('BASIC', 'Basic'), ('HRA', 'House Rent Allowance'), ('SPEC', 'Special Allowance')):
            component, _ = SalaryComponent.objects.get_or_create(code=code, defaults={
                'name': name, 'component_type': 'earning', 'calculation_type': 'fixed', 'is_taxable': True,
                'is_pf_applicable': code == 'BASIC'})
            components.append(component)
        structure, created = SalaryStructure.objects.get_or_create(code='STD', defaults={'name': 'Standard CTC'})
        if created:
            for order, component in enumerate(components):
                structure.components.create(component=component, display_order=order)
        fy_start = date(self.today.year if self.today.month >= 4 else self.today.year - 1, 4, 1)
        for employee, basic, hra, special in ((self.manager, 50000, 20000, 30000), (self.employee, 25000, 10000, 15000)):
            gross = Decimal(basic + hra + special)
            EmployeeSalary.objects.create(
                employee=employee, salary_structure=structure, ctc=gross * 12, monthly_ctc=gross,
                basic=Decimal(basic), hra=Decimal(hra), special_allowance=Decimal(special), gross_salary=gross,
                effective_from=fy_start, revision_reason='Annual appraisal', revised_by=self.admin)
        last_month_start = (self.today.replace(day=1) - timedelta(days=1)).replace(day=1)
        LoanRecord.objects.create(
            employee=self.employee, loan_type='advance', loan_amount=Decimal('10000'), outstanding_amount=Decimal('10000'),
            monthly_installment=Decimal('2500'), disbursed_date=last_month_start - timedelta(days=5),
            start_deduction_month=last_month_start, reason='Salary advance for relocation', status='active')

    # ── history ─────────────────────────────────────────────────────────
    def _history(self):
        """Approved attendance from the start of last month to yesterday, with an
        approved 2-day casual leave and a half day for the employee."""
        from apps.leave_management.models import LeaveApplication, LeaveBalance
        from apps.payroll.services.policy import employee_working_dates
        start = (self.today.replace(day=1) - timedelta(days=1)).replace(day=1)
        end = self.today - timedelta(days=1)
        working, _ = employee_working_dates(self.employee, start, end)
        leave_days = working[7:9]
        self.half_day = working[13]
        self.pending_days = working[-2:]
        self.missed_punch_day = working[-5]

        leave = LeaveApplication.objects.create(
            employee=self.employee, leave_type=self.leave_types['CL'], from_date=leave_days[0], to_date=leave_days[-1],
            total_days=Decimal(len(leave_days)), reason='Family function', status='approved',
            manager_status='approved', manager_reviewed_by=self.manager.user,
            manager_reviewed_at=timezone.make_aware(datetime.combine(leave_days[0] - timedelta(days=3), time(11))))
        LeaveBalance.objects.filter(employee=self.employee, leave_type=self.leave_types['CL'],
                                    year=leave.from_date.year).update(availed=leave.total_days)

        for employee, approver in ((self.manager, self.admin), (self.employee, self.manager.user)):
            days, _ = employee_working_dates(employee, start, end)
            for day in days:
                if employee == self.employee and (day in leave_days or day in self.pending_days or day == self.missed_punch_day):
                    continue
                status, hours = ('half_day', 4.5) if (employee == self.employee and day == self.half_day) else ('present', None)
                self._attendance(employee, day, status, approved_by=approver, hours=hours)

    def _attendance(self, employee, day, status, approved_by=None, hours=None):
        from apps.attendance.models import Attendance
        clock_in = timezone.make_aware(datetime.combine(day, time(9, 0))) + timedelta(minutes=self.rng.randint(15, 40))
        worked = hours or self.rng.uniform(8.6, 9.3)
        clock_out = clock_in + timedelta(hours=worked)
        minutes = int(worked * 60)
        approved = approved_by is not None
        return Attendance.objects.create(
            employee=employee, date=day, shift=self.shift, status=status, clock_in=clock_in, clock_out=clock_out,
            total_working_minutes=minutes, effective_working_minutes=minutes,
            clock_in_source='mobile', clock_out_source='mobile',
            clock_in_latitude=self.location.latitude, clock_in_longitude=self.location.longitude,
            approval_status='approved' if approved else 'pending',
            approved_by=approved_by, approved_at=clock_out + timedelta(hours=2) if approved else None)

    def _pending_for_manager(self):
        from apps.attendance.models import Attendance
        from apps.leave_management.models import LeaveApplication
        from apps.workflow.models import SwipeRequest
        for day in self.pending_days:
            self._attendance(self.employee, day, 'present')
        missed = Attendance.objects.create(employee=self.employee, date=self.missed_punch_day, shift=self.shift,
                                           status='absent', approval_status='pending')
        SwipeRequest.objects.create(
            employee=self.employee, attendance=missed, request_type='both', status='pending', current_level=1,
            requested_in=timezone.make_aware(datetime.combine(self.missed_punch_day, time(9, 25))),
            requested_out=timezone.make_aware(datetime.combine(self.missed_punch_day, time(18, 40))),
            reason='Phone battery died; forgot to punch in and out.', current_approver=self.manager.user)
        start = self.today + timedelta(days=7)
        while start.weekday() != 0:
            start += timedelta(days=1)
        LeaveApplication.objects.create(
            employee=self.employee, leave_type=self.leave_types['CL'], from_date=start, to_date=start + timedelta(days=1),
            total_days=Decimal('2'), reason='Travelling home for a family event', status='pending')

    def _run_last_month_payroll(self):
        from apps.payroll.models import PayrollPeriod
        from apps.payroll.services.adjustments import apply_loan_repayments
        from apps.payroll.services.calculator import process_payroll_period
        start = (self.today.replace(day=1) - timedelta(days=1)).replace(day=1)
        end = self.today.replace(day=1) - timedelta(days=1)
        period = PayrollPeriod.objects.create(name=start.strftime('%B %Y'), month=start.month, year=start.year,
                                              from_date=start, to_date=end, status='processing')
        process_payroll_period(period.id, self.admin)
        with transaction.atomic():
            period.refresh_from_db()
            now = timezone.now()
            period.status, period.approved_at, period.approved_by = 'approved', now, self.admin
            period.save()
            period.payslips.filter(status='generated').update(status='approved')
            apply_loan_repayments(period)
            period.status, period.released_at, period.released_by = 'released', now, self.admin
            period.save()
            period.payslips.filter(status='approved').update(
                status='released', released_at=now, released_by=self.admin, payment_date=end,
                payment_mode='bank_transfer', bank_reference=f'NEFT{end:%Y%m%d}')
        nets = ', '.join(f'{p.employee.first_name} net Rs {p.net_salary:,.2f}' for p in period.payslips.select_related('employee'))
        return f'{period.name} released ({nets}).'
