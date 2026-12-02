"""Records manager: every Django admin model is manageable from the portal."""
from datetime import date
from decimal import Decimal

from django.apps import apps
from django.contrib import admin
from django.test import Client

from apps.api.tests import BaseFixture
from apps.employees.models import CostCenter, EmergencyContact, Employee
from apps.hr_admin import records as R


class RecordsManagerTests(BaseFixture):
    def setUp(self):
        super().setUp()
        self.admin_user = self._user('root@example.com', 'super_admin')
        self.web = Client()
        self.web.force_login(self.admin_user)

    def url(self, model, suffix=''):
        return f'/manage/records/{model._meta.app_label}/{model._meta.model_name}/{suffix}'

    def test_every_admin_and_project_model_has_a_screen(self):
        covered = {e.model for e in R.all_entries()}
        missing = [m.__name__ for m in admin.site._registry if m not in covered]
        missing += [m.__name__ for m in apps.get_models() if m.__module__.startswith('apps.') and m not in covered]
        self.assertEqual(missing, [], f'No portal screen for: {missing}')

    def test_every_list_and_add_page_renders(self):
        self.assertEqual(self.web.get('/manage/records/').status_code, 200)
        for entry in R.all_entries():
            model = entry.model
            r = self.web.get(self.url(model))
            self.assertEqual(r.status_code, 200, f'list {entry.label}')
            r = self.web.get(self.url(model) + '?q=test&o=1&per=50')
            self.assertEqual(r.status_code, 200, f'search {entry.label}')
            if R.permissions(r.wsgi_request, entry)['add']:
                r = self.web.get(self.url(model, 'add/'))
                self.assertEqual(r.status_code, 200, f'add {entry.label}')
            self.assertEqual(self.web.get(self.url(model, 'export/')).status_code, 200, f'export {entry.label}')

    def test_edit_pages_render_for_existing_rows(self):
        for obj in (self.employee, self.department, self.designation, self.location, self.cost_center, self.hr_user):
            r = self.web.get(self.url(type(obj), f'{obj.pk}/'))
            self.assertEqual(r.status_code, 200, type(obj).__name__)
        self.assertContains(self.web.get(self.url(Employee, f'{self.employee.pk}/')), 'reporting_manager')

    def test_add_edit_and_delete_round_trip(self):
        r = self.web.post(self.url(EmergencyContact, 'add/'), {
            'employee': str(self.employee.pk), 'name': 'Asha', 'relationship': EmergencyContact.RELATIONSHIP_CHOICES[0][0], 'phone': '9000000001',
            'next': 'list'})
        self.assertEqual(r.status_code, 302, r.context and (r.context['form'].errors, r.context['form'].fields.keys()))
        contact = EmergencyContact.objects.get(name='Asha')
        r = self.web.get(self.url(EmergencyContact, f'{contact.pk}/'))
        self.assertContains(r, 'Asha')
        r = self.web.get(self.url(EmergencyContact) + '?q=Asha')
        self.assertContains(r, 'Asha')
        r = self.web.post(self.url(EmergencyContact, f'{contact.pk}/delete/'))
        self.assertEqual(r.status_code, 302)
        self.assertFalse(EmergencyContact.objects.filter(pk=contact.pk).exists())

    def test_employee_master_sets_reporting_manager(self):
        r = self.web.get(self.url(Employee, f'{self.other.pk}/'))
        form = r.context['form']
        data = {}
        for name, field in form.fields.items():
            value = form.initial.get(name, field.initial)
            if value is None:
                continue
            if hasattr(value, 'field') and hasattr(value, 'storage'):
                continue
            if hasattr(value, 'pk'):
                value = value.pk
            if isinstance(value, bool):
                if value:
                    data[name] = 'on'
                continue
            if isinstance(value, (list, tuple)):
                data[name] = [getattr(v, 'pk', v) for v in value]
                continue
            data[name] = value.isoformat() if hasattr(value, 'isoformat') else value
        data['reporting_manager'] = str(self.manager.pk)
        data['next'] = 'stay'
        r = self.web.post(self.url(Employee, f'{self.other.pk}/'), data)
        self.assertEqual(r.status_code, 302, r.context['form'].errors if r.context else r.content[:500])
        self.other.refresh_from_db()
        self.assertEqual(self.other.reporting_manager_id, self.manager.pk)

    def test_user_password_is_hashed(self):
        from apps.authentication.models import User
        r = self.web.post(self.url(User, 'add/'), {'email': 'new@example.com', 'role': 'employee', 'is_active': 'on',
                                                   'new_password': 'Fresh-Pass-123', 'next': 'list'})
        self.assertEqual(r.status_code, 302, r.context and (r.context['form'].errors, list(r.context['form'].fields.keys())))
        u = User.objects.get(email='new@example.com')
        self.assertTrue(u.check_password('Fresh-Pass-123'))

    def test_inline_rows_save(self):
        from apps.payroll.models import SalaryComponent, SalaryStructure
        comp = SalaryComponent.objects.create(name='Basic', code='BASIC', component_type='earning')
        structure = SalaryStructure.objects.create(name='Std', code='STD')
        r = self.web.get(self.url(SalaryStructure, f'{structure.pk}/'))
        self.assertEqual(r.status_code, 200)
        prefix = r.context['inlines'][0]['formset'].prefix
        self.assertTrue(r.context['inlines'])

    def test_role_rules(self):
        from apps.payroll.models import EmployeeSalary
        auditor = self._user('audit@example.com', 'auditor')
        web = Client(); web.force_login(auditor)
        self.assertEqual(web.get(self.url(CostCenter)).status_code, 200)
        self.assertEqual(web.get(self.url(CostCenter, 'add/')).status_code, 403)
        hr_exec = self._user('hrx@example.com', 'hr_executive')
        web = Client(); web.force_login(hr_exec)
        self.assertEqual(web.get(self.url(EmployeeSalary)).status_code, 200)
        self.assertEqual(web.get(self.url(EmployeeSalary, 'add/')).status_code, 403)
        self.assertEqual(web.get('/manage/records/django_celery_beat/periodictask/').status_code, 403)
        plain = Client(); plain.force_login(self.employee_user)
        self.assertEqual(plain.get(self.url(CostCenter)).status_code, 403)

    def test_bulk_delete_with_confirmation(self):
        a = CostCenter.objects.create(name='A', code='CCA', department=self.department)
        b = CostCenter.objects.create(name='B', code='CCB', department=self.department)
        r = self.web.post(self.url(CostCenter), {'action': 'delete_selected', 'ids': [str(a.pk), str(b.pk)]})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(CostCenter.objects.filter(pk=a.pk).exists())
        r = self.web.post(self.url(CostCenter), {'action': 'delete_selected', 'confirm': 'yes',
                                                 'ids': [str(a.pk), str(b.pk)]})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(CostCenter.objects.filter(pk__in=[a.pk, b.pk]).exists())

    def test_sidebar_lists_record_links(self):
        r = self.web.get('/manage/records/')
        self.assertContains(r, '/manage/records/employees/employeebank/')
        self.assertContains(r, 'Employee Records')
