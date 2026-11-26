"""WorkSphere HR - Employee API URLs"""
from django.urls import path
from .views import (
    EmployeeListAPIView, EmployeeDetailAPIView,
    DepartmentListAPIView, DesignationListAPIView, MyProfileAPIView, EmployeeLifecycleAPIView,
    EmployeeBankVerifyAPIView,
)

urlpatterns = [
    path('',               EmployeeListAPIView.as_view(),    name='employee_list'),
    path('me/',            MyProfileAPIView.as_view(),       name='my_profile'),
    path('<uuid:pk>/',     EmployeeDetailAPIView.as_view(),  name='employee_detail'),
    path('departments/',   DepartmentListAPIView.as_view(),  name='department_list'),
    path('designations/',  DesignationListAPIView.as_view(), name='designation_list'),
    path('lifecycle/', EmployeeLifecycleAPIView.as_view(), name='employee_lifecycle'),
    path('lifecycle/<uuid:pk>/', EmployeeLifecycleAPIView.as_view(), name='employee_lifecycle_detail'),
    path('bank-accounts/<int:pk>/verify/', EmployeeBankVerifyAPIView.as_view(), name='employee_bank_verify'),
]
