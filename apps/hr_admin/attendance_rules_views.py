"""HR pages for the attendance rules and for deciding late arrivals."""
from datetime import date

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.attendance import rules
from apps.attendance.models import Attendance, AttendancePolicy

from .views import admin_required

INPUT = 'w-full px-3 py-2 border border-gray-300 rounded-lg text-sm'


class PolicyForm(forms.ModelForm):
    class Meta:
        model = AttendancePolicy
        fields = ['office_start_time', 'office_end_time', 'grace_minutes',
                  'late_rule_enabled', 'late_allowed_per_month', 'late_action', 'beyond_grace_action',
                  'hours_rule_enabled', 'full_day_hours', 'half_day_hours']
        widgets = {
            'office_start_time': forms.TimeInput(attrs={'type': 'time'}, format='%H:%M'),
            'office_end_time': forms.TimeInput(attrs={'type': 'time'}, format='%H:%M'),
            'late_action': forms.RadioSelect, 'beyond_grace_action': forms.RadioSelect,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if not isinstance(field.widget, (forms.CheckboxInput, forms.RadioSelect)):
                field.widget.attrs.setdefault('class', INPUT)

    def clean(self):
        data = super().clean()
        start, end = data.get('office_start_time'), data.get('office_end_time')
        if start and end and start == end:
            self.add_error('office_end_time', 'Office end time must differ from the start time.')
        full, half = data.get('full_day_hours'), data.get('half_day_hours')
        if full is not None and half is not None and half > full:
            self.add_error('half_day_hours', 'Half-day hours cannot be more than full-day hours.')
        return data


def _hr_only(user):
    if not getattr(user, 'can_manage_employees', False):
        raise PermissionDenied('Only HR can change attendance rules or decide late arrivals.')


@admin_required
def attendance_rules(request):
    policy = AttendancePolicy.load()
    can_edit = getattr(request.user, 'can_manage_employees', False)
    form = PolicyForm(request.POST or None, instance=policy)
    if request.method == 'POST':
        _hr_only(request.user)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.updated_by = request.user
            obj.save()
            messages.success(request, 'Attendance rules saved. They apply to days approved from now on.')
            return redirect('hr_admin:attendance_rules')
    return render(request, 'hr_admin/attendance/rules.html', {
        'form': form, 'policy': policy, 'summary': rules.describe(policy), 'can_edit': can_edit,
    })


@admin_required
def late_arrivals(request):
    today = date.today()
    try:
        y, m = (int(x) for x in request.GET.get('month', f'{today:%Y-%m}').split('-'))
        month = date(y, m, 1)
    except ValueError:
        month = today.replace(day=1)
    show = request.GET.get('show', 'action')
    qs = (Attendance.objects.filter(date__year=month.year, date__month=month.month, late_minutes__gt=0)
          .exclude(approval_status='rejected')
          .select_related('employee', 'employee__department', 'late_decided_by').order_by('-date', 'employee__first_name'))
    counts = {
        'action': qs.filter(late_penalty__in=('half_day', 'review', 'waived')).count(),
        'review': qs.filter(late_penalty='review').count(),
        'all': qs.count(),
    }
    if show == 'review':
        qs = qs.filter(late_penalty='review')
    elif show == 'action':
        qs = qs.filter(late_penalty__in=('half_day', 'review', 'waived'))
    policy = AttendancePolicy.load()
    return render(request, 'hr_admin/attendance/late.html', {
        'records': qs[:500], 'month': month, 'show': show, 'counts': counts, 'policy': policy,
        'can_edit': getattr(request.user, 'can_manage_employees', False),
    })


@admin_required
@require_POST
def late_decide(request, pk):
    _hr_only(request.user)
    att = get_object_or_404(Attendance.objects.select_related('employee'), pk=pk)
    if att.employee.user_id == request.user.id:
        raise PermissionDenied('You cannot decide your own late arrival.')
    if not att.late_penalty:
        messages.error(request, 'This late arrival is within the rules; there is nothing to decide.')
    else:
        full = request.POST.get('decision') == 'full_day'
        rules.decide_late(att, request.user, keep_full_day=full)
        what = 'kept as a full day' if full else 'marked half day'
        note = '' if att.approval_status == 'approved' and att.clock_out else \
            ' It takes effect once both punches are approved.'
        messages.success(request, f'{att.employee.get_full_name()} on {att.date:%d %b}: {what}.{note}')
    nxt = request.POST.get('next', '')
    return redirect(nxt if nxt.startswith('/manage/') else 'hr_admin:late_arrivals')
