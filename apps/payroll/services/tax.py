"""Income tax on salary: regime slabs, rebate, HRA exemption, declarations and monthly TDS.

Slabs, standard deduction, rebate and section caps live in IncomeTaxRegime rows
per financial year. Surcharge (income above 50 lakh) is not computed; the
details record says so when it would apply.
"""
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Sum

from .policy import financial_year_bounds, financial_year_for, months_remaining_after

ZERO = Decimal('0')
FINAL_PAYSLIP_STATUSES = ('generated', 'approved', 'released', 'paid')
SURCHARGE_THRESHOLD = Decimal('5000000')


def regime_config(fy, regime):
    from ..models import IncomeTaxRegime
    config = IncomeTaxRegime.objects.filter(financial_year=fy, regime=regime, is_active=True).first()
    if config is None:
        # Fall back to the most recent year configured for this regime.
        config = IncomeTaxRegime.objects.filter(regime=regime, is_active=True).order_by('-financial_year').first()
    return config


def declaration_for(employee, fy):
    from ..models import TaxDeclaration
    return TaxDeclaration.objects.filter(employee=employee, financial_year=fy).prefetch_related('items').first()


def slab_tax(slabs, income):
    tax, lower = ZERO, ZERO
    for upper, rate in slabs:
        upper = Decimal(str(upper)) if upper is not None else None
        if income <= lower:
            break
        band_top = income if upper is None else min(income, upper)
        tax += (band_top - lower) * Decimal(str(rate)) / 100
        if upper is None:
            break
        lower = upper
    return tax


def tax_on_income(config, taxable):
    """Tax with section 87A rebate (and marginal relief where configured) plus cess."""
    taxable = Decimal(taxable)
    tax = slab_tax(config.slabs, taxable)
    rebate = ZERO
    limit = Decimal(config.rebate_income_limit)
    if limit and taxable <= limit:
        rebate = min(tax, Decimal(config.rebate_max))
    elif limit and config.rebate_marginal_relief and taxable > limit:
        # Tax may not exceed the income earned above the rebate limit.
        rebate = max(tax - (taxable - limit), ZERO)
    after_rebate = tax - rebate
    cess = after_rebate * Decimal(config.cess_rate) / 100
    return {
        'tax': _rupee(tax), 'rebate': _rupee(rebate), 'tax_after_rebate': _rupee(after_rebate),
        'cess': _rupee(cess), 'total': _rupee(after_rebate + cess),
        'surcharge_not_computed': taxable > SURCHARGE_THRESHOLD,
    }


def taxable_income(config, declaration, *, gross, basic, hra, professional_tax, previous_income=ZERO):
    """Annual taxable salary after the exemptions and deductions the regime allows."""
    gross = Decimal(gross) + Decimal(previous_income)
    details = {'gross_salary': _rupee(gross), 'standard_deduction': min(Decimal(config.standard_deduction), gross)}
    deductions = details['standard_deduction']
    hra_exemption = ZERO
    chapter_vi = {}
    if config.regime == 'old':
        items = list(declaration.items.all()) if declaration else []
        rent = sum((item.effective_amount for item in items if item.section == 'HRA_RENT'), ZERO)
        if rent > 0 and hra > 0:
            share = Decimal('0.5') if declaration.is_metro else Decimal('0.4')
            hra_exemption = max(min(Decimal(hra), rent - basic / 10, basic * share), ZERO)
        limits = config.deduction_limits or {}
        for item in items:
            if item.section == 'HRA_RENT':
                continue
            chapter_vi[item.section] = chapter_vi.get(item.section, ZERO) + item.effective_amount
        for section, amount in chapter_vi.items():
            if section in limits:
                chapter_vi[section] = min(amount, Decimal(str(limits[section])))
        deductions += hra_exemption + Decimal(professional_tax) + sum(chapter_vi.values(), ZERO)
        details.update({'hra_exemption': _rupee(hra_exemption), 'professional_tax': _rupee(professional_tax),
                        'chapter_vi_a': {k: str(_rupee(v)) for k, v in chapter_vi.items()}})
    taxable = max(gross - deductions, ZERO)
    # Section 288A: taxable income is rounded to the nearest ten rupees.
    details['taxable_income'] = (taxable / 10).quantize(Decimal('1'), rounding=ROUND_HALF_UP) * 10
    return details


def _ytd(employee, period):
    from ..models import PayslipRecord
    fy_start, _ = financial_year_bounds(financial_year_for(period.from_date))
    payslips = PayslipRecord.objects.filter(
        employee=employee, payroll_period__from_date__gte=fy_start,
        payroll_period__from_date__lt=period.from_date, status__in=FINAL_PAYSLIP_STATUSES,
    )
    taxable = sum((Decimal(str(p.calculation_details.get('taxable_earnings', p.gross_earnings)))
                   for p in payslips), ZERO)
    sums = payslips.aggregate(basic=Sum('basic'), hra=Sum('hra'), pt=Sum('professional_tax'), tds=Sum('tds'))
    return {'taxable': taxable, 'basic': sums['basic'] or ZERO, 'hra': sums['hra'] or ZERO,
            'pt': sums['pt'] or ZERO, 'tds': sums['tds'] or ZERO, 'months': payslips.count()}


def monthly_tds(employee, period, *, current, future_monthly, setting, has_pan):
    """TDS for this month = (projected annual tax - tax already deducted) / months left including this one.

    current / future_monthly: dicts with taxable, basic, hra, pt for this month and a typical future month.
    """
    fy = financial_year_for(period.from_date)
    declaration = declaration_for(employee, fy)
    regime = declaration.regime if declaration else 'new'
    config = regime_config(fy, regime)
    if config is None:
        return ZERO, {'warning': f'No income tax regime configured for {fy}.'}

    remaining = months_remaining_after(period.month)
    _, fy_end = financial_year_bounds(fy)
    last_day = getattr(employee, 'last_working_day', None)
    if last_day and last_day <= period.to_date:
        remaining = 0
    elif last_day and last_day < fy_end:
        remaining = min(remaining, (last_day.year - period.to_date.year) * 12 + last_day.month - period.month)

    ytd = _ytd(employee, period)
    previous_income = declaration.previous_employer_income if declaration else ZERO
    previous_tds = declaration.previous_employer_tds if declaration else ZERO
    annual = {key: ytd[key] + current[key] + future_monthly[key] * remaining for key in ('taxable', 'basic', 'hra', 'pt')}
    income = taxable_income(config, declaration, gross=annual['taxable'], basic=annual['basic'],
                            hra=annual['hra'], professional_tax=annual['pt'], previous_income=previous_income)
    tax = tax_on_income(config, income['taxable_income'])
    balance = tax['total'] - ytd['tds'] - Decimal(previous_tds)
    monthly = _rupee(max(balance, ZERO) / (remaining + 1))
    if not has_pan and tax['total'] > 0 and setting is not None:
        # Section 206AA: without PAN, deduct at the higher of the average rate and 20%.
        monthly = max(monthly, _rupee(Decimal(current['taxable']) * Decimal(setting.tds_rate_without_pan) / 100))
    details = {
        'financial_year': fy, 'regime': regime, 'projected_annual_gross': str(_rupee(annual['taxable'])),
        'taxable_income': str(income['taxable_income']), 'annual_tax': str(tax['total']),
        'tds_deducted_ytd': str(ytd['tds']), 'months_remaining_after_this': remaining,
        'pan_available': has_pan, 'declaration_status': declaration.status if declaration else 'none',
    }
    if tax['surcharge_not_computed']:
        details['warning'] = 'Income above 50 lakh: surcharge is not computed; review TDS manually.'
    return monthly, details


def form16_summary(employee, fy):
    """Actual figures for Form 16 Part B / 24Q Annexure II from the year's payslips."""
    from ..models import PayslipRecord
    fy_start, fy_end = financial_year_bounds(fy)
    payslips = list(PayslipRecord.objects.filter(
        employee=employee, payroll_period__from_date__range=(fy_start, fy_end),
        status__in=('approved', 'released', 'paid'),
    ).select_related('payroll_period').order_by('payroll_period__from_date'))
    declaration = declaration_for(employee, fy)
    regime = declaration.regime if declaration else 'new'
    config = regime_config(fy, regime)
    gross = sum((Decimal(str(p.calculation_details.get('taxable_earnings', p.gross_earnings))) for p in payslips), ZERO)
    basic = sum((p.basic for p in payslips), ZERO)
    hra = sum((p.hra for p in payslips), ZERO)
    pt = sum((p.professional_tax for p in payslips), ZERO)
    tds = sum((p.tds for p in payslips), ZERO)
    summary = {
        'financial_year': fy, 'regime': regime, 'gross_salary': _rupee(gross), 'tds_deducted': _rupee(tds),
        'months': [{'month': p.payroll_period.name, 'paid_on': (p.payment_date or p.payroll_period.to_date),
                    'taxable': Decimal(str(p.calculation_details.get('taxable_earnings', p.gross_earnings))),
                    'tds': p.tds} for p in payslips],
    }
    if config is None:
        summary['warning'] = f'No income tax regime configured for {fy}.'
        return summary
    income = taxable_income(config, declaration, gross=gross, basic=basic, hra=hra, professional_tax=pt,
                            previous_income=declaration.previous_employer_income if declaration else ZERO)
    summary.update(income)
    summary['tax'] = tax_on_income(config, income['taxable_income'])
    return summary


def _rupee(value):
    return Decimal(value).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
