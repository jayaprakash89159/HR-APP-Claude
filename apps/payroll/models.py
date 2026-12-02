"""
WorkSphere HR - Payroll Models
Complete payroll processing with Indian compliance
"""
from decimal import Decimal

from django.db import models
from django.conf import settings
from apps.employees.models import Employee
import uuid


class SalaryStructure(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=20, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'hr_salary_structures'

    def __str__(self):
        return self.name


class SalaryStructureComponent(models.Model):
    """A component included in a salary structure, in display/calculation order."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    salary_structure = models.ForeignKey(
        SalaryStructure, on_delete=models.CASCADE, related_name='components'
    )
    component = models.ForeignKey(
        'SalaryComponent', on_delete=models.PROTECT, related_name='structures'
    )
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = 'hr_salary_structure_components'
        ordering = ['display_order', 'component__display_order', 'component__name']
        constraints = [
            models.UniqueConstraint(
                fields=['salary_structure', 'component'],
                name='unique_salary_structure_component',
            ),
        ]

    def __str__(self):
        return f'{self.salary_structure} - {self.component}'


class SalaryComponent(models.Model):
    COMPONENT_TYPE_CHOICES = [('earning', 'Earning'), ('deduction', 'Deduction')]
    CALCULATION_TYPE_CHOICES = [
        ('fixed', 'Fixed Amount'),
        ('percentage', 'Percentage of Basic'),
        ('percentage_ctc', 'Percentage of CTC'),
        ('formula', 'Formula Based'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=20, unique=True)
    component_type = models.CharField(max_length=10, choices=COMPONENT_TYPE_CHOICES)
    calculation_type = models.CharField(max_length=20, choices=CALCULATION_TYPE_CHOICES, default='fixed')
    fixed_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    percentage = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    formula = models.TextField(blank=True)
    is_taxable = models.BooleanField(default=True)
    is_statutory = models.BooleanField(default=False)
    is_pf_applicable = models.BooleanField(default=False)
    is_esi_applicable = models.BooleanField(default=False)
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    # Common Indian salary components
    COMMON_COMPONENTS = {
        'BASIC': 'Basic Salary',
        'HRA': 'House Rent Allowance',
        'SPEC': 'Special Allowance',
        'MED': 'Medical Allowance',
        'CONV': 'Conveyance Allowance',
        'BONUS': 'Bonus',
        'PERF': 'Performance Incentive',
        'OT': 'Overtime',
        'ARR': 'Arrears',
        'PF': 'Provident Fund',
        'ESI': 'ESI',
        'PT': 'Professional Tax',
        'TDS': 'TDS',
        'LWF': 'Labour Welfare Fund',
        'LOP': 'Loss of Pay',
        'LOAN': 'Loan Recovery',
        'ADV': 'Advance Recovery',
    }

    class Meta:
        db_table = 'hr_salary_components'
        ordering = ['component_type', 'display_order']

    def __str__(self):
        return f"{self.code} - {self.name}"


class EmployeeSalary(models.Model):
    SALARY_TYPE_CHOICES = [
        ('monthly', 'Monthly'), ('daily', 'Daily'), ('hourly', 'Hourly'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='salary_records')
    salary_structure = models.ForeignKey(SalaryStructure, on_delete=models.PROTECT)
    ctc = models.DecimalField(max_digits=12, decimal_places=2, help_text='Cost to Company annually')
    monthly_ctc = models.DecimalField(max_digits=12, decimal_places=2)
    basic = models.DecimalField(max_digits=12, decimal_places=2)
    hra = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    special_allowance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    medical_allowance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    conveyance_allowance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    other_allowances = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    gross_salary = models.DecimalField(max_digits=12, decimal_places=2)
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    salary_type = models.CharField(max_length=10, choices=SALARY_TYPE_CHOICES, default='monthly')
    revision_reason = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    revised_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'hr_employee_salaries'
        ordering = ['-effective_from']

    def __str__(self):
        return f"{self.employee} - {self.monthly_ctc} - {self.effective_from}"


class PayrollPeriod(models.Model):
    STATUS_CHOICES = [
        ('draft', 'Draft'), ('processing', 'Processing'),
        ('processed', 'Processed'), ('approved', 'Approved'),
        ('released', 'Released'), ('paid', 'Paid'), ('locked', 'Locked'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100)
    month = models.PositiveIntegerField()
    year = models.PositiveIntegerField()
    from_date = models.DateField()
    to_date = models.DateField()
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='draft')
    total_employees = models.PositiveIntegerField(default=0)
    total_gross = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    total_deductions = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    total_net = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    processed_at = models.DateTimeField(null=True, blank=True)
    processed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                      on_delete=models.SET_NULL, related_name='processed_payrolls')
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name='approved_payrolls')
    released_at = models.DateTimeField(null=True, blank=True)
    released_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name='released_payrolls')
    paid_at = models.DateTimeField(null=True, blank=True)
    paid_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                on_delete=models.SET_NULL, related_name='paid_payrolls')
    locked_at = models.DateTimeField(null=True, blank=True)
    locked_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                  on_delete=models.SET_NULL, related_name='locked_payrolls')
    rejection_reason = models.TextField(blank=True)
    remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'hr_payroll_periods'
        unique_together = ['month', 'year']
        ordering = ['-year', '-month']

    def __str__(self):
        return self.name


class PayslipRecord(models.Model):
    STATUS_CHOICES = [
        ('draft', 'Draft'), ('generated', 'Generated'),
        ('approved', 'Approved'), ('released', 'Released'), ('paid', 'Paid'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    payroll_period = models.ForeignKey(PayrollPeriod, on_delete=models.CASCADE, related_name='payslips')
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='payslips')
    payslip_number = models.CharField(max_length=30, unique=True)

    # Attendance data
    total_working_days = models.PositiveIntegerField(default=0)
    days_present = models.DecimalField(max_digits=5, decimal_places=1, default=0)
    days_absent = models.DecimalField(max_digits=5, decimal_places=1, default=0)
    days_on_leave = models.DecimalField(max_digits=5, decimal_places=1, default=0)
    days_lop = models.DecimalField(max_digits=5, decimal_places=1, default=0)
    overtime_hours = models.DecimalField(max_digits=6, decimal_places=2, default=0)

    # Earnings
    basic = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    hra = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    special_allowance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    medical_allowance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    conveyance_allowance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    bonus = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    overtime_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    arrears = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    other_earnings = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    gross_earnings = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    # Deductions
    pf_employee = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    pf_employer = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    esi_employee = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    esi_employer = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    professional_tax = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tds = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    lwf_employee = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    lwf_employer = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    loan_deduction = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    advance_deduction = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    other_deductions = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    lop_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total_deductions = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    # Net
    net_salary = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    calculation_details = models.JSONField(default=dict, blank=True)

    # Payslip file
    payslip_pdf = models.FileField(upload_to='payslips/', null=True, blank=True)
    released_at = models.DateTimeField(null=True, blank=True)
    released_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name='released_payslips')
    is_email_sent = models.BooleanField(default=False)
    email_sent_at = models.DateTimeField(null=True, blank=True)

    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='draft')
    payment_date = models.DateField(null=True, blank=True)
    payment_mode = models.CharField(max_length=50, blank=True)
    bank_reference = models.CharField(max_length=100, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'hr_payslips'
        unique_together = ['payroll_period', 'employee']
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['employee', 'payroll_period']),
        ]

    def __str__(self):
        return f"{self.payslip_number} - {self.employee} - {self.payroll_period}"

    def save(self, *args, **kwargs):
        if not self.payslip_number:
            period = self.payroll_period
            emp = self.employee
            self.payslip_number = f"PS{period.year}{str(period.month).zfill(2)}{emp.employee_code}"
        super().save(*args, **kwargs)


class LoanRecord(models.Model):
    LOAN_TYPE_CHOICES = [
        ('personal', 'Personal Loan'), ('vehicle', 'Vehicle Loan'),
        ('housing', 'Housing Loan'), ('education', 'Education Loan'),
        ('advance', 'Salary Advance'),
    ]
    STATUS_CHOICES = [
        ('pending', 'Pending'), ('approved', 'Approved'),
        ('rejected', 'Rejected'), ('active', 'Active'),
        ('closed', 'Closed'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='loans')
    loan_type = models.CharField(max_length=15, choices=LOAN_TYPE_CHOICES)
    loan_amount = models.DecimalField(max_digits=12, decimal_places=2)
    outstanding_amount = models.DecimalField(max_digits=12, decimal_places=2)
    monthly_installment = models.DecimalField(max_digits=12, decimal_places=2)
    disbursed_date = models.DateField(null=True, blank=True)
    start_deduction_month = models.DateField()
    interest_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    reason = models.TextField()
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='pending')
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                     on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'hr_loans'


# ─────────────────────────────────────────────────────────────
# Statutory compliance configuration (stored in the database so
# payroll/finance can maintain rates without a code change)
# ─────────────────────────────────────────────────────────────

class StatutorySetting(models.Model):
    """Organisation-wide statutory rates. The row with the latest
    effective_from on or before the payroll month applies."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    effective_from = models.DateField(unique=True)

    # Provident Fund (EPF & MP Act)
    pf_enabled = models.BooleanField(default=True)
    pf_employee_rate = models.DecimalField(max_digits=5, decimal_places=2, default=12)
    pf_employer_rate = models.DecimalField(max_digits=5, decimal_places=2, default=12)
    pf_wage_ceiling = models.DecimalField(max_digits=10, decimal_places=2, default=15000)
    pf_restrict_to_ceiling = models.BooleanField(
        default=True, help_text='Contribute on wages up to the ceiling only (most employers).')
    eps_rate = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('8.33'))
    eps_wage_ceiling = models.DecimalField(max_digits=10, decimal_places=2, default=15000)
    eps_age_limit = models.PositiveIntegerField(default=58)
    edli_rate = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('0.50'))
    pf_admin_rate = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('0.50'))
    apply_labour_code_wage_rule = models.BooleanField(
        default=True,
        help_text='Code on Wages: if allowances exceed 50% of remuneration, the excess counts as wages for PF/gratuity.')

    # Employees' State Insurance
    esi_enabled = models.BooleanField(default=True)
    esi_employee_rate = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('0.75'))
    esi_employer_rate = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('3.25'))
    esi_wage_limit = models.DecimalField(max_digits=10, decimal_places=2, default=21000)
    # Monthly limits on contributions (blank = no limit).
    pf_employee_max_amount = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, default=None,
        verbose_name='Max employee PF deduction / month (₹)',
        help_text='Set by HR. Employee PF (at the employee PF rate above) is deducted up to this amount; below it the normal rate applies. Blank = no limit.')
    employer_pf_esi_max_amount = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, default=None,
        verbose_name='Max employer PF + ESI / month (₹)',
        help_text='Set by HR. Employer PF (EPS + EPF at the rates above) plus employer ESI together never exceed this. '
                  'ESI is kept in full and PF is reduced first. Blank = no limit.')

    pt_enabled = models.BooleanField(default=True)
    lwf_enabled = models.BooleanField(default=True)
    tds_enabled = models.BooleanField(default=True)
    tds_rate_without_pan = models.DecimalField(max_digits=5, decimal_places=2, default=20)

    # Overtime (Factories Act default: twice the ordinary rate)
    overtime_enabled = models.BooleanField(default=False)
    overtime_multiplier = models.DecimalField(max_digits=4, decimal_places=2, default=2)
    overtime_on_gross = models.BooleanField(default=False, help_text='Off = hourly rate from basic; on = from fixed gross.')
    default_daily_hours = models.DecimalField(max_digits=4, decimal_places=2, default=8)

    # Final settlement
    gratuity_days_per_year = models.PositiveIntegerField(default=15)
    gratuity_divisor = models.PositiveIntegerField(default=26)
    gratuity_min_years = models.PositiveIntegerField(default=5)
    gratuity_min_years_fixed_term = models.PositiveIntegerField(default=1)
    gratuity_cap = models.DecimalField(max_digits=12, decimal_places=2, default=2000000)
    leave_encashment_divisor = models.PositiveIntegerField(default=26)
    default_notice_period_days = models.PositiveIntegerField(default=30)

    notes = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'hr_statutory_settings'
        ordering = ['-effective_from']

    def __str__(self):
        return f'Statutory settings from {self.effective_from}'


class ProfessionalTaxSlab(models.Model):
    GENDER_CHOICES = [('A', 'All'), ('M', 'Male'), ('F', 'Female')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    state = models.CharField(max_length=100, help_text='Must match the Location state name.')
    gender = models.CharField(max_length=1, choices=GENDER_CHOICES, default='A')
    min_monthly_gross = models.DecimalField(max_digits=12, decimal_places=2)
    max_monthly_gross = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    monthly_amount = models.DecimalField(max_digits=8, decimal_places=2)
    february_amount = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True,
                                          help_text='Different amount deducted in February, if any.')
    effective_from = models.DateField()
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = 'hr_professional_tax_slabs'
        ordering = ['state', 'gender', 'min_monthly_gross']

    def __str__(self):
        upper = self.max_monthly_gross or 'above'
        return f'{self.state} {self.min_monthly_gross}-{upper}: {self.monthly_amount}'


class LabourWelfareFundRule(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    state = models.CharField(max_length=100)
    employee_amount = models.DecimalField(max_digits=8, decimal_places=2)
    employer_amount = models.DecimalField(max_digits=8, decimal_places=2)
    deduction_months = models.JSONField(default=list, help_text='Months (1-12) in which LWF is deducted, e.g. [6, 12].')
    effective_from = models.DateField()
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = 'hr_lwf_rules'
        ordering = ['state', '-effective_from']

    def __str__(self):
        return f'LWF {self.state}'


class IncomeTaxRegime(models.Model):
    REGIME_CHOICES = [('new', 'New regime'), ('old', 'Old regime')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    financial_year = models.CharField(max_length=7, help_text='e.g. 2026-27')
    regime = models.CharField(max_length=3, choices=REGIME_CHOICES)
    slabs = models.JSONField(help_text='[[upper_limit_or_null, rate_percent], ...] in ascending order')
    standard_deduction = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    rebate_income_limit = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    rebate_max = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    rebate_marginal_relief = models.BooleanField(default=False)
    cess_rate = models.DecimalField(max_digits=5, decimal_places=2, default=4)
    deduction_limits = models.JSONField(default=dict, blank=True,
                                        help_text='Caps per section code, e.g. {"80C": 150000}. Old regime only.')
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = 'hr_income_tax_regimes'
        unique_together = ['financial_year', 'regime']
        ordering = ['-financial_year', 'regime']

    def __str__(self):
        return f'{self.financial_year} {self.get_regime_display()}'


class TaxDeclaration(models.Model):
    STATUS_CHOICES = [('draft', 'Draft'), ('submitted', 'Submitted'), ('approved', 'Approved'), ('locked', 'Locked')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='tax_declarations')
    financial_year = models.CharField(max_length=7)
    regime = models.CharField(max_length=3, choices=IncomeTaxRegime.REGIME_CHOICES, default='new')
    is_metro = models.BooleanField(default=False, help_text='Rented house in Delhi, Mumbai, Kolkata or Chennai (HRA 50%).')
    previous_employer_income = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    previous_employer_tds = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='draft')
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='reviewed_tax_declarations')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'hr_tax_declarations'
        unique_together = ['employee', 'financial_year']

    def __str__(self):
        return f'{self.employee} {self.financial_year} ({self.regime})'


class TaxDeclarationItem(models.Model):
    SECTION_CHOICES = [
        ('80C', '80C - PF/PPF/ELSS/LIC/tuition etc.'),
        ('80CCD1B', '80CCD(1B) - additional NPS'),
        ('80D', '80D - medical insurance'),
        ('80E', '80E - education loan interest'),
        ('80G', '80G - donations'),
        ('24B', '24(b) - home loan interest'),
        ('HRA_RENT', 'Annual rent paid (HRA)'),
        ('OTHER', 'Other deductions'),
    ]
    STATUS_CHOICES = [('declared', 'Declared'), ('proof_submitted', 'Proof submitted'),
                      ('verified', 'Verified'), ('rejected', 'Rejected')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    declaration = models.ForeignKey(TaxDeclaration, on_delete=models.CASCADE, related_name='items')
    section = models.CharField(max_length=10, choices=SECTION_CHOICES)
    description = models.CharField(max_length=200, blank=True)
    declared_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    approved_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    proof = models.FileField(upload_to='tax_proofs/', null=True, blank=True)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default='declared')
    remarks = models.TextField(blank=True)

    class Meta:
        db_table = 'hr_tax_declaration_items'

    @property
    def effective_amount(self):
        if self.status == 'rejected':
            return Decimal('0')
        return self.approved_amount if self.approved_amount is not None else self.declared_amount


class PayrollAdjustment(models.Model):
    TYPE_CHOICES = [
        ('arrear', 'Arrears'), ('bonus', 'Bonus'), ('incentive', 'Incentive'),
        ('reimbursement', 'Reimbursement (non-taxable)'), ('other_earning', 'Other earning'),
        ('other_deduction', 'Other deduction'),
    ]
    STATUS_CHOICES = [('pending', 'Pending'), ('approved', 'Approved'), ('cancelled', 'Cancelled')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='payroll_adjustments')
    payroll_period = models.ForeignKey(PayrollPeriod, on_delete=models.CASCADE, related_name='adjustments')
    adjustment_type = models.CharField(max_length=20, choices=TYPE_CHOICES)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    is_taxable = models.BooleanField(default=True)
    description = models.CharField(max_length=255, blank=True)
    reference_period = models.ForeignKey(PayrollPeriod, null=True, blank=True, on_delete=models.SET_NULL,
                                         related_name='arrear_adjustments',
                                         help_text='For arrears: the month the arrear relates to.')
    is_auto = models.BooleanField(default=False, help_text='Created by the payroll engine (e.g. revision arrears).')
    meta = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='approved')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'hr_payroll_adjustments'
        ordering = ['payroll_period', 'employee', 'adjustment_type']

    def __str__(self):
        return f'{self.employee} {self.get_adjustment_type_display()} {self.amount}'


class LoanRepayment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    loan = models.ForeignKey(LoanRecord, on_delete=models.CASCADE, related_name='repayments')
    payslip = models.ForeignKey(PayslipRecord, on_delete=models.CASCADE, related_name='loan_repayments')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'hr_loan_repayments'
        unique_together = ['loan', 'payslip']
