"""Payroll page: bulk upload employee salaries from CSV / Excel."""
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError
from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache

from . import salary_upload as upload
from .complete_upload import UploadError

XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
TEMPLATE = 'hr_admin/payroll/salary_upload.html'


def salary_admin_required(view):
    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        user = request.user
        if not (getattr(user, 'can_manage_payroll', False) or getattr(user, 'can_manage_employees', False)):
            raise PermissionDenied('Only HR or payroll admins can upload salaries.')
        return view(request, *args, **kwargs)
    return wrapper


@never_cache
@salary_admin_required
def page(request):
    context = {'columns': upload.COLUMNS, 'max_rows': upload.MAX_ROWS}
    if request.method == 'POST':
        uploaded = request.FILES.get('file')
        import_now = request.POST.get('action') == 'import'
        if not uploaded:
            context['file_error'] = 'Choose a .csv or .xlsx file first.'
            return render(request, TEMPLATE, context)
        context['file_name'] = uploaded.name
        try:
            rows = upload.read_rows(uploaded)
        except UploadError as exc:
            context['file_error'] = str(exc)
            return render(request, TEMPLATE, context)
        plans, problems = upload.check(rows, request.user)
        context.update(row_count=len(rows), problems=problems,
                       problem_rows=len({problem.row for problem in problems}))
        if problems:
            return render(request, TEMPLATE, context)
        context['plans'] = plans
        context['revisions'] = sum(1 for plan in plans if plan['closes'])
        if import_now:
            try:
                context['saved'] = upload.save(plans, request.user)
            except (DatabaseError, ValueError) as exc:
                context['file_error'] = f'Nothing was imported: {exc}'
    return render(request, TEMPLATE, context)


@salary_admin_required
def template_csv(request):
    response = HttpResponse(upload.csv_template(), content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="employee_salary_upload_template.csv"'
    return response


@salary_admin_required
def template_xlsx(request):
    response = HttpResponse(upload.xlsx_template(), content_type=XLSX)
    response['Content-Disposition'] = 'attachment; filename="employee_salary_upload.xlsx"'
    return response
