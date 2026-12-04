"""Bulk upload of employee salaries (CSV / Excel)."""
import csv
import datetime
import io
from decimal import Decimal

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from openpyxl import load_workbook

from apps.authentication.models import User
from apps.employees.models import Department, Designation, Employee, Location
from apps.payroll.models import EmployeeSalary, SalaryStructure

URL = '/manage/payroll/employee-salaries/bulk-upload/'
HEADER = ['employee_code*', 'salary_structure_code*', 'effective_from*', 'gross_salary*', 'basic*',
          'hra', 'special_allowance', 'conveyance_allowance', 'revision_reason']


class SalaryUploadTests(TestCase):
    def setUp(self):
        cache.clear()
        dept = Department.objects.create(name='Engineering', code='ENG')
        desig = Designation.objects.create(name='Engineer', department=dept)
        loc = Location.objects.create(name='HQ', code='HYD', address='x', city='Hyderabad', state='Telangana',
                                      pincode='500001')
        self.structure = SalaryStructure.objects.create(name='Standard', code='STD')
        self.hr = User.objects.create_user(email='hr@example.com', password='Str0ng!Passw0rd', role='hr_admin')

        def employee(code, user=None):
            return Employee.objects.create(
                user=user, employee_id=code, employee_code=code, first_name=code, last_name='Test',
                official_email=f'{code.lower()}@example.com', mobile='9000000000', gender='M',
                date_of_birth=datetime.date(1990, 1, 1), joining_date=datetime.date(2025, 1, 1),
                department=dept, designation=desig, location=loc)
        self.a, self.b = employee('EMP1'), employee('EMP2')
        self.own = employee('EMP9', user=self.hr)
        self.old = EmployeeSalary.objects.create(
            employee=self.a, salary_structure=self.structure, ctc=Decimal('240000'), monthly_ctc=Decimal('20000'),
            basic=Decimal('10000'), hra=Decimal('4000'), special_allowance=Decimal('6000'),
            gross_salary=Decimal('20000'), effective_from=datetime.date(2025, 1, 1))
        self.client.force_login(self.hr)

    def upload(self, rows, action='import', header=HEADER):
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(header)
        writer.writerows(rows)
        file = SimpleUploadedFile('salaries.csv', out.getvalue().encode('utf-8'), content_type='text/csv')
        return self.client.post(URL, {'file': file, 'action': action})

    def test_revision_and_first_salary(self):
        r = self.upload([
            ['emp1', 'STD', '01-12-2026', '25000', '12500', '5000', '', '1600', 'Increment'],
            ['EMP2', 'std', '2026-12-01', '18000', '9000', '3600', '5400', '', ''],
        ])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.context['saved']), 2)
        self.old.refresh_from_db()
        self.assertEqual(self.old.effective_to, datetime.date(2026, 11, 30))
        new = EmployeeSalary.objects.get(employee=self.a, effective_from=datetime.date(2026, 12, 1))
        self.assertEqual(new.special_allowance, Decimal('5900.00'))   # 25000 - 12500 - 5000 - 1600
        self.assertEqual(new.monthly_ctc, Decimal('25000.00'))
        self.assertEqual(new.ctc, Decimal('300000.00'))
        self.assertEqual(new.revised_by, self.hr)
        self.assertTrue(EmployeeSalary.objects.filter(employee=self.b, gross_salary=Decimal('18000')).exists())

    def test_check_only_saves_nothing(self):
        r = self.upload([['EMP2', 'STD', '2026-12-01', '18000', '9000', '', '', '', '']], action='check')
        self.assertEqual(len(r.context['plans']), 1)
        self.assertNotIn('saved', r.context)
        self.assertFalse(EmployeeSalary.objects.filter(employee=self.b).exists())

    def test_all_or_nothing_with_problems(self):
        r = self.upload([
            ['EMP2', 'STD', '2026-12-01', '18000', '9000', '', '', '', ''],          # fine
            ['NOPE', 'STD', '2026-12-01', '18000', '9000', '', '', '', ''],          # unknown employee
            ['EMP1', 'XXX', 'tomorrow', '18000', '9000', '', '', '', ''],            # bad structure and date
            ['EMP9', 'STD', '2026-12-01', '18000', '9000', '', '', '', ''],          # own salary
            ['EMP2', 'STD', '2026-12-01', '18000', '9000', '', '', '', ''],          # same employee twice
        ])
        columns = [(p.row, p.column) for p in r.context['problems']]
        self.assertIn((3, 'employee_code'), columns)
        self.assertIn((4, 'salary_structure_code'), columns)
        self.assertIn((4, 'effective_from'), columns)
        self.assertIn((5, 'employee_code'), columns)
        self.assertIn((6, 'employee_code'), columns)
        self.assertFalse(EmployeeSalary.objects.filter(employee=self.b).exists())
        self.assertEqual(EmployeeSalary.objects.count(), 1)

    def test_amount_and_date_rules(self):
        r = self.upload([
            ['EMP1', 'STD', '2024-12-01', '18000', '9000', '', '', '', ''],          # starts before existing salary
            ['EMP2', 'STD', '2026-12-01', '18000', '20000', '', '', '', ''],         # basic more than gross
        ])
        columns = [(p.row, p.column) for p in r.context['problems']]
        self.assertIn((2, 'effective_from'), columns)
        self.assertIn((3, 'basic'), columns)
        r = self.upload([['EMP2', 'STD', '2026-12-01', '18000', '9000', '1000', '1000', '', '']])
        self.assertEqual([p.column for p in r.context['problems']], ['gross_salary'])  # parts != gross

    def test_missing_mandatory_column(self):
        r = self.upload([['EMP2', 'STD', '2026-12-01', '18000']], header=HEADER[:4])
        self.assertIn('basic*', r.context['file_error'])

    def test_xlsx_template_lists_employees_and_reimports(self):
        r = self.client.get(URL + 'template.xlsx')
        self.assertEqual(r.status_code, 200)
        book = load_workbook(io.BytesIO(r.content))
        sheet = book['Salaries']
        rows = {row[0]: row for row in sheet.iter_rows(min_row=2, values_only=True)}
        self.assertIn('EMP1', rows)
        self.assertEqual(rows['EMP1'][4], 20000)          # current gross pre-filled
        header = [c.value for c in sheet[1]]
        for row in sheet.iter_rows(min_row=2):
            row[header.index('effective_from*')].value = '2027-01-01'
        out = io.BytesIO()
        book.save(out)
        file = SimpleUploadedFile('s.xlsx', out.getvalue())
        r = self.client.post(URL, {'file': file, 'action': 'check'})
        # EMP2 / EMP9 have no amounts in the template; EMP9 is also the uploader
        problem_codes = {p.name for p in r.context['problems']}
        self.assertNotIn('EMP1', {p.name for p in r.context['problems'] if p.row == 2})
        self.assertTrue(problem_codes)

    def test_employees_cannot_open_page(self):
        user = User.objects.create_user(email='e@example.com', password='Str0ng!Passw0rd', role='employee')
        self.client.force_login(user)
        self.assertEqual(self.client.get(URL).status_code, 403)

    def test_list_page_links_to_upload(self):
        r = self.client.get('/manage/payroll/employee-salaries/')
        self.assertContains(r, URL)
