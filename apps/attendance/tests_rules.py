"""Attendance rules: grace period, monthly late allowance, HR decision, rules on/off,
and the day being marked only once both punches are approved."""
from datetime import date, datetime, time

from django.test import Client
from django.utils import timezone

from apps.api.tests import BaseFixture
from apps.attendance import rules
from apps.attendance.models import Attendance, AttendancePolicy
from apps.attendance.views import decide_attendance
from apps.payroll.models import PayrollPeriod
from apps.payroll.services.calculator import pending_approvals

# Working days in October 2026 (Mon 5 .. Fri 9, Mon 12)
DAYS = [date(2026, 10, d) for d in (5, 6, 7, 8, 9, 12)]


def at(day, hh, mm):
    return timezone.make_aware(datetime.combine(day, time(hh, mm)))


class AttendanceRulesTests(BaseFixture):
    def setUp(self):
        super().setUp()
        self.policy = AttendancePolicy.load()  # defaults: 10:00-18:00, grace 15, 3 a month, auto half day
        self.hr_web = Client(); self.hr_web.force_login(self.hr_user)

    def punch(self, day, cin, cout=None, approve=True):
        att = Attendance.objects.create(employee=self.employee, date=day, clock_in=at(day, *cin), status='pending')
        if cout:
            att.clock_out = at(day, *cout)
        rules.on_punch(att)
        att.save()
        if approve:
            decide_attendance(att, self.hr_user, 'approved')
        return att

    def test_fourth_late_in_month_is_half_day(self):
        days = [self.punch(d, (10, 8), (18, 30)) for d in DAYS[:4]]
        self.assertEqual([a.status for a in days[:3]], ['late_mark'] * 3)
        self.assertEqual([a.late_count for a in days], [1, 2, 3, 4])
        fourth = days[3]
        self.assertEqual((fourth.status, fourth.late_penalty), ('half_day', 'half_day'))
        self.assertIn('late #4', fourth.status_label)
        on_time = self.punch(DAYS[4], (9, 55), (18, 30))
        self.assertEqual((on_time.status, on_time.late_count), ('present', 0))

    def test_hr_keeps_full_day_or_half_day(self):
        fourth = [self.punch(d, (10, 5), (18, 30)) for d in DAYS[:4]][3]
        r = self.hr_web.post(f'/manage/attendance/late/{fourth.pk}/', {'decision': 'full_day'})
        self.assertEqual(r.status_code, 302)
        fourth.refresh_from_db()
        self.assertEqual((fourth.status, fourth.late_penalty), ('late_mark', 'waived'))
        self.hr_web.post(f'/manage/attendance/late/{fourth.pk}/', {'decision': 'half_day'})
        fourth.refresh_from_db()
        self.assertEqual((fourth.status, fourth.late_penalty), ('half_day', 'half_day'))
        self.assertContains(self.hr_web.get('/manage/attendance/late/?month=2026-10'), self.employee.get_full_name())
        emp = Client(); emp.force_login(self.employee_user)
        self.assertEqual(emp.post(f'/manage/attendance/late/{fourth.pk}/', {'decision': 'full_day'}).status_code, 403)

    def test_rule_switched_off(self):
        self.policy.late_rule_enabled = False
        self.policy.save()
        fourth = [self.punch(d, (10, 8), (18, 30)) for d in DAYS[:4]][3]
        self.assertEqual((fourth.status, fourth.late_penalty), ('late_mark', ''))

    def test_review_mode_waits_for_hr_and_blocks_payroll(self):
        self.policy.late_action = 'review'
        self.policy.save()
        fourth = [self.punch(d, (10, 8), (18, 30)) for d in DAYS[:4]][3]
        self.assertEqual((fourth.status, fourth.late_penalty), ('late_mark', 'review'))
        period = PayrollPeriod.objects.create(name='Oct', month=10, year=2026, from_date=date(2026, 10, 1),
                                              to_date=date(2026, 10, 31))
        self.assertEqual(pending_approvals(period, [self.employee])[0]['pending_attendance'], 1)
        self.hr_web.post(f'/manage/attendance/late/{fourth.pk}/', {'decision': 'half_day'})
        self.assertEqual(pending_approvals(period, [self.employee]), [])

    def test_after_grace_half_day_option(self):
        self.policy.beyond_grace_action = 'half_day'
        self.policy.save()
        first = self.punch(DAYS[0], (10, 40), (19, 0))
        self.assertEqual((first.late_count, first.status), (1, 'half_day'))
        within = self.punch(DAYS[1], (10, 10), (19, 0))
        self.assertEqual(within.status, 'late_mark')

    def test_rejected_late_day_does_not_count(self):
        bad = self.punch(DAYS[0], (10, 8), (18, 30), approve=False)
        decide_attendance(bad, self.hr_user, 'rejected')
        days = [self.punch(d, (10, 8), (18, 30)) for d in DAYS[1:4]]
        self.assertEqual([a.late_count for a in days], [1, 2, 3])
        self.assertEqual(days[-1].status, 'late_mark')

    def test_marked_only_after_in_and_out_approved(self):
        att = self.punch(DAYS[0], (9, 50))
        self.assertEqual((att.status, att.status_label), ('pending', 'In approved · no clock-out yet'))
        att.clock_out = at(DAYS[0], 18, 15)
        att.approval_status = 'pending'
        rules.on_punch(att)
        att.save()
        self.assertEqual((att.status, att.status_label), ('pending', 'Out punch awaiting approval'))
        decide_attendance(att, self.hr_user, 'approved')
        self.assertEqual((att.status, att.status_label), ('present', 'Present'))
        fresh = self.punch(DAYS[1], (9, 50), (18, 0), approve=False)
        self.assertEqual(fresh.status_label, 'In & out awaiting approval')

    def test_short_hours_rule(self):
        self.assertEqual(self.punch(DAYS[0], (9, 55), (15, 0)).status, 'half_day')   # 5h < 7h
        self.assertEqual(self.punch(DAYS[1], (9, 55), (12, 0)).status, 'absent')     # 2h < 4h
        self.policy.hours_rule_enabled = False
        self.policy.save()
        self.assertEqual(self.punch(DAYS[2], (9, 55), (12, 0)).status, 'present')

    def test_shift_timing_wins_over_office_timing(self):
        from apps.shifts.models import EmployeeShiftAssignment, Shift
        early = Shift.objects.create(name='Early', code='EAR', start_time='07:00', end_time='15:00', grace_period_minutes=10,
                                     full_day_hours=7, minimum_hours=4)
        EmployeeShiftAssignment.objects.create(employee=self.employee, shift=early, effective_from=date(2026, 1, 1))
        att = self.punch(DAYS[0], (7, 20), (15, 30))
        self.assertEqual((att.late_minutes, att.status), (20, 'late_mark'))

    def test_rules_page(self):
        self.assertContains(self.hr_web.get('/manage/attendance/rules/'), 'Late-coming rule')
        data = {'office_start_time': '09:30', 'office_end_time': '18:30', 'grace_minutes': 10,
                'late_rule_enabled': 'on', 'late_allowed_per_month': 2, 'late_action': 'review',
                'beyond_grace_action': 'count', 'full_day_hours': '8', 'half_day_hours': '4'}
        self.assertEqual(self.hr_web.post('/manage/attendance/rules/', data).status_code, 302)
        p = AttendancePolicy.load()
        self.assertEqual((p.grace_minutes, p.late_allowed_per_month, p.late_action, p.hours_rule_enabled),
                         (10, 2, 'review', False))
        bad = dict(data, half_day_hours='9')
        self.assertContains(self.hr_web.post('/manage/attendance/rules/', bad), 'cannot be more than')
        emp = Client(); emp.force_login(self.employee_user)
        self.assertEqual(emp.get('/manage/attendance/rules/').status_code, 403)
