"""Running payroll from the web: create → calculate → recalculate → approve → release, as the Run Payroll tab does."""
from django.test import Client
from rest_framework.test import APIClient

from apps.attendance.models import Attendance

from .models import PayslipRecord
from .tests_compliance import ComplianceFixture


class RunPayrollFromWebTests(ComplianceFixture):
    def setUp(self):
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(self.payroll_user)

    def transition(self, period, action):
        return self.api.post(f'/api/v1/payroll/manage/periods/{period.pk}/transition/', {'action': action}, format='json')

    def test_run_payroll_tab_is_reachable(self):
        web = Client()
        web.force_login(self.payroll_user)
        r = web.get('/payroll/run/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'id="btn-periods"')
        self.assertContains(r, "showSection('periods')")
        self.assertContains(web.get('/payroll/'), 'Run Payroll')

    def test_full_cycle_with_recalculate(self):
        period = self.period()
        self.mark_present(self.employee, period)
        r = self.transition(period, 'process')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['status'], 'processed')
        first = PayslipRecord.objects.get(payroll_period=period, employee=self.employee)

        slips = self.api.get(f'/api/v1/payroll/manage/periods/{period.pk}/payslips/').data
        self.assertEqual([s['employee_code'] for s in slips], ['E100'])
        self.assertEqual(slips[0]['net_salary'], str(first.net_salary))

        r = self.transition(period, 'recalculate')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['status'], 'processed')
        self.assertEqual(PayslipRecord.objects.filter(payroll_period=period).count(), 1)

        for action, status in (('approve', 'approved'), ('release', 'released'), ('mark_paid', 'paid'), ('lock', 'locked')):
            r = self.transition(period, action)
            self.assertEqual(r.status_code, 200, (action, r.data))
            self.assertEqual(r.data['status'], status)
        self.assertEqual(self.transition(period, 'recalculate').status_code, 409)

        all_slips = self.api.get('/api/v1/payroll/manage/payslips/?year=2026').data
        self.assertEqual(all_slips[0]['employee_name'], self.employee.get_full_name())

    def test_missing_salary_error_names_the_employee(self):
        period = self.period()
        other = self.make_employee('E200')
        other.salaries.all().delete() if hasattr(other, 'salaries') else None
        from .models import EmployeeSalary
        EmployeeSalary.objects.filter(employee=other).delete()
        r = self.transition(period, 'process')
        self.assertEqual(r.status_code, 400)
        self.assertEqual([e['code'] for e in r.data['missing_employees']], ['E200'])
        period.refresh_from_db()
        self.assertEqual(period.status, 'draft')

    def test_pending_attendance_blocks_and_period_stays_put(self):
        period = self.period()
        working = self.mark_present(self.employee, period)
        Attendance.objects.filter(employee=self.employee, date=working[0]).update(approval_status='pending')
        r = self.transition(period, 'process')
        self.assertEqual(r.status_code, 400)
        self.assertTrue(r.data['details']['pending_approvals'])
        period.refresh_from_db()
        self.assertEqual(period.status, 'draft')

    def test_only_payroll_staff_can_list_payslips(self):
        period = self.period()
        emp_api = APIClient()
        emp_api.force_authenticate(self.employee_user)
        self.assertEqual(emp_api.get(f'/api/v1/payroll/manage/periods/{period.pk}/payslips/').status_code, 403)
        self.assertEqual(emp_api.get('/api/v1/payroll/manage/payslips/').status_code, 403)
