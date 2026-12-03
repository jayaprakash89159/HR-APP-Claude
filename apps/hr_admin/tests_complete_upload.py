"""Complete employee upload: one CSV/Excel row creates a fully usable employee."""
import csv
import datetime
import io
from decimal import Decimal

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from openpyxl import load_workbook

from apps.authentication.models import User
from apps.employees.models import CostCenter, Department, Designation, Employee, Location
from apps.leave_management.models import LeaveBalance, LeaveType
from apps.payroll.models import EmployeeSalary, SalaryStructure, TaxDeclaration
from apps.shifts.models import Shift

URL = '/manage/employees/complete-upload/'


class CompleteUploadTests(TestCase):
    def setUp(self):
        cache.clear()
        self.eng = Department.objects.create(name='Engineering', code='ENG')
        self.ops = Department.objects.create(name='Operations', code='OPS')
        self.hq = Location.objects.create(name='HQ', code='HYD', address='Main St', city='Hyderabad', state='Telangana',
                                          country='India', pincode='500001', geo_fence_radius=200)
        Designation.objects.create(name='Site Engineer', department=self.eng, grade='G2', level=2)
        Designation.objects.create(name='Site Engineer', department=self.ops, grade='G3', level=2)  # same name, other dept
        CostCenter.objects.create(name='Projects', code='PRJ', department=self.eng)
        self.structure = SalaryStructure.objects.create(name='Standard', code='STD')
        Shift.objects.create(name='General', code='GEN', start_time='09:00', end_time='18:00')
        LeaveType.objects.create(name='Casual', code='CL', category='casual')
        LeaveType.objects.create(name='Sick', code='SL', category='sick')
        self.hr = User.objects.create_user(email='hr@example.com', password='Str0ng!Passw0rd', role='hr_admin')
        self.client.force_login(self.hr)

    def base_row(self, **extra):
        row = {
            'first_name*': 'Ravi', 'last_name*': 'Kumar', 'gender*': 'M', 'date_of_birth*': '14-05-1992',
            'mobile*': '+91 98765 43210', 'official_email*': 'ravi@company.com', 'joining_date*': '2026-12-01',
            'department_code*': 'eng', 'designation_name*': 'site engineer', 'location_code*': 'HYD',
        }
        row.update(extra)
        return row

    def upload(self, rows, action='import', name='employees.csv'):
        headers = []
        for row in rows:
            headers += [key for key in row if key not in headers]
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)
        file = SimpleUploadedFile(name, output.getvalue().encode('utf-8-sig'), content_type='text/csv')
        return self.client.post(URL, {'file': file, 'action': action})

    def full_row(self, **extra):
        return self.base_row(**{
            'employee_code': 'EMP2001', 'bank_name*': 'SBI', 'account_number*': '12345678901', 'ifsc_code*': 'sbin0001234',
            'bank_verified': 'Y', 'salary_structure_code*': 'STD', 'annual_ctc*': '600000', 'monthly_basic*': '25000',
            'monthly_hra': '10000', 'monthly_special_allowance': '15000', 'pan_number': 'abcpk1234f', 'uan_number': '100200300400',
            'pf_applicable': 'Y', 'esi_applicable': 'N', 'tax_regime': 'old', 'emergency_contact_name*': 'Lakshmi',
            'emergency_contact_relationship*': 'spouse', 'emergency_contact_phone*': '9123456780', 'shift_code': 'GEN',
            'leave_cl': '6', 'leave_sl': '4', 'cost_center_code': 'PRJ', **extra,
        })

    def test_one_row_creates_everything(self):
        response = self.upload([self.full_row()])
        self.assertContains(response, '1 employee imported')
        employee = Employee.objects.get(employee_code='EMP2001')
        self.assertEqual((employee.mobile, employee.date_of_birth, employee.designation.department.code),
                         ('9876543210', datetime.date(1992, 5, 14), 'ENG'))
        self.assertEqual(employee.cost_center.code, 'PRJ')
        user = employee.user
        self.assertTrue(user.must_change_password)
        self.assertEqual(user.role, 'employee')
        password = response.context['created'][0]['password']
        self.assertTrue(user.check_password(password))
        bank = employee.bank_accounts.get()
        self.assertEqual((bank.ifsc_code, bank.is_primary, bank.is_verified), ('SBIN0001234', True, True))
        salary = EmployeeSalary.objects.get(employee=employee)
        self.assertEqual((salary.ctc, salary.monthly_ctc, salary.gross_salary, salary.effective_from),
                         (Decimal('600000'), Decimal('50000.00'), Decimal('50000'), datetime.date(2026, 12, 1)))
        self.assertEqual((employee.statutory.pan_number, employee.statutory.is_esi_applicable), ('ABCPK1234F', False))
        self.assertEqual(TaxDeclaration.objects.get(employee=employee).regime, 'old')
        self.assertEqual(employee.emergency_contacts.get().relationship, 'spouse')
        self.assertEqual(employee.shift_assignments.get().shift.code, 'GEN')
        self.assertEqual({b.leave_type.code: b.entitled_days for b in LeaveBalance.objects.filter(employee=employee)},
                         {'CL': Decimal('6.0'), 'SL': Decimal('4.0')})

    def test_optional_sections_can_be_empty_but_are_complete_when_used(self):
        response = self.upload([self.base_row()])
        self.assertContains(response, '1 employee imported')
        employee = Employee.objects.get()
        self.assertFalse(employee.bank_accounts.exists())
        self.assertFalse(EmployeeSalary.objects.exists())
        self.assertTrue(employee.employee_code.startswith('EMP'))
        response = self.upload([self.base_row(**{'official_email*': 'b@company.com', 'bank_name*': 'SBI'})])
        self.assertContains(response, 'Nothing was imported')
        self.assertContains(response, 'account_number* is required because other bank columns are filled')
        self.assertContains(response, 'ifsc_code* is required')

    def test_all_or_nothing_and_clear_messages(self):
        good = self.full_row()
        bad = self.full_row(**{
            'employee_code': 'EMP2002', 'official_email*': 'not-an-email', 'ifsc_code*': 'SBIN001234',
            'pan_number': 'ABC123', 'designation_name*': 'Plumber', 'mobile*': '12345', 'gender*': 'X',
            'monthly_basic*': '60000', 'leave_cl': 'ten',
        })
        response = self.upload([good, bad])
        self.assertContains(response, 'Nothing was imported')
        for text in ('is not a valid email address', 'is not a valid IFSC', 'is not a valid PAN',
                     'is not a designation in department ENG', 'is not a 10-digit mobile number',
                     'is not allowed. Use one of: M, F, O', 'more than the monthly CTC', 'is not a number of days'):
            self.assertContains(response, text)
        self.assertFalse(Employee.objects.exists())
        self.assertFalse(User.objects.exclude(pk=self.hr.pk).exists())

    def test_duplicates_in_file_and_against_existing(self):
        self.upload([self.base_row()])
        response = self.upload([self.base_row(), self.base_row(**{'employee_code': 'X1'}), self.base_row(**{'employee_code': 'X1', 'official_email*': 'z@company.com'})])
        self.assertContains(response, 'ravi@company.com already has a WorkSphere login')
        self.assertContains(response, 'X1 is also used on row 3 of this file')

    def test_managers_from_same_file_and_unique_usernames(self):
        User.objects.create_user(email='ravi@other.com', password='Str0ng!Passw0rd')  # username "ravi" is taken
        rows = [
            self.base_row(**{'employee_code': 'E10', 'reporting_manager_code': 'E11'}),   # manager is a later row
            self.base_row(**{'employee_code': 'E11', 'official_email*': 'boss@company.com', 'first_name*': 'Boss'}),
        ]
        response = self.upload(rows)
        self.assertContains(response, '2 employees imported')
        self.assertEqual(Employee.objects.get(employee_code='E10').reporting_manager.employee_code, 'E11')
        self.assertEqual(User.objects.get(email='ravi@company.com').username, 'ravi2')
        response = self.upload([self.base_row(**{'official_email*': 'c@company.com', 'reporting_manager_code': 'NOPE'})])
        self.assertContains(response, 'is not an existing employee code or a code in this file')

    def test_admin_roles_need_super_admin(self):
        response = self.upload([self.base_row(**{'role': 'super_admin'})])
        self.assertContains(response, 'only a super admin can upload users')
        boss = User.objects.create_user(email='root@example.com', password='Str0ng!Passw0rd', role='super_admin')
        self.client.force_login(boss)
        self.assertContains(self.upload([self.base_row(**{'role': 'hr_executive'})]), '1 employee imported')

    def test_check_only_saves_nothing(self):
        response = self.upload([self.full_row()], action='check')
        self.assertContains(response, 'are correct')
        self.assertFalse(Employee.objects.exists())

    def test_templates_and_excel_upload(self):
        csv_text = self.client.get(URL + 'template.csv').content.decode('utf-8-sig')
        header = csv_text.splitlines()[0].split(',')
        self.assertIn('first_name*', header)
        self.assertIn('bank_name*', header)
        self.assertIn('pan_number', header)
        self.assertIn('leave_cl', header)
        xlsx = self.client.get(URL + 'template.xlsx')
        workbook = load_workbook(io.BytesIO(xlsx.content))
        self.assertEqual(workbook.sheetnames, ['Instructions', 'Employees', 'Lists'])
        sheet = workbook['Employees']
        headers = [cell.value for cell in sheet[1]]
        row = self.full_row()
        for key, value in row.items():
            sheet.cell(row=2, column=headers.index(key) + 1, value=value)
        sheet.cell(row=2, column=headers.index('date_of_birth*') + 1, value=datetime.datetime(1992, 5, 14))  # real Excel date
        output = io.BytesIO()
        workbook.save(output)
        file = SimpleUploadedFile('filled.xlsx', output.getvalue())
        response = self.client.post(URL, {'file': file, 'action': 'import'})
        self.assertContains(response, '1 employee imported')
        self.assertEqual(Employee.objects.get().date_of_birth, datetime.date(1992, 5, 14))

    def test_header_problems_and_permissions(self):
        response = self.upload([{'first_name*': 'A', 'colour': 'red'}])
        self.assertContains(response, 'Unknown column(s): colour')
        response = self.client.post(URL, {'file': SimpleUploadedFile('x.pdf', b'%PDF'), 'action': 'check'})
        self.assertContains(response, 'Upload a .csv or .xlsx file')
        payroll = User.objects.create_user(email='pay@example.com', password='Str0ng!Passw0rd', role='payroll_admin')
        self.client.force_login(payroll)
        self.assertEqual(self.client.get(URL).status_code, 403)
