"""Regression tests for payroll correctness fixes (Tier 3 of the readiness review)."""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from apps.attendance.models import Attendance
from apps.employees.models import EmployeeExit
from apps.leave_management.models import LeaveApplication, LeaveType

from .api_views import serialize_payslip
from .models import EmployeeSalary, LoanRecord, PayrollAdjustment, PayrollPeriod, PayslipRecord, StatutorySetting
from .pdf_service import payslip_lines
from .services.adjustments import refresh_revision_arrears
from .services.calculator import PayrollCalculationError, _calculate_employee, process_payroll_period
from .services.policy import employee_working_dates
from .services.salary_revisions import (
    SalaryRevisionError, create_revision, parse_salary_form, update_salary,
)
from .services.settlement import compute_final_settlement
from .tests_compliance import ComplianceFixture

CENT = Decimal('0.01')


def salary_form(basic, hra='6000', special='9000', effective_from='2026-09-16', **extra):
    gross = Decimal(basic) + Decimal(hra) + Decimal(special)
    return {'basic': basic, 'hra': hra, 'special_allowance': special, 'gross_salary': str(gross),
            'monthly_ctc': str(gross), 'ctc': str(gross * 12), 'effective_from': effective_from, **extra}


class Tier3Fixture(ComplianceFixture):
    def setUp(self):
        super().setUp()
        self.sept = self.period()
        self.working, _ = employee_working_dates(self.employee, self.sept.from_date, self.sept.to_date)
        self.wd = Decimal(len(self.working))
        self.casual = LeaveType.objects.create(name='Casual', code='CL', category='casual', days_allowed_per_year=12)

    def form(self, *args, **kwargs):
        data = salary_form(*args, **kwargs)
        data['salary_structure'] = str(self.structure.id)
        return data

    def save_payslip(self, result, period, status='approved'):
        result = dict(result)
        employee = result.pop('employee')
        return PayslipRecord.objects.create(payroll_period=period, employee=employee, status=status, **result)


class PendingApprovalTests(Tier3Fixture):
    def test_pending_attendance_blocks_processing(self):
        self.mark_present(self.employee, self.sept, self.working[1:])
        Attendance.objects.create(employee=self.employee, date=self.working[0], status='present',
                                  approval_status='pending')
        PayrollPeriod.objects.filter(id=self.sept.id).update(status='processing')
        with self.assertRaises(PayrollCalculationError) as ctx:
            process_payroll_period(self.sept.id, self.payroll_user)
        pending = ctx.exception.details['pending_approvals']
        self.assertEqual(pending[0]['employee_code'], 'E100')
        self.assertEqual(pending[0]['pending_attendance'], 1)
        self.assertFalse(PayslipRecord.objects.filter(payroll_period=self.sept).exists())

    def test_pending_leave_blocks_processing(self):
        self.mark_present(self.employee, self.sept, self.working[1:])
        LeaveApplication.objects.create(employee=self.employee, leave_type=self.casual, from_date=self.working[0],
                                        to_date=self.working[0], total_days=1, reason='x', status='pending')
        PayrollPeriod.objects.filter(id=self.sept.id).update(status='processing')
        with self.assertRaises(PayrollCalculationError) as ctx:
            process_payroll_period(self.sept.id, self.payroll_user)
        self.assertEqual(ctx.exception.details['pending_approvals'][0]['pending_leave'], 1)


class HalfDayLeaveTests(Tier3Fixture):
    def leave(self, day, day_type='first_half'):
        return LeaveApplication.objects.create(
            employee=self.employee, leave_type=self.casual, from_date=day, to_date=day, total_days=Decimal('0.5'),
            from_day_type=day_type, to_day_type=day_type, reason='x', status='approved')

    def test_half_day_attendance_plus_half_day_paid_leave_is_a_full_paid_day(self):
        self.mark_present(self.employee, self.sept, self.working[1:])
        Attendance.objects.create(employee=self.employee, date=self.working[0], status='half_day', approval_status='approved')
        self.leave(self.working[0], 'second_half')
        result = self.calculate(self.employee, self.sept)
        self.assertEqual(result['days_lop'], Decimal('0'))
        self.assertEqual(result['days_on_leave'], Decimal('0.5'))
        self.assertEqual(result['basic'], Decimal('15000.00'))

    def test_half_day_leave_without_attendance_leaves_half_day_lop(self):
        self.mark_present(self.employee, self.sept, self.working[1:])
        self.leave(self.working[0])
        result = self.calculate(self.employee, self.sept)
        self.assertEqual(result['days_on_leave'], Decimal('0.5'))
        self.assertEqual(result['days_lop'], Decimal('0.5'))


class MidMonthRevisionTests(Tier3Fixture):
    def test_revision_applies_only_from_its_effective_date(self):
        self.mark_present(self.employee, self.sept)
        create_revision(self.employee, parse_salary_form(self.form('25000')), self.payroll_user)
        result = self.calculate(self.employee, self.sept)
        before = Decimal(len([d for d in self.working if d < date(2026, 9, 16)]))
        after = self.wd - before
        expected = (Decimal('15000') * before / self.wd + Decimal('25000') * after / self.wd).quantize(CENT)
        self.assertEqual(result['basic'], expected)
        self.assertEqual(len(result['calculation_details']['salary_segments']), 2)

    def test_back_dated_revision_pays_arrears_only_for_days_after_it(self):
        self.mark_present(self.employee, self.sept)
        self.save_payslip(self.calculate(self.employee, self.sept), self.sept)  # paid on the old salary
        create_revision(self.employee, parse_salary_form(self.form('25000')), self.payroll_user)
        october = self.period(month=10)
        refresh_revision_arrears(self.employee, october)
        arrear = PayrollAdjustment.objects.get(employee=self.employee, payroll_period=october, adjustment_type='arrear')
        after = Decimal(len([d for d in self.working if d >= date(2026, 9, 16)]))
        expected = (Decimal('10000') * after / self.wd).quantize(CENT)
        self.assertAlmostEqual(arrear.amount, expected, delta=Decimal('0.05'))


class NegativeNetTests(Tier3Fixture):
    def test_loan_is_deferred_instead_of_negative_net(self):
        self.mark_present(self.employee, self.sept, self.working[:2])  # tiny gross
        loan = LoanRecord.objects.create(employee=self.employee, loan_type='personal', loan_amount=50000,
                                         outstanding_amount=50000, monthly_installment=20000,
                                         start_deduction_month=date(2026, 1, 1), reason='x', status='active')
        result = self.calculate(self.employee, self.sept)
        self.assertGreaterEqual(result['net_salary'], Decimal('0'))
        self.assertLess(result['loan_deduction'], Decimal('20000'))
        self.assertIn('loan', result['calculation_details']['deferred_recoveries'])
        recorded = sum(Decimal(e['amount']) for e in result['calculation_details']['loans'] if e['loan_id'] == str(loan.id))
        self.assertEqual(recorded, result['loan_deduction'])


class PayslipLinesTests(Tier3Fixture):
    def test_pdf_and_api_lines_add_up_to_totals(self):
        self.mark_present(self.employee, self.sept)
        PayrollAdjustment.objects.create(employee=self.employee, payroll_period=self.sept, adjustment_type='bonus',
                                         amount=Decimal('2500'), description='Festival bonus')
        LoanRecord.objects.create(employee=self.employee, loan_type='personal', loan_amount=10000,
                                  outstanding_amount=10000, monthly_installment=1000,
                                  start_deduction_month=date(2026, 1, 1), reason='x', status='active')
        payslip = self.save_payslip(self.calculate(self.employee, self.sept), self.sept)
        earnings, deductions = payslip_lines(payslip)
        self.assertEqual(sum(a for _, a in earnings), payslip.gross_earnings)
        self.assertEqual(sum(a for _, a in deductions), payslip.total_deductions)
        self.assertIn('Bonus', [label for label, _ in earnings])
        self.assertIn('Loan recovery', [label for label, _ in deductions])

        data = serialize_payslip(payslip, detail=True)
        self.assertIsInstance(data['net_salary'], str)
        self.assertEqual(Decimal(data['net_salary']), payslip.net_salary)
        self.assertEqual(Decimal(data['bonus']), Decimal('2500.00'))


class FinalSettlementTests(Tier3Fixture):
    def test_final_month_uses_attendance_and_statutory_and_loans_are_not_recovered_twice(self):
        leaver = self.make_employee('E120', joining=date(2024, 1, 1))
        last_day = date(2026, 9, 15)
        worked = [d for d in self.working if d <= last_day]
        self.mark_present(leaver, self.sept, worked[:-2])  # two days absent before leaving
        loan = LoanRecord.objects.create(employee=leaver, loan_type='personal', loan_amount=10000,
                                         outstanding_amount=10000, monthly_installment=2000,
                                         start_deduction_month=date(2026, 1, 1), reason='x', status='active')
        august = self.period(month=8)
        PayslipRecord.objects.create(payroll_period=august, employee=leaver, status='generated',
                                     loan_deduction=Decimal('2000'),
                                     calculation_details={'loans': [{'loan_id': str(loan.id), 'type': 'personal',
                                                                     'amount': '2000'}]})
        exit_case = EmployeeExit.objects.create(employee=leaver, resignation_date=date(2026, 7, 1),
                                                approved_last_working_day=last_day, reason='x')
        values, details = compute_final_settlement(exit_case)

        full_month = Decimal('30000')
        self.assertLess(values['payable_salary'], full_month * Decimal(len(worked)) / self.wd)  # LOP applied
        self.assertEqual(Decimal(details['final_month']['lop_days']), Decimal('2'))
        self.assertGreater(values['statutory_deductions'], 0)  # PF/PT on the final salary
        self.assertEqual(values['loan_recovery'], Decimal('8000.00'))  # 2000 already in August payroll
        self.assertEqual(values['net_payable'], (
            values['payable_salary'] + values['leave_encashment'] + values['gratuity'] - values['statutory_deductions']
            - values['notice_recovery'] - values['loan_recovery']).quantize(CENT))

    def test_pending_final_month_attendance_blocks_settlement(self):
        leaver = self.make_employee('E121', joining=date(2024, 1, 1))
        Attendance.objects.create(employee=leaver, date=self.working[0], status='present', approval_status='pending')
        exit_case = EmployeeExit.objects.create(employee=leaver, resignation_date=date(2026, 7, 1),
                                                approved_last_working_day=date(2026, 9, 15), reason='x')
        with self.assertRaisesMessage(ValueError, 'pending approval'):
            compute_final_settlement(exit_case)


class ReleaseGuardTests(Tier3Fixture):
    def setUp(self):
        super().setUp()
        self.mark_present(self.employee, self.sept)
        self.payslip = self.save_payslip(self.calculate(self.employee, self.sept), self.sept, status='generated')
        self.client = APIClient()
        self.client.force_authenticate(self.payroll_user)
        self.url = f'/api/v1/payroll/periods/{self.sept.id}/release/'

    def test_processed_period_cannot_be_released_without_approval(self):
        PayrollPeriod.objects.filter(id=self.sept.id).update(status='processed')
        response = self.client.post(self.url, {}, format='json')
        self.assertEqual(response.status_code, 409)
        self.payslip.refresh_from_db()
        self.assertEqual(self.payslip.status, 'generated')

    def test_approved_period_is_released(self):
        PayrollPeriod.objects.filter(id=self.sept.id).update(status='approved')
        PayslipRecord.objects.filter(id=self.payslip.id).update(status='approved')
        response = self.client.post(self.url, {}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.payslip.refresh_from_db()
        self.assertEqual(self.payslip.status, 'released')

    def test_hr_period_form_cannot_change_status_or_totals(self):
        from apps.authentication.models import User
        admin = User.objects.create_user(email='hradmin@example.com', password='Str0ng!Passw0rd', role='super_admin')
        self.client.force_login(admin)
        PayrollPeriod.objects.filter(id=self.sept.id).update(status='processed', total_net=Decimal('100'))
        self.client.post(f'/manage/payroll/periods/{self.sept.id}/edit/',
                         {'name': 'Renamed', 'status': 'locked', 'total_net': '999999'})
        self.sept.refresh_from_db()
        self.assertEqual(self.sept.status, 'processed')
        self.assertEqual(self.sept.total_net, Decimal('100'))
        self.assertEqual(self.sept.name, 'Renamed')


class SalaryRevisionTests(Tier3Fixture):
    def current(self):
        return EmployeeSalary.objects.get(employee=self.employee)

    def test_unused_salary_is_corrected_in_place_and_zero_is_allowed(self):
        record = self.current()
        data = self.form('15000', hra='0', effective_from=record.effective_from.isoformat())
        updated, mode = update_salary(record, parse_salary_form(data, instance=record), self.payroll_user)
        self.assertEqual(mode, 'updated')
        self.assertEqual(updated.hra, Decimal('0'))
        self.assertEqual(EmployeeSalary.objects.filter(employee=self.employee).count(), 1)

    def test_salary_used_in_approved_payroll_becomes_a_new_revision(self):
        self.mark_present(self.employee, self.sept)
        self.save_payslip(self.calculate(self.employee, self.sept), self.sept)
        record = self.current()
        same_date = self.form('20000', effective_from=record.effective_from.isoformat())
        with self.assertRaises(SalaryRevisionError):
            update_salary(record, parse_salary_form(same_date, instance=record), self.payroll_user)

        new, mode = update_salary(record, parse_salary_form(self.form('20000', effective_from='2026-10-01'),
                                                            instance=record), self.payroll_user)
        self.assertEqual(mode, 'revised')
        record.refresh_from_db()
        self.assertEqual(record.basic, Decimal('15000'))  # history untouched
        self.assertEqual(record.effective_to, date(2026, 9, 30))
        self.assertEqual(new.basic, Decimal('20000'))

    def test_overlapping_record_is_refused(self):
        create_revision(self.employee, parse_salary_form(self.form('20000', effective_from='2026-10-01')),
                        self.payroll_user)
        with self.assertRaises(SalaryRevisionError):
            create_revision(self.employee, parse_salary_form(self.form('22000', effective_from='2026-10-01')),
                            self.payroll_user)
