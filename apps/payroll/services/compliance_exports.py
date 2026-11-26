"""Statutory return files: PF ECR, ESI monthly contribution, Form 24Q and Form 16 Part B.

These produce the data in the layouts the portals and utilities expect; upload
or import them with the official tool (EPFO ECR upload, ESIC portal, NSDL RPU).
"""
import csv
import io
from decimal import Decimal, ROUND_HALF_UP

from .policy import financial_year_bounds
from .tax import form16_summary

ZERO = Decimal('0')
QUARTERS = {1: (4, 5, 6), 2: (7, 8, 9), 3: (10, 11, 12), 4: (1, 2, 3)}


def _int(value):
    return int(Decimal(value or 0).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def _pf(payslip):
    return ((payslip.calculation_details or {}).get('statutory') or {}).get('pf') or {}


def generate_pf_ecr(period):
    """EPFO ECR 2.0 text: one member per line, fields separated by #~#."""
    lines, skipped = [], []
    payslips = period.payslips.select_related('employee__statutory').order_by('employee__employee_code')
    for payslip in payslips:
        pf = _pf(payslip)
        profile = getattr(payslip.employee, 'statutory', None)
        if not pf or Decimal(payslip.pf_employee) == 0:
            continue
        uan = (profile.uan_number if profile else '') or ''
        if not uan:
            skipped.append(payslip.employee.employee_code)
            continue
        fields = [
            uan,
            payslip.employee.get_full_name().upper(),
            _int(payslip.gross_earnings),
            _int(pf.get('epf_wages')),
            _int(pf.get('eps_wages')),
            _int(pf.get('edli_wages')),
            _int(payslip.pf_employee),
            _int(pf.get('eps')),
            _int(pf.get('epf_employer')),
            _int(payslip.days_lop),
            0,
        ]
        lines.append('#~#'.join(str(field) for field in fields))
    return '\n'.join(lines) + ('\n' if lines else ''), skipped


def generate_esi_return(period):
    """ESIC monthly contribution sheet (XLSX)."""
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'ESI Contribution'
    sheet.append(['IP Number', 'IP Name', 'No of Days for which wages paid/payable during the month',
                  'Total Monthly Wages', 'Reason Code for Zero workings days', 'Last Working Day'])
    skipped = []
    payslips = period.payslips.select_related('employee__statutory').order_by('employee__employee_code')
    for payslip in payslips:
        esi = ((payslip.calculation_details or {}).get('statutory') or {}).get('esi') or {}
        if not esi.get('covered'):
            continue
        profile = getattr(payslip.employee, 'statutory', None)
        ip_number = (profile.esi_number if profile else '') or ''
        if not ip_number:
            skipped.append(payslip.employee.employee_code)
            continue
        days = _int(Decimal(payslip.days_present) + Decimal(payslip.days_on_leave))
        last_day = payslip.employee.last_working_day
        left = bool(last_day and period.from_date <= last_day <= period.to_date)
        reason = 3 if left else (1 if days == 0 else 0)
        sheet.append([ip_number, payslip.employee.get_full_name(), days, _int(esi.get('esi_wages')),
                      reason, last_day.strftime('%d/%m/%Y') if left else ''])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue(), skipped


def generate_24q(financial_year, quarter, annexure=1):
    """Form 24Q data as CSV. Annexure I: deductee rows for the quarter.
    Annexure II (Q4 only): annual salary and tax details per employee."""
    from ..models import PayslipRecord

    fy_start, _ = financial_year_bounds(financial_year)
    months = QUARTERS[quarter]
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    payslips = PayslipRecord.objects.filter(
        status__in=('approved', 'released', 'paid'),
        payroll_period__month__in=months,
        payroll_period__year__in=(fy_start.year, fy_start.year + 1),
    ).select_related('employee__statutory', 'payroll_period').order_by('payroll_period__year', 'payroll_period__month', 'employee__employee_code')
    payslips = [p for p in payslips if financial_year_bounds(financial_year)[0] <= p.payroll_period.from_date <= financial_year_bounds(financial_year)[1]]

    if annexure == 1:
        writer.writerow(['Employee Code', 'PAN', 'Employee Name', 'Section', 'Date of Payment/Credit',
                         'Amount Paid/Credited', 'TDS', 'Surcharge', 'Cess', 'Total Tax Deducted',
                         'Total Tax Deposited', 'Date of Deduction'])
        for payslip in payslips:
            profile = getattr(payslip.employee, 'statutory', None)
            paid_on = payslip.payment_date or payslip.payroll_period.to_date
            taxable = Decimal(str(payslip.calculation_details.get('taxable_earnings', payslip.gross_earnings)))
            tds = Decimal(payslip.tds)
            # TDS on salary includes 4% cess; split it out for the return.
            base_tax = (tds / Decimal('1.04')).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
            writer.writerow([payslip.employee.employee_code, (profile.pan_number if profile else '') or 'PANNOTAVBL',
                             payslip.employee.get_full_name(), '192', paid_on.strftime('%d/%m/%Y'), _int(taxable),
                             _int(base_tax), 0, _int(tds - base_tax), _int(tds), _int(tds), paid_on.strftime('%d/%m/%Y')])
    else:
        writer.writerow(['Employee Code', 'PAN', 'Employee Name', 'Regime', 'Gross Salary', 'Standard Deduction',
                         'HRA Exemption', 'Professional Tax', 'Chapter VI-A', 'Taxable Income', 'Tax',
                         'Rebate 87A', 'Cess', 'Total Tax', 'TDS Deducted', 'Shortfall/Excess'])
        employees = {p.employee_id: p.employee for p in payslips}
        for employee in sorted(employees.values(), key=lambda e: e.employee_code):
            summary = form16_summary(employee, financial_year)
            if 'tax' not in summary:
                continue
            profile = getattr(employee, 'statutory', None)
            chapter = sum((Decimal(v) for v in summary.get('chapter_vi_a', {}).values()), ZERO)
            tax = summary['tax']
            writer.writerow([employee.employee_code, (profile.pan_number if profile else '') or 'PANNOTAVBL',
                             employee.get_full_name(), summary['regime'], summary['gross_salary'],
                             summary['standard_deduction'], summary.get('hra_exemption', 0),
                             summary.get('professional_tax', 0), chapter, summary['taxable_income'], tax['tax'],
                             tax['rebate'], tax['cess'], tax['total'], summary['tds_deducted'],
                             tax['total'] - summary['tds_deducted']])
    return buffer.getvalue()


def generate_form16_pdf(employee, financial_year, company_name='WorkSphere HR'):
    """Form 16 Part B (salary and tax computation). Part A is downloaded from TRACES."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    summary = form16_summary(employee, financial_year)
    profile = getattr(employee, 'statutory', None)
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm)
    styles = getSampleStyleSheet()
    story = [
        Paragraph(f'Form 16 - Part B (Annexure) - FY {financial_year}', styles['Title']),
        Paragraph(f'Employer: {company_name}', styles['Normal']),
        Paragraph(f'Employee: {employee.get_full_name()} ({employee.employee_code}) - PAN: '
                  f'{(profile.pan_number if profile else "") or "Not available"}', styles['Normal']),
        Paragraph(f"Tax regime: {summary['regime'].title()}", styles['Normal']),
        Spacer(1, 6 * mm),
    ]
    if 'tax' not in summary:
        story.append(Paragraph(summary.get('warning', 'Tax configuration missing.'), styles['Normal']))
    else:
        tax = summary['tax']
        chapter = summary.get('chapter_vi_a', {})
        rows = [
            ['Particulars', 'Amount (Rs.)'],
            ['1. Gross salary', summary['gross_salary']],
            ['2. Less: HRA exemption u/s 10(13A)', summary.get('hra_exemption', 0)],
            ['3. Less: Standard deduction u/s 16(ia)', summary['standard_deduction']],
            ['4. Less: Professional tax u/s 16(iii)', summary.get('professional_tax', 0)],
        ]
        rows += [[f'5. Less: Deduction {section}', amount] for section, amount in chapter.items()]
        rows += [
            ['6. Total taxable income', summary['taxable_income']],
            ['7. Tax on total income', tax['tax']],
            ['8. Less: Rebate u/s 87A', tax['rebate']],
            ['9. Health and education cess', tax['cess']],
            ['10. Total tax payable', tax['total']],
            ['11. Tax deducted at source', summary['tds_deducted']],
            ['12. Tax payable / (refundable)', tax['total'] - summary['tds_deducted']],
        ]
        story.append(_table(rows, [120 * mm, 50 * mm], colors, TableStyle))
        story.append(Spacer(1, 6 * mm))
        month_rows = [['Month', 'Paid on', 'Taxable salary', 'TDS']] + [
            [m['month'], m['paid_on'].strftime('%d/%m/%Y'), _int(m['taxable']), _int(m['tds'])]
            for m in summary['months']]
        story.append(Paragraph('Month-wise tax deducted', styles['Heading3']))
        story.append(_table(month_rows, [55 * mm, 35 * mm, 45 * mm, 35 * mm], colors, TableStyle))
        if tax.get('surcharge_not_computed'):
            story.append(Paragraph('Note: surcharge applies to this income and is not included above.', styles['Normal']))
    story.append(Spacer(1, 8 * mm))
    story.append(Paragraph('Part A (TDS deposited, challan details) must be downloaded from TRACES. '
                           'Verify figures with your tax adviser before issuing.', styles['Italic']))
    doc.build(story)
    return buffer.getvalue()


def _table(rows, widths, colors, TableStyle):
    from reportlab.platypus import Table
    table = Table([[str(cell) for cell in row] for row in rows], colWidths=widths)
    table.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#d1d5db')),
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f3f4f6')),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('ALIGN', (1, 1), (-1, -1), 'RIGHT'),
        ('PADDING', (0, 0), (-1, -1), 5),
    ]))
    return table
