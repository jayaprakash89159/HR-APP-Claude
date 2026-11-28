"""Per-employee approver chains set on the admin Approvers page."""
from datetime import date
from decimal import Decimal

from django.test import Client, override_settings

from apps.api.tests import BaseFixture
from apps.attendance.models import Attendance
from apps.leave_management.models import LeaveApplication, LeaveBalance, LeaveType
from apps.workflow.models import EmployeeApprover, SwipeRequest


@override_settings(APPROVALS_MANAGER_ONLY=True, LEAVE_APPROVAL_LEVELS=2)
class CustomApproverChainTests(BaseFixture):

    def setUp(self):
        super().setUp()
        # A plain employee (not a manager by role) who gets named as an approver.
        self.lead_user = self._user('lead@example.com', 'employee')
        self.lead = self._employee(self.lead_user, 'E010')
        self.leave_type = LeaveType.objects.create(name='Casual', code='CL', category='casual',
                                                   days_allowed_per_year=12)
        self.balance = LeaveBalance.objects.create(employee=self.employee, leave_type=self.leave_type,
                                                   year=2026, entitled_days=Decimal('5'))
        self.app = LeaveApplication.objects.create(
            employee=self.employee, leave_type=self.leave_type, from_date=date(2026, 9, 1),
            to_date=date(2026, 9, 2), total_days=2, reason='Trip')
        self.url = f'/api/v1/leave/applications/{self.app.id}/'

    def _set_chain(self, module, *approvers):
        EmployeeApprover.objects.filter(employee=self.employee, module=module).delete()
        for i, a in enumerate(approvers, start=1):
            EmployeeApprover.objects.create(employee=self.employee, module=module, stage=i, approver=a)

    def _decide_leave(self, user):
        return self.client_for(user).patch(self.url, {'status': 'approved'}, format='json').status_code

    def _hr_web(self):
        web = Client()
        web.force_login(self.hr_user)
        return web

    def test_named_stage1_then_hr_stage2(self):
        self._set_chain('leave', self.lead, None)
        self.assertIn(self._decide_leave(self.manager_user), (403, 404))  # manager no longer in the chain
        queue = self.client_for(self.lead_user).get('/api/v1/leave/pending-approvals/').data
        self.assertIn(str(self.app.id), [i['id'] for i in queue])
        self.assertEqual(self._decide_leave(self.lead_user), 200)
        self.app.refresh_from_db()
        self.assertEqual((self.app.status, self.app.current_approval_level), ('pending', 2))
        self.assertEqual(self._decide_leave(self.lead_user), 403)
        self.assertEqual(self._decide_leave(self.hr_user), 200)
        self.app.refresh_from_db()
        self.balance.refresh_from_db()
        self.assertEqual(self.app.status, 'approved')
        self.assertEqual(self.balance.availed, Decimal('2'))

    def test_two_named_stages_hidden_from_hr_under_manager_only(self):
        self._set_chain('leave', self.manager, self.lead)
        self.assertEqual(self._decide_leave(self.manager_user), 200)
        self.assertEqual(self._decide_leave(self.hr_user), 403)
        hr_queue = self.client_for(self.hr_user).get('/api/v1/leave/pending-approvals/').data
        self.assertNotIn(str(self.app.id), [i['id'] for i in hr_queue])
        manager_queue = self.client_for(self.manager_user).get('/api/v1/leave/pending-approvals/').data
        self.assertNotIn(str(self.app.id), [i['id'] for i in manager_queue])
        self.assertEqual(self._decide_leave(self.lead_user), 200)
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, 'approved')

    def test_departed_approver_falls_to_hr(self):
        self._set_chain('leave', self.lead)
        self.lead.status = 'resigned'
        self.lead.save(update_fields=['status'])
        hr_queue = self.client_for(self.hr_user).get('/api/v1/leave/pending-approvals/').data
        self.assertIn(str(self.app.id), [i['id'] for i in hr_queue])
        self.assertEqual(self._decide_leave(self.hr_user), 200)

    def test_attendance_two_stages(self):
        self._set_chain('attendance', self.lead, self.manager)
        att = Attendance.objects.create(employee=self.employee, date=date(2026, 9, 3), status='absent',
                                        approval_status='pending')
        url = f'/api/v1/attendance/{att.id}/approve/'
        post = lambda user: self.client_for(user).post(url, {'decision': 'approved'}, format='json').status_code
        self.assertEqual(post(self.manager_user), 403)
        self.assertEqual(post(self.lead_user), 200)
        att.refresh_from_db()
        self.assertEqual((att.approval_status, att.approval_level), ('pending', 2))
        queue = self.client_for(self.manager_user).get('/api/v1/attendance/pending_approvals/').data
        self.assertIn(str(att.id), [i['id'] for i in queue])
        self.assertEqual(post(self.manager_user), 200)
        att.refresh_from_db()
        self.assertEqual(att.approval_status, 'approved')

    def test_swipe_routed_to_named_approver(self):
        self._set_chain('swipe_request', self.lead)
        response = self.client_for(self.employee_user).post('/api/v1/workflow/swipe-requests/', {
            'request_type': 'both', 'attendance_date': '2026-09-04', 'reason': 'Forgot'}, format='json')
        swipe = SwipeRequest.objects.get(id=response.data['id'])
        self.assertEqual(swipe.current_approver_id, self.lead_user.id)
        decision = f'/api/v1/workflow/swipe-requests/{swipe.id}/decision/'
        post = lambda user: self.client_for(user).post(decision, {'decision': 'approved'}, format='json').status_code
        self.assertEqual(post(self.manager_user), 403)
        self.assertEqual(post(self.lead_user), 200)
        swipe.refresh_from_db()
        self.assertEqual(swipe.status, 'approved')

    def test_named_approver_gets_approval_pages(self):
        self._set_chain('leave', self.lead)
        web = Client()
        web.force_login(self.lead_user)
        self.assertEqual(web.get('/leave/requests/').status_code, 200)
        self.assertEqual(web.get('/attendance/team/approvals/').status_code, 200)

    def test_my_approvers_endpoint(self):
        self._set_chain('leave', self.lead, None)
        data = self.client_for(self.employee_user).get('/api/v1/workflow/my-approvers/').data
        leave = [r for r in data['approvers'] if r['module'] == 'leave']
        self.assertEqual([r['approver_name'] for r in leave], [self.lead.get_full_name(), 'HR Team'])
        attendance = [r for r in data['approvers'] if r['module'] == 'attendance']
        self.assertEqual(attendance[0]['source'], 'reporting_manager')
        web = Client()
        web.force_login(self.employee_user)
        self.assertEqual(web.get('/workflow/my-approvers/').status_code, 200)

    def test_admin_page_bulk_save_validation_and_reset(self):
        web = self._hr_web()
        self.assertEqual(web.get('/manage/approvers/').status_code, 200)
        body = {'employee_ids': [str(self.employee.id), str(self.other.id)], 'modules': ['leave', 'attendance'],
                'stages': [str(self.lead.id), 'hr']}
        save = lambda b: web.post('/manage/approvers/save/', b, content_type='application/json')
        r = save(body)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(EmployeeApprover.objects.filter(approver=self.lead).count(), 4)
        self.assertEqual(save(dict(body, stages=[str(self.employee.id)])).status_code, 400)  # self-approval
        self.assertEqual(save(dict(body, stages=[str(self.lead.id), str(self.lead.id)])).status_code, 400)
        self.assertEqual(save(dict(body, stages=['', 'hr'])).status_code, 400)
        self.assertEqual(save(dict(body, reset=True)).status_code, 200)
        self.assertFalse(EmployeeApprover.objects.exists())
        self.assertEqual(len(web.get('/manage/approvers/data/').json()['employees']), 5)
        self.assertEqual(web.get('/manage/approvers/export/').status_code, 200)
        plain = Client()
        plain.force_login(self.employee_user)
        self.assertEqual(plain.get('/manage/approvers/data/').status_code, 403)

    def test_replace_approver_including_reportees(self):
        r = self._hr_web().post('/manage/approvers/replace/', {
            'from_id': str(self.manager.id), 'to_id': str(self.lead.id), 'include_reportees': True,
        }, content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(EmployeeApprover.objects.filter(employee=self.employee, module='leave', stage=1,
                                                        approver=self.lead).exists())
        self.assertIn(self._decide_leave(self.manager_user), (403, 404))
        self.assertEqual(self._decide_leave(self.lead_user), 200)

    def test_hr_dashboard_inbox(self):
        web = self._hr_web()
        Attendance.objects.create(employee=self.other, date=date(2026, 9, 3), status='absent', approval_status='pending')
        r = web.get('/')
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('Approval inbox', html)
        # Under manager-only, the employee's leave waits on the manager, not HR;
        # the punch of someone with no manager waits on HR.
        self.assertNotIn(str(self.app.id), html)
        self.assertIn('data-kind="attendance"', html)
        manager = Client()
        manager.force_login(self.manager_user)
        self.assertEqual(manager.get('/').status_code, 200)
