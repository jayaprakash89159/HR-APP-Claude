import csv
import io
from decimal import Decimal


def build_bank_export_rows(payslips, payment_mode='bank_transfer'):
    """Return normalized rows for bank payment export."""
    rows = []
    for payslip in payslips:
        employee = getattr(payslip, 'employee', None)
        bank = None
        if employee is not None:
            bank_accounts = getattr(employee, 'bank_accounts', None)
            if bank_accounts is not None:
                # Only an HR-verified primary account may receive salary.
                bank = bank_accounts.filter(is_primary=True, is_verified=True).first()
            if bank is None:
                bank_name = ''
                account_number = ''
                ifsc_code = ''
            else:
                bank_name = getattr(bank, 'bank_name', '') or ''
                account_number = getattr(bank, 'account_number', '') or ''
                ifsc_code = getattr(bank, 'ifsc_code', '') or ''
        else:
            bank_name = ''
            account_number = ''
            ifsc_code = ''

        rows.append({
            'employee_code': getattr(employee, 'employee_code', ''),
            'employee_name': employee.get_full_name() if employee and hasattr(employee, 'get_full_name') else '',
            'bank_name': bank_name,
            'account_number': account_number,
            'ifsc_code': ifsc_code,
            'net_salary': str(getattr(payslip, 'net_salary', Decimal('0'))),
            'payment_mode': payment_mode,
            'payslip_number': getattr(payslip, 'payslip_number', ''),
        })
    return rows


def generate_bank_export_csv(period, payslips, payment_mode='bank_transfer'):
    """Return CSV text for bank payment file export."""
    rows = build_bank_export_rows(payslips, payment_mode=payment_mode)
    buffer = io.StringIO()
    fieldnames = [
        'payslip_number',
        'employee_code',
        'employee_name',
        'bank_name',
        'account_number',
        'ifsc_code',
        'net_salary',
        'payment_mode',
    ]
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue()
