"""WorkSphere HR - Leave Management Celery Tasks"""
from celery import shared_task


@shared_task(name='apps.leave_management.tasks.monthly_leave_accrual')
def monthly_leave_accrual():
    """Accrue monthly leave for all active employees"""
    from apps.employees.models import Employee
    from apps.leave_management.models import LeaveType, LeaveBalance
    from django.utils import timezone
    from decimal import Decimal, ROUND_HALF_UP

    today = timezone.now().date()
    year = today.year

    accrual_types = LeaveType.objects.filter(
        accrual_type='monthly', is_active=True
    )
    count = 0
    for lt in accrual_types:
        monthly_days = (Decimal(lt.days_allowed_per_year) / 12).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)
        for emp in Employee.objects.filter(status='active'):
            # Monthly-accrual types earn their entitlement through `accrued`;
            # seeding entitled_days as well would count the year twice.
            balance, _ = LeaveBalance.objects.get_or_create(
                employee=emp, leave_type=lt, year=year,
                defaults={'entitled_days': 0}
            )
            balance.accrued = balance.accrued + monthly_days
            balance.save(update_fields=['accrued'])
            count += 1

    return f'Accrued leave for {count} employee-leave combinations'
