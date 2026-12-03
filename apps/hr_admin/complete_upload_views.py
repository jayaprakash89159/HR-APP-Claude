"""HR admin page: upload complete employees (profile, login, bank, salary, statutory, …) from one file."""
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError
from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache

from . import complete_upload as upload

XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def hr_required(view):
    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        if not getattr(request.user, 'can_manage_employees', False):
            raise PermissionDenied('Only HR admins can upload employees.')
        return view(request, *args, **kwargs)
    return wrapper


def _sections():
    grouped = {}
    for column in upload.all_columns():
        grouped.setdefault(column.section, []).append(column)
    return [(upload.SECTION_TITLES[key], columns) for key, columns in grouped.items()]


@never_cache
@hr_required
def page(request):
    context = {'sections': _sections(), 'max_rows': upload.MAX_ROWS}
    if request.method == 'POST':
        uploaded = request.FILES.get('file')
        import_now = request.POST.get('action') == 'import'
        context['action'] = 'import' if import_now else 'check'
        if not uploaded:
            context['file_error'] = 'Choose a .csv or .xlsx file first.'
            return render(request, 'hr_admin/employees/complete_upload.html', context)
        context['file_name'] = uploaded.name
        try:
            rows = upload.read_rows(uploaded)
        except upload.UploadError as exc:
            context['file_error'] = str(exc)
            return render(request, 'hr_admin/employees/complete_upload.html', context)
        plans, problems = upload.check(rows, request.user)
        context.update(row_count=len(rows), problems=problems,
                       problem_rows=len({problem.row for problem in problems}))
        if problems:
            return render(request, 'hr_admin/employees/complete_upload.html', context)
        context['summary'] = {
            section: sum(1 for plan in plans if section in plan['filled_sections'])
            for section in ('bank', 'salary', 'statutory', 'emergency', 'shift', 'leave')
        }
        if import_now:
            try:
                context['created'] = upload.save(plans, request.user)
            except (DatabaseError, ValueError) as exc:
                context['file_error'] = f'Nothing was imported: the database refused a record ({exc}). Check the file and try again.'
    return render(request, 'hr_admin/employees/complete_upload.html', context)


@hr_required
def template_csv(request):
    response = HttpResponse(upload.csv_template(), content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="complete_employee_upload_template.csv"'
    return response


@hr_required
def template_xlsx(request):
    response = HttpResponse(upload.xlsx_template(), content_type=XLSX)
    response['Content-Disposition'] = 'attachment; filename="complete_employee_upload_template.xlsx"'
    return response
