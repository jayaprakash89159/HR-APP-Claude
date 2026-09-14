from django.contrib import admin

from .models import HolidayCalendar, LeaveApplication, LeaveCancellation, LeaveType


@admin.register(HolidayCalendar)
class HolidayCalendarAdmin(admin.ModelAdmin):
    list_display = ('name', 'date', 'holiday_type', 'location', 'is_active')
    list_filter = ('holiday_type', 'is_active', 'location')
    search_fields = ('name', 'description', 'location__name')
    ordering = ('-date',)
    fieldsets = (
        (None, {
            'fields': ('name', 'date', 'holiday_type', 'year', 'is_optional', 'location', 'is_active')
        }),
        ('Details', {
            'fields': ('description',),
        }),
    )


@admin.register(LeaveType)
class LeaveTypeAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'category', 'is_active', 'is_paid')
    list_filter = ('category', 'is_active', 'is_paid')
    search_fields = ('name', 'code')


@admin.register(LeaveApplication)
class LeaveApplicationAdmin(admin.ModelAdmin):
    list_display = ('application_number', 'employee', 'leave_type', 'from_date', 'to_date', 'status')
    list_filter = ('status', 'leave_type', 'manager_status', 'hr_status')
    search_fields = ('application_number', 'employee__first_name', 'employee__last_name', 'employee__employee_code')
    ordering = ('-created_at',)


@admin.register(LeaveCancellation)
class LeaveCancellationAdmin(admin.ModelAdmin):
    list_display = ('leave_application', 'status', 'reviewed_by', 'created_at')
    list_filter = ('status',)
    search_fields = ('leave_application__application_number', 'reason')
