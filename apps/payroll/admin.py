from django.contrib import admin

from .models import (
    EmployeeSalary, IncomeTaxRegime, LabourWelfareFundRule, LoanRecord, LoanRepayment, PayrollAdjustment,
    PayrollPeriod, PayslipRecord, ProfessionalTaxSlab, SalaryComponent, SalaryStructure, SalaryStructureComponent,
    StatutorySetting, TaxDeclaration, TaxDeclarationItem,
)


@admin.register(SalaryComponent)
class SalaryComponentAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'component_type', 'calculation_type', 'is_statutory', 'is_active')
    list_filter = ('component_type', 'calculation_type', 'is_statutory', 'is_active')
    search_fields = ('code', 'name')


class SalaryStructureComponentInline(admin.TabularInline):
    model = SalaryStructureComponent
    extra = 1
    autocomplete_fields = ('component',)


@admin.register(SalaryStructure)
class SalaryStructureAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'is_active', 'created_at')
    list_filter = ('is_active',)
    search_fields = ('code', 'name')
    inlines = (SalaryStructureComponentInline,)


@admin.register(EmployeeSalary)
class EmployeeSalaryAdmin(admin.ModelAdmin):
    list_display = ('employee', 'salary_structure', 'monthly_ctc', 'effective_from', 'effective_to', 'is_active')
    list_filter = ('salary_type', 'is_active', 'salary_structure')
    search_fields = ('employee__employee_code', 'employee__first_name', 'employee__last_name')
    autocomplete_fields = ('employee', 'salary_structure', 'revised_by')


@admin.register(PayrollPeriod)
class PayrollPeriodAdmin(admin.ModelAdmin):
    list_display = ('name', 'month', 'year', 'status', 'total_employees', 'total_net')
    list_filter = ('status', 'year')
    search_fields = ('name',)


@admin.register(PayslipRecord)
class PayslipRecordAdmin(admin.ModelAdmin):
    list_display = ('payslip_number', 'employee', 'payroll_period', 'net_salary', 'status', 'payment_date')
    list_filter = ('status', 'payment_date')
    search_fields = ('payslip_number', 'employee__employee_code', 'employee__first_name', 'employee__last_name')
    readonly_fields = ('payslip_number', 'created_at', 'updated_at')


@admin.register(LoanRecord)
class LoanRecordAdmin(admin.ModelAdmin):
    list_display = ('employee', 'loan_type', 'loan_amount', 'outstanding_amount', 'status')
    list_filter = ('loan_type', 'status')
    search_fields = ('employee__employee_code', 'employee__first_name', 'employee__last_name')

@admin.register(StatutorySetting)
class StatutorySettingAdmin(admin.ModelAdmin):
    list_display = ('effective_from', 'pf_enabled', 'esi_enabled', 'pt_enabled', 'tds_enabled', 'overtime_enabled')
    fieldsets = (
        (None, {'fields': ('effective_from', 'notes')}),
        ('Provident Fund', {'fields': ('pf_enabled', 'pf_employee_rate', 'pf_employer_rate', 'pf_wage_ceiling',
                                       'pf_restrict_to_ceiling', 'eps_rate', 'eps_wage_ceiling', 'eps_age_limit',
                                       'edli_rate', 'pf_admin_rate', 'apply_labour_code_wage_rule')}),
        ('ESI', {'fields': ('esi_enabled', 'esi_employee_rate', 'esi_employer_rate', 'esi_wage_limit')}),
        ('Contribution limits', {'fields': ('pf_employee_max_amount', 'employer_pf_esi_max_amount')}),
        ('PT, LWF and TDS', {'fields': ('pt_enabled', 'lwf_enabled', 'tds_enabled', 'tds_rate_without_pan')}),
        ('Overtime', {'fields': ('overtime_enabled', 'overtime_multiplier', 'overtime_on_gross', 'default_daily_hours')}),
        ('Final settlement', {'fields': ('gratuity_days_per_year', 'gratuity_divisor', 'gratuity_min_years',
                                         'gratuity_min_years_fixed_term', 'gratuity_cap', 'leave_encashment_divisor',
                                         'default_notice_period_days')}),
    )


@admin.register(ProfessionalTaxSlab)
class ProfessionalTaxSlabAdmin(admin.ModelAdmin):
    list_display = ('state', 'gender', 'min_monthly_gross', 'max_monthly_gross', 'monthly_amount', 'february_amount', 'effective_from', 'is_active')
    list_filter = ('state', 'is_active')


@admin.register(LabourWelfareFundRule)
class LabourWelfareFundRuleAdmin(admin.ModelAdmin):
    list_display = ('state', 'employee_amount', 'employer_amount', 'deduction_months', 'effective_from', 'is_active')


@admin.register(IncomeTaxRegime)
class IncomeTaxRegimeAdmin(admin.ModelAdmin):
    list_display = ('financial_year', 'regime', 'standard_deduction', 'rebate_income_limit', 'rebate_max', 'is_active')
    list_filter = ('financial_year', 'regime')


class TaxDeclarationItemInline(admin.TabularInline):
    model = TaxDeclarationItem
    extra = 0


@admin.register(TaxDeclaration)
class TaxDeclarationAdmin(admin.ModelAdmin):
    list_display = ('employee', 'financial_year', 'regime', 'status', 'reviewed_at')
    list_filter = ('financial_year', 'regime', 'status')
    search_fields = ('employee__employee_code', 'employee__first_name', 'employee__last_name')
    inlines = (TaxDeclarationItemInline,)


@admin.register(PayrollAdjustment)
class PayrollAdjustmentAdmin(admin.ModelAdmin):
    list_display = ('employee', 'payroll_period', 'adjustment_type', 'amount', 'is_taxable', 'is_auto', 'status')
    list_filter = ('adjustment_type', 'status', 'is_auto', 'payroll_period')
    search_fields = ('employee__employee_code', 'employee__first_name', 'employee__last_name')


@admin.register(LoanRepayment)
class LoanRepaymentAdmin(admin.ModelAdmin):
    list_display = ('loan', 'payslip', 'amount', 'created_at')
