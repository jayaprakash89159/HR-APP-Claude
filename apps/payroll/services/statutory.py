"""Statutory deductions: PF (EPF/EPS/EDLI), ESI, Professional Tax and LWF.

All rates come from the database (StatutorySetting, ProfessionalTaxSlab,
LabourWelfareFundRule) so finance can keep them current. With no settings
row in force, nothing is deducted and the payslip records why.
"""
from datetime import date
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP

from .policy import age_on, employee_state, labour_welfare_fund, professional_tax, statutory_setting
from django.utils import timezone

CENT = Decimal('0.01')
RUPEE = Decimal('1')
ZERO = Decimal('0')


def calculate_statutory(employee, basic, gross, *, on_date=None, month=None, remuneration=None,
                        esi_eligibility_gross=None, setting=None):
    """Return statutory amounts for one employee-month.

    basic: earned basic (PF wages before the Code on Wages 50% rule)
    gross: earned gross used for ESI contribution and PT slab
    remuneration: earned total remuneration for the 50% wage rule (defaults to gross)
    esi_eligibility_gross: fixed monthly gross at the start of the ESI contribution period
    """
    on_date = on_date or timezone.localdate()
    month = month or on_date.month
    setting = setting if setting is not None else statutory_setting(on_date)
    result = {
        'pf_employee': ZERO, 'pf_employer': ZERO,
        'esi_employee': ZERO, 'esi_employer': ZERO,
        'professional_tax': ZERO, 'lwf_employee': ZERO, 'lwf_employer': ZERO,
        'details': {},
    }
    if setting is None:
        result['details']['warning'] = 'No statutory settings configured; no statutory deductions applied.'
        return result
    profile = getattr(employee, 'statutory', None)
    if profile is None:
        result['details']['warning'] = 'Employee statutory profile is missing.'
        return result

    basic, gross = Decimal(basic), Decimal(gross)
    remuneration = Decimal(remuneration) if remuneration is not None else gross

    if setting.pf_enabled and profile.is_pf_applicable:
        pf = _provident_fund(setting, employee, basic, remuneration, on_date)
        result['pf_employee'], result['pf_employer'] = pf['employee'], pf['employer_total']
        result['details']['pf'] = {key: str(value) for key, value in pf.items()}

    if setting.esi_enabled and profile.is_esi_applicable:
        eligibility = Decimal(esi_eligibility_gross) if esi_eligibility_gross is not None else gross
        covered = eligibility <= Decimal(setting.esi_wage_limit)
        if covered and gross > 0:
            result['esi_employee'] = _ceil(gross * Decimal(setting.esi_employee_rate) / 100)
            result['esi_employer'] = _ceil(gross * Decimal(setting.esi_employer_rate) / 100)
        result['details']['esi'] = {'covered': covered, 'eligibility_wage': str(eligibility),
                                    'esi_wages': str(gross if covered else ZERO)}

    _apply_contribution_limits(setting, result)

    state = employee_state(employee)
    if setting.pt_enabled and profile.is_pt_applicable:
        amount, slab = professional_tax(state, getattr(employee, 'gender', 'A'), gross, month, on_date)
        result['professional_tax'] = _money(amount)
        result['details']['professional_tax'] = {'state': state, 'slab': slab}

    if setting.lwf_enabled:
        employee_share, employer_share = labour_welfare_fund(state, month, on_date)
        result['lwf_employee'], result['lwf_employer'] = _money(employee_share), _money(employer_share)
    return result


def _apply_contribution_limits(setting, result):
    """Monthly caps from Statutory Settings: employee PF up to a maximum, and
    employer PF + employer ESI together up to a maximum (ESI kept, PF reduced first;
    within employer PF the EPF part is reduced before EPS)."""
    cap = getattr(setting, 'pf_employee_max_amount', None)
    if cap is not None and result['pf_employee'] > Decimal(cap):
        result['details'].setdefault('limits', {})['pf_employee_before_limit'] = str(result['pf_employee'])
        result['pf_employee'] = _money(cap)
        if 'pf' in result['details']:
            result['details']['pf']['employee'] = str(result['pf_employee'])

    cap = getattr(setting, 'employer_pf_esi_max_amount', None)
    if cap is not None and result['pf_employer'] + result['esi_employer'] > Decimal(cap):
        limits = result['details'].setdefault('limits', {})
        limits['employer_pf_before_limit'] = str(result['pf_employer'])
        limits['esi_employer_before_limit'] = str(result['esi_employer'])
        cap = Decimal(cap)
        esi = min(result['esi_employer'], cap)
        pf_total = max(_money(cap - esi), ZERO)
        result['esi_employer'], result['pf_employer'] = _money(esi), pf_total
        pf = result['details'].get('pf')
        if pf:
            eps = min(Decimal(pf['eps']), pf_total)
            pf.update({'employer_total': str(pf_total), 'eps': str(eps), 'epf_employer': str(pf_total - eps)})


def statutory_wages(setting, basic, remuneration):
    """Code on Wages: excluded allowances above 50% of remuneration are added back to wages."""
    if setting is not None and setting.apply_labour_code_wage_rule and remuneration > 0:
        return max(basic, remuneration / 2)
    return basic


def _provident_fund(setting, employee, basic, remuneration, on_date):
    wage = statutory_wages(setting, basic, remuneration)
    pf_wage = min(wage, Decimal(setting.pf_wage_ceiling)) if setting.pf_restrict_to_ceiling else wage
    eps_wage = min(wage, Decimal(setting.eps_wage_ceiling))
    if age_on(getattr(employee, 'date_of_birth', None), on_date) >= setting.eps_age_limit:
        eps_wage = ZERO
    employee_share = _rupee(pf_wage * Decimal(setting.pf_employee_rate) / 100)
    employer_total = _rupee(pf_wage * Decimal(setting.pf_employer_rate) / 100)
    eps = min(_rupee(eps_wage * Decimal(setting.eps_rate) / 100), employer_total)
    edli_wage = min(wage, Decimal(setting.eps_wage_ceiling))
    return {
        'wages': _money(wage), 'epf_wages': _money(pf_wage), 'eps_wages': _money(eps_wage),
        'edli_wages': _money(edli_wage), 'employee': employee_share, 'employer_total': employer_total,
        'eps': eps, 'epf_employer': employer_total - eps,
        'edli': _rupee(edli_wage * Decimal(setting.edli_rate) / 100),
        'admin_charges': _rupee(pf_wage * Decimal(setting.pf_admin_rate) / 100),
    }


def _money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _rupee(value):
    return Decimal(value).quantize(RUPEE, rounding=ROUND_HALF_UP).quantize(CENT)


def _ceil(value):
    """ESI contributions are rounded up to the next rupee."""
    return Decimal(value).quantize(RUPEE, rounding=ROUND_CEILING).quantize(CENT)
