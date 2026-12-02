"""Permission-checked access to uploaded files (MEDIA_ROOT).

nginx no longer serves /media/ directly. Every request comes here first; once
the user is allowed to see the file, nginx streams it from the internal
/protected-media/ location (X-Accel-Redirect). With MEDIA_X_ACCEL off
(local runserver) Django streams the file itself.
"""
import mimetypes
import posixpath
from pathlib import Path

from django.conf import settings
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponse
from rest_framework_simplejwt.authentication import JWTAuthentication

INLINE_TYPES = ('image/', 'application/pdf')


def validate_upload(upload):
    """Return an error message when an uploaded file breaks the WORKSPHERE type/size limits."""
    if upload is None:
        return 'A file is required.'
    limits = getattr(settings, 'WORKSPHERE', {})
    allowed = limits.get('ALLOWED_FILE_TYPES', [])
    extension = posixpath.splitext(upload.name)[1].lstrip('.').lower()
    if allowed and extension not in allowed:
        return f"File type .{extension} is not allowed. Allowed: {', '.join(allowed)}."
    max_size = limits.get('MAX_FILE_UPLOAD_SIZE')
    if max_size and upload.size > max_size:
        return f'File is larger than {max_size // (1024 * 1024)} MB.'
    return None


def _request_user(request):
    if request.user.is_authenticated:
        return request.user
    try:
        result = JWTAuthentication().authenticate(request)
    except Exception:
        return None
    return result[0] if result else None


def _is_owner_or_manager(user, employee):
    if employee is None:
        return False
    if employee.user_id == user.id:
        return True
    manager = employee.reporting_manager
    return bool(manager and manager.user_id == user.id)


def _can_view(user, path):
    from apps.attendance.models import Attendance
    from apps.employees.models import EmployeeDocument
    from apps.leave_management.models import LeaveApplication
    from apps.payroll.models import PayslipRecord

    if path.startswith('employees/photos/'):
        return True  # profile photos are visible to every signed-in user

    if path.startswith('payslips/'):
        payslip = PayslipRecord.objects.select_related('employee').filter(payslip_pdf=path).first()
        if payslip is None:
            return getattr(user, 'can_manage_payroll', False)
        if getattr(user, 'can_manage_payroll', False):
            return True
        return payslip.employee.user_id == user.id and payslip.status in ('released', 'paid')

    if path.startswith('tax_proofs/'):
        from apps.payroll.models import TaxDeclarationItem
        item = TaxDeclarationItem.objects.select_related('declaration__employee').filter(proof=path).first()
        if getattr(user, 'can_manage_payroll', False):
            return True
        return bool(item) and item.declaration.employee.user_id == user.id

    if getattr(user, 'is_admin_portal', False):
        return True

    if path.startswith('attendance/selfies/'):
        record = Attendance.objects.select_related('employee__reporting_manager').filter(
            Q(clock_in_selfie=path) | Q(clock_out_selfie=path)).first()
        return bool(record) and _is_owner_or_manager(user, record.employee)

    if path.startswith('leave/documents/'):
        leave = LeaveApplication.objects.select_related('employee__reporting_manager').filter(document=path).first()
        return bool(leave) and _is_owner_or_manager(user, leave.employee)

    if path.startswith('employees/lifecycle_documents/'):
        document = EmployeeDocument.objects.select_related('employee').filter(file=path).first()
        return bool(document) and document.employee.user_id == user.id

    return False


def protected_media(request, path):
    user = _request_user(request)
    if user is None or not user.is_active:
        return HttpResponse('Authentication required', status=401)

    path = posixpath.normpath(path).lstrip('/')
    if path.startswith('..') or path == '.':
        raise Http404
    if not _can_view(user, path):
        # 404 rather than 403 so file names cannot be probed.
        raise Http404

    content_type = mimetypes.guess_type(path)[0] or 'application/octet-stream'
    disposition = 'inline' if content_type.startswith(INLINE_TYPES) else 'attachment'
    filename = posixpath.basename(path)

    if getattr(settings, 'MEDIA_X_ACCEL', True):
        response = HttpResponse(content_type=content_type)
        response['X-Accel-Redirect'] = f'/protected-media/{path}'
    else:
        full_path = (Path(settings.MEDIA_ROOT) / path).resolve()
        if not full_path.is_relative_to(Path(settings.MEDIA_ROOT).resolve()) or not full_path.is_file():
            raise Http404
        response = FileResponse(open(full_path, 'rb'), content_type=content_type)

    response['Content-Disposition'] = f'{disposition}; filename="{filename}"'
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response
