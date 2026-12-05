from django.urls import path
from apps.dashboard import hr_views
from apps.employees.request_inbox import inbox as request_inbox_view
from . import complete_upload_views, salary_upload_views

from . import approvers_views, attendance_rules_views, records_views, views

app_name = 'hr_admin'

urlpatterns = [
    path('',                                views.admin_dashboard,            name='admin_dashboard'),
    path('requests/', request_inbox_view, name='request_inbox'),
    path('records/',                        records_views.index,               name='records_index'),
    path('records/<str:app_label>/<str:model_name>/',             records_views.list_view,   name='records_list'),
    path('records/<str:app_label>/<str:model_name>/add/',         records_views.add_view,    name='records_add'),
    path('records/<str:app_label>/<str:model_name>/export/',      records_views.export_view, name='records_export'),
    path('records/<str:app_label>/<str:model_name>/<str:pk>/',    records_views.edit_view,   name='records_edit'),
    path('records/<str:app_label>/<str:model_name>/<str:pk>/delete/', records_views.delete_view, name='records_delete'),
    path('approvers/',                      approvers_views.approvers_page,    name='approvers'),
    path('approvers/data/',                 approvers_views.approvers_data,    name='approvers_data'),
    path('approvers/save/',                 approvers_views.approvers_save,    name='approvers_save'),
    path('approvers/replace/',              approvers_views.approvers_replace, name='approvers_replace'),
    path('approvers/export/',               approvers_views.approvers_export,  name='approvers_export'),
    path('approval-flow/',                  views.approval_flow_dashboard,    name='approval_flow_dashboard'),
    path('employee-lifecycle/',             views.employee_lifecycle,         name='employee_lifecycle'),

    # Payroll management (inside admin portal only)
    path('payroll/',                        views.payroll_management,         name='payroll_management'),
    path('payroll/components/',             views.payroll_components,         name='payroll_components'),
    path('payroll/components/add/',         views.payroll_component_add,      name='payroll_component_add'),
    path('payroll/components/<uuid:pk>/edit/', views.payroll_component_edit,    name='payroll_component_edit'),
    path('payroll/structures/',             views.payroll_structures,         name='payroll_structures'),
    path('payroll/structures/add/',         views.payroll_structure_add,      name='payroll_structure_add'),
    path('payroll/structures/<uuid:pk>/edit/', views.payroll_structure_edit,    name='payroll_structure_edit'),
    path('payroll/employee-salaries/',      views.payroll_employee_salaries,  name='payroll_employee_salaries'),
    path('payroll/employee-salaries/add/', views.payroll_employee_salary_add, name='payroll_employee_salary_add'),
    path('payroll/employee-salaries/bulk-upload/', salary_upload_views.page, name='payroll_salary_upload'),
    path('payroll/employee-salaries/bulk-upload/template.csv', salary_upload_views.template_csv, name='payroll_salary_upload_csv'),
    path('payroll/employee-salaries/bulk-upload/template.xlsx', salary_upload_views.template_xlsx, name='payroll_salary_upload_xlsx'),
    path('payroll/employee-salaries/<uuid:pk>/edit/', views.payroll_employee_salary_edit, name='payroll_employee_salary_edit'),
    path('payroll/periods/',                views.payroll_periods,            name='payroll_periods'),
    path('payroll/periods/add/',            views.payroll_period_add,         name='payroll_period_add'),
    path('payroll/periods/<uuid:pk>/edit/', views.payroll_period_edit,       name='payroll_period_edit'),

    # Employees
    path('employees/',                      views.employee_list,              name='employee_list'),
    path('employees/add/',                  views.employee_add,               name='employee_add'),
    path('employees/bulk-upload/',          views.employee_bulk_upload_page,  name='employee_bulk_upload_page'),
    path('employees/bulk-upload/process/',  views.employee_bulk_upload,       name='employee_bulk_upload'),
    path('employees/bulk-upload/template/', views.employee_csv_template,      name='employee_csv_template'),
    path('employees/complete-upload/',            complete_upload_views.page,          name='employee_complete_upload'),
    path('employees/complete-upload/template.csv', complete_upload_views.template_csv,  name='employee_complete_upload_csv'),
    path('employees/complete-upload/template.xlsx', complete_upload_views.template_xlsx, name='employee_complete_upload_xlsx'),
    path('employees/<uuid:pk>/',            views.employee_detail,            name='employee_detail'),
    path('employees/<uuid:pk>/edit/',       views.employee_edit,              name='employee_edit'),
    path('employees/<uuid:pk>/bank/<int:bank_id>/verify/', views.employee_bank_verify, name='employee_bank_verify'),

    # Departments
    path('departments/',                    views.department_list,            name='department_list'),
    path('departments/add/',                views.department_add,             name='department_add'),
    path('departments/bulk-upload/',        views.department_bulk_upload,     name='department_bulk_upload'),
    path('departments/template/',           views.department_csv_template,    name='department_csv_template'),
    path('departments/<uuid:pk>/edit/',     views.department_edit,            name='department_edit'),

    # Designations
    path('designations/',                   views.designation_list,           name='designation_list'),
    path('designations/add/',               views.designation_add,            name='designation_add'),
    path('designations/bulk-upload/',       views.designation_bulk_upload,    name='designation_bulk_upload'),
    path('designations/template/',          views.designation_csv_template,   name='designation_csv_template'),
    path('designations/<uuid:pk>/edit/',    views.designation_edit,           name='designation_edit'),

    # Locations
    path('locations/',                      views.location_list,              name='location_list'),
    path('locations/add/',                  views.location_add,               name='location_add'),
    path('locations/bulk-upload/',          views.location_bulk_upload,       name='location_bulk_upload'),
    path('locations/template/',             views.location_csv_template,      name='location_csv_template'),
    path('locations/<uuid:pk>/edit/',       views.location_edit,              name='location_edit'),

    # Users
    path('users/',                          views.user_list,                  name='user_list'),
    path('users/add/',                      views.user_add,                   name='user_add'),
    path('users/<uuid:pk>/edit/',           views.user_edit,                  name='user_edit'),

    # Leave Types
    path('leave-types/',                    views.leave_type_list,            name='leave_type_list'),
    path('leave-types/add/',                views.leave_type_add,             name='leave_type_add'),
    path('leave-types/<uuid:pk>/edit/',     views.leave_type_edit,            name='leave_type_edit'),

    # Attendance
    path('attendance/',                     views.attendance_list,            name='attendance_list'),
    path('attendance/approvals/',           views.attendance_approvals,       name='attendance_approvals'),
    path('attendance/<uuid:pk>/decide/',    views.attendance_approve_action,  name='attendance_approve_action'),
    path('attendance/rules/',               attendance_rules_views.attendance_rules, name='attendance_rules'),
    path('attendance/late/',                attendance_rules_views.late_arrivals,    name='late_arrivals'),
    path('attendance/late/<uuid:pk>/',      attendance_rules_views.late_decide,      name='late_decide'),
    path('attendance/bulk-upload/',        views.attendance_bulk_upload,     name='attendance_bulk_upload'),
    path('attendance/template/',            views.attendance_csv_template,    name='attendance_csv_template'),

    # Leaves
    path('leaves/',                         views.leave_list,                 name='leave_list'),
    path('leaves/bulk-upload/',             views.leave_bulk_upload,          name='leave_bulk_upload'),
    path('leaves/template/',                views.leave_csv_template,         name='leave_csv_template'),
]
