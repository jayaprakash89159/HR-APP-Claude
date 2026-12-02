from django.urls import path

from . import self_service as v
from . import self_service_leave as lv
from . import approvals_web

app_name = 'self_service'

urlpatterns = [
    path('', v.home, name='home'),
    path('statutory/', v.statutory_view, name='statutory'),
    path('statutory/edit/', v.statutory_edit, name='statutory_edit'),
    path('nominees/', v.nominees_view, name='nominees'),
    path('bank/', v.bank_view, name='bank'),
    path('bank/change/', v.bank_change, name='bank_change'),
    path('documents/', v.documents, name='documents'),
    path('ctc/', v.ctc, name='ctc'),
    path('requests/', v.my_requests, name='requests'),
    path('approvals/', approvals_web.approvals_page, name='approvals'),
    path('org-chart/', v.org_chart, name='org_chart'),
    path('confirmation/', v.confirmation, name='confirmation'),
    path('resignation/', v.resignation, name='resignation'),
    path('time/<str:kind>/', v.time_request, name='time_request'),
    path('leave/register/', lv.leave_register, name='leave_register'),
    path('leave/rules/', lv.leave_rules, name='leave_rules'),
    path('leave/planner/', lv.planner_view, name='leave_planner'),
    path('leave/planner/add/', lv.planner_add, name='leave_planner_add'),
    path('leave/cancel/', lv.leave_cancel, name='leave_cancel'),
    path('leave/od-cancel/', lv.od_cancel, name='od_cancel'),
    path('leave/<str:kind>/', lv.simple_request, name='leave_request'),
    path('<str:section>/', v.single_or_list, name='section'),
    path('<str:section>/edit/', v.single_edit, name='single_edit'),
    path('<str:section>/add/', v.list_edit, name='list_add'),
    path('<str:section>/<int:pk>/', v.list_edit, name='list_edit'),
]
