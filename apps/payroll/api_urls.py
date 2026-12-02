"""WorkSphere HR - Payroll API URLs"""
from django.urls import path
from . import api_views
from . import management_views
from . import period_views
from . import compliance_views

urlpatterns = [
    path('payslips/', api_views.MyPayslipsAPIView.as_view(), name='my_payslips'),
    path('payslips/<uuid:pk>/', api_views.PayslipDetailAPIView.as_view(), name='payslip_detail'),
    path('payslips/<uuid:pk>/pdf/', api_views.PayslipPDFAPIView.as_view(), name='payslip_pdf'),
    path('summary/', api_views.PayrollSummaryAPIView.as_view(), name='payroll_summary'),
    path('periods/<uuid:pk>/release/', api_views.PayrollReleaseAPIView.as_view(), name='payroll_release'),
    path('periods/<uuid:pk>/bank-export/', api_views.PayrollBankExportAPIView.as_view(), name='payroll_bank_export'),
    # Statutory configuration (database-backed, effective-dated)
    path('config/statutory/', compliance_views.StatutorySettingListCreateView.as_view(), name='payroll_statutory_config'),
    path('config/statutory/<uuid:pk>/', compliance_views.StatutorySettingDetailView.as_view(), name='payroll_statutory_config_detail'),
    path('config/professional-tax/', compliance_views.ProfessionalTaxSlabListCreateView.as_view(), name='payroll_pt_slabs'),
    path('config/professional-tax/<uuid:pk>/', compliance_views.ProfessionalTaxSlabDetailView.as_view(), name='payroll_pt_slab'),
    path('config/lwf/', compliance_views.LabourWelfareFundRuleListCreateView.as_view(), name='payroll_lwf_rules'),
    path('config/income-tax/', compliance_views.IncomeTaxRegimeListCreateView.as_view(), name='payroll_tax_regimes'),
    path('config/income-tax/<uuid:pk>/', compliance_views.IncomeTaxRegimeDetailView.as_view(), name='payroll_tax_regime'),
    # Adjustments (arrears, bonus, reimbursements) and loans
    path('adjustments/', compliance_views.PayrollAdjustmentListCreateView.as_view(), name='payroll_adjustments'),
    path('adjustments/<uuid:pk>/', compliance_views.PayrollAdjustmentDetailView.as_view(), name='payroll_adjustment'),
    path('loans/', compliance_views.LoanRecordListCreateView.as_view(), name='payroll_loans'),
    path('loans/<uuid:pk>/', compliance_views.LoanRecordDetailView.as_view(), name='payroll_loan'),
    # Income tax declarations
    path('tax/declaration/', compliance_views.MyTaxDeclarationView.as_view(), name='my_tax_declaration'),
    path('tax/declaration/items/<uuid:pk>/proof/', compliance_views.MyTaxProofUploadView.as_view(), name='my_tax_proof'),
    path('tax/regime-comparison/', compliance_views.TaxRegimeComparisonView.as_view(), name='tax_regime_comparison'),
    path('tax/declarations/', compliance_views.TaxDeclarationReviewListView.as_view(), name='tax_declarations'),
    path('tax/declarations/<uuid:pk>/review/', compliance_views.TaxDeclarationReviewView.as_view(), name='tax_declaration_review'),
    # Statutory returns
    path('periods/<uuid:pk>/pf-ecr/', compliance_views.PfEcrExportView.as_view(), name='payroll_pf_ecr'),
    path('periods/<uuid:pk>/esi-return/', compliance_views.EsiReturnExportView.as_view(), name='payroll_esi_return'),
    path('returns/24q/', compliance_views.Form24QExportView.as_view(), name='payroll_24q'),
    path('form16/', compliance_views.Form16View.as_view(), name='my_form16'),
    path('form16/<uuid:employee_id>/', compliance_views.Form16View.as_view(), name='employee_form16'),
    # Full & final settlement
    path('final-settlement/<uuid:pk>/calculate/', compliance_views.FinalSettlementCalculateView.as_view(), name='final_settlement_calculate'),
    path('manage/components/', management_views.SalaryComponentListCreateView.as_view(), name='manage_salary_components'),
    path('manage/components/<uuid:pk>/', management_views.SalaryComponentDetailView.as_view(), name='manage_salary_component'),
    path('manage/structures/', management_views.SalaryStructureListCreateView.as_view(), name='manage_salary_structures'),
    path('manage/structures/<uuid:pk>/', management_views.SalaryStructureDetailView.as_view(), name='manage_salary_structure'),
    path('manage/employee-salaries/', management_views.EmployeeSalaryListCreateView.as_view(), name='manage_employee_salaries'),
    path('manage/employee-salaries/<uuid:pk>/', management_views.EmployeeSalaryDetailView.as_view(), name='manage_employee_salary'),
    path('manage/periods/', period_views.PayrollPeriodListCreateView.as_view(), name='manage_payroll_periods'),
    path('manage/periods/<uuid:pk>/', period_views.PayrollPeriodDetailView.as_view(), name='manage_payroll_period'),
    path('manage/periods/<uuid:pk>/transition/', period_views.PayrollPeriodTransitionView.as_view(), name='manage_payroll_period_transition'),
    path('manage/periods/<uuid:pk>/payslips/', period_views.PayrollPeriodPayslipsView.as_view(), name='manage_payroll_period_payslips'),
    path('manage/payslips/', period_views.PayrollAllPayslipsView.as_view(), name='manage_all_payslips'),
]
