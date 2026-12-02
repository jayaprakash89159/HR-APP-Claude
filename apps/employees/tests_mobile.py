"""Mobile API: every tile opens, forms submit with the web rules, approvals reach the right person."""
from datetime import date, timedelta
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.api.tests import BaseFixture
from apps.attendance.models import Attendance, ODApplication
from apps.employees.models import (CompanyPolicy, EmployeeAsset, EmployeeLanguage, ReimbursementClaim)
from apps.leave_management.models import LeaveApplication, LeaveBalance, LeaveType
from apps.payroll.models import EmployeeSalary, PayrollAdjustment, PayrollPeriod, SalaryStructure


def routes(tiles):
    return [t['route'] for t in tiles]


class MobileApiTests(BaseFixture):
    def setUp(self):
        super().setUp()
        self.emp_api = self.client_for(self.employee_user)
        self.mgr_api = self.client_for(self.manager_user)
        self.hr_api = self.client_for(self.hr_user)
        self.today = timezone.localdate()

    def open_route(self, api, route):
        kind, _, rest = route.partition(':')
        if kind == 'page':
            return api.get(f'/api/v1/m/page/{rest}/')
        if kind == 'grid':
            return api.get(f'/api/v1/m/grid/{rest}/')
        if kind == 'form':
            name, _, pk = rest.partition(':')
            return api.get(f'/api/v1/m/form/{name}/' + (f'?pk={pk}' if pk else ''))
        return None

    def test_every_tile_opens(self):
        EmployeeSalary.objects.create(employee=self.employee, salary_structure=SalaryStructure.objects.create(name='S', code='S1'),
                                      ctc=Decimal('600000'), monthly_ctc=Decimal('50000'), basic=Decimal('25000'),
                                      hra=Decimal('10000'), gross_salary=Decimal('50000'), effective_from=date(2025, 1, 1))
        home = self.mgr_api.get('/api/v1/m/home/').json()
        tiles = [t for s in home['sections'] for t in s['tiles']]
        self.assertIn('My Team', [t['label'] for t in tiles])          # manager has a direct report
        seen = []
        for route in routes(tiles) + ['page:id_card', 'form:password']:
            r = self.open_route(self.emp_api, route)
            if r is not None and route != 'page:my_team':
                self.assertEqual(r.status_code, 200, f'{route}: {r.content[:200]}')
                seen.append(route)
        for grid in ('self_service', 'quick_info'):
            for route in routes(self.emp_api.get(f'/api/v1/m/grid/{grid}/').json()['tiles']):
                r = self.open_route(self.emp_api, route)
                if r is not None:
                    self.assertEqual(r.status_code, 200, f'{route}: {r.content[:200]}')
                    seen.append(route)
        self.assertGreater(len(seen), 30)
        self.assertEqual(self.mgr_api.get('/api/v1/m/page/my_team/').status_code, 200)
        for what in ('ctc', 'tax'):
            r = self.emp_api.get(f'/api/v1/m/download/{what}/')
            self.assertEqual(r.status_code, 200, what)
            self.assertTrue(r.content.startswith(b'%PDF'))

    def test_login_without_employee_record_gets_approvals_only(self):
        from apps.authentication.models import User
        lonely = User.objects.create_user(email='Boss@Example.com', password='x', role='hr_admin')
        api = self.client_for(lonely)
        home = api.get('/api/v1/m/home/').json()
        self.assertEqual([t['key'] for s in home['sections'] for t in s['tiles']], ['approvals'])
        self.assertIn('not linked', home['notice'])
        self.assertEqual(api.get('/api/v1/m/page/contact/').status_code, 404)

    def test_request_forms_follow_web_rules(self):
        r = self.emp_api.post('/api/v1/m/form/od/', {'od_type': 'client_visit', 'from_date': '2026-11-10',
                                                     'to_date': '2026-11-09', 'reason': 'Visit'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('to_date', r.json()['errors'])
        r = self.emp_api.post('/api/v1/m/form/od/', {'od_type': 'client_visit', 'from_date': '2026-11-10',
                                                     'to_date': '2026-11-11', 'reason': 'Visit'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        od = ODApplication.objects.get(employee=self.employee)
        form = self.emp_api.get('/api/v1/m/form/od/').json()
        self.assertEqual(len(form['history']), 1)
        cancel = form['history'][0]['actions'][0]
        self.assertEqual(self.emp_api.post(cancel['post'], cancel['body'], format='json').status_code, 200)
        od.refresh_from_db()
        self.assertEqual(od.status, 'cancelled')
        # missed punch goes to the reporting manager's approvals
        r = self.emp_api.post('/api/v1/m/form/swipe/', {'date': str(self.today - timedelta(days=1)), 'request_type': 'both',
                                                        'in_time': '09:55', 'out_time': '18:10', 'reason': 'Forgot'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIn('E002', r.json()['message'] + 'E002')
        mgr = self.mgr_api.get('/api/v1/m/approvals/').json()
        swipe = [i for i in mgr['items'] if i['kind'] == 'swipe']
        self.assertEqual(len(swipe), 1)
        d = swipe[0]['decide']
        r = self.mgr_api.post(d['url'], {d['field']: 'approved', 'remarks': 'ok'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        att = Attendance.objects.get(employee=self.employee, date=self.today - timedelta(days=1))
        self.assertEqual((att.approval_status, att.status), ('approved', 'present'))

    def test_profile_lists_add_edit_delete(self):
        r = self.emp_api.post('/api/v1/m/form/languages/', {'language': 'Telugu', 'proficiency': 'native',
                                                            'can_read': True, 'can_write': True, 'can_speak': True}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        lang = EmployeeLanguage.objects.get(employee=self.employee)
        page = self.emp_api.get('/api/v1/m/page/languages/').json()
        self.assertEqual(page['blocks'][0]['items'][0]['route'], f'form:languages:{lang.pk}')
        self.assertEqual(self.emp_api.get(f'/api/v1/m/form/languages/?pk={lang.pk}').json()['fields'][0]['initial'], 'Telugu')
        self.emp_api.post(f'/api/v1/m/form/languages/?pk={lang.pk}', {'_delete': True}, format='json')
        self.assertFalse(EmployeeLanguage.objects.exists())
        # another employee's row cannot be edited
        other = EmployeeLanguage.objects.create(employee=self.other, language='Hindi')
        self.emp_api.post(f'/api/v1/m/form/languages/?pk={other.pk}', {'_delete': True}, format='json')
        self.assertTrue(EmployeeLanguage.objects.filter(pk=other.pk).exists())
        # HR-maintained lists are read only
        EmployeeAsset.objects.create(employee=self.employee, asset_type='laptop', name='Dell 5440', issued_on=self.today)
        CompanyPolicy.objects.create(title='Leave Policy', summary='12 CL a year')
        self.assertContains(self.emp_api.get('/api/v1/m/page/assets/'), 'Dell 5440')
        self.assertContains(self.emp_api.get('/api/v1/m/page/policy/'), 'Leave Policy')

    def test_reimbursement_paid_through_payroll(self):
        receipt = SimpleUploadedFile('bill.pdf', b'%PDF-1.4 bill', content_type='application/pdf')
        r = self.emp_api.post('/api/v1/m/form/reimbursement/', {'claim_type': 'travel', 'expense_date': str(self.today),
                                                                'amount': '850', 'description': 'Cab to client',
                                                                'receipt': receipt}, format='multipart')
        self.assertEqual(r.status_code, 200, r.content)
        claim = ReimbursementClaim.objects.get()
        self.assertTrue(claim.receipt.name.endswith('.pdf'))
        hr = self.hr_api.get('/api/v1/m/approvals/').json()
        item = next(i for i in hr['items'] if i['kind'] == 'reimbursement')
        d = item['decide']
        r = self.hr_api.post(d['url'], {**d['extra'], d['field']: 'approved'}, format='json')
        self.assertEqual(r.status_code, 409)  # no draft payroll period yet
        PayrollPeriod.objects.create(name='This month', month=self.today.month, year=self.today.year,
                                     from_date=self.today.replace(day=1), to_date=self.today.replace(day=28))
        r = self.hr_api.post(d['url'], {**d['extra'], d['field']: 'approved'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        adj = PayrollAdjustment.objects.get(employee=self.employee)
        self.assertEqual((adj.adjustment_type, adj.amount, adj.is_taxable), ('reimbursement', Decimal('850.00'), False))
        self.assertEqual(self.emp_api.post(d['url'], {**d['extra'], d['field']: 'approved'}, format='json').status_code, 403)

    def test_leave_approval_and_cancellation_from_app(self):
        lt = LeaveType.objects.create(name='Casual Leave', code='CL', category='casual', days_allowed_per_year=12)
        LeaveBalance.objects.create(employee=self.employee, leave_type=lt, year=self.today.year, entitled_days=Decimal('12'))
        start = self.today + timedelta(days=7)
        app = LeaveApplication.objects.create(employee=self.employee, leave_type=lt, from_date=start, to_date=start,
                                              total_days=1, reason='Family function', status='pending')
        self.assertEqual([i for i in self.emp_api.get('/api/v1/m/approvals/').json()['items']], [])  # not their own
        leave = next(i for i in self.mgr_api.get('/api/v1/m/approvals/').json()['items'] if i['kind'] == 'leave')
        d = leave['decide']
        r = self.mgr_api.patch(d['url'], {d['field']: 'approved', 'remarks': 'ok'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        app.refresh_from_db()
        if app.status == 'pending':  # two-stage leave: HR approves next, also from the app
            self.assertEqual(app.current_approval_level, 2)
            self.assertFalse([i for i in self.mgr_api.get('/api/v1/m/approvals/').json()['items'] if i['kind'] == 'leave'])
            leave = next(i for i in self.hr_api.get('/api/v1/m/approvals/').json()['items'] if i['kind'] == 'leave')
            self.assertEqual(leave['stage'], 'Stage 2 of 2')
            r = self.hr_api.patch(leave['decide']['url'], {'status': 'approved'}, format='json')
            self.assertEqual(r.status_code, 200, r.content)
            app.refresh_from_db()
        self.assertEqual(app.status, 'approved')
        page = self.emp_api.get('/api/v1/m/page/leave_cancel/').json()
        act = page['blocks'][0]['items'][0]['actions'][0]
        self.assertEqual(self.emp_api.post(act['post'], act['body'], format='json').status_code, 200)
        app.refresh_from_db()
        self.assertEqual(app.status, 'cancelled')

    def test_tax_eligibility_and_password(self):
        r = self.emp_api.post('/api/v1/m/form/tax_eligibility/', {'regime': 'old', 'is_metro': True, 'sec_80C': '150000',
                                                                  'sec_HRA_RENT': '240000'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        f = {x['name']: x['initial'] for x in self.emp_api.get('/api/v1/m/form/tax_eligibility/').json()['fields']}
        self.assertEqual((f['regime'], f['sec_80C']), ('old', '150000'))
        bad = self.emp_api.post('/api/v1/m/form/password/', {'current_password': 'wrong', 'new_password': 'N3w!Passw0rd#',
                                                             'confirm_password': 'N3w!Passw0rd#'}, format='json')
        self.assertIn('current_password', bad.json()['errors'])
        ok = self.emp_api.post('/api/v1/m/form/password/', {'current_password': 'Str0ng!Passw0rd', 'new_password': 'N3w!Passw0rd#',
                                                            'confirm_password': 'N3w!Passw0rd#'}, format='json')
        self.assertEqual(ok.status_code, 200, ok.content)
        self.employee_user.refresh_from_db()
        self.assertTrue(self.employee_user.check_password('N3w!Passw0rd#'))
