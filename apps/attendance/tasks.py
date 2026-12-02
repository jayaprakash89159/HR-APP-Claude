"""WorkSphere HR - Attendance Celery Tasks"""
from celery import shared_task
from django.utils import timezone


@shared_task(name='apps.attendance.tasks.auto_punch_out')
def auto_punch_out():
    """Auto clock-out employees who forgot to clock out"""
    from apps.attendance.models import Attendance
    now = timezone.localtime()
    today = now.date()

    # Clock-in sets status to present/late_mark/absent, so match on the punch itself.
    pending = Attendance.objects.filter(
        date=today,
        clock_in__isnull=False,
        clock_out__isnull=True,
    )

    from apps.attendance import rules
    count = 0
    for record in pending:
        record.clock_out = now.replace(hour=23, minute=59, second=0, microsecond=0)
        record.admin_remarks = 'Auto punched out by system at midnight'
        # The out punch was not made by the employee, so an approver must look at it.
        record.approval_status = 'pending'
        record.approval_level = 1
        rules.on_punch(record)
        record.save()
        count += 1

    return f'Auto punched out {count} employees'


@shared_task(name='apps.attendance.tasks.generate_daily_summary')
def generate_daily_summary():
    """Return the current day's recorded attendance without creating records."""
    today = timezone.localdate()
    return f'Attendance summary available for {today}; no records were created'
