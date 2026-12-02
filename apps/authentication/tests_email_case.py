from django.test import Client, TestCase

from apps.authentication.models import User


class EmailCaseLoginTests(TestCase):
    def test_capitalised_email_can_log_in(self):
        user = User.objects.create_user(email='Jayaprakash@Example.com', password='Vishwa@1234x', role='hr_admin')
        self.assertEqual(user.email, 'jayaprakash@example.com')
        for typed in ('Jayaprakash@Example.com', 'jayaprakash@example.com', ' JAYAPRAKASH@example.com '):
            c = Client()
            r = c.post('/auth/login/', {'email': typed, 'password': 'Vishwa@1234x'})
            self.assertIn('_auth_user_id', c.session, f'{typed!r} could not log in (status {r.status_code})')

    def test_saving_lowercases(self):
        user = User.objects.create_user(email='a@b.com', password='x')
        user.email = 'New.Person@Company.IN'
        user.save()
        user.refresh_from_db()
        self.assertEqual(user.email, 'new.person@company.in')
