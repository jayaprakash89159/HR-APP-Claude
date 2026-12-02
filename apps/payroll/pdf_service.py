from io import BytesIO
from decimal import Decimal

from django.conf import settings
from django.core.files.base import ContentFile
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Spacer, Table, TableStyle, Paragraph


def payslip_lines(payslip):
    """Earning and deduction lines that add up exactly to gross and total deductions.

    Fixed components are always shown; optional lines (overtime, arrears, bonus,
    loan, advance, ...) only when non-zero so the payslip stays readable.
    """
    earnings = [
        ('Basic', payslip.basic, True),
        ('HRA', payslip.hra, True),
        ('Special allowance', payslip.special_allowance, True),
        ('Medical allowance', payslip.medical_allowance, False),
        ('Conveyance', payslip.conveyance_allowance, False),
        ('Overtime', payslip.overtime_amount, False),
        ('Arrears', payslip.arrears, False),
        ('Bonus', payslip.bonus, False),
        ('Other earnings & reimbursements', payslip.other_earnings, False),
    ]
    deductions = [
        ('Provident fund (PF)', payslip.pf_employee, True),
        ('ESI', payslip.esi_employee, False),
        ('Professional tax', payslip.professional_tax, True),
        ('Income tax (TDS)', payslip.tds, True),
        ('Labour welfare fund', payslip.lwf_employee, False),
        ('Loan recovery', payslip.loan_deduction, False),
        ('Salary advance recovery', payslip.advance_deduction, False),
        ('Other deductions', payslip.other_deductions, False),
    ]
    keep = lambda rows: [(label, Decimal(amount or 0)) for label, amount, always in rows if always or Decimal(amount or 0)]
    return keep(earnings), keep(deductions)


def generate_payslip_pdf(payslip):
    """Generate a stored PDF for a payslip without making the file public."""
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
    )
    styles = getSampleStyleSheet()
    period = payslip.payroll_period
    employee = payslip.employee
    company = getattr(settings, 'WORKSPHERE', {}).get('COMPANY_NAME') or 'WorkSphere HR'
    rows = [
        [company, 'PAYSLIP'],
        ['Employee', employee.get_full_name()],
        ['Employee code', employee.employee_code],
        ['Department', employee.department.name if employee.department_id else '-'],
        ['Designation', employee.designation.name if employee.designation_id else '-'],
        ['Period', f'{period.year}-{period.month:02d}'],
        ['Payslip number', payslip.payslip_number],
    ]
    story = [Paragraph(company, styles['Title']), Paragraph('Monthly Salary Payslip', styles['Heading2']), Spacer(1, 6 * mm)]
    info = Table(rows, colWidths=[48 * mm, 125 * mm])
    info.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#d1d5db')),
        ('BACKGROUND', (0, 0), (0, 0), colors.HexColor('#eff6ff')),
        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
        ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('PADDING', (0, 0), (-1, -1), 6),
    ]))
    story.append(info)
    story.append(Spacer(1, 8 * mm))

    earnings, deductions = payslip_lines(payslip)
    earnings = [['Earnings', 'Amount'], *[[label, _money(amount)] for label, amount in earnings],
                ['Gross earnings', _money(payslip.gross_earnings)]]
    deductions = [['Deductions', 'Amount'], *[[label, _money(amount)] for label, amount in deductions],
                  ['Total deductions', _money(payslip.total_deductions)]]
    for data in (earnings, deductions):
        table = Table(data, colWidths=[48 * mm, 45 * mm])
        table.setStyle(TableStyle([
            ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#d1d5db')),
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f3f4f6')),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
            ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
            ('PADDING', (0, 0), (-1, -1), 6),
        ]))
        story.extend([table, Spacer(1, 6 * mm)])

    attendance = [
        ['Attendance summary', 'Days'],
        ['Working days', str(payslip.total_working_days)],
        ['Present', str(payslip.days_present)],
        ['Approved leave', str(payslip.days_on_leave)],
        ['Absent', str(payslip.days_absent)],
        ['LOP', str(payslip.days_lop)],
        ['Overtime hours', str(payslip.overtime_hours)],
    ]
    table = Table(attendance, colWidths=[48 * mm, 45 * mm])
    table.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#d1d5db')),
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f3f4f6')),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('PADDING', (0, 0), (-1, -1), 6),
    ]))
    story.extend([table, Spacer(1, 8 * mm), Paragraph(f'Net salary: Rs. {_money(payslip.net_salary)}', styles['Heading2'])])
    document.build(story)
    content = buffer.getvalue()
    payslip.payslip_pdf.save(f'{payslip.payslip_number}.pdf', ContentFile(content), save=False)
    payslip.save(update_fields=['payslip_pdf', 'updated_at'])
    return content


def _money(value: Decimal) -> str:
    return f'{Decimal(value):,.2f}'
