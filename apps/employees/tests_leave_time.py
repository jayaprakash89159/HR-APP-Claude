"""Leave and Time menus: requests employees raise, and what HR approval in the Request Inbox does."""
from datetime import timedelta
from decimal import Decimal

from django.test import Client
from django.utils import timezone

from apps.api.tests import BaseFixture
from apps.attendance.models import Attendance, ODApplication, OvertimeRequest
from apps.leave_management.models import (CompOffRequest, LeaveAdjustmentRequest, LeaveApplication, LeaveBalance,
                                          LeaveCancellation, LeaveEncashmentRequest, LeavePlan, LeaveType)
from apps.payroll.models import EmployeeSalary, PayrollAdjustment, PayrollPeriod, SalaryStructure
from apps.shifts.models import EmployeeShiftAssignment, Shift, ShiftChangeRequest, current_shift


class LeaveTimeTests(BaseFixture):
    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()
        self.web = Client(); self.web.force_login(self.employee_user)
        self.hr = Client(); self.hr.force_login(self.hr_user)
        self.cl = LeaveType.objects.create(name='Earned Leave', code='EL', category='earned', days_allowed_per_year=15,
                                           is_encashable=True, min_balance_for_encashment=Decimal('2'))
        self.co = LeaveType.objects.create(name='Comp Off', code='CO', category='comp_off', days_allowed_per_year=0)
        self.bal = LeaveBalance.objects.create(employee=self.employee, leave_type=self.cl, year=self.today.year,
                                               entitled_days=Decimal('10'))

    def decide(self, kind, pk, decision='approved'):
        return self.hr.post('/manage/requests/', {'kind': kind, 'pk': str(pk), 'decision': decision, 'remarks': 'ok'})

    def test_pages_open(self):
        for url in ('/me/leave/register/', '/me/leave/rules/', '/me/leave/planner/', '/me/leave/planner/add/',
                    '/me/leave/cancel/', '/me/leave/od-cancel/', '/me/leave/comp-off/', '/me/leave/encashment/',
                    '/me/leave/adjustment/', '/me/time/overtime/', '/me/time/shift-change/'):
            self.assertEqual(self.web.get(url).status_code, 200, url)
        self.assertEqual(self.hr.get('/manage/requests/').status_code, 200)
        self.assertEqual(self.web.get('/manage/requests/').status_code, 403)

    def test_comp_off_credit_on_approval(self):
        r = self.web.post('/me/leave/comp-off/', {'worked_date': self.today - timedelta(days=3), 'days': '1', 'reason': 'Sunday go-live'})
        self.assertEqual(r.status_code, 302)
        req = CompOffRequest.objects.get(employee=self.employee)
        self.decide('comp_off', req.pk)
        req.refresh_from_db()
        self.assertEqual(req.status, 'approved')
        self.assertEqual(LeaveBalance.objects.get(employee=self.employee, leave_type=self.co).entitled_days, Decimal('1'))
        self.assertContains(self.web.get('/me/leave/register/'), 'Comp off for working')

    def test_encashment_limits_and_payroll(self):
        r = self.web.post('/me/leave/encashment/', {'leave_type': self.cl.pk, 'days': '9'})
        self.assertContains(r, 'You can encash up to 8')
        self.web.post('/me/leave/encashment/', {'leave_type': self.cl.pk, 'days': '3'})
        req = LeaveEncashmentRequest.objects.get(employee=self.employee)
        self.decide('encashment', req.pk)
        req.refresh_from_db()
        self.assertEqual(req.status, 'pending')  # refused: no payroll period and no salary yet
        PayrollPeriod.objects.create(name='This month', month=self.today.month, year=self.today.year,
                                     from_date=self.today.replace(day=1), to_date=self.today.replace(day=28))
        EmployeeSalary.objects.create(employee=self.employee, salary_structure=SalaryStructure.objects.create(name='S', code='S1'),
                                      ctc=Decimal('360000'), monthly_ctc=Decimal('30000'), basic=Decimal('15600'),
                                      gross_salary=Decimal('30000'), effective_from=self.today.replace(day=1))
        self.decide('encashment', req.pk)
        req.refresh_from_db()
        self.bal.refresh_from_db()
        self.assertEqual(req.status, 'approved')
        self.assertEqual(self.bal.encashed, Decimal('3'))
        adj = PayrollAdjustment.objects.get(employee=self.employee)
        self.assertEqual(adj.amount, Decimal('1800.00'))  # 15600 / 26 * 3

    def test_adjustment(self):
        self.web.post('/me/leave/adjustment/', {'leave_type': self.cl.pk, 'days': '-2', 'reason': 'Double credit'})
        self.decide('leave_adjustment', LeaveAdjustmentRequest.objects.get().pk)
        self.bal.refresh_from_db()
        self.assertEqual(self.bal.entitled_days, Decimal('8'))

    def test_overtime_goes_onto_attendance(self):
        day = self.today - timedelta(days=1)
        self.web.post('/me/time/overtime/', {'date': day, 'hours': '2', 'reason': 'Month end'})
        req = OvertimeRequest.objects.get()
        self.decide('overtime', req.pk)
        req.refresh_from_db()
        self.assertEqual(req.status, 'pending')  # no attendance that day
        Attendance.objects.create(employee=self.employee, date=day, status='present', approval_status='approved')
        self.decide('overtime', req.pk)
        self.assertEqual(Attendance.objects.get(employee=self.employee, date=day).overtime_minutes, 120)

    def test_shift_change_temporary_then_back(self):
        general = Shift.objects.create(name='General', code='GEN', start_time='09:00', end_time='18:00')
        night = Shift.objects.create(name='Night', code='NGT', start_time='21:00', end_time='06:00', is_night_shift=True)
        EmployeeShiftAssignment.objects.create(employee=self.employee, shift=general, effective_from=self.today - timedelta(days=30))
        start, end = self.today + timedelta(days=2), self.today + timedelta(days=4)
        self.web.post('/me/time/shift-change/', {'requested_shift': night.pk, 'from_date': start, 'to_date': end, 'reason': 'Project'})
        self.decide('shift_change', ShiftChangeRequest.objects.get().pk)
        self.assertEqual(current_shift(self.employee, start), night)
        self.assertEqual(current_shift(self.employee, end + timedelta(days=1)), general)
        self.assertEqual(current_shift(self.employee, self.today), general)

    def test_on_duty_marks_attendance_and_cancel(self):
        d = self.today
        self.web.post('/me/time/on-duty/', {'od_type': 'client_visit', 'from_date': d, 'to_date': d + timedelta(days=1), 'reason': 'Client'})
        od = ODApplication.objects.get()
        self.decide('on_duty', od.pk)
        self.assertEqual(Attendance.objects.filter(employee=self.employee, status='on_duty', approval_status='approved').count(), 2)
        self.web.post('/me/time/on-duty/', {'od_type': 'training', 'from_date': d, 'to_date': d, 'reason': 'Course'})
        second = ODApplication.objects.filter(status='pending').get()
        self.web.post('/me/leave/od-cancel/', {'cancel': str(second.pk)})
        second.refresh_from_db()
        self.assertEqual(second.status, 'cancelled')

    def test_leave_cancellation(self):
        future = LeaveApplication.objects.create(employee=self.employee, leave_type=self.cl, from_date=self.today + timedelta(days=5),
                                                 to_date=self.today + timedelta(days=6), total_days=2, reason='Trip', status='approved')
        self.bal.availed = Decimal('2'); self.bal.save()
        self.web.post('/me/leave/cancel/', {'pk': str(future.pk)})
        future.refresh_from_db(); self.bal.refresh_from_db()
        self.assertEqual((future.status, self.bal.availed), ('cancelled', Decimal('0')))
        started = LeaveApplication.objects.create(employee=self.employee, leave_type=self.cl, from_date=self.today,
                                                  to_date=self.today + timedelta(days=1), total_days=2, reason='Ill', status='approved')
        self.bal.availed = Decimal('2'); self.bal.save()
        self.web.post('/me/leave/cancel/', {'pk': str(started.pk), 'reason': 'Recovered'})
        started.refresh_from_db()
        self.assertEqual(started.status, 'approved')
        self.decide('leave_cancellation', LeaveCancellation.objects.get().pk)
        started.refresh_from_db(); self.bal.refresh_from_db()
        self.assertEqual((started.status, self.bal.availed), ('cancelled', Decimal('0')))

    def test_planner(self):
        d = self.today + timedelta(days=10)
        self.web.post('/me/leave/planner/add/', {'from_date': d, 'to_date': d, 'note': 'Wedding'})
        self.assertTrue(LeavePlan.objects.filter(employee=self.employee).exists())
        self.assertContains(self.web.get(f'/me/leave/planner/?month={d:%Y-%m}'), 'Wedding')
        past = self.web.post('/me/leave/planner/add/', {'from_date': self.today - timedelta(days=1), 'to_date': self.today})
        self.assertEqual(past.status_code, 200)

    def test_employee_can_cancel_own_pending_from_my_requests(self):
        self.web.post('/me/time/overtime/', {'date': self.today, 'hours': '1', 'reason': 'x'})
        req = OvertimeRequest.objects.get()
        self.web.post('/me/requests/', {'kind': 'ot', 'pk': str(req.pk)})
        req.refresh_from_db()
        self.assertEqual(req.status, 'cancelled')
