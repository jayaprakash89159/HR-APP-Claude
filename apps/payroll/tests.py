from datetime import date
from decimal import Decimal

from django.test import TestCase

from .services.calculator import _working_dates
from .services.formula import UnsafeFormulaError, evaluate_formula
from .services.statutory import calculate_statutory


class PayrollCalculationUtilityTests(TestCase):
    def test_working_dates_exclude_weekends_and_holidays(self):
        dates = _working_dates(date(2026, 9, 7), date(2026, 9, 13), {date(2026, 9, 9)})
        self.assertEqual(dates, [date(2026, 9, 7), date(2026, 9, 8), date(2026, 9, 10), date(2026, 9, 11)])


from django.test import TestCase
from django.urls import reverse

from apps.authentication.models import User


class PayrollAdminCrudTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email='admin@worksphere.hr', password='Test@123', role='super_admin')
        self.client.force_login(self.user)

    def test_payroll_component_page_has_add_action(self):
        from .models import SalaryComponent
        SalaryComponent.objects.create(name='Basic', code='BASIC', component_type='earning')
        response = self.client.get(reverse('hr_admin:payroll_components'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Add Salary Component')
        self.assertContains(response, 'Edit')

    def test_statutory_values_are_zero_without_settings(self):
        from .models import StatutorySetting
        StatutorySetting.objects.all().delete()

        class Statutory:
            is_pf_applicable = True
            is_esi_applicable = True
            is_pt_applicable = True

        class Employee:
            statutory = Statutory()

        result = calculate_statutory(Employee(), Decimal('50000'), Decimal('70000'))
        self.assertEqual(result['pf_employee'], Decimal('0'))
        self.assertEqual(result['esi_employee'], Decimal('0'))
        self.assertEqual(result['professional_tax'], Decimal('0'))

    def test_pf_capped_at_wage_ceiling(self):
        from .models import StatutorySetting

        class Statutory:
            is_pf_applicable = True
            is_esi_applicable = False
            is_pt_applicable = False

        class Employee:
            statutory = Statutory()

        setting = StatutorySetting(effective_from=date(2025, 4, 1), apply_labour_code_wage_rule=False)
        result = calculate_statutory(Employee(), Decimal('50000'), Decimal('70000'), setting=setting)
        self.assertEqual(result['pf_employee'], Decimal('1800.00'))
        self.assertEqual(result['pf_employer'], Decimal('1800.00'))

    def _limit_case(self, basic, gross, esi=False, **kw):
        from .models import StatutorySetting

        class Statutory:
            is_pf_applicable = True
            is_esi_applicable = esi
            is_pt_applicable = False

        class Employee:
            statutory = Statutory()
            date_of_birth = date(1990, 1, 1)

        kw.setdefault('pf_employee_max_amount', Decimal('3000'))   # limits HR set
        kw.setdefault('employer_pf_esi_max_amount', Decimal('3000'))
        setting = StatutorySetting(effective_from=date(2025, 4, 1), apply_labour_code_wage_rule=False,
                                   pf_restrict_to_ceiling=False, lwf_enabled=False, **kw)
        return calculate_statutory(Employee(), Decimal(basic), Decimal(gross), setting=setting)

    def test_employee_pf_limited_to_3000(self):
        high = self._limit_case('50000', '70000')                 # 12% = 6000 -> 3000
        self.assertEqual(high['pf_employee'], Decimal('3000.00'))
        self.assertEqual(high['details']['limits']['pf_employee_before_limit'], '6000.00')
        low = self._limit_case('20000', '30000')                  # 12% = 2400, under the limit
        self.assertEqual(low['pf_employee'], Decimal('2400.00'))
        exact = self._limit_case('25000', '30000')                # 12% = 3000 exactly
        self.assertEqual(exact['pf_employee'], Decimal('3000.00'))
        off = self._limit_case('50000', '70000', pf_employee_max_amount=None)
        self.assertEqual(off['pf_employee'], Decimal('6000.00'))
        hr_choice = self._limit_case('50000', '70000', pf_employee_max_amount=Decimal('2500'), pf_employee_rate=Decimal('10'))
        self.assertEqual(hr_choice['pf_employee'], Decimal('2500.00'))  # 10% = 5000 -> HR limit 2500
        self.assertEqual(self._limit_case('20000', '30000', pf_employee_rate=Decimal('10'))['pf_employee'], Decimal('2000.00'))

    def test_employer_pf_plus_esi_limited_to_3000(self):
        # employer PF 12% of 20000 = 2400, employer ESI 3.25% of 20000 = 650 -> 3050 > 3000
        r = self._limit_case('20000', '20000', esi=True)
        self.assertEqual(r['esi_employer'], Decimal('650.00'))     # ESI kept in full
        self.assertEqual(r['pf_employer'], Decimal('2350.00'))     # PF reduced
        self.assertEqual(r['pf_employer'] + r['esi_employer'], Decimal('3000.00'))
        pf = r['details']['pf']
        self.assertEqual(Decimal(pf['eps']) + Decimal(pf['epf_employer']), Decimal('2350.00'))
        self.assertEqual(r['pf_employee'], Decimal('2400.00'))     # employee side unaffected
        small = self._limit_case('10000', '12000', esi=True)      # 1200 + 390 = 1590, untouched
        self.assertEqual((small['pf_employer'], small['esi_employer']), (Decimal('1200.00'), Decimal('390.00')))
        big = self._limit_case('50000', '70000')                  # no ESI; employer PF 6000 -> 3000
        self.assertEqual(big['pf_employer'], Decimal('3000.00'))
        self.assertEqual(Decimal(big['details']['pf']['eps']), Decimal('1250.00'))  # 8.33% of 15000 ceiling

    def test_formula_evaluator_supports_approved_arithmetic(self):
        self.assertEqual(evaluate_formula('basic * 0.1 + 25', {'basic': 1000}), Decimal('125.0'))

    def test_formula_evaluator_rejects_attribute_access(self):
        with self.assertRaises(UnsafeFormulaError):
            evaluate_formula("__import__('os').system('whoami')", {})


from django.test import TestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.audit.models import AuditLog
from apps.authentication.models import User
from apps.employees.models import CostCenter, Department, Designation, Employee, Location
from apps.payroll.models import PayrollPeriod, PayslipRecord
from apps.payroll.period_views import PayrollPeriodTransitionView


class PayrollTransitionAuditTests(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.user = User.objects.create_user(email='payroll@example.com', password='StrongPass!123')
        self.user.role = 'payroll_admin'
        self.user.save()

        self.department = Department.objects.create(name='Engineering', code='ENG', description='Engineering')
        self.location = Location.objects.create(
            name='HQ', code='HQ1', address='Main Street', city='Hyderabad', state='TS',
            country='India', pincode='500001', geo_fence_radius=200,
        )
        self.designation = Designation.objects.create(
            name='Software Engineer', department=self.department, grade='G1', level=1,
        )
        self.cost_center = CostCenter.objects.create(name='Product', code='PC1', department=self.department)
        self.employee = Employee.objects.create(
            employee_id='EMP9001', employee_code='EMP9001', first_name='Ashok', last_name='Test',
            official_email='ashok.test@company.com', personal_email='ashok.personal@company.com',
            mobile='9000000009', gender='M', date_of_birth='1992-01-01', joining_date='2022-01-01',
            department=self.department, designation=self.designation, location=self.location,
            cost_center=self.cost_center,
        )

        self.period = PayrollPeriod.objects.create(
            name='Payroll 2026-08', month=8, year=2026,
            from_date='2026-08-01', to_date='2026-08-31', status='approved',
        )
        PayslipRecord.objects.create(
            payroll_period=self.period,
            employee=self.employee,
            payslip_number='PS202608EMP9001',
            status='approved',
            total_working_days=22,
            net_salary=37000.00,
        )

    def test_release_transition_records_audit_log(self):
        request = self.factory.post(
            f'/api/payroll/periods/{self.period.pk}/transition/',
            {'action': 'release', 'remarks': 'Approved and released'},
        )
        force_authenticate(request, user=self.user)

        response = PayrollPeriodTransitionView.as_view()(request, pk=str(self.period.pk))

        self.assertEqual(response.status_code, 200)
        self.period.refresh_from_db()
        self.assertEqual(self.period.status, 'released')
        self.assertTrue(AuditLog.objects.filter(user=self.user, path__icontains='transition').exists())

    def test_repeated_release_is_blocked_by_status_guard(self):
        self.period.status = 'released'
        self.period.save(update_fields=['status'])

        request = self.factory.post(
            f'/api/payroll/periods/{self.period.pk}/transition/',
            {'action': 'release', 'remarks': 'Repeat release attempt'},
        )
        force_authenticate(request, user=self.user)

        response = PayrollPeriodTransitionView.as_view()(request, pk=str(self.period.pk))

        self.assertEqual(response.status_code, 409)
        self.assertIn('Cannot release a period in released status.', response.data['error'])


class ContributionLimitSettingsPageTests(TestCase):
    """HR sets the limits and the percentages on the Statutory Settings page."""

    def test_hr_edits_limits_and_rates_in_portal(self):
        from django.test import Client
        from apps.authentication.models import User
        from .models import StatutorySetting
        hr = User.objects.create_user(email='hr@example.com', password='x', role='hr_admin')
        setting = StatutorySetting.objects.order_by('effective_from').first() or             StatutorySetting.objects.create(effective_from=date(2025, 4, 1))
        self.assertIsNone(setting.pf_employee_max_amount)   # no limit until HR sets one
        c = Client()
        c.force_login(hr)
        url = f'/manage/records/payroll/statutorysetting/{setting.pk}/'
        page = c.get(url)
        for text in ('Max employee PF deduction', 'Max employer PF + ESI', 'Pf employee rate', 'Eps rate', 'Esi employer rate'):
            self.assertContains(page, text)
        form = page.context['form']
        data = {}
        for name, field in form.fields.items():
            value = form[name].value()
            if isinstance(value, bool):
                if value:
                    data[name] = 'on'
            elif value is not None:
                data[name] = value
        data.update({'pf_employee_max_amount': '2500', 'employer_pf_esi_max_amount': '4000', 'pf_employee_rate': '10'})
        r = c.post(url, data)
        self.assertIn(r.status_code, (200, 302))
        setting.refresh_from_db()
        self.assertEqual((setting.pf_employee_max_amount, setting.employer_pf_esi_max_amount, setting.pf_employee_rate),
                         (Decimal('2500.00'), Decimal('4000.00'), Decimal('10.00')))
