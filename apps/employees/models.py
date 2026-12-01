"""
WorkSphere HR - Employee Models
Complete employee data management
"""
from django.db import models
from django.conf import settings
from django.utils import timezone
import uuid


class Department(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=20, unique=True)
    head = models.ForeignKey('Employee', null=True, blank=True, on_delete=models.SET_NULL,
                              related_name='headed_department')
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL,
                                related_name='sub_departments')
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'hr_departments'
        ordering = ['name']

    def __str__(self):
        return self.name


class Designation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    department = models.ForeignKey(Department, on_delete=models.CASCADE, related_name='designations')
    grade = models.CharField(max_length=20, blank=True)
    level = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = 'hr_designations'
        ordering = ['department', 'level']

    def __str__(self):
        return f"{self.name} - {self.department.name}"


class Location(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=20, unique=True)
    address = models.TextField()
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=100)
    country = models.CharField(max_length=100, default='India')
    pincode = models.CharField(max_length=10)
    latitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    longitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    geo_fence_radius = models.PositiveIntegerField(default=200, help_text='Radius in meters')
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = 'hr_locations'

    def __str__(self):
        return f"{self.name} - {self.city}"


class CostCenter(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=20, unique=True)
    department = models.ForeignKey(Department, null=True, blank=True, on_delete=models.SET_NULL)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = 'hr_cost_centers'

    def __str__(self):
        return f"{self.code} - {self.name}"


class Employee(models.Model):
    GENDER_CHOICES = [('M', 'Male'), ('F', 'Female'), ('O', 'Other'), ('P', 'Prefer not to say')]
    BLOOD_GROUP_CHOICES = [
        ('A+', 'A+'), ('A-', 'A-'), ('B+', 'B+'), ('B-', 'B-'),
        ('O+', 'O+'), ('O-', 'O-'), ('AB+', 'AB+'), ('AB-', 'AB-'),
    ]
    MARITAL_STATUS_CHOICES = [
        ('single', 'Single'), ('married', 'Married'),
        ('divorced', 'Divorced'), ('widowed', 'Widowed'),
    ]
    EMPLOYMENT_TYPE_CHOICES = [
        ('permanent', 'Permanent'), ('contract', 'Contract'),
        ('intern', 'Intern'), ('consultant', 'Consultant'), ('probation', 'Probation'),
    ]
    STATUS_CHOICES = [
        ('active', 'Active'), ('inactive', 'Inactive'),
        ('on_leave', 'On Leave'), ('resigned', 'Resigned'),
        ('terminated', 'Terminated'), ('absconding', 'Absconding'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                 related_name='employee_profile', null=True, blank=True)

    # Identity
    employee_id = models.CharField(max_length=20, unique=True)
    employee_code = models.CharField(max_length=20, unique=True)
    first_name = models.CharField(max_length=100)
    middle_name = models.CharField(max_length=100, blank=True)
    last_name = models.CharField(max_length=100)
    profile_photo = models.ImageField(upload_to='employees/photos/', null=True, blank=True)

    # Contact
    personal_email = models.EmailField(blank=True)
    official_email = models.EmailField(unique=True)
    mobile = models.CharField(max_length=15)
    alternate_mobile = models.CharField(max_length=15, blank=True)

    # Personal
    gender = models.CharField(max_length=1, choices=GENDER_CHOICES)
    date_of_birth = models.DateField()
    blood_group = models.CharField(max_length=3, choices=BLOOD_GROUP_CHOICES, blank=True)
    marital_status = models.CharField(max_length=10, choices=MARITAL_STATUS_CHOICES, blank=True)
    nationality = models.CharField(max_length=100, default='Indian')
    religion = models.CharField(max_length=100, blank=True)

    # Address
    current_address = models.TextField(blank=True)
    permanent_address = models.TextField(blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    country = models.CharField(max_length=100, default='India')
    pincode = models.CharField(max_length=10, blank=True)

    # Employment
    joining_date = models.DateField()
    confirmation_date = models.DateField(null=True, blank=True)
    probation_end_date = models.DateField(null=True, blank=True)
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name='employees')
    designation = models.ForeignKey(Designation, on_delete=models.PROTECT, related_name='employees')
    reporting_manager = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL,
                                           related_name='direct_reports')
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name='employees')
    cost_center = models.ForeignKey(CostCenter, null=True, blank=True, on_delete=models.SET_NULL)
    employment_type = models.CharField(max_length=15, choices=EMPLOYMENT_TYPE_CHOICES, default='permanent')
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='active')

    # Separation
    last_working_day = models.DateField(null=True, blank=True)
    separation_reason = models.TextField(blank=True)
    separation_type = models.CharField(max_length=50, blank=True)

    # System
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name='created_employees')

    class Meta:
        db_table = 'hr_employees'
        ordering = ['first_name', 'last_name']
        indexes = [
            models.Index(fields=['employee_code']),
            models.Index(fields=['official_email']),
            models.Index(fields=['department']),
            models.Index(fields=['status']),
            models.Index(fields=['joining_date']),
        ]

    def __str__(self):
        return f"{self.get_full_name()} ({self.employee_code})"

    def get_full_name(self):
        parts = [self.first_name]
        if self.middle_name:
            parts.append(self.middle_name)
        parts.append(self.last_name)
        return ' '.join(parts)

    @property
    def age(self):
        today = timezone.localdate()
        dob = self.date_of_birth
        return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))

    @property
    def years_of_service(self):
        today = timezone.localdate()
        joined = self.joining_date
        return today.year - joined.year - ((today.month, today.day) < (joined.month, joined.day))


class EmergencyContact(models.Model):
    RELATIONSHIP_CHOICES = [
        ('spouse', 'Spouse'), ('parent', 'Parent'), ('sibling', 'Sibling'),
        ('child', 'Child'), ('friend', 'Friend'), ('other', 'Other'),
    ]
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='emergency_contacts')
    name = models.CharField(max_length=200)
    relationship = models.CharField(max_length=20, choices=RELATIONSHIP_CHOICES)
    phone = models.CharField(max_length=15)
    alternate_phone = models.CharField(max_length=15, blank=True)
    address = models.TextField(blank=True)
    is_primary = models.BooleanField(default=False)

    class Meta:
        db_table = 'hr_emergency_contacts'


class EmployeeBank(models.Model):
    ACCOUNT_TYPE_CHOICES = [('savings', 'Savings'), ('current', 'Current')]

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='bank_accounts')
    bank_name = models.CharField(max_length=200)
    account_number = models.CharField(max_length=30)
    account_type = models.CharField(max_length=10, choices=ACCOUNT_TYPE_CHOICES, default='savings')
    ifsc_code = models.CharField(max_length=15)
    branch_name = models.CharField(max_length=200, blank=True)
    is_primary = models.BooleanField(default=False)
    is_verified = models.BooleanField(default=False)

    class Meta:
        db_table = 'hr_employee_banks'


class EmployeeStatutory(models.Model):
    employee = models.OneToOneField(Employee, on_delete=models.CASCADE, related_name='statutory')
    pan_number = models.CharField(max_length=10, blank=True)
    aadhaar_number = models.CharField(max_length=12, blank=True)
    uan_number = models.CharField(max_length=12, blank=True)
    pf_number = models.CharField(max_length=22, blank=True)
    esi_number = models.CharField(max_length=17, blank=True)
    pt_number = models.CharField(max_length=20, blank=True)
    passport_number = models.CharField(max_length=20, blank=True)
    passport_expiry = models.DateField(null=True, blank=True)
    driving_license_number = models.CharField(max_length=20, blank=True)
    driving_license_expiry = models.DateField(null=True, blank=True)
    is_pf_applicable = models.BooleanField(default=True)
    is_esi_applicable = models.BooleanField(default=True)
    is_pt_applicable = models.BooleanField(default=True)
    pf_contribution_type = models.CharField(max_length=20, default='statutory',
                                             choices=[('statutory', 'Statutory'), ('voluntary', 'Voluntary')])

    class Meta:
        db_table = 'hr_employee_statutory'


class EmployeeFamily(models.Model):
    RELATION_CHOICES = [
        ('spouse', 'Spouse'), ('child', 'Child'), ('parent', 'Parent'),
        ('sibling', 'Sibling'), ('other', 'Other'),
    ]
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='family_members')
    name = models.CharField(max_length=200)
    relationship = models.CharField(max_length=20, choices=RELATION_CHOICES)
    date_of_birth = models.DateField(null=True, blank=True)
    is_nominee = models.BooleanField(default=False)
    nominee_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    is_dependent = models.BooleanField(default=False)

    class Meta:
        db_table = 'hr_employee_family'


class EmployeeEducation(models.Model):
    DEGREE_CHOICES = [
        ('10th', '10th Standard'), ('12th', '12th Standard'),
        ('diploma', 'Diploma'), ('bachelor', "Bachelor's"),
        ('master', "Master's"), ('phd', 'PhD'), ('other', 'Other'),
    ]
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='education')
    degree = models.CharField(max_length=20, choices=DEGREE_CHOICES)
    institution = models.CharField(max_length=300)
    field_of_study = models.CharField(max_length=200)
    start_year = models.PositiveIntegerField()
    end_year = models.PositiveIntegerField(null=True, blank=True)
    grade = models.CharField(max_length=20, blank=True)
    is_highest = models.BooleanField(default=False)

    class Meta:
        db_table = 'hr_employee_education'
        ordering = ['-end_year']


class EmployeeExperience(models.Model):
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='experience')
    company_name = models.CharField(max_length=300)
    designation = models.CharField(max_length=200)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    is_current = models.BooleanField(default=False)
    reason_for_leaving = models.TextField(blank=True)
    salary = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)

    class Meta:
        db_table = 'hr_employee_experience'
        ordering = ['-start_date']


class EmployeeSkill(models.Model):
    PROFICIENCY_CHOICES = [
        ('beginner', 'Beginner'), ('intermediate', 'Intermediate'),
        ('advanced', 'Advanced'), ('expert', 'Expert'),
    ]
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='skills')
    skill_name = models.CharField(max_length=200)
    proficiency = models.CharField(max_length=15, choices=PROFICIENCY_CHOICES)
    years_of_experience = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = 'hr_employee_skills'


class EmployeeOffer(models.Model):
    STATUS_CHOICES = [('draft', 'Draft'), ('sent', 'Sent'), ('accepted', 'Accepted'), ('declined', 'Declined'), ('expired', 'Expired')]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='offers')
    offer_number = models.CharField(max_length=30, unique=True)
    position_title = models.CharField(max_length=200)
    offered_ctc = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    joining_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='draft')
    sent_at = models.DateTimeField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    declined_reason = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'hr_employee_offers'
        ordering = ['-created_at']


class EmployeeOnboarding(models.Model):
    STATUS_CHOICES = [('not_started', 'Not Started'), ('in_progress', 'In Progress'), ('blocked', 'Blocked'), ('completed', 'Completed'), ('cancelled', 'Cancelled')]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.OneToOneField(Employee, on_delete=models.CASCADE, related_name='onboarding')
    offer = models.ForeignKey(EmployeeOffer, null=True, blank=True, on_delete=models.SET_NULL, related_name='onboardings')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='not_started')
    target_completion_date = models.DateField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='owned_onboardings')
    checklist = models.JSONField(default=dict, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'hr_employee_onboardings'


class EmployeeKYCCheck(models.Model):
    STATUS_CHOICES = [('pending', 'Pending'), ('submitted', 'Submitted'), ('verified', 'Verified'), ('rejected', 'Rejected')]
    DOCUMENT_CHOICES = [('pan', 'PAN'), ('aadhaar', 'Aadhaar'), ('passport', 'Passport'), ('address', 'Address Proof'), ('other', 'Other')]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='kyc_checks')
    document_type = models.CharField(max_length=20, choices=DOCUMENT_CHOICES)
    document_reference = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='pending')
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='verified_kyc_checks')
    verified_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'hr_employee_kyc_checks'
        unique_together = [('employee', 'document_type')]


class EmployeeDocument(models.Model):
    STATUS_CHOICES = [('requested', 'Requested'), ('submitted', 'Submitted'), ('approved', 'Approved'), ('rejected', 'Rejected')]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='lifecycle_documents')
    document_type = models.CharField(max_length=50)
    file = models.FileField(upload_to='employees/lifecycle_documents/', null=True, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='requested')
    required = models.BooleanField(default=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_remarks = models.TextField(blank=True)
    due_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'hr_employee_lifecycle_documents'
        ordering = ['employee', 'document_type']


class EmployeeMovement(models.Model):
    MOVEMENT_CHOICES = [('promotion', 'Promotion'), ('transfer', 'Transfer'), ('designation_change', 'Designation Change'), ('salary_revision', 'Salary Revision')]
    STATUS_CHOICES = [('draft', 'Draft'), ('pending_approval', 'Pending Approval'), ('approved', 'Approved'), ('rejected', 'Rejected'), ('applied', 'Applied')]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='movements')
    movement_type = models.CharField(max_length=25, choices=MOVEMENT_CHOICES)
    effective_date = models.DateField()
    from_department = models.ForeignKey(Department, null=True, blank=True, on_delete=models.PROTECT, related_name='outgoing_movements')
    to_department = models.ForeignKey(Department, null=True, blank=True, on_delete=models.PROTECT, related_name='incoming_movements')
    from_designation = models.ForeignKey(Designation, null=True, blank=True, on_delete=models.PROTECT, related_name='previous_movements')
    to_designation = models.ForeignKey(Designation, null=True, blank=True, on_delete=models.PROTECT, related_name='new_movements')
    reason = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='approved_employee_movements')
    approved_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_employee_movements')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'hr_employee_movements'
        ordering = ['-effective_date']


class EmployeeExit(models.Model):
    STATUS_CHOICES = [('initiated', 'Initiated'), ('notice_period', 'Notice Period'), ('clearance', 'Clearance'), ('settlement_pending', 'Settlement Pending'), ('closed', 'Closed'), ('cancelled', 'Cancelled')]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.OneToOneField(Employee, on_delete=models.CASCADE, related_name='exit_case')
    resignation_date = models.DateField()
    requested_last_working_day = models.DateField(null=True, blank=True)
    approved_last_working_day = models.DateField(null=True, blank=True)
    exit_type = models.CharField(max_length=30, default='resignation')
    reason = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='initiated')
    clearance_checklist = models.JSONField(default=dict, blank=True)
    exit_interview_notes = models.TextField(blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='approved_exits')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'hr_employee_exits'


class EmployeeFinalSettlement(models.Model):
    STATUS_CHOICES = [('draft', 'Draft'), ('pending_approval', 'Pending Approval'), ('approved', 'Approved'), ('paid', 'Paid'), ('disputed', 'Disputed')]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    exit_case = models.OneToOneField(EmployeeExit, on_delete=models.CASCADE, related_name='final_settlement')
    payable_salary = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    leave_encashment = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    gratuity = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    statutory_deductions = models.DecimalField(
        max_digits=14, decimal_places=2, default=0,
        help_text='PF, ESI, PT, LWF and TDS on the final month salary paid through the settlement.')
    notice_recovery = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    loan_recovery = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    other_adjustments = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    net_payable = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='approved_final_settlements')
    paid_at = models.DateTimeField(null=True, blank=True)
    payment_reference = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class SelfServiceRequest(models.Model):
    """A request an employee raises to HR from Self Service (e.g. confirmation)."""
    TYPE_CHOICES = [('confirmation', 'Confirmation'), ('profile_correction', 'Profile Correction'), ('other', 'Other')]
    STATUS_CHOICES = [('pending', 'Pending'), ('approved', 'Approved'), ('rejected', 'Rejected'), ('cancelled', 'Cancelled')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='self_service_requests')
    request_type = models.CharField(max_length=30, choices=TYPE_CHOICES)
    message = models.TextField(blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='pending')
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='reviewed_self_service_requests')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'hr_self_service_requests'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.employee} - {self.get_request_type_display()} ({self.status})'


class ReviewedRequest(models.Model):
    """Common status/review fields for requests HR decides in the Request Inbox."""
    STATUS_CHOICES = [('pending', 'Pending'), ('approved', 'Approved'), ('rejected', 'Rejected'), ('cancelled', 'Cancelled')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='pending')
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='+')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True
        ordering = ['-created_at']


# ── Profile records shown on the mobile Self Service / Quick Info screens ────

class EmployeeLanguage(models.Model):
    PROFICIENCY = [('basic', 'Basic'), ('conversational', 'Conversational'), ('fluent', 'Fluent'), ('native', 'Native')]
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='languages')
    language = models.CharField(max_length=50)
    can_read = models.BooleanField(default=True)
    can_write = models.BooleanField(default=True)
    can_speak = models.BooleanField(default=True)
    proficiency = models.CharField(max_length=15, choices=PROFICIENCY, default='fluent')

    class Meta:
        db_table = 'hr_employee_languages'
        ordering = ['language']

    def __str__(self):
        return f'{self.employee} - {self.language}'


class EmployeeSocialProfile(models.Model):
    PLATFORMS = [('linkedin', 'LinkedIn'), ('github', 'GitHub'), ('twitter', 'X / Twitter'), ('facebook', 'Facebook'),
                 ('instagram', 'Instagram'), ('website', 'Website / blog'), ('other', 'Other')]
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='social_profiles')
    platform = models.CharField(max_length=15, choices=PLATFORMS)
    url = models.URLField(max_length=300, verbose_name='Profile link')

    class Meta:
        db_table = 'hr_employee_social_profiles'
        ordering = ['platform']

    def __str__(self):
        return f'{self.employee} - {self.get_platform_display()}'


class EmployeeImmigration(models.Model):
    DOC_TYPES = [('visa', 'Visa'), ('work_permit', 'Work permit'), ('residence_permit', 'Residence permit'),
                 ('oci', 'OCI / PIO card'), ('other', 'Other')]
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='immigration_documents')
    document_type = models.CharField(max_length=20, choices=DOC_TYPES, default='visa')
    country = models.CharField(max_length=60)
    document_number = models.CharField(max_length=50)
    visa_category = models.CharField(max_length=60, blank=True, help_text='e.g. H-1B, B1/B2, Schengen C')
    issue_date = models.DateField(null=True, blank=True)
    expiry_date = models.DateField(null=True, blank=True)
    remarks = models.CharField(max_length=200, blank=True)

    class Meta:
        db_table = 'hr_employee_immigration'
        ordering = ['-expiry_date']

    def __str__(self):
        return f'{self.employee} - {self.get_document_type_display()} {self.country}'


class EmployeeAsset(models.Model):
    """Company property issued to an employee; maintained by HR/IT."""
    ASSET_TYPES = [('laptop', 'Laptop'), ('desktop', 'Desktop'), ('mobile', 'Mobile phone'), ('sim', 'SIM card'),
                   ('id_card', 'ID / access card'), ('vehicle', 'Vehicle'), ('tools', 'Tools / equipment'),
                   ('furniture', 'Furniture'), ('other', 'Other')]
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='assets')
    asset_type = models.CharField(max_length=15, choices=ASSET_TYPES)
    name = models.CharField(max_length=120, help_text='e.g. Dell Latitude 5440')
    asset_code = models.CharField(max_length=50, blank=True, verbose_name='Asset tag / serial no.')
    issued_on = models.DateField()
    returned_on = models.DateField(null=True, blank=True)
    condition = models.CharField(max_length=60, blank=True)
    remarks = models.CharField(max_length=200, blank=True)

    class Meta:
        db_table = 'hr_employee_assets'
        ordering = ['returned_on', '-issued_on']

    def __str__(self):
        return f'{self.name} ({self.employee})'


class CompanyPolicy(models.Model):
    """HR policies employees can read on the portal and the app."""
    CATEGORIES = [('hr', 'HR'), ('leave', 'Leave & attendance'), ('travel', 'Travel & expenses'), ('it', 'IT & security'),
                  ('conduct', 'Code of conduct'), ('safety', 'Health & safety'), ('other', 'Other')]
    title = models.CharField(max_length=150)
    category = models.CharField(max_length=15, choices=CATEGORIES, default='hr')
    summary = models.TextField(blank=True, help_text='Short text shown in the app')
    document = models.FileField(upload_to='policies/', null=True, blank=True)
    effective_from = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'hr_company_policies'
        ordering = ['category', 'title']
        verbose_name_plural = 'Company policies'

    def __str__(self):
        return self.title


class ReimbursementClaim(ReviewedRequest):
    """Expense claim; on HR approval it is paid with the next salary (non-taxable)."""
    CLAIM_TYPES = [('travel', 'Travel'), ('food', 'Food'), ('fuel', 'Fuel / conveyance'), ('medical', 'Medical'),
                   ('phone', 'Phone / internet'), ('accommodation', 'Accommodation'), ('other', 'Other')]
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='reimbursement_claims')
    claim_type = models.CharField(max_length=15, choices=CLAIM_TYPES)
    expense_date = models.DateField()
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    description = models.CharField(max_length=300)
    receipt = models.FileField(upload_to='reimbursements/', null=True, blank=True)

    class Meta(ReviewedRequest.Meta):
        db_table = 'hr_reimbursement_claims'

    def __str__(self):
        return f'{self.employee} {self.get_claim_type_display()} ₹{self.amount} ({self.status})'
