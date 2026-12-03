"""Web "Approvals" page: everything waiting for the signed-in person's decision.

Same list as the mobile app (apps.employees.mobile_api.approval_items): leave,
attendance punches and missed punches where the employee's approver chain names
this user, plus HR-inbox requests for HR. Decisions go to the same endpoints the
app uses, so the approver rules are identical.
"""
from django.contrib.auth.decorators import login_required
from django.shortcuts import render

from .mobile_api import approval_items


def approvals_count(request):
    """Context processor: number of items waiting on the user (sidebar badge)."""
    user = getattr(request, 'user', None)
    if not (user and user.is_authenticated):
        return {}
    try:
        return {'my_approvals_count': len(approval_items(user))}
    except Exception:
        return {}


@login_required
def approvals_page(request):
    items = approval_items(request.user)
    groups = {}
    for i in items:
        groups[i['group']] = groups.get(i['group'], 0) + 1
    group = request.GET.get('type', '')
    shown = [i for i in items if not group or i['group'] == group]
    return render(request, 'self_service/approvals.html', {
        'items': shown, 'groups': groups, 'group': group, 'total': len(items),
    })
