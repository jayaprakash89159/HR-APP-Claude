"""
WorkSphere HR - Dashboard Views
"""
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.utils import timezone
from datetime import datetime, timedelta
import calendar
import json

from apps.employees.models import Employee, Department
from apps.attendance.models import Attendance
from apps.leave_management.models import LeaveBalance, LeaveApplication, HolidayCalendar
from apps.notifications.models import Notification


def get_greeting():
    hour = timezone.now().hour
    if hour < 12:
        return "Morning"
    elif hour < 17:
        return "Afternoon"
    else:
        return "Evening"


@login_required
def home(request):
    user = request.user
    today = timezone.localdate()

    try:
        employee = user.employee_profile
    except Exception:
        employee = None

    # Route to role-specific dashboards
    if user.has_role('super_admin', 'hr_admin', 'hr_executive', 'payroll_admin', 'auditor', 'finance'):
        return hr_dashboard(request, employee, today)
    elif user.is_manager:
        return manager_dashboard(request, employee, today)
    elif employee:
        return employee_dashboard_view(request, employee, today)
    else:
        # No employee profile yet - show generic dashboard
        context = {
            'user': user,
            'employee': employee,
            'today': today,
        }
        return render(request, 'dashboard/modern_dashboard.html', context)


def employee_dashboard_view(request, employee, today):
    # Today's attendance
    today_attendance = Attendance.objects.filter(employee=employee, date=today).first()
    if today_attendance is None and today.weekday() < 5:
        today_attendance = type('MissingAttendance', (), {
            'status': 'absent',
            'clock_in': None,
            'clock_out': None,
            'get_status_display': lambda self: 'Absent',
        })()

    # Monthly stats
    month_start = today.replace(day=1)
    monthly_records = Attendance.objects.filter(
        employee=employee, date__gte=month_start, date__lte=today
    )

    monthly_stats = {
        'present': monthly_records.filter(status__in=['present', 'late_mark']).count(),
        # Do not infer absence from a missing row. An employee may be new,
        # on an unrecorded holiday, or awaiting an admin attendance decision.
        'absent': monthly_records.filter(status='absent').count(),
        'half_day': monthly_records.filter(status='half_day').count(),
        'late_mark': monthly_records.filter(status='late_mark').count(),
        'on_duty': monthly_records.filter(status='on_duty').count(),
    }

    total_mins = sum(r.effective_working_minutes for r in monthly_records)
    monthly_stats['total_hours'] = f"{total_mins // 60}h {total_mins % 60}m"

    # Leave balances
    current_year = today.year
    leave_balances = LeaveBalance.objects.filter(
        employee=employee, year=current_year
    ).select_related('leave_type')[:6]

    leave_available = sum(b.available_days for b in leave_balances)

    # Upcoming holidays
    upcoming_holidays = HolidayCalendar.objects.filter(
        date__gte=today,
        date__lte=today + timedelta(days=30),
        is_active=True
    ).order_by('date')[:5]

    # Pending leave applications
    pending_applications = LeaveApplication.objects.filter(
        employee=employee, status='pending'
    ).select_related('leave_type').order_by('-created_at')[:5]

    # Build calendar data
    cal = calendar.monthcalendar(today.year, today.month)
    month_attendance = {
        r.date: r for r in Attendance.objects.filter(
            employee=employee,
            date__year=today.year,
            date__month=today.month
        )
    }

    # Holiday dates
    holiday_dates = set(HolidayCalendar.objects.filter(
        date__year=today.year,
        date__month=today.month
    ).values_list('date', flat=True))

    calendar_days = []
    # First day offset (calendar.monthcalendar returns Monday=0)
    for week in cal:
        for day_num in week:
            if day_num == 0:
                calendar_days.append({'empty': True})
            else:
                day_date = today.replace(day=day_num)
                record = month_attendance.get(day_date)
                is_today = (day_date == today)
                is_future = day_date > today

                if is_future:
                    css = ''
                elif day_date in holiday_dates:
                    css = 'holiday'
                elif record:
                    status_css_map = {
                        'present': 'present', 'late_mark': 'present',
                        'absent': 'absent', 'half_day': 'half-day',
                        'leave': 'leave', 'on_duty': 'present',
                        'holiday': 'holiday', 'week_off': 'week-off',
                        'work_from_home': 'present',
                    }
                    css = status_css_map.get(record.status, '')
                else:
                    # Check if it's a weekday
                    if day_date.weekday() >= 5:  # Weekend
                        css = 'week-off'
                    elif record and record.status == 'absent':
                        css = 'absent'
                    else:
                        css = ''

                calendar_days.append({
                    'empty': False,
                    'day': day_num,
                    'date': day_date,
                    'is_today': is_today,
                    'css_class': css,
                    'status_display': record.get_status_display() if record else ('Holiday' if day_date in holiday_dates else 'No Record'),
                })

    context = {
        'employee': employee,
        'today': today,
        'greeting': get_greeting(),
        'today_attendance': today_attendance,
        'monthly_stats': monthly_stats,
        'leave_balances': leave_balances,
        'leave_available': int(leave_available),
        'upcoming_holidays': upcoming_holidays,
        'pending_applications': pending_applications,
        'calendar_days': calendar_days,
    }
    return render(request, 'dashboard/employee_dashboard.html', context)


def _sparkline(values, width=120, height=24, pad=3):
    """SVG polyline points for a small trend line."""
    if not values:
        return ''
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1
    step = width / max(len(values) - 1, 1)
    return ' '.join(f'{i * step:.1f},{pad + (height - 2 * pad) * (1 - (v - lo) / span):.1f}'
                    for i, v in enumerate(values))


def _approval_inbox(user, limit=8):
    """Pending leave, punches and missed punches waiting on this user now."""
    from apps.workflow import approvers
    from apps.workflow.models import SwipeRequest
    items = []

    leave_qs = (LeaveApplication.objects.filter(status='pending')
                .filter(approvers.pending_queue_q(user, 'leave', 'current_approval_level'))
                .select_related('employee', 'employee__reporting_manager', 'leave_type').order_by('created_at'))
    att_qs = (Attendance.objects.filter(approval_status='pending')
              .filter(approvers.pending_queue_q(user, 'attendance', 'approval_level'))
              .select_related('employee', 'employee__reporting_manager').order_by('date', 'clock_in'))
    swipe_qs = (SwipeRequest.objects.filter(status='pending')
                .filter(approvers.pending_queue_q(user, 'swipe_request', 'current_level'))
                .select_related('employee', 'employee__reporting_manager', 'attendance').order_by('created_at'))
    counts = {'leave': leave_qs.count(), 'attendance': att_qs.count(), 'swipe': swipe_qs.count()}

    def stage_label(emp, module, level):
        stage, total = approvers.stage_at(emp, module, level)
        return stage, ('HR Team' if stage.is_hr_team and total == 1 else f'{stage.number} of {total}')

    for app in leave_qs[:limit]:
        stage, label = stage_label(app.employee, 'leave', app.current_approval_level)
        days = format(app.total_days.normalize(), 'f')
        if app.from_date == app.to_date:
            dates = app.from_date.strftime('%d %b')
        else:
            dates = app.from_date.strftime('%d') + '–' + app.to_date.strftime('%d %b')
        items.append({'kind': 'leave', 'id': str(app.id), 'name': app.employee.get_full_name(),
                      'detail': f'{app.leave_type.name} · {dates} · {days} day(s)', 'stage': label,
                      'can_act': approvers.can_act(user, app.employee, stage), 'sort': app.created_at})
    for att in att_qs[:limit]:
        stage, label = stage_label(att.employee, 'attendance', att.approval_level)
        parts = [att.date.strftime('%d %b')]
        if att.clock_in:
            parts.append('in ' + timezone.localtime(att.clock_in).strftime('%H:%M'))
        if att.clock_out:
            parts.append('out ' + timezone.localtime(att.clock_out).strftime('%H:%M'))
        if att.clock_in_within_geofence is False:
            parts.append('outside geo-fence')
        items.append({'kind': 'attendance', 'id': str(att.id), 'name': att.employee.get_full_name(),
                      'detail': 'Punch · ' + ' · '.join(parts), 'stage': label,
                      'can_act': approvers.can_act(user, att.employee, stage), 'sort': att.created_at})
    for sw in swipe_qs[:limit]:
        stage, label = stage_label(sw.employee, 'swipe_request', sw.current_level)
        day = (sw.attendance.date if sw.attendance else sw.created_at.date()).strftime('%d %b')
        items.append({'kind': 'swipe', 'id': str(sw.id), 'name': sw.employee.get_full_name(),
                      'detail': f'Missed punch · {day}', 'stage': label,
                      'can_act': approvers.can_act(user, sw.employee, stage), 'sort': sw.created_at})
    items.sort(key=lambda i: i['sort'])
    for i in items:
        i.pop('sort')
    return items[:limit], counts


def hr_dashboard(request, employee, today):
    """HR dashboard: dark command centre (design option D)."""
    from django.db.models import Count, Q
    from apps.payroll.models import PayrollPeriod

    user = request.user
    hour = timezone.localtime().hour
    greeting = 'Morning' if hour < 12 else 'Afternoon' if hour < 17 else 'Evening'
    display_name = (employee.first_name.title() if employee else '') or user.email.split('@')[0]

    active = Employee.objects.filter(status='active')
    total_employees = active.count()
    present_statuses = ['present', 'late_mark', 'on_duty']

    # Daily present (approved punches) for the last 30 days in one query.
    start_30 = today - timedelta(days=29)
    daily = {r['date']: r for r in Attendance.objects.filter(
        date__gte=start_30, date__lte=today, approval_status='approved', employee__status='active')
        .values('date').annotate(present=Count('employee_id', filter=Q(status__in=present_statuses), distinct=True),
                                 attended=Count('employee_id', distinct=True))}
    last7 = [today - timedelta(days=i) for i in range(6, -1, -1)]
    present_7 = [daily.get(d, {}).get('present', 0) for d in last7]
    absent_7 = [max(0, total_employees - daily.get(d, {}).get('attended', 0)) for d in last7]
    joined_7 = [active.filter(joining_date__lte=d).count() for d in last7]

    # Attendance rate over working days only (days with at least one approved punch).
    rate_points = [(start_30 + timedelta(days=i)) for i in range(30)]
    rate_points = [(d, round(daily[d]['present'] * 100 / total_employees, 1))
                   for d in rate_points if d in daily and total_employees]
    rate_chart = None
    if len(rate_points) >= 2:
        width, top, bottom = 640, 14, 130
        lo = max(0, min(v for _, v in rate_points) - 5)
        hi = min(100, max(v for _, v in rate_points) + 5)
        span = (hi - lo) or 1
        step = width / (len(rate_points) - 1)
        pts = [(i * step, bottom - (v - lo) / span * (bottom - top)) for i, (_, v) in enumerate(rate_points)]
        coords = ' '.join(f'{x:.1f},{y:.1f}' for x, y in pts)
        rate_chart = {
            'line': coords, 'area': f'M0,{bottom} L{coords.replace(" ", " L")} L{width},{bottom} Z',
            'hi': f'{hi:.0f}%', 'lo': f'{lo:.0f}%', 'first': rate_points[0][0].strftime('%d %b'),
            'last_x': f'{pts[-1][0]:.1f}', 'last_y': f'{pts[-1][1]:.1f}', 'last': rate_points[-1][1],
            'avg': round(sum(v for _, v in rate_points) / len(rate_points), 1), 'days': len(rate_points),
        }

    # Today.
    today_rows = Attendance.objects.filter(date=today, employee__status='active')
    today_present = present_7[-1]
    late_today = today_rows.filter(approval_status='approved', status='late_mark').count()
    on_leave = (LeaveApplication.objects.filter(status='approved', from_date__lte=today, to_date__gte=today,
                                                employee__status='active')
                .values('employee_id').distinct().count())
    punched = today_rows.values('employee_id').distinct().count()
    no_punch = max(0, total_employees - punched - on_leave)
    pending_today = today_rows.filter(approval_status='pending').count()
    rate = round(today_present * 100 / total_employees, 1) if total_employees else 0

    inbox, counts = _approval_inbox(user)
    waiting = counts['leave'] + counts['attendance'] + counts['swipe']

    # Payroll for this month.
    period = PayrollPeriod.objects.filter(month=today.month, year=today.year).order_by('-created_at').first()
    last_paid = (PayrollPeriod.objects.filter(status__in=['approved', 'released', 'paid', 'locked'])
                 .order_by('-year', '-month').first())
    payroll = {'name': period.name if period else today.strftime('%B %Y'),
               'status': period.get_status_display() if period else 'Not created yet',
               'cutoff': period.to_date if period else None,
               'last_net': last_paid.total_net if last_paid else None,
               'last_name': last_paid.name if last_paid else None, 'blocked': 0, 'tone': 'muted'}
    if period:
        blocked = (Attendance.objects.filter(date__gte=period.from_date, date__lte=period.to_date,
                                             approval_status='pending').count()
                   + LeaveApplication.objects.filter(status='pending', from_date__lte=period.to_date,
                                                     to_date__gte=period.from_date).count())
        payroll['blocked'] = blocked
        if period.status in ('draft', 'processing') and blocked:
            payroll['status'], payroll['tone'] = 'Blocked', 'warn'
        elif period.status in ('released', 'paid', 'locked'):
            payroll['tone'] = 'ok'

    context = {
        'employee': employee, 'today': today, 'greeting': greeting, 'display_name': display_name,
        'total_employees': total_employees, 'today_present': today_present,
        'today_absent': max(0, total_employees - today_present - on_leave),
        'attendance_rate': rate, 'ring_dash': f'{rate * 4.02:.1f}',
        'late_today': late_today, 'on_leave': on_leave, 'no_punch': no_punch, 'pending_today': pending_today,
        'spark_employees': _sparkline(joined_7), 'spark_present': _sparkline(present_7),
        'spark_absent': _sparkline(absent_7),
        'waiting': waiting, 'counts': counts, 'inbox': inbox,
        'review_url': '/leave/requests/' if counts['leave'] else '/manage/attendance/approvals/',
        'rate_chart': rate_chart, 'payroll': payroll,
    }
    return render(request, 'dashboard/hr_dashboard.html', context)


def manager_dashboard(request, employee, today):
    # Get team members
    team = Employee.objects.filter(reporting_manager=employee, status='active')
    team_ids = team.values_list('id', flat=True)

    approved_team_today = Attendance.objects.filter(
        date=today, employee_id__in=team_ids, approval_status='approved'
    )
    team_present = approved_team_today.filter(
        status__in=['present', 'late_mark', 'on_duty']
    ).values('employee_id').distinct().count()
    team_absent = team.count() - approved_team_today.values('employee_id').distinct().count()
    pending_leaves = LeaveApplication.objects.filter(
        employee__in=team, status='pending'
    ).select_related('employee', 'leave_type').order_by('-created_at')[:5]

    context = {
        'employee': employee,
        'today': today,
        'greeting': get_greeting(),
        'team': team,
        'team_count': team.count(),
        'team_present': team_present,
        'team_absent': team_absent,
        'pending_leaves': pending_leaves,
    }
    return render(request, 'dashboard/manager_dashboard.html', context)
