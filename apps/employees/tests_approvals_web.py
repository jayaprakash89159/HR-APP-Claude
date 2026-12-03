"""Web Approvals page: approvers see what waits on them and decide from the browser."""
import json
from datetime import timedelta
from decimal import Decimal

from django.test import Client
from django.utils import timezone

from apps.api.tests import BaseFixture
from apps.attendance.models import Attendance
from apps.leave_management.models import LeaveApplication, LeaveBalance, LeaveType
from apps.workflow.models import SwipeRequest


class WebApprovalsTests(BaseFixture):
    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()
        self.mgr = Client(enforce_csrf_checks=False)
        self.mgr.force_login(self.manager_user)
        lt = LeaveType.objects.create(name='Casual Leave', code='CL', category='casual', days_allowed_per_year=12)
        LeaveBalance.objects.create(employee=self.employee, leave_type=lt, year=self.today.year, entitled_days=Decimal('12'))
        self.leave = LeaveApplication.objects.create(employee=self.employee, leave_type=lt, from_date=self.today + timedelta(days=3),
                                                     to_date=self.today + timedelta(days=3), total_days=1, reason='Trip', status='pending')
        self.att = Attendance.objects.create(employee=self.employee, date=self.today - timedelta(days=1), status='pending',
                                             clock_in=timezone.now() - timedelta(days=1, hours=8),
                                             clock_out=timezone.now() - timedelta(days=1))
        self.swipe = SwipeRequest.objects.create(employee=self.employee, attendance=self.att, request_type='out',
                                                 requested_out=timezone.now(), reason='Forgot', status='pending')

    def test_sidebar_link_and_page(self):
        home = self.mgr.get('/')
        self.assertContains(home, 'href="/me/approvals/"')
        page = self.mgr.get('/me/approvals/')
        for text in ('Casual Leave', 'balance: 12 day(s) available', 'Missed punch', 'Punch ·', 'E003 Test'):
            self.assertContains(page, text)
        self.assertEqual(page.context['total'], 3)
        self.assertEqual(self.mgr.get('/me/approvals/?type=Leave').context['items'][0]['kind'], 'leave')

    def test_approve_from_web_session(self):
        page = self.mgr.get('/me/approvals/')
        for item in page.context['items']:
            d = item['decide']
            body = json.dumps({d['field']: 'approved', 'remarks': 'ok'})
            method = self.mgr.patch if d['method'] == 'PATCH' else self.mgr.post
            r = method(d['url'], body, content_type='application/json')
            self.assertEqual(r.status_code, 200, (item['kind'], r.content))
        self.att.refresh_from_db()
        self.swipe.refresh_from_db()
        self.assertEqual(self.swipe.status, 'approved')
        self.assertEqual(self.att.approval_status, 'approved')

    def test_employee_sees_nothing_to_approve_and_cannot_approve_own(self):
        emp = Client()
        emp.force_login(self.employee_user)
        page = emp.get('/me/approvals/')
        self.assertEqual(page.context['total'], 0)
        self.assertContains(page, 'Nothing is waiting for your approval')
        r = emp.patch(f'/api/v1/leave/applications/{self.leave.id}/', json.dumps({'status': 'approved'}),
                      content_type='application/json')
        self.assertEqual(r.status_code, 403)
