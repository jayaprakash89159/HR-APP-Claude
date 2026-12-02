"""Regression tests for the Phase 1 security and correctness fixes."""
import os
from datetime import date
from decimal import Decimal
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.attendance.models import Attendance
from apps.authentication.models import User
from apps.employees.models import CostCenter, Department, Designation, Employee, EmployeeBank, Location
from apps.leave_management.models import LeaveApplication, LeaveBalance, LeaveType
from apps.payroll.models import EmployeeSalary, PayrollPeriod, PayslipRecord, SalaryStructure
from apps.payroll.services.bank_export import build_bank_export_rows
from apps.payroll.services.calculator import _calculate_employee, _working_dates
from apps.workflow.models import SwipeRequest


class BaseFixture(TestCase):
    def setUp(self):
        cache.clear()
        self.department = Department.objects.create(name='Engineering', code='ENG')
        self.location = Location.objects.create(
            name='HQ', code='HQ1', address='Main Street', city='Hyderabad', state='TS',
            country='India', pincode='500001', geo_fence_radius=200,
        )
        self.designation = Designation.objects.create(name='Engineer', department=self.department, grade='G1', level=1)
        self.cost_center = CostCenter.objects.create(name='Product', code='PC1', department=self.department)

        self.hr_user = self._user('hr@example.com', 'hr_admin')
        self.manager_user = self._user('manager@example.com', 'manager')
        self.employee_user = self._user('employee@example.com', 'employee')
        self.other_user = self._user('other@example.com', 'employee')

        self.hr = self._employee(self.hr_user, 'E001')
        self.manager = self._employee(self.manager_user, 'E002')
        self.employee = self._employee(self.employee_user, 'E003', manager=self.manager)
        self.other = self._employee(self.other_user, 'E004')

    def _user(self, email, role):
        return User.objects.create_user(email=email, password='Str0ng!Passw0rd', role=role)

    def _employee(self, user, code, manager=None):
        return Employee.objects.create(
            user=user, employee_id=code, employee_code=code, first_name=code, last_name='Test',
            official_email=user.email, mobile='9000000000', gender='M', date_of_birth=date(1990, 1, 1),
            joining_date=date(2020, 1, 1), department=self.department, designation=self.designation,
            location=self.location, cost_center=self.cost_center, reporting_manager=manager,
        )

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client


class PayrollLopTests(BaseFixture):
    def test_lop_is_not_deducted_twice(self):
        structure = SalaryStructure.objects.create(name='Std', code='STD')
        salary = EmployeeSalary.objects.create(
            employee=self.employee, salary_structure=structure, ctc=Decimal('360000'),
            monthly_ctc=Decimal('30000'), basic=Decimal('15000'), hra=Decimal('6000'),
            special_allowance=Decimal('9000'), gross_salary=Decimal('30000'), effective_from=date(2026, 1, 1),
        )
        period = PayrollPeriod.objects.create(name='Sep', month=9, year=2026,
                                              from_date=date(2026, 9, 1), to_date=date(2026, 9, 30))
        working = _working_dates(period.from_date, period.to_date, set())
        # Present every working day except two (absent, unpaid).
        for day in working[2:]:
            Attendance.objects.create(employee=self.employee, date=day, status='present', approval_status='approved')

        result = _calculate_employee(self.employee, salary, period, working)

        days = Decimal(len(working))
        expected_gross = (Decimal('30000') * (days - 2) / days).quantize(Decimal('0.01'))
        self.assertEqual(result['days_lop'], Decimal('2'))
        self.assertAlmostEqual(result['gross_earnings'], expected_gross, delta=Decimal('0.05'))
        # LOP is shown for transparency but already reflected in prorated earnings.
        self.assertEqual(result['total_deductions'], Decimal('0.00'))
        self.assertEqual(result['net_salary'], result['gross_earnings'])

    def test_half_day_counts_half_lop(self):
        structure = SalaryStructure.objects.create(name='Std2', code='STD2')
        salary = EmployeeSalary.objects.create(
            employee=self.employee, salary_structure=structure, ctc=Decimal('120000'),
            monthly_ctc=Decimal('10000'), basic=Decimal('10000'), gross_salary=Decimal('10000'),
            effective_from=date(2026, 1, 1),
        )
        period = PayrollPeriod.objects.create(name='Sep', month=9, year=2026,
                                              from_date=date(2026, 9, 1), to_date=date(2026, 9, 30))
        working = _working_dates(period.from_date, period.to_date, set())
        Attendance.objects.create(employee=self.employee, date=working[0], status='half_day', approval_status='approved')
        for day in working[1:]:
            Attendance.objects.create(employee=self.employee, date=day, status='present', approval_status='approved')

        result = _calculate_employee(self.employee, salary, period, working)
        self.assertEqual(result['days_lop'], Decimal('0.5'))


class SwipeRequestPermissionTests(BaseFixture):
    def setUp(self):
        super().setUp()
        attendance = Attendance.objects.create(employee=self.employee, date=date(2026, 9, 1), status='absent')
        self.swipe = SwipeRequest.objects.create(employee=self.employee, attendance=attendance,
                                                 request_type='in', reason='Forgot', status='pending')
        self.url = f'/api/v1/workflow/swipe-requests/{self.swipe.id}/decision/'

    def test_requester_cannot_approve_own_request(self):
        response = self.client_for(self.employee_user).post(self.url, {'decision': 'approved'}, format='json')
        self.assertEqual(response.status_code, 403)

    def test_unrelated_employee_cannot_approve(self):
        response = self.client_for(self.other_user).post(self.url, {'decision': 'approved'}, format='json')
        self.assertEqual(response.status_code, 403)

    def test_reporting_manager_can_approve(self):
        response = self.client_for(self.manager_user).post(self.url, {'decision': 'approved'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.swipe.refresh_from_db()
        self.assertEqual(self.swipe.status, 'approved')


class LifecyclePermissionTests(BaseFixture):
    url = '/api/v1/employees/lifecycle/'

    def test_employee_cannot_create_own_offer_or_settlement(self):
        client = self.client_for(self.employee_user)
        for action in ('offer', 'kyc', 'onboarding', 'movement', 'settlement'):
            response = client.post(self.url, {'action': action, 'employee': str(self.employee.id)}, format='json')
            self.assertEqual(response.status_code, 403, action)

    def test_hr_cannot_process_own_record(self):
        response = self.client_for(self.hr_user).post(
            self.url, {'action': 'offer', 'employee': str(self.hr.id), 'offered_ctc': 1}, format='json')
        self.assertEqual(response.status_code, 403)

    def test_hr_can_create_offer_for_employee(self):
        response = self.client_for(self.hr_user).post(
            self.url, {'action': 'offer', 'employee': str(self.employee.id), 'offered_ctc': 500000}, format='json')
        self.assertEqual(response.status_code, 201)

    def test_missing_employee_returns_404(self):
        response = self.client_for(self.hr_user).get(f'{self.url}00000000-0000-0000-0000-000000000000/')
        self.assertEqual(response.status_code, 404)


@override_settings(APPROVALS_MANAGER_ONLY=False, LEAVE_APPROVAL_LEVELS=2)
class LeaveApprovalTests(BaseFixture):
    """Default two-level policy (pinned so a local .env cannot change it)."""
    def setUp(self):
        super().setUp()
        self.leave_type = LeaveType.objects.create(name='Casual', code='CL', category='casual',
                                                   days_allowed_per_year=12)
        self.balance = LeaveBalance.objects.create(employee=self.employee, leave_type=self.leave_type,
                                                   year=2026, entitled_days=Decimal('5'))
        self.app = LeaveApplication.objects.create(
            employee=self.employee, leave_type=self.leave_type, from_date=date(2026, 9, 1),
            to_date=date(2026, 9, 2), total_days=2, reason='Trip')
        self.url = f'/api/v1/leave/applications/{self.app.id}/'

    def test_manager_cannot_approve_own_leave(self):
        own = LeaveApplication.objects.create(
            employee=self.manager, leave_type=self.leave_type, from_date=date(2026, 9, 5),
            to_date=date(2026, 9, 5), total_days=1, reason='Own')
        response = self.client_for(self.manager_user).patch(
            f'/api/v1/leave/applications/{own.id}/', {'status': 'approved', 'level': 3}, format='json')
        self.assertIn(response.status_code, (403, 404))
        own.refresh_from_db()
        self.assertEqual(own.status, 'pending')

    def test_level_parameter_cannot_skip_manager_stage(self):
        response = self.client_for(self.hr_user).patch(self.url, {'status': 'approved', 'level': 3}, format='json')
        self.assertEqual(response.status_code, 200)
        self.app.refresh_from_db()
        # HR acted at the manager stage only; final approval is still pending.
        self.assertEqual(self.app.status, 'pending')
        self.assertEqual(self.app.manager_status, 'approved')

    def test_two_stage_approval_deducts_balance(self):
        self.client_for(self.manager_user).patch(self.url, {'status': 'approved'}, format='json')
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, 'pending')

        response = self.client_for(self.hr_user).patch(self.url, {'status': 'approved'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.app.refresh_from_db()
        self.balance.refresh_from_db()
        self.assertEqual(self.app.status, 'approved')
        self.assertEqual(self.balance.availed, Decimal('2'))

    def test_manager_cannot_give_final_approval(self):
        self.client_for(self.manager_user).patch(self.url, {'status': 'approved'}, format='json')
        response = self.client_for(self.manager_user).patch(self.url, {'status': 'approved'}, format='json')
        self.assertEqual(response.status_code, 403)

    def test_apply_rejects_insufficient_balance(self):
        response = self.client_for(self.employee_user).post('/api/v1/leave/applications/', {
            'leave_type_id': str(self.leave_type.id), 'from_date': '2026-10-01', 'to_date': '2026-10-10',
            'reason': 'Long trip'}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_apply_rejects_overlap(self):
        response = self.client_for(self.employee_user).post('/api/v1/leave/applications/', {
            'leave_type_id': str(self.leave_type.id), 'from_date': '2026-09-02', 'to_date': '2026-09-02',
            'reason': 'Overlap'}, format='json')
        self.assertEqual(response.status_code, 400)


class EmployeeProfileAndBankTests(BaseFixture):
    def test_me_endpoint_returns_profile(self):
        response = self.client_for(self.employee_user).get('/api/v1/employees/me/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['date_of_joining'], '2020-01-01')

    def test_employee_list_works_for_hr(self):
        response = self.client_for(self.hr_user).get('/api/v1/employees/')
        self.assertEqual(response.status_code, 200)

    def test_bank_change_needs_hr_verification(self):
        EmployeeBank.objects.create(employee=self.employee, bank_name='Old', account_number='111122223333',
                                    ifsc_code='OLD0000001', is_primary=True, is_verified=True)
        response = self.client_for(self.employee_user).patch('/api/v1/employees/me/', {
            'bank_account_number': '999988887777', 'bank_name': 'New', 'ifsc_code': 'new0000001'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['bank_change_pending'])
        self.assertEqual(response.data['bank_account_number'], 'XXXXXXXX3333')

        period = PayrollPeriod.objects.create(name='Sep', month=9, year=2026,
                                              from_date=date(2026, 9, 1), to_date=date(2026, 9, 30))
        payslip = PayslipRecord.objects.create(payroll_period=period, employee=self.employee,
                                               net_salary=Decimal('1000'), status='released')
        self.assertEqual(build_bank_export_rows([payslip])[0]['account_number'], '111122223333')

        pending = self.employee.bank_accounts.get(is_verified=False)
        self.assertEqual(self.client_for(self.employee_user).post(
            f'/api/v1/employees/bank-accounts/{pending.id}/verify/').status_code, 403)
        self.assertEqual(self.client_for(self.hr_user).post(
            f'/api/v1/employees/bank-accounts/{pending.id}/verify/').status_code, 200)
        self.assertEqual(build_bank_export_rows([payslip])[0]['account_number'], '999988887777')


@override_settings(MEDIA_X_ACCEL=True)
class ProtectedMediaTests(BaseFixture):
    def setUp(self):
        super().setUp()
        Attendance.objects.create(employee=self.employee, date=date(2026, 9, 1), status='present',
                                  clock_in_selfie='attendance/selfies/e3.jpg')

    def test_anonymous_is_rejected(self):
        self.assertEqual(self.client.get('/media/attendance/selfies/e3.jpg').status_code, 401)

    def test_unrelated_employee_gets_404(self):
        self.client.force_login(self.other_user)
        self.assertEqual(self.client.get('/media/attendance/selfies/e3.jpg').status_code, 404)

    def test_owner_and_manager_get_internal_redirect(self):
        for user in (self.employee_user, self.manager_user, self.hr_user):
            self.client.force_login(user)
            response = self.client.get('/media/attendance/selfies/e3.jpg')
            self.assertEqual(response.status_code, 200, user.email)
            self.assertEqual(response['X-Accel-Redirect'], '/protected-media/attendance/selfies/e3.jpg')

    def test_path_traversal_is_blocked(self):
        self.client.force_login(self.hr_user)
        self.assertEqual(self.client.get('/media/../worksphere/settings.py').status_code, 404)


class LoginAndDemoDataTests(BaseFixture):
    def test_login_ignores_external_next_url(self):
        response = self.client.post('/auth/login/?next=https://evil.example.com/',
                                    {'email': 'employee@example.com', 'password': 'Str0ng!Passw0rd'})
        self.assertEqual(response.status_code, 302)
        self.assertNotIn('evil.example.com', response['Location'])

    def test_api_login_locks_after_failures(self):
        client = APIClient()
        with mock.patch('rest_framework.throttling.ScopedRateThrottle.allow_request', return_value=True):
            for _ in range(5):
                client.post('/api/v1/auth/login/', {'email': 'other@example.com', 'password': 'wrong'}, format='json')
            response = client.post('/api/v1/auth/login/', {'email': 'other@example.com', 'password': 'Str0ng!Passw0rd'},
                                   format='json')
        self.assertEqual(response.status_code, 403)

    def test_demo_data_is_skipped_without_flag(self):
        with mock.patch.dict(os.environ, {'SEED_DEMO_DATA': 'false'}):
            call_command('create_demo_data', stdout=open(os.devnull, 'w'))
        self.assertFalse(User.objects.filter(email='admin@worksphere.hr').exists())


class AttendanceTimezoneTests(BaseFixture):
    """Clock times must use the org's local date and be returned with the
    local offset (12:47 PM IST was shown as 07:17 in the app)."""

    def test_clock_in_just_after_midnight_ist_uses_local_date_and_offset(self):
        from datetime import datetime, timezone as dt_timezone
        # 2026-11-25 19:00 UTC == 2026-11-26 00:30 IST
        fixed_now = datetime(2026, 11, 25, 19, 0, tzinfo=dt_timezone.utc)
        with mock.patch('django.utils.timezone.now', return_value=fixed_now):
            response = self.client_for(self.employee_user).post(
                '/api/v1/attendance/clock-in/', {'source': 'mobile'}, format='multipart')
        self.assertEqual(response.status_code, 200, response.data)
        attendance = Attendance.objects.get(employee=self.employee)
        self.assertEqual(attendance.date, date(2026, 11, 26))
        self.assertTrue(response.data['clock_in'].startswith('2026-11-26T00:30'), response.data['clock_in'])
        self.assertTrue(response.data['clock_in'].endswith('+05:30'), response.data['clock_in'])


@override_settings(APPROVALS_MANAGER_ONLY=True, LEAVE_APPROVAL_LEVELS=1)
class ManagerOnlyApprovalPolicyTests(BaseFixture):
    """Single-level approvals routed only to the reporting manager, never HR/admin."""

    def setUp(self):
        super().setUp()
        self.admin_user = self._user('admin-policy@example.com', 'super_admin')
        self.leave_type = LeaveType.objects.create(name='Casual', code='CL', category='casual',
                                                   days_allowed_per_year=12)
        self.balance = LeaveBalance.objects.create(employee=self.employee, leave_type=self.leave_type,
                                                   year=2026, entitled_days=Decimal('5'))
        self.app = LeaveApplication.objects.create(
            employee=self.employee, leave_type=self.leave_type, from_date=date(2026, 9, 1),
            to_date=date(2026, 9, 2), total_days=2, reason='Trip')
        self.leave_url = f'/api/v1/leave/applications/{self.app.id}/'
        self.attendance = Attendance.objects.create(employee=self.employee, date=date(2026, 9, 3), status='absent',
                                                    approval_status='pending')

    def test_manager_approval_is_final_and_deducts_balance(self):
        response = self.client_for(self.manager_user).patch(self.leave_url, {'status': 'approved'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.app.refresh_from_db()
        self.balance.refresh_from_db()
        self.assertEqual(self.app.status, 'approved')
        self.assertEqual(self.balance.availed, Decimal('2'))

    def test_approvals_page_history_tabs(self):
        self.client_for(self.manager_user).patch(self.leave_url, {'status': 'approved'}, format='json')
        manager = self.client_for(self.manager_user)
        approved = manager.get('/api/v1/leave/pending-approvals/?status=approved').data
        self.assertEqual([item['id'] for item in approved], [str(self.app.id)])
        self.assertFalse(approved[0]['can_review'])
        self.assertEqual(manager.get('/api/v1/leave/pending-approvals/').data, [])
        everything = manager.get('/api/v1/leave/pending-approvals/?status=all').data
        self.assertEqual(len(everything), 1)
        self.assertEqual(manager.get('/api/v1/leave/pending-approvals/?status=bogus').status_code, 400)

    def test_admin_and_hr_cannot_approve_or_see_managed_leave(self):
        for user in (self.admin_user, self.hr_user):
            response = self.client_for(user).patch(self.leave_url, {'status': 'approved'}, format='json')
            self.assertEqual(response.status_code, 403)
            queue = self.client_for(user).get('/api/v1/leave/pending-approvals/').data
            self.assertNotIn(str(self.app.id), [str(item.get('id')) for item in queue])
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, 'pending')
        queue = self.client_for(self.manager_user).get('/api/v1/leave/pending-approvals/').data
        self.assertIn(str(self.app.id), [str(item.get('id')) for item in queue])

    def test_attendance_only_the_manager_can_approve(self):
        url = f'/api/v1/attendance/{self.attendance.id}/approve/'
        response = self.client_for(self.admin_user).post(url, {'decision': 'approved'}, format='json')
        self.assertEqual(response.status_code, 403)
        admin_queue = self.client_for(self.admin_user).get('/api/v1/attendance/pending_approvals/').data
        self.assertNotIn(str(self.attendance.id), [item['id'] for item in admin_queue])
        response = self.client_for(self.manager_user).post(url, {'decision': 'approved'}, format='json')
        self.assertEqual(response.status_code, 200)

    def test_swipe_request_goes_to_manager_only(self):
        response = self.client_for(self.employee_user).post('/api/v1/workflow/swipe-requests/', {
            'request_type': 'both', 'attendance_date': '2026-09-04', 'reason': 'Forgot to punch'}, format='json')
        self.assertEqual(response.status_code, 201)
        swipe = SwipeRequest.objects.get(id=response.data['id'])
        self.assertEqual(swipe.current_approver_id, self.manager_user.id)
        decision = f'/api/v1/workflow/swipe-requests/{swipe.id}/decision/'
        self.assertEqual(self.client_for(self.admin_user).post(decision, {'decision': 'approved'}, format='json').status_code, 403)
        manager_list = self.client_for(self.manager_user).get('/api/v1/workflow/swipe-requests/').data
        self.assertIn(str(swipe.id), [item['id'] for item in manager_list])

    def test_employee_without_manager_still_goes_to_hr(self):
        orphan_app = LeaveApplication.objects.create(
            employee=self.other, leave_type=self.leave_type, from_date=date(2026, 9, 8),
            to_date=date(2026, 9, 8), total_days=1, reason='x')
        LeaveBalance.objects.create(employee=self.other, leave_type=self.leave_type, year=2026, entitled_days=5)
        response = self.client_for(self.hr_user).patch(
            f'/api/v1/leave/applications/{orphan_app.id}/', {'status': 'approved'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
