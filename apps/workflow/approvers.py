"""Who approves what, for whom.

Every leave, attendance and missed-punch (swipe) request walks an approval
chain of one or two stages. Each stage is either a named person or the HR team.

Where the chain comes from, per employee and module:
  * Custom chain - an admin set it on the "Approvers" page (EmployeeApprover
    rows). Exactly those stages apply.
  * Default chain - nothing set: the reporting manager, then (leave only, when
    LEAVE_APPROVAL_LEVELS=2) the HR team. No reporting manager: the HR team.

A named approver who has left, or has no login, cannot act; the stage then
falls to the HR team so nothing gets stuck.

Who may act at a stage:
  * the named approver; or
  * HR/admin, when the stage is the HR team; or
  * HR/admin as an override on a named stage, unless APPROVALS_MANAGER_ONLY is
    set (then only the named approver may act).
The requester never approves their own request.
"""
from dataclasses import dataclass
from typing import Optional

from django.db.models import Q

from apps.workflow import approval_policy

MODULES = [
    ('leave', 'Leave Application'),
    ('attendance', 'Attendance'),
    ('swipe_request', 'Missed Punch (Swipe)'),
]
MODULE_KEYS = [key for key, _ in MODULES]
MAX_STAGES = 2
INACTIVE_STATUSES = ('resigned', 'terminated', 'absconding', 'inactive')


@dataclass
class Stage:
    number: int
    approver: Optional[object]   # Employee or None (HR team)
    source: str                  # 'custom' | 'reporting_manager' | 'hr'
    unavailable: bool = False    # named approver left / has no login -> HR acts

    @property
    def approver_user_id(self):
        if self.approver is None or self.unavailable:
            return None
        return self.approver.user_id

    @property
    def is_hr_team(self):
        return self.approver_user_id is None

    def as_dict(self):
        a = self.approver
        return {
            'stage': self.number,
            'source': self.source,
            'approver_id': str(a.id) if a else None,
            'approver_name': a.get_full_name() if a else 'HR Team',
            'approver_code': a.employee_code if a else '',
            'approver_designation': a.designation.name if a and a.designation_id else '',
            'unavailable': self.unavailable,
        }


def _usable(employee):
    return bool(employee and employee.user_id and employee.status not in INACTIVE_STATUSES)


def default_chain(employee, module):
    manager = employee.reporting_manager
    if manager and manager.user_id:
        stages = [Stage(1, manager, 'reporting_manager', unavailable=not _usable(manager))]
        if module == 'leave' and approval_policy.leave_approval_levels() == 2:
            stages.append(Stage(2, None, 'hr'))
        return stages
    return [Stage(1, None, 'hr')]


def chain(employee, module, custom_rows=None):
    """The effective approval chain for one employee and module.

    custom_rows: optional pre-fetched EmployeeApprover rows for this employee
    and module (avoids a query when building lists).
    """
    if custom_rows is None:
        from apps.workflow.models import EmployeeApprover
        custom_rows = list(EmployeeApprover.objects.filter(employee=employee, module=module)
                           .select_related('approver', 'approver__designation').order_by('stage'))
    if custom_rows:
        rows = sorted(custom_rows, key=lambda r: r.stage)
        return [Stage(i, r.approver, 'custom', unavailable=bool(r.approver) and not _usable(r.approver))
                for i, r in enumerate(rows, start=1)]
    return default_chain(employee, module)


def stage_at(employee, module, level):
    stages = chain(employee, module)
    level = min(max(int(level or 1), 1), len(stages))
    return stages[level - 1], len(stages)


def is_hr_user(user):
    return bool(getattr(user, 'can_manage_employees', False)) and not user.has_role('auditor')


def can_act(user, employee, stage):
    if employee.user_id == user.id:
        return False
    if stage.approver_user_id == user.id:
        return True
    if not is_hr_user(user):
        return False
    if stage.is_hr_team:
        return True
    return not approval_policy.manager_only()


def deny_message(stage):
    if stage.is_hr_team:
        return 'Only HR can act at this stage'
    return f'Only {stage.approver.get_full_name()} can approve this request at stage {stage.number}'


# ── Queues ───────────────────────────────────────────────────────────────────

def _custom_employee_ids(module):
    from apps.workflow.models import EmployeeApprover
    return EmployeeApprover.objects.filter(module=module).values_list('employee_id', flat=True)


def _named_stage_q(module, stage_number, user=None, prefix='employee'):
    """Q matching requests whose employee has a usable named approver at the
    given stage (optionally: that approver is `user`)."""
    from apps.workflow.models import EmployeeApprover
    custom = EmployeeApprover.objects.filter(module=module, stage=stage_number, approver__isnull=False,
                                             approver__user__isnull=False).exclude(
        approver__status__in=INACTIVE_STATUSES)
    if user is not None:
        custom = custom.filter(approver__user=user)
    q = Q(**{f'{prefix}_id__in': custom.values_list('employee_id', flat=True)})
    if stage_number == 1:
        manager_q = Q(**{f'{prefix}__reporting_manager__user__isnull': False}) & \
            ~Q(**{f'{prefix}__reporting_manager__status__in': INACTIVE_STATUSES})
        if user is not None:
            manager_q &= Q(**{f'{prefix}__reporting_manager__user': user})
        q |= manager_q & ~Q(**{f'{prefix}_id__in': _custom_employee_ids(module)})
    return q


def approver_queue_q(user, module, level_field, prefix='employee'):
    """Pending requests waiting on `user` personally (as a named approver)."""
    q = Q(**{level_field: 1}) & _named_stage_q(module, 1, user, prefix)
    q |= Q(**{level_field: 2}) & _named_stage_q(module, 2, user, prefix)
    return q & ~Q(**{f'{prefix}__user': user})


def hr_queue_q(user, module, level_field, prefix='employee'):
    """Pending requests an HR/admin user may act on."""
    if not approval_policy.manager_only():
        return ~Q(**{f'{prefix}__user': user})
    named = (Q(**{level_field: 1}) & _named_stage_q(module, 1, prefix=prefix)) | \
            (Q(**{level_field: 2}) & _named_stage_q(module, 2, prefix=prefix))
    return (~named | approver_queue_q(user, module, level_field, prefix)) & ~Q(**{f'{prefix}__user': user})


def pending_queue_q(user, module, level_field, prefix='employee'):
    if is_hr_user(user):
        return hr_queue_q(user, module, level_field, prefix)
    return approver_queue_q(user, module, level_field, prefix)


def visible_to_approver_q(user, module, prefix='employee'):
    """Requests (any status) whose employee has `user` anywhere in the chain -
    for history tabs and detail access."""
    from apps.workflow.models import EmployeeApprover
    custom_ids = EmployeeApprover.objects.filter(module=module, approver__user=user).values_list('employee_id', flat=True)
    return (Q(**{f'{prefix}_id__in': custom_ids})
            | (Q(**{f'{prefix}__reporting_manager__user': user}) & ~Q(**{f'{prefix}_id__in': _custom_employee_ids(module)})))


def is_assigned_approver(user):
    """Whether the user approves anything for anyone (custom chain or as a manager)."""
    if not user.is_authenticated:
        return False
    cached = getattr(user, '_is_assigned_approver', None)
    if cached is None:
        from apps.employees.models import Employee
        from apps.workflow.models import EmployeeApprover
        cached = (EmployeeApprover.objects.filter(approver__user=user).exists()
                  or Employee.objects.filter(reporting_manager__user=user).exists())
        user._is_assigned_approver = cached
    return cached


def next_level_after_approval(employee, module, level):
    """Returns (next_level, is_final) after the approver at `level` approves."""
    stages = chain(employee, module)
    level = min(max(int(level or 1), 1), len(stages))
    if level >= len(stages):
        return level, True
    return level + 1, False


def in_chain(user, employee, module):
    return any(s.approver is not None and s.approver.user_id == user.id for s in chain(employee, module))
