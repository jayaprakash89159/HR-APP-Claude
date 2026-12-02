"""
WorkSphere HR - Attendance Models
Complete attendance management with geo-fencing
"""
from django.db import models
from django.conf import settings
from apps.employees.models import Employee
import uuid


class Attendance(models.Model):
    STATUS_CHOICES = [
        ('present', 'Present'),
        ('absent', 'Absent'),
        ('half_day', 'Half Day'),
        ('late_mark', 'Late Mark'),
        ('holiday', 'Holiday'),
        ('week_off', 'Week Off'),
        ('on_duty', 'On Duty'),
        ('work_from_home', 'Work From Home'),
        ('leave', 'Leave'),
        ('comp_off', 'Comp Off'),
        ('short_leave', 'Short Leave'),
        # A punched day is only marked present/half day/absent once both
        # the in and the out punch are approved; until then it is pending.
        ('pending', 'Awaiting Approval'),
    ]

    SOURCE_CHOICES = [
        ('web', 'Web'), ('mobile', 'Mobile'), ('biometric', 'Biometric'),
        ('qr', 'QR Code'), ('admin', 'Admin'), ('auto', 'Auto'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='attendance_records')
    date = models.DateField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='absent')

    # Clock times
    clock_in = models.DateTimeField(null=True, blank=True)
    clock_out = models.DateTimeField(null=True, blank=True)

    # Break times
    break_in = models.DateTimeField(null=True, blank=True)
    break_out = models.DateTimeField(null=True, blank=True)
    total_break_minutes = models.PositiveIntegerField(default=0)

    # Hours
    total_working_minutes = models.PositiveIntegerField(default=0)
    effective_working_minutes = models.PositiveIntegerField(default=0)
    overtime_minutes = models.PositiveIntegerField(default=0)

    # Late/Early
    late_minutes = models.PositiveIntegerField(default=0, help_text='Minutes after office start time')
    early_leaving_minutes = models.PositiveIntegerField(default=0)
    # Late-coming rule (see AttendancePolicy): which late arrival of the month
    # this was, and what happened to it.
    LATE_PENALTY_CHOICES = [
        ('', 'None'),
        ('half_day', 'Half day'),
        ('review', 'Awaiting HR decision'),
        ('waived', 'Kept as full day'),
    ]
    late_count = models.PositiveSmallIntegerField(default=0, help_text='Nth late arrival of the month (0 = on time)')
    late_penalty = models.CharField(max_length=10, choices=LATE_PENALTY_CHOICES, blank=True, default='')
    late_decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                        on_delete=models.SET_NULL, related_name='late_decisions')
    late_decided_at = models.DateTimeField(null=True, blank=True)
    clock_in_approved = models.BooleanField(default=False)

    # Source
    clock_in_source = models.CharField(max_length=15, choices=SOURCE_CHOICES, blank=True)
    clock_out_source = models.CharField(max_length=15, choices=SOURCE_CHOICES, blank=True)

    # Location at clock in
    clock_in_latitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    clock_in_longitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    clock_in_address = models.TextField(blank=True)
    clock_in_within_geofence = models.BooleanField(null=True, blank=True)

    # Location at clock out
    clock_out_latitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    clock_out_longitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    clock_out_address = models.TextField(blank=True)
    clock_out_within_geofence = models.BooleanField(null=True, blank=True)

    # Selfie at clock in/out
    clock_in_selfie = models.ImageField(upload_to='attendance/selfies/', null=True, blank=True)
    clock_out_selfie = models.ImageField(upload_to='attendance/selfies/', null=True, blank=True)

    # Work from home
    is_wfh = models.BooleanField(default=False)
    wfh_approved = models.BooleanField(default=False)

    # Remarks
    remarks = models.TextField(blank=True)
    admin_remarks = models.TextField(blank=True)

    # Regularization
    is_regularized = models.BooleanField(default=False)
    regularized_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                        on_delete=models.SET_NULL, related_name='regularized_attendance')
    regularized_at = models.DateTimeField(null=True, blank=True)

    # Shift reference
    shift = models.ForeignKey('shifts.Shift', null=True, blank=True, on_delete=models.SET_NULL)

    # ── Approval workflow ──────────────────────────────────────
    # A punch (photo + GPS) only counts in reports once approved.
    # Until then it's 'pending' and visible only to the employee
    # themselves as their own "today" status.
    APPROVAL_CHOICES = [
        ('pending', 'Pending Approval'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]
    approval_status = models.CharField(max_length=10, choices=APPROVAL_CHOICES, default='pending')
    # Stage of the approval chain a pending record is waiting at (1 or 2).
    approval_level = models.PositiveSmallIntegerField(default=1)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name='approved_attendance')
    approved_at = models.DateTimeField(null=True, blank=True)
    approval_remarks = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'hr_attendance'
        unique_together = ['employee', 'date']
        ordering = ['-date']
        indexes = [
            models.Index(fields=['employee', 'date']),
            models.Index(fields=['date', 'status']),
            models.Index(fields=['employee', '-date']),
        ]

    def __str__(self):
        return f"{self.employee} - {self.date} - {self.status}"

    def calculate_hours(self):
        if self.clock_in and self.clock_out:
            total = (self.clock_out - self.clock_in).total_seconds() / 60
            self.total_working_minutes = int(total)
            self.effective_working_minutes = int(total) - self.total_break_minutes
            self.save(update_fields=['total_working_minutes', 'effective_working_minutes'])

    @property
    def working_hours_display(self) -> str:
        minutes = self.effective_working_minutes
        hours = minutes // 60
        mins = minutes % 60
        return f"{hours}h {mins}m"

    @property
    def status_label(self) -> str:
        """What the day stands at, in words: the final status only once both
        punches are approved, otherwise which punch is still waiting."""
        if self.approval_status == 'rejected':
            return 'Rejected'
        if self.clock_in and not self.clock_out:
            return 'In approved · no clock-out yet' if self.approval_status == 'approved' else 'In punch awaiting approval'
        if self.clock_in and self.clock_out and self.approval_status == 'pending':
            return 'Out punch awaiting approval' if self.clock_in_approved else 'In & out awaiting approval'
        label = self.get_status_display()
        if self.late_penalty == 'half_day':
            label += f' (late #{self.late_count})'
        elif self.late_penalty == 'review':
            label += f' · late #{self.late_count}, HR to decide'
        return label


class AttendancePolicy(models.Model):
    """Company-wide attendance rules, set by HR. One row."""
    LATE_ACTIONS = [
        ('auto', 'Mark half day automatically (HR can change it to full day)'),
        ('review', 'Flag it and let HR decide half day or full day'),
    ]
    BEYOND_GRACE = [
        ('count', 'Count it as a late arrival like any other'),
        ('half_day', 'Half day straight away'),
    ]
    office_start_time = models.TimeField(default='10:00',
                                         help_text='Used for employees without a shift; a shift\'s own timing wins.')
    office_end_time = models.TimeField(default='18:00')
    grace_minutes = models.PositiveIntegerField(default=15, help_text='Late arrival within this many minutes is tolerated')

    late_rule_enabled = models.BooleanField(default=True, verbose_name='Late-coming rule on')
    late_allowed_per_month = models.PositiveSmallIntegerField(default=3)
    late_action = models.CharField(max_length=10, choices=LATE_ACTIONS, default='auto',
                                   verbose_name='When the allowance is used up')
    beyond_grace_action = models.CharField(max_length=10, choices=BEYOND_GRACE, default='count',
                                           verbose_name='Arrival after the grace period')

    hours_rule_enabled = models.BooleanField(default=True, verbose_name='Short-hours rule on')
    full_day_hours = models.DecimalField(max_digits=4, decimal_places=2, default=7,
                                         help_text='Worked less than this → half day (shift value wins)')
    half_day_hours = models.DecimalField(max_digits=4, decimal_places=2, default=4,
                                         help_text='Worked less than this → absent (shift value wins)')

    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'hr_attendance_policy'
        verbose_name = 'Attendance rules'
        verbose_name_plural = 'Attendance rules'

    def __str__(self):
        return 'Attendance rules'

    @classmethod
    def load(cls):
        policy = cls.objects.order_by('pk').first()
        if policy is None:
            # Re-read so the defaults come back as real time/decimal values.
            policy = cls.objects.get(pk=cls.objects.create().pk)
        return policy



class AttendanceRegularization(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'), ('approved', 'Approved'),
        ('rejected', 'Rejected'), ('cancelled', 'Cancelled'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='regularizations')
    attendance = models.ForeignKey(Attendance, on_delete=models.CASCADE, related_name='regularizations')
    requested_clock_in = models.DateTimeField(null=True, blank=True)
    requested_clock_out = models.DateTimeField(null=True, blank=True)
    reason = models.TextField()
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='pending')
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                     on_delete=models.SET_NULL)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewer_remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'hr_attendance_regularization'
        ordering = ['-created_at']


class ODApplication(models.Model):
    """On Duty Application"""
    OD_TYPE_CHOICES = [
        ('client_visit', 'Client Visit'),
        ('business_travel', 'Business Travel'),
        ('site_visit', 'Site Visit'),
        ('external_meeting', 'External Meeting'),
        ('training', 'Training'),
        ('other', 'Other'),
    ]
    STATUS_CHOICES = [
        ('pending', 'Pending'), ('approved', 'Approved'),
        ('rejected', 'Rejected'), ('cancelled', 'Cancelled'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='od_applications')
    od_type = models.CharField(max_length=20, choices=OD_TYPE_CHOICES)
    from_date = models.DateField()
    to_date = models.DateField()
    from_time = models.TimeField(null=True, blank=True)
    to_time = models.TimeField(null=True, blank=True)
    total_days = models.DecimalField(max_digits=4, decimal_places=1, default=1)
    client_name = models.CharField(max_length=200, blank=True)
    location = models.CharField(max_length=300, blank=True)
    reason = models.TextField()
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='pending')

    # Approvals
    manager_approved = models.BooleanField(null=True, blank=True)
    manager_approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                             on_delete=models.SET_NULL, related_name='od_manager_approvals')
    manager_approved_at = models.DateTimeField(null=True, blank=True)
    manager_remarks = models.TextField(blank=True)

    hr_approved = models.BooleanField(null=True, blank=True)
    hr_approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                        on_delete=models.SET_NULL, related_name='od_hr_approvals')
    hr_approved_at = models.DateTimeField(null=True, blank=True)
    hr_remarks = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'hr_od_applications'
        ordering = ['-created_at']


class ShortTimeOff(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'), ('approved', 'Approved'),
        ('rejected', 'Rejected'), ('cancelled', 'Cancelled'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='short_time_offs')
    date = models.DateField()
    from_time = models.TimeField()
    to_time = models.TimeField()
    duration_minutes = models.PositiveIntegerField()
    reason = models.TextField()
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='pending')
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                     on_delete=models.SET_NULL)
    approved_at = models.DateTimeField(null=True, blank=True)
    remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'hr_short_time_off'
        ordering = ['-created_at']


class SwipeLog(models.Model):
    """Raw biometric/device swipe logs"""
    SWIPE_TYPE_CHOICES = [('in', 'In'), ('out', 'Out'), ('break_in', 'Break In'), ('break_out', 'Break Out')]
    SWIPE_SOURCE_CHOICES = [('biometric', 'Biometric'), ('mobile', 'Mobile'), ('web', 'Web'), ('qr', 'QR')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='swipe_logs')
    swipe_time = models.DateTimeField()
    swipe_type = models.CharField(max_length=10, choices=SWIPE_TYPE_CHOICES)
    source = models.CharField(max_length=15, choices=SWIPE_SOURCE_CHOICES)
    device_id = models.CharField(max_length=100, blank=True)
    latitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    longitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    is_processed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'hr_swipe_logs'
        ordering = ['-swipe_time']
        indexes = [
            models.Index(fields=['employee', 'swipe_time']),
        ]



from apps.employees.models import ReviewedRequest  # noqa: E402


class OvertimeRequest(ReviewedRequest):
    """Overtime claim; on approval the minutes go onto that day's attendance, which payroll pays."""
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='overtime_requests')
    date = models.DateField()
    minutes = models.PositiveIntegerField()
    reason = models.TextField()

    class Meta(ReviewedRequest.Meta):
        db_table = 'hr_overtime_requests'

    def __str__(self):
        return f'{self.employee} OT {self.minutes} min on {self.date} ({self.status})'
