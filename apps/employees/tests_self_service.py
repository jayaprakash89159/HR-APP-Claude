"""Employee Self Service: every hover-menu link works, and employees can only see and change their own data."""
from datetime import date, timedelta
from urllib.parse import urlparse

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone

from apps.api.tests import BaseFixture
from apps.employees.models import (EmployeeBank, EmployeeDocument, EmployeeExit, EmployeeFamily, SelfServiceRequest)
from apps.employees.self_service import menus_for


class SelfServiceTests(BaseFixture):
    def setUp(self):
        super().setUp()
        self.web = Client()
        self.web.force_login(self.employee_user)

    def test_every_menu_link_opens(self):
        for user in (self.employee_user, self.manager_user):
            web = Client()
            web.force_login(user)
            for menu in menus_for(user):
                for group in menu['groups']:
                    for link in group['links']:
                        path = urlparse(link['url']).path
                        if path.startswith('/api/'):
                            continue
                        r = web.get(path)
                        self.assertIn(r.status_code, (200, 302), f'{user.email}: {link["label"]} -> {path} gave {r.status_code}')
                        if r.status_code == 302:
                            self.assertNotIn('/auth/login', r['Location'], f'{path} sent {user.email} to login')
                            self.assertNotEqual(r['Location'], '/', f'{path} bounced {user.email} to the dashboard')

    def test_sidebar_shows_hover_menus_for_employees_only(self):
        html = self.web.get('/').content.decode()
        for title in ('Self Service', 'fly-self', 'fly-leave', 'fly-time', '/me/bank/', '/me/resignation/'):
            self.assertIn(title, html)
        admin = Client()
        admin.force_login(self.hr_user)
        self.assertNotIn('fly-self', admin.get('/manage/records/').content.decode())

    def test_contact_edit_and_validation(self):
        r = self.web.post('/me/contact/edit/', {'personal_email': 'me@home.example', 'mobile': 'abc', 'country': 'India'})
        self.assertEqual(r.status_code, 200)
        r = self.web.post('/me/contact/edit/', {'personal_email': 'me@home.example', 'mobile': '9876543210',
                                                'city': 'Hyderabad', 'country': 'India'})
        self.assertEqual(r.status_code, 302)
        self.employee.refresh_from_db()
        self.assertEqual((self.employee.mobile, self.employee.city), ('9876543210', 'Hyderabad'))

    def test_family_nominee_total_and_isolation(self):
        ok = {'name': 'Asha', 'relationship': EmployeeFamily._meta.get_field('relationship').choices[0][0],
              'is_nominee': 'on', 'nominee_percentage': '60'}
        self.assertEqual(self.web.post('/me/family/add/', ok).status_code, 302)
        too_much = dict(ok, name='Ravi', nominee_percentage='50')
        r = self.web.post('/me/family/add/', too_much)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'cannot exceed 100%')
        row = EmployeeFamily.objects.get(employee=self.employee, name='Asha')
        self.assertContains(self.web.get('/me/nominees/'), 'Asha')
        other = Client()
        other.force_login(self.other_user)
        self.assertEqual(other.get(f'/me/family/{row.pk}/').status_code, 404)
        self.assertEqual(self.web.post(f'/me/family/{row.pk}/', {'delete': '1'}).status_code, 302)
        self.assertFalse(EmployeeFamily.objects.filter(pk=row.pk).exists())

    def test_bank_change_waits_for_hr(self):
        EmployeeBank.objects.create(employee=self.employee, bank_name='Old Bank', account_number='111122223333',
                                    ifsc_code='HDFC0001234', is_primary=True, is_verified=True)
        bad = {'bank_name': 'New', 'account_number': '9999', 'confirm_account_number': '8888', 'ifsc_code': 'BAD',
               'account_type': 'savings'}
        self.assertEqual(self.web.post('/me/bank/change/', bad).status_code, 200)
        good = dict(bad, confirm_account_number='9999', ifsc_code='icic0004321')
        self.assertEqual(self.web.post('/me/bank/change/', good).status_code, 302)
        primary = EmployeeBank.objects.get(employee=self.employee, is_primary=True)
        self.assertEqual(primary.bank_name, 'Old Bank')
        pending = EmployeeBank.objects.get(employee=self.employee, is_verified=False)
        self.assertEqual(pending.ifsc_code, 'ICIC0004321')
        page = self.web.get('/me/bank/').content.decode()
        self.assertIn('Waiting for HR verification', page)
        self.assertNotIn('111122223333', page)

    def test_document_upload(self):
        f = SimpleUploadedFile('pan.pdf', b'%PDF-1.4 test', content_type='application/pdf')
        r = self.web.post('/me/documents/', {'document_type': 'PAN card', 'file': f})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(EmployeeDocument.objects.get(employee=self.employee).status, 'submitted')
        exe = SimpleUploadedFile('x.exe', b'MZ', content_type='application/octet-stream')
        self.assertEqual(self.web.post('/me/documents/', {'document_type': 'Bad', 'file': exe}).status_code, 200)

    def test_resignation_submit_and_withdraw(self):
        last = timezone.localdate() + timedelta(days=30)
        r = self.web.post('/me/resignation/', {'requested_last_working_day': last.isoformat(), 'reason': 'Moving city'})
        self.assertEqual(r.status_code, 302)
        exit_case = EmployeeExit.objects.get(employee=self.employee)
        self.assertEqual((exit_case.status, exit_case.exit_type), ('initiated', 'resignation'))
        self.assertEqual(self.web.post('/me/resignation/', {'action': 'withdraw'}).status_code, 302)
        exit_case.refresh_from_db()
        self.assertEqual(exit_case.status, 'cancelled')

    def test_confirmation_request_once(self):
        self.web.post('/me/confirmation/', {'message': 'Probation done'})
        self.web.post('/me/confirmation/', {'message': 'Again'})
        self.assertEqual(SelfServiceRequest.objects.filter(employee=self.employee, status='pending').count(), 1)
        self.assertContains(self.web.get('/me/requests/'), 'Confirmation request')

    def test_time_requests_and_cancel(self):
        from apps.attendance.models import ODApplication, ShortTimeOff
        d = date.today()
        r = self.web.post('/me/time/on-duty/', {'od_type': 'client_visit', 'from_date': d, 'to_date': d, 'reason': 'Client'})
        self.assertEqual(r.status_code, 302)
        r = self.web.post('/me/time/short-time-off/', {'date': d, 'from_time': '10:00', 'to_time': '09:00', 'reason': 'x'})
        self.assertEqual(r.status_code, 200)
        r = self.web.post('/me/time/short-time-off/', {'date': d, 'from_time': '09:00', 'to_time': '10:30', 'reason': 'Doctor'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ShortTimeOff.objects.get(employee=self.employee).duration_minutes, 90)
        od = ODApplication.objects.get(employee=self.employee)
        self.assertEqual(self.web.post('/me/requests/', {'kind': 'od', 'pk': str(od.pk)}).status_code, 302)
        od.refresh_from_db()
        self.assertEqual(od.status, 'cancelled')

    def test_org_chart_and_old_links(self):
        self.assertContains(self.web.get('/me/org-chart/'), self.manager.get_full_name())
        self.assertContains(self.web.get('/me/org-chart/?view=company'), '(you)')
        self.assertEqual(self.web.get('/employees/profile/')['Location'], '/me/')
        self.assertEqual(self.web.get('/attendance/od/')['Location'], '/me/time/on-duty/')
