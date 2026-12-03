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

    def test_mobile_login_works_in_browser_already_signed_in_to_web(self):
        """The /m/ app shares the web portal's cookies; a web session must not
        make the token login (or token refresh) demand a CSRF token."""
        User.objects.create_user(email='emp@example.com', password='Vishwa@1234x', role='employee')
        c = Client(enforce_csrf_checks=True)
        c.get('/auth/login/')
        c.post('/auth/login/', {'email': 'emp@example.com', 'password': 'Vishwa@1234x',
                                'csrfmiddlewaretoken': c.cookies['csrftoken'].value})
        self.assertIn('_auth_user_id', c.session)
        r = c.post('/api/v1/auth/login/', {'email': 'emp@example.com', 'password': 'Vishwa@1234x'},
                   content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)
        r = c.post('/api/v1/auth/token/refresh/', {'refresh': r.json()['refresh']}, content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)

    def test_saving_lowercases(self):
        user = User.objects.create_user(email='a@b.com', password='x')
        user.email = 'New.Person@Company.IN'
        user.save()
        user.refresh_from_db()
        self.assertEqual(user.email, 'new.person@company.in')
