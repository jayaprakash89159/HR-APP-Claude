"""WorkSphere HR - Payroll Web URLs"""
from django.urls import path
from django.shortcuts import render
from django.utils import timezone
from django.contrib.auth.decorators import login_required
from apps.authentication.utils import employee_portal_only, payroll_portal_only

app_name = 'payroll'

def payroll_dashboard(request):
    path = request.path.rstrip('/')
    if path.endswith('/payslips'):
        initial_section = 'payslips'
    elif path.endswith('/run') or request.GET.get('section') == 'run':
        initial_section = 'periods'
    else:
        initial_section = 'summary'
    return render(request, 'payroll/modern_payroll.html', {'initial_section': initial_section})

def my_payslips_view(request):
    today = timezone.now()
    years = list(range(today.year - 3, today.year + 1))
    return render(request, 'payroll/my_payslips.html', {'years': years, 'current_year': today.year})

def my_tax_view(request):
    return render(request, 'payroll/my_tax.html')

urlpatterns = [
    path('', payroll_portal_only(payroll_dashboard), name='index'),
    path('process/', payroll_portal_only(payroll_dashboard), name='process'),
    path('run/', payroll_portal_only(payroll_dashboard), name='run'),
    path('payslips/', payroll_portal_only(payroll_dashboard), name='payslips'),
    path('my-payslips/', employee_portal_only(my_payslips_view), name='my_payslips'),
    path('my-tax/', employee_portal_only(my_tax_view), name='my_tax'),
]
