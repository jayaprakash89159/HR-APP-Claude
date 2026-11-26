"""Organisation approval policy for leave, attendance and swipe (missed punch) requests.

Two settings (environment variables) control routing:

APPROVALS_MANAGER_ONLY (default False)
    When True, an employee who has a reporting manager is approved ONLY by that
    manager: HR and admin users neither see those items in their queues nor can
    decide them. Employees without a reporting manager still go to HR, so
    nothing is left without an approver.

LEAVE_APPROVAL_LEVELS (default 2)
    2 = reporting manager, then HR gives final approval (original behaviour).
    1 = the reporting manager's approval is final.
"""
from django.conf import settings
from django.db.models import Q


def manager_only():
    return bool(getattr(settings, 'APPROVALS_MANAGER_ONLY', False))


def leave_approval_levels():
    return 1 if int(getattr(settings, 'LEAVE_APPROVAL_LEVELS', 2)) <= 1 else 2


def manager_user_id(employee):
    manager = employee.reporting_manager
    return manager.user_id if manager and manager.user_id else None


def is_manager_of(user, employee):
    return manager_user_id(employee) == user.id


def can_approve(user, employee, hr_allowed):
    """Whether `user` may decide a request raised by `employee`.

    hr_allowed: whether the user qualifies as an HR/admin approver under the
    caller's own role rules. It only applies when the policy lets HR act.
    """
    if employee.user_id == user.id:
        return False
    if is_manager_of(user, employee):
        return True
    if manager_only() and manager_user_id(employee):
        return False
    return bool(hr_allowed)


def hr_queue_filter(user, prefix='employee'):
    """Filter for HR/admin approval queues: under the manager-only policy, hide
    items that belong to another person's reporting manager."""
    if not manager_only():
        return Q()
    return (Q(**{f'{prefix}__reporting_manager__isnull': True})
            | Q(**{f'{prefix}__reporting_manager__user__isnull': True})
            | Q(**{f'{prefix}__reporting_manager__user': user}))
