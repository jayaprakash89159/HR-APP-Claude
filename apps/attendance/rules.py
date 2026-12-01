"""Attendance rules: office timing, grace period, the monthly late-coming
allowance and the short-hours rule. HR switches each rule on or off in
AttendancePolicy (Manage → Attendance → Attendance Rules).

A punched day stays 'pending' until both the in and the out punch are
approved; only then is it marked present / late / half day / absent.
"""
from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal

from django.utils import timezone

from .models import Attendance, AttendancePolicy


@dataclass
class Timing:
    start: time
    end: time
    grace: int
    full_day_hours: Decimal
    half_day_hours: Decimal
    source: str


def timing_for(employee, on_date, policy=None):
    """The employee's shift timing on that date, or the company office timing."""
    from apps.shifts.models import current_shift
    policy = policy or AttendancePolicy.load()
    shift = current_shift(employee, on_date)
    if shift:
        return Timing(shift.start_time, shift.end_time, shift.grace_period_minutes,
                      Decimal(shift.full_day_hours), Decimal(shift.minimum_hours), f'shift {shift.code}')
    return Timing(policy.office_start_time, policy.office_end_time, policy.grace_minutes,
                  Decimal(policy.full_day_hours), Decimal(policy.half_day_hours), 'office timing')


def _at(on_date, t):
    return timezone.make_aware(datetime.combine(on_date, t))


def set_late_minutes(att, timing):
    if not att.clock_in:
        att.late_minutes = 0
        return
    att.late_minutes = max(0, int((att.clock_in - _at(att.date, timing.start)).total_seconds() // 60))


def late_number(att):
    """Which late arrival of the calendar month this day is (0 if on time).
    Earlier late days count unless their punch was rejected."""
    if att.late_minutes <= 0:
        return 0
    earlier = (Attendance.objects.filter(employee=att.employee, date__year=att.date.year, date__month=att.date.month,
                                         date__lt=att.date, late_minutes__gt=0)
               .exclude(approval_status='rejected').exclude(pk=att.pk).count())
    return earlier + 1


def set_hours(att, timing):
    if not (att.clock_in and att.clock_out):
        return
    total = max(0, int((att.clock_out - att.clock_in).total_seconds() // 60))
    att.total_working_minutes = total
    att.effective_working_minutes = max(0, total - (att.total_break_minutes or 0))
    if timing.source.startswith('shift'):  # as before: automatic overtime only against a shift
        full = int(timing.full_day_hours * 60)
        att.overtime_minutes = max(att.overtime_minutes or 0, att.effective_working_minutes - full)
    att.early_leaving_minutes = max(0, int((_at(att.date, timing.end) - att.clock_out).total_seconds() // 60)) \
        if timing.end > timing.start else 0


def on_punch(att):
    """Recalculate late minutes, hours and the provisional late number after a
    punch. The day itself waits for approval."""
    timing = timing_for(att.employee, att.date)
    set_late_minutes(att, timing)
    set_hours(att, timing)
    att.late_count = late_number(att)
    att.status = 'pending'


def late_breach(att, policy, timing):
    """True when this late arrival goes over the rules: beyond the monthly
    allowance, or (if HR chose so) after the grace period."""
    if not policy.late_rule_enabled or att.late_minutes <= 0:
        return False
    if att.late_count > policy.late_allowed_per_month:
        return True
    return policy.beyond_grace_action == 'half_day' and att.late_minutes > timing.grace


def finalize(att, policy=None):
    """Work out the day's status once both punches are approved."""
    policy = policy or AttendancePolicy.load()
    if not (att.clock_in and att.clock_out):
        att.status = 'pending'
        return
    timing = timing_for(att.employee, att.date, policy)
    set_late_minutes(att, timing)
    set_hours(att, timing)
    att.late_count = late_number(att)

    status = 'present'
    if policy.hours_rule_enabled:
        if att.effective_working_minutes < timing.half_day_hours * 60:
            status = 'absent'
        elif att.effective_working_minutes < timing.full_day_hours * 60:
            status = 'half_day'

    penalty = ''
    if late_breach(att, policy, timing):
        if att.late_decided_by_id and att.late_penalty in ('half_day', 'waived'):
            penalty = att.late_penalty            # HR already decided this day
        else:
            penalty = 'half_day' if policy.late_action == 'auto' else 'review'
    att.late_penalty = penalty

    if status == 'present':
        if penalty == 'half_day':
            status = 'half_day'
        elif att.late_minutes > 0:
            status = 'late_mark'
    att.status = status


def decide_late(att, user, keep_full_day):
    """HR's call on a late arrival that broke the rules."""
    att.late_penalty = 'waived' if keep_full_day else 'half_day'
    att.late_decided_by = user
    att.late_decided_at = timezone.now()
    if att.approval_status == 'approved' and att.clock_out:
        finalize(att)
        if keep_full_day:
            att.late_penalty = 'waived'
    att.save()


def describe(policy, timing=None):
    """One-paragraph plain-English summary of the rules for the settings page."""
    t = timing or Timing(policy.office_start_time, policy.office_end_time, policy.grace_minutes,
                         policy.full_day_hours, policy.half_day_hours, 'office timing')
    start = t.start.strftime('%I:%M %p').lstrip('0')
    lines = [f'Office starts at {start}. Arriving after {start} is a late arrival.']
    if policy.late_rule_enabled:
        n = policy.late_allowed_per_month
        lines.append(f'Each month the first {n} late arrival{"s" if n != 1 else ""} '
                     f'within {t.grace} minutes are allowed and the day stays full.')
        what = 'is marked half day (HR can change it to a full day)' if policy.late_action == 'auto' \
            else 'is flagged for HR to decide half day or full day'
        lines.append(f'Late arrival number {n + 1} and every one after it in the month {what}.')
        if policy.beyond_grace_action == 'half_day':
            lines.append(f'Arriving more than {t.grace} minutes late is treated the same way straight away.')
    else:
        lines.append('The late-coming rule is off: late arrivals are only recorded.')
    if policy.hours_rule_enabled:
        lines.append(f'Working less than {t.full_day_hours.normalize()} hours makes the day a half day, '
                     f'and less than {t.half_day_hours.normalize()} hours makes it absent.')
    lines.append('A day is marked present, half day or absent only after both the in and the out punch are approved.')
    return lines
