"""WorkSphere HR - Dashboard Context Processors"""
from django.conf import settings


def worksphere_settings(request):
    """Inject global settings into all templates"""
    try:
        ws = settings.WORKSPHERE
        ctx = {
            'COMPANY_NAME': ws.get('COMPANY_NAME', 'WorkSphere HR'),
            'COMPANY_LOGO': ws.get('COMPANY_LOGO', ''),
            'CURRENCY_SYMBOL': ws.get('CURRENCY_SYMBOL', '₹'),
        }
    except Exception:
        ctx = {
            'COMPANY_NAME': 'WorkSphere HR',
            'COMPANY_LOGO': '',
            'CURRENCY_SYMBOL': '₹',
        }

    # Pending approvals count for approvers/HR
    user = request.user
    ctx['pending_leave_count'] = 0
    if user.is_authenticated:
        try:
            from apps.leave_management.models import LeaveApplication
            from apps.workflow import approvers
            if user.is_hr_admin or user.is_super_admin or approvers.is_assigned_approver(user):
                ctx['pending_leave_count'] = LeaveApplication.objects.filter(
                    approvers.pending_queue_q(user, 'leave', 'current_approval_level'), status='pending').count()
        except Exception:
            ctx['pending_leave_count'] = 0

    return ctx


def records_nav(request):
    """Sidebar links to every record type the signed-in admin may open."""
    user = getattr(request, 'user', None)
    if not (user and user.is_authenticated and getattr(user, 'is_admin_portal', False)):
        return {}
    try:
        from apps.hr_admin.records import nav_for
        ctx = {'records_nav': nav_for(user)}
        if getattr(user, 'can_manage_employees', False):
            from apps.employees.request_inbox import pending_counts
            ctx['hr_request_count'] = sum(pending_counts().values())
        return ctx
    except Exception:
        return {}
