"""Regression tests for statutory compliance, proration, adjustments, loans, tax and F&F."""
from datetime import date, time
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from apps.attendance.models import Attendance
from apps.authentication.models import User
from apps.employees.models import (
    CostCenter, Department, Designation, Employee, EmployeeExit, EmployeeStatutory, Location,
)
from apps.leave_management.models import HolidayCalendar, LeaveBalance, LeaveType
from apps.shifts.models import EmployeeShiftAssignment, Shift

from .models import (
    EmployeeSalary, IncomeTaxRegime, LoanRecord, PayrollAdjustment, PayrollPeriod, PayslipRecord,
    ProfessionalTaxSlab, SalaryStructure, StatutorySetting, TaxDeclaration, TaxDeclarationItem,
)
from .services.adjustments import apply_loan_repayments, refresh_revision_arrears
from .services.calculator import _calculate_employee, payroll_employees, process_payroll_period
from .services.compliance_exports import generate_24q, generate_esi_return, generate_form16_pdf, generate_pf_ecr
from .services.policy import employee_working_dates
from .services.settlement import compute_final_settlement
from .services.statutory import calculate_statutory
from .services.tax import tax_on_income, taxable_income

NEW_SLABS = [[400000, 0], [800000, 5], [1200000, 10], [1600000, 15], [2000000, 20], [2400000, 25], [None, 30]]
OLD_SLABS = [[250000, 0], [500000, 5], [1000000, 20], [None, 30]]


class ComplianceFixture(TestCase):
    def setUp(self):
        self.department = Department.objects.create(name='Engineering', code='ENG')
        self.location = Location.objects.create(name='Bengaluru', code='BLR', address='MG Road', city='Bengaluru',
                                                state='Karnataka', pincode='560001')
        self.other_location = Location.objects.create(name='Mumbai', code='BOM', address='BKC', city='Mumbai',
                                                      state='Maharashtra', pincode='400051')
        self.designation = Designation.objects.create(name='Engineer', department=self.department, grade='G1', level=1)
        self.cost_center = CostCenter.objects.create(name='Product', code='PC1', department=self.department)
        # Migration 0006 seeds default statutory config; replace it with this fixture's own.
        StatutorySetting.objects.all().delete()
        ProfessionalTaxSlab.objects.all().delete()
        IncomeTaxRegime.objects.all().delete()
        self.setting = StatutorySetting.objects.create(effective_from=date(2025, 4, 1))
        for low, high, monthly, feb in (('0', '24999.99', '0', None), ('25000', None, '200', '300')):
            ProfessionalTaxSlab.objects.create(state='Karnataka', min_monthly_gross=Decimal(low),
                                               max_monthly_gross=Decimal(high) if high else None,
                                               monthly_amount=Decimal(monthly),
                                               february_amount=Decimal(feb) if feb else None,
                                               effective_from=date(2025, 4, 1))
        for gender, low, high, amount in (('M', '0', '7500', '0'), ('M', '7500.01', None, '200'),
                                          ('F', '0', '25000', '0'), ('F', '25000.01', None, '200')):
            ProfessionalTaxSlab.objects.create(state='Maharashtra', gender=gender, min_monthly_gross=Decimal(low),
                                               max_monthly_gross=Decimal(high) if high else None,
                                               monthly_amount=Decimal(amount), effective_from=date(2025, 4, 1))
        for fy in ('2025-26', '2026-27'):
            IncomeTaxRegime.objects.create(financial_year=fy, regime='new', slabs=NEW_SLABS, standard_deduction=75000,
                                           rebate_income_limit=1200000, rebate_max=60000, rebate_marginal_relief=True)
            IncomeTaxRegime.objects.create(financial_year=fy, regime='old', slabs=OLD_SLABS, standard_deduction=50000,
                                           rebate_income_limit=500000, rebate_max=12500,
                                           deduction_limits={'80C': 150000, '80D': 25000, '24B': 200000})
        self.structure = SalaryStructure.objects.create(name='Standard', code='STD')
        self.payroll_user = User.objects.create_user(email='payroll@example.com', password='Str0ng!Passw0rd', role='payroll_admin')
        self.employee_user = User.objects.create_user(email='emp@example.com', password='Str0ng!Passw0rd', role='employee')
        self.employee = self.make_employee('E100', user=self.employee_user)

    def make_employee(self, code, joining=date(2020, 1, 1), user=None, location=None, gender='M', dob=date(1990, 1, 1),
                      basic='15000', hra='6000', special='9000', pan='ABCDE1234F', **extra):
        employee = Employee.objects.create(
            user=user, employee_id=code, employee_code=code, first_name=code, last_name='Test',
            official_email=f'{code.lower()}@example.com', mobile='9000000000', gender=gender, date_of_birth=dob,
            joining_date=joining, department=self.department, designation=self.designation,
            location=location or self.location, cost_center=self.cost_center, **extra,
        )
        EmployeeStatutory.objects.create(employee=employee, pan_number=pan, uan_number='100200300400',
                                         esi_number='1234567890')
        gross = Decimal(basic) + Decimal(hra) + Decimal(special)
        EmployeeSalary.objects.create(employee=employee, salary_structure=self.structure, ctc=gross * 12,
                                      monthly_ctc=gross, basic=Decimal(basic), hra=Decimal(hra),
                                      special_allowance=Decimal(special), gross_salary=gross,
                                      effective_from=date(2020, 1, 1))
        return Employee.objects.select_related('location', 'statutory').get(id=employee.id)

    def period(self, year=2026, month=9):
        from calendar import monthrange
        return PayrollPeriod.objects.get_or_create(
            month=month, year=year,
            defaults={'name': f'{year}-{month:02d}', 'from_date': date(year, month, 1),
                      'to_date': date(year, month, monthrange(year, month)[1])})[0]

    def mark_present(self, employee, period, dates=None):
        working, _ = employee_working_dates(employee, period.from_date, period.to_date)
        for day in dates if dates is not None else working:
            Attendance.objects.create(employee=employee, date=day, status='present', approval_status='approved')
        return working

    def calculate(self, employee, period):
        salary = EmployeeSalary.objects.filter(employee=employee).order_by('-effective_from').first()
        return _calculate_employee(employee, salary, period, setting=StatutorySetting.objects.first())


class ProrationAndCalendarTests(ComplianceFixture):
    def test_mid_month_joiner_is_prorated_without_lop(self):
        period = self.period()
        joiner = self.make_employee('E101', joining=date(2026, 9, 16))
        working, _ = employee_working_dates(joiner, period.from_date, period.to_date)
        employed = [d for d in working if d >= date(2026, 9, 16)]
        self.mark_present(joiner, period, employed)

        result = self.calculate(joiner, period)
        self.assertEqual(result['days_lop'], Decimal('0'))
        self.assertEqual(result['days_absent'], Decimal('0'))
        expected_basic = (Decimal('15000') * len(employed) / len(working)).quantize(Decimal('0.01'))
        self.assertEqual(result['basic'], expected_basic)

    def test_leavers_are_included_until_last_working_day(self):
        period = self.period()
        leaver = self.make_employee('E102', status='resigned', last_working_day=date(2026, 9, 10))
        gone = self.make_employee('E103', status='resigned', last_working_day=date(2026, 8, 31))
        ids = set(payroll_employees(period).values_list('id', flat=True))
        self.assertIn(leaver.id, ids)
        self.assertNotIn(gone.id, ids)

        working, _ = employee_working_dates(leaver, period.from_date, period.to_date)
        self.mark_present(leaver, period, [d for d in working if d <= date(2026, 9, 10)])
        result = self.calculate(leaver, period)
        self.assertEqual(result['days_lop'], Decimal('0'))
        self.assertLess(result['basic'], Decimal('15000'))

    def test_shift_week_offs_replace_weekend_default(self):
        shift = Shift.objects.create(name='Six day', code='SIX', start_time=time(9), end_time=time(18),
                                     working_days=[0, 1, 2, 3, 4, 5], week_off_days=[6])
        EmployeeShiftAssignment.objects.create(employee=self.employee, shift=shift, effective_from=date(2026, 1, 1))
        working, _ = employee_working_dates(self.employee, date(2026, 9, 1), date(2026, 9, 30))
        self.assertIn(date(2026, 9, 5), working)        # Saturday is a working day
        self.assertNotIn(date(2026, 9, 6), working)     # Sunday is the week-off

    def test_location_holidays_only_apply_to_that_location(self):
        HolidayCalendar.objects.create(name='State day', date=date(2026, 9, 2), holiday_type='state', year=2026,
                                       location=self.other_location)
        working, _ = employee_working_dates(self.employee, date(2026, 9, 1), date(2026, 9, 30))
        self.assertIn(date(2026, 9, 2), working)
        mumbai = self.make_employee('E104', location=self.other_location)
        working, _ = employee_working_dates(mumbai, date(2026, 9, 1), date(2026, 9, 30))
        self.assertNotIn(date(2026, 9, 2), working)


class StatutoryTests(ComplianceFixture):
    def test_pf_split_between_epf_and_eps(self):
        result = calculate_statutory(self.employee, Decimal('15000'), Decimal('30000'), on_date=date(2026, 9, 30),
                                     remuneration=Decimal('30000'), setting=self.setting)
        pf = result['details']['pf']
        self.assertEqual(result['pf_employee'], Decimal('1800.00'))
        self.assertEqual(pf['eps'], '1250.00')
        self.assertEqual(pf['epf_employer'], '550.00')

    def test_no_eps_after_age_limit(self):
        senior = self.make_employee('E105', dob=date(1960, 1, 1))
        result = calculate_statutory(senior, Decimal('15000'), Decimal('30000'), on_date=date(2026, 9, 30),
                                     setting=self.setting)
        self.assertEqual(result['details']['pf']['eps'], '0.00')
        self.assertEqual(result['pf_employer'], Decimal('1800.00'))

    def test_labour_code_fifty_percent_wage_rule(self):
        result = calculate_statutory(self.employee, Decimal('5000'), Decimal('20000'), on_date=date(2026, 9, 30),
                                     remuneration=Decimal('20000'), setting=self.setting)
        # Basic is only 25% of pay, so wages become 50% of remuneration = 10,000.
        self.assertEqual(result['details']['pf']['epf_wages'], '10000.00')
        self.assertEqual(result['pf_employee'], Decimal('1200.00'))

    def test_esi_eligibility_is_a_threshold_not_a_cap(self):
        covered = calculate_statutory(self.employee, Decimal('10000'), Decimal('20000'), on_date=date(2026, 9, 30),
                                      esi_eligibility_gross=Decimal('20000'), setting=self.setting)
        self.assertEqual(covered['esi_employee'], Decimal('150.00'))
        self.assertEqual(covered['esi_employer'], Decimal('650.00'))
        above = calculate_statutory(self.employee, Decimal('10000'), Decimal('30000'), on_date=date(2026, 9, 30),
                                    esi_eligibility_gross=Decimal('30000'), setting=self.setting)
        self.assertEqual(above['esi_employee'], Decimal('0'))

    def test_state_wise_professional_tax(self):
        sept = calculate_statutory(self.employee, Decimal('15000'), Decimal('30000'), on_date=date(2026, 9, 30), month=9,
                                   setting=self.setting)
        feb = calculate_statutory(self.employee, Decimal('15000'), Decimal('30000'), on_date=date(2027, 2, 28), month=2,
                                  setting=self.setting)
        low = calculate_statutory(self.employee, Decimal('8000'), Decimal('20000'), on_date=date(2026, 9, 30), month=9,
                                  setting=self.setting)
        self.assertEqual(sept['professional_tax'], Decimal('200.00'))
        self.assertEqual(feb['professional_tax'], Decimal('300.00'))
        self.assertEqual(low['professional_tax'], Decimal('0.00'))

        woman = self.make_employee('E106', location=self.other_location, gender='F')
        man = self.make_employee('E107', location=self.other_location, gender='M')
        self.assertEqual(calculate_statutory(woman, Decimal('8000'), Decimal('20000'), on_date=date(2026, 9, 30),
                                             setting=self.setting)['professional_tax'], Decimal('0.00'))
        self.assertEqual(calculate_statutory(man, Decimal('8000'), Decimal('20000'), on_date=date(2026, 9, 30),
                                             setting=self.setting)['professional_tax'], Decimal('200.00'))


class IncomeTaxTests(ComplianceFixture):
    def test_new_regime_rebate_and_marginal_relief(self):
        config = IncomeTaxRegime.objects.get(financial_year='2026-27', regime='new')
        self.assertEqual(tax_on_income(config, Decimal('1200000'))['total'], Decimal('0'))
        # Slab tax 61,500 is limited to the 10,000 earned above 12 lakh, plus 4% cess.
        self.assertEqual(tax_on_income(config, Decimal('1210000'))['total'], Decimal('10400'))
        self.assertEqual(tax_on_income(config, Decimal('1600000'))['total'], Decimal('124800'))

    def test_old_regime_uses_declarations_with_caps_and_hra(self):
        config = IncomeTaxRegime.objects.get(financial_year='2026-27', regime='old')
        declaration = TaxDeclaration.objects.create(employee=self.employee, financial_year='2026-27', regime='old')
        TaxDeclarationItem.objects.create(declaration=declaration, section='80C', declared_amount=200000)
        TaxDeclarationItem.objects.create(declaration=declaration, section='HRA_RENT', declared_amount=180000)
        income = taxable_income(config, declaration, gross=Decimal('1000000'), basic=Decimal('500000'),
                                hra=Decimal('200000'), professional_tax=Decimal('2500'))
        self.assertEqual(income['chapter_vi_a']['80C'], '150000')
        # HRA exemption = min(200000, 180000 - 50000, 40% of 500000) = 130000.
        self.assertEqual(income['hra_exemption'], Decimal('130000'))
        self.assertEqual(income['taxable_income'], Decimal('667500'))

    def test_monthly_tds_spreads_annual_tax(self):
        period = self.period(2026, 4)
        rich = self.make_employee('E108', basic='80000', hra='40000', special='40000')
        self.mark_present(rich, period)
        result = self.calculate(rich, period)
        annual_taxable = Decimal('160000') * 12 - 75000
        config = IncomeTaxRegime.objects.get(financial_year='2026-27', regime='new')
        expected = (tax_on_income(config, annual_taxable)['total'] / 12).quantize(Decimal('1'))
        self.assertAlmostEqual(result['tds'], expected, delta=Decimal('5'))
        self.assertEqual(result['calculation_details']['tds']['regime'], 'new')

    def test_missing_pan_uses_twenty_percent_floor(self):
        period = self.period(2026, 4)
        no_pan = self.make_employee('E109', basic='80000', hra='40000', special='40000', pan='')
        self.mark_present(no_pan, period)
        result = self.calculate(no_pan, period)
        self.assertGreaterEqual(result['tds'], Decimal('32000'))


class AdjustmentLoanOvertimeTests(ComplianceFixture):
    def test_loan_instalment_deducted_and_recovered_once(self):
        period = self.period()
        loan = LoanRecord.objects.create(employee=self.employee, loan_type='personal', loan_amount=10000,
                                         outstanding_amount=10000, monthly_installment=4000,
                                         start_deduction_month=date(2026, 9, 1), reason='Need', status='active')
        self.mark_present(self.employee, period)
        PayrollPeriod.objects.filter(id=period.id).update(status='processing')
        process_payroll_period(period.id, self.payroll_user)
        payslip = PayslipRecord.objects.get(employee=self.employee, payroll_period=period)
        self.assertEqual(payslip.loan_deduction, Decimal('4000.00'))
        apply_loan_repayments(period)
        apply_loan_repayments(period)
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_amount, Decimal('6000.00'))

    def test_reimbursement_is_paid_but_not_taxed(self):
        period = self.period()
        self.mark_present(self.employee, period)
        PayrollAdjustment.objects.create(employee=self.employee, payroll_period=period, adjustment_type='reimbursement',
                                         amount=Decimal('2500'), is_taxable=False)
        PayrollAdjustment.objects.create(employee=self.employee, payroll_period=period, adjustment_type='bonus',
                                         amount=Decimal('5000'))
        result = self.calculate(self.employee, period)
        self.assertEqual(result['gross_earnings'], Decimal('37500.00'))
        self.assertEqual(result['calculation_details']['taxable_earnings'], '35000.00')
        self.assertEqual(result['bonus'], Decimal('5000.00'))

    def test_revision_arrears_for_back_dated_increment(self):
        august, september = self.period(2026, 8), self.period(2026, 9)
        self.mark_present(self.employee, august)
        PayrollPeriod.objects.filter(id=august.id).update(status='processing')
        process_payroll_period(august.id, self.payroll_user)
        PayslipRecord.objects.filter(payroll_period=august).update(status='approved')
        # Increment of 3,000 basic effective from 1 August, entered in September.
        EmployeeSalary.objects.filter(employee=self.employee).update(effective_to=date(2026, 7, 31))
        EmployeeSalary.objects.create(employee=self.employee, salary_structure=self.structure, ctc=396000,
                                      monthly_ctc=33000, basic=18000, hra=6000, special_allowance=9000,
                                      gross_salary=33000, effective_from=date(2026, 8, 1))
        arrears = refresh_revision_arrears(self.employee, september)
        self.assertEqual(len(arrears), 1)
        self.assertEqual(arrears[0].amount, Decimal('3000.00'))
        self.assertEqual(arrears[0].reference_period, august)
        # Recomputing does not duplicate the arrear.
        self.assertEqual(len(refresh_revision_arrears(self.employee, september)), 1)
        self.assertEqual(PayrollAdjustment.objects.filter(payroll_period=september).count(), 1)

    def test_overtime_paid_when_enabled(self):
        StatutorySetting.objects.filter(id=self.setting.id).update(overtime_enabled=True)
        period = self.period()
        working = self.mark_present(self.employee, period)
        Attendance.objects.filter(employee=self.employee, date=working[0]).update(overtime_minutes=120)
        result = self.calculate(self.employee, period)
        hourly = Decimal('15000') / (len(working) * 8)
        self.assertEqual(result['overtime_amount'], (hourly * 2 * 2).quantize(Decimal('0.01')))


class FinalSettlementTests(ComplianceFixture):
    def test_gratuity_encashment_notice_and_loans(self):
        leaver = self.make_employee('E110', joining=date(2020, 1, 1))
        leave_type = LeaveType.objects.create(name='Earned', code='EL', category='earned', is_encashable=True)
        LeaveBalance.objects.create(employee=leaver, leave_type=leave_type, year=2026, entitled_days=10)
        LoanRecord.objects.create(employee=leaver, loan_type='advance', loan_amount=5000, outstanding_amount=2000,
                                  monthly_installment=1000, start_deduction_month=date(2026, 1, 1), reason='x',
                                  status='active')
        exit_case = EmployeeExit.objects.create(employee=leaver, resignation_date=date(2026, 8, 20),
                                                approved_last_working_day=date(2026, 9, 9), reason='Moving')
        period = self.period()
        working = self.mark_present(leaver, period, [d for d in employee_working_dates(
            leaver, period.from_date, period.to_date)[0] if d <= date(2026, 9, 9)])
        present_days = len([d for d in working if d <= date(2026, 9, 9)])
        values, details = compute_final_settlement(exit_case)
        # Service 6y 8m -> 7 years; wages = 50% of 30,000 gross = 15,000 (equals basic).
        self.assertEqual(values['gratuity'], (Decimal('15000') * 15 / 26 * 7).quantize(Decimal('0.01')))
        self.assertEqual(values['leave_encashment'], (Decimal('15000') / 26 * 10).quantize(Decimal('0.01')))
        self.assertEqual(details['notice']['shortfall_days'], 9)
        self.assertEqual(values['notice_recovery'], (Decimal('30000') / 30 * 9).quantize(Decimal('0.01')))
        self.assertEqual(values['loan_recovery'], Decimal('2000.00'))
        # Final month runs through the payroll engine: paid working days / working days in the month.
        # (each component is rounded separately, so allow a few paise)
        self.assertAlmostEqual(values['payable_salary'],
                               (Decimal('30000') * present_days / len(working)).quantize(Decimal('0.01')),
                               delta=Decimal('0.03'))
        self.assertGreater(values['statutory_deductions'], 0)

    def test_no_gratuity_before_five_years(self):
        short = self.make_employee('E111', joining=date(2023, 1, 1))
        exit_case = EmployeeExit.objects.create(employee=short, resignation_date=date(2026, 8, 1),
                                                approved_last_working_day=date(2026, 8, 31), reason='x')
        values, details = compute_final_settlement(exit_case)
        self.assertEqual(values['gratuity'], Decimal('0'))
        self.assertFalse(details['gratuity']['eligible'])

    def test_fixed_term_employee_eligible_after_one_year(self):
        contract = self.make_employee('E112', joining=date(2025, 1, 1), employment_type='contract')
        exit_case = EmployeeExit.objects.create(employee=contract, resignation_date=date(2026, 8, 1),
                                                approved_last_working_day=date(2026, 8, 31), reason='End of term',
                                                exit_type='contract_end')
        values, _ = compute_final_settlement(exit_case)
        self.assertGreater(values['gratuity'], 0)


class ReturnFileTests(ComplianceFixture):
    def setUp(self):
        super().setUp()
        self.esi_employee = self.make_employee('E113', basic='8000', hra='4000', special='6000')
        self.sept = self.period()
        for employee in (self.employee, self.esi_employee):
            self.mark_present(employee, self.sept)
        PayrollPeriod.objects.filter(id=self.sept.id).update(status='processing')
        process_payroll_period(self.sept.id, self.payroll_user)
        PayslipRecord.objects.filter(payroll_period=self.sept).update(status='approved')

    def test_pf_ecr_format(self):
        content, skipped = generate_pf_ecr(self.sept)
        lines = content.strip().split('\n')
        self.assertEqual(len(lines), 2)
        fields = lines[0].split('#~#')
        self.assertEqual(len(fields), 11)
        self.assertEqual(fields[0], '100200300400')
        self.assertEqual(skipped, [])

    def test_esi_return_lists_covered_employees_only(self):
        from io import BytesIO
        from openpyxl import load_workbook
        content, _ = generate_esi_return(self.sept)
        rows = list(load_workbook(BytesIO(content)).active.iter_rows(values_only=True))
        self.assertEqual(len(rows), 2)  # header + the 18,000 gross employee
        self.assertEqual(rows[1][3], 18000)

    def test_24q_and_form16(self):
        csv_text = generate_24q('2026-27', 2, 1)
        self.assertIn('ABCDE1234F', csv_text)
        self.assertIn('192', csv_text)
        pdf = generate_form16_pdf(self.employee, '2026-27')
        self.assertTrue(pdf.startswith(b'%PDF'))


class ComplianceApiTests(ComplianceFixture):
    def test_employee_declares_and_payroll_reviews(self):
        client = APIClient()
        client.force_authenticate(self.employee_user)
        response = client.post('/api/v1/payroll/tax/declaration/', {
            'financial_year': '2026-27', 'regime': 'old', 'submit': True,
            'items': [{'section': '80C', 'declared_amount': 120000}]}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], 'submitted')
        declaration_id = response.data['id']
        item_id = response.data['items'][0]['id']

        payroll = APIClient()
        payroll.force_authenticate(self.payroll_user)
        response = payroll.post(f'/api/v1/payroll/tax/declarations/{declaration_id}/review/', {
            'status': 'approved', 'items': [{'id': item_id, 'approved_amount': 100000, 'status': 'verified'}]},
            format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], 'approved')
        response = client.post('/api/v1/payroll/tax/declaration/', {'financial_year': '2026-27', 'regime': 'new'},
                               format='json')
        self.assertEqual(response.status_code, 409)

    def test_exports_and_config_need_payroll_role(self):
        client = APIClient()
        client.force_authenticate(self.employee_user)
        period = self.period()
        self.assertEqual(client.get(f'/api/v1/payroll/periods/{period.id}/pf-ecr/').status_code, 403)
        self.assertEqual(client.get('/api/v1/payroll/config/statutory/').status_code, 403)
        self.assertEqual(client.get(f'/api/v1/payroll/form16/{self.employee.id}/').status_code, 403)
        self.assertEqual(client.get('/api/v1/payroll/form16/?financial_year=2026-27').status_code, 200)

    def test_settlement_api_calculates(self):
        leaver = self.make_employee('E114', joining=date(2019, 1, 1))
        exit_case = EmployeeExit.objects.create(employee=leaver, resignation_date=date(2026, 8, 1),
                                                approved_last_working_day=date(2026, 8, 31), reason='x')
        hr = User.objects.create_user(email='hr@example.com', password='Str0ng!Passw0rd', role='hr_admin')
        client = APIClient()
        client.force_authenticate(hr)
        response = client.post(f'/api/v1/payroll/final-settlement/{exit_case.id}/calculate/')
        self.assertEqual(response.status_code, 200)
        self.assertGreater(Decimal(response.data['gratuity']), 0)
