# WorkSphere HRMS — Gap Analysis vs. Market HR Software

**Assessment date:** 2026-10-03
**Scope:** Full codebase — Django apps, REST API, templates, payroll engine, infrastructure, Flutter mobile app
**Benchmarked against:** Keka, Darwinbox, greytHR, Zoho People, Rippling

> Items marked ✅ **verified** were checked directly against the code at the referenced line.

---

## Summary

WorkSphere has broad data models, good enough for an early product. Much of the logic behind them is missing or broken, though. Before adding features, fix the critical problems below: wrong salaries, employees approving their own requests, and payslips and ID documents that anyone can download.

| Area | State |
|---|---|
| Employee master, attendance, leave, workflow models | Broad and well thought out |
| Payroll | Basic calculation, PDF and bank CSV work; Indian statutory compliance about 10% |
| Performance, Recruitment, Assets, Documents, Taxation | **Empty apps** (one-line `models.py`, not in `INSTALLED_APPS`) |
| Security | Several critical holes (secrets in git, public media, missing permission checks) |
| Tests / CI | 10 tests total, no CI pipeline |

---

## Part 1 — Critical fixes (do these first)

### 1.1 Payroll calculating wrong salaries

| # | Issue | Location |
|---|---|---|
| P1 | ✅ **Loss-of-pay is deducted twice.** Pay is already reduced by `payable_days / working_days`, then `lop_amount` (based on full CTC) is subtracted again. Every employee with LOP days is underpaid. | [apps/payroll/services/calculator.py:112-128](apps/payroll/services/calculator.py#L112-L128) |
| P2 | Half days add 0.5 to payable days but only 0.25 to LOP. | [calculator.py:96,110](apps/payroll/services/calculator.py#L110) |
| P3 | No proration for joiners or leavers. Only `status='active'` employees are processed, so mid-month joiners lose pay for days before they joined and mid-month leavers are left out. | [calculator.py:33](apps/payroll/services/calculator.py#L33) |
| P4 | Saturday and Sunday are hard-coded as weekly offs, ignoring each employee's shift. | [calculator.py:213](apps/payroll/services/calculator.py#L213) |
| P5 | ESI is applied as a wage cap; it should be an eligibility limit (gross ≤ ₹21,000). PT, TDS and LWF are flat amounts. LWF employee share is wrongly tied to `is_pt_applicable`. | [apps/payroll/services/statutory.py](apps/payroll/services/statutory.py) |
| P6 | A failed run commits `status='processing'`, so the period is stuck and can't be retried. | [apps/payroll/period_views.py:109-116](apps/payroll/period_views.py#L109-L116) |
| P7 | A second release endpoint lets payslips go out without approval, with no transaction or lock. | [apps/payroll/api_views.py:148](apps/payroll/api_views.py#L148) |
| P8 | Statutory settings are saved with `setattr(settings, ...)`. The change is per-process, lost on restart and not audited. | [apps/payroll/api_views.py:204-211](apps/payroll/api_views.py#L204-L211) |
| P9 | Formula errors (division by zero, syntax) are not caught and crash the payroll run. | [apps/payroll/services/formula.py](apps/payroll/services/formula.py) |
| P10 | `LoanRecord`, arrears, bonus and OT amount are never computed (always zero). | [apps/payroll/models.py:269](apps/payroll/models.py#L269) |
| P11 | Payslip PDF leaves out other earnings, other deductions and LWF, so line items don't add up to the totals. The PDF is regenerated on every download. | [apps/payroll/pdf_service.py](apps/payroll/pdf_service.py) |
| P12 | The API returns money as `float`. | [apps/payroll/api_views.py:20-43](apps/payroll/api_views.py#L20-L43) |
| P13 | The salary edit form overwrites rows in place, and `or obj.x` means a field can't be set to 0. There is no overlap check on effective dates. | [apps/hr_admin/views.py:487-512](apps/hr_admin/views.py#L487-L512) |

### 1.2 Security holes

| # | Severity | Issue | Location |
|---|---|---|---|
| S1 | 🔴 Critical | ✅ **Secrets committed to git.** `.env.ec2` and `.env.example` are tracked. The compose file hard-codes the DB password, SECRET_KEY and Flower credentials. **Change all of them** and remove the files from git. | `.env.ec2`, [docker-compose.yml](docker-compose.yml), [worksphere/settings.py:11-14](worksphere/settings.py#L11-L14) |
| S2 | 🔴 Critical | ✅ **Uploaded files are public.** nginx serves `/media/` with no login check: payslip PDFs, KYC documents, selfies and leave documents. Fix: serve through Django with a permission check plus nginx `X-Accel-Redirect`. | [nginx/nginx.conf:47,108](nginx/nginx.conf#L47) |
| S3 | 🔴 Critical | ✅ **Any user can approve any swipe request**, including their own, which rewrites their attendance. | [apps/workflow/views.py:270-289](apps/workflow/views.py#L270-L289) |
| S4 | 🔴 Critical | Employees can create their own offer (any CTC), "verified" KYC record, onboarding completion or final settlement. | [apps/employees/views.py:137-226](apps/employees/views.py#L137-L226) |
| S5 | 🟠 High | ✅ CORS lets any website call the API with a logged-in user's credentials (`CORS_ALLOW_ALL_ORIGINS=True` together with `CORS_ALLOW_CREDENTIALS=True`). | [worksphere/settings.py:175-176](worksphere/settings.py#L175-L176) |
| S6 | 🟠 High | Managers can approve their own leave. Any approver can pass `level=2/3` to skip stages. | [apps/leave_management/views.py:147-205](apps/leave_management/views.py#L147-L205) |
| S7 | 🟠 High | Employees can change their bank account with no approval, so salary can be diverted. | [apps/employees/views.py:118-131](apps/employees/views.py#L118-L131) |
| S8 | 🟠 High | No TLS. SSL redirect and secure cookies are off; HSTS and CSP are missing. | [worksphere/settings.py:209-211](worksphere/settings.py#L209-L211), [nginx/nginx.conf](nginx/nginx.conf) |
| S9 | 🟠 High | No API throttling. The API login never counts failed attempts. The web login messages reveal which emails exist. | [apps/authentication/api_views.py:18-60](apps/authentication/api_views.py#L18-L60) |
| S10 | 🟠 High | PAN, Aadhaar, UAN, passport and bank numbers are stored in plain text and shown unmasked. | [apps/employees/models.py:217-237](apps/employees/models.py#L217) |
| S11 | 🟠 High | Uploads are not validated. `ALLOWED_FILE_TYPES` and `MAX_FILE_UPLOAD_SIZE` are defined but never enforced. | [worksphere/settings.py:224-225](worksphere/settings.py#L224-L225) |
| S12 | 🟠 High | Postgres (5432), Redis (6379) and Flower (5555) are published on host ports. | [docker-compose.yml](docker-compose.yml) |
| S13 | 🟡 Medium | `create_demo_data` runs on every boot and recreates demo accounts with known passwords (`Admin@123`). New users get hard-coded `Welcome@123`. | [docker-compose.yml:130](docker-compose.yml#L130), [apps/hr_admin/views.py:650](apps/hr_admin/views.py#L650) |
| S14 | 🟡 Medium | The audit log stores bank details, `new_password` and `confirm_password` in clear text, and it trusts X-Forwarded-For. | [apps/audit/middleware.py:38,57](apps/audit/middleware.py#L38) |
| S15 | 🟡 Medium | Open redirect via `?next=` on login. | [apps/authentication/views.py:65-66](apps/authentication/views.py#L65-L66) |
| S16 | 🟡 Medium | Change-password skips Django's password validators (only checks length ≥ 8). | [apps/authentication/views.py:118](apps/authentication/views.py#L118) |
| S17 | 🟡 Medium | Any authenticated user can escalate any workflow. The `auditor` role sees full PII and bank data and can approve attendance. | [apps/workflow/views.py:131-136](apps/workflow/views.py#L131-L136) |
| S18 | 🟡 Medium | MFA fields exist but are unused. No SSO. JWT access tokens last 8 hours. | [apps/authentication/models.py:54-55](apps/authentication/models.py#L54-L55) |
| S19 | ⚪ Low | Swagger at `/api/docs/` and the schema are reachable without login. | [worksphere/urls.py:43-45](worksphere/urls.py#L43-L45) |

### 1.3 Features that crash or silently do nothing

| # | Issue | Location |
|---|---|---|
| B1 | ✅ The employee list, detail and "me" APIs return 500 because the code reads fields the model doesn't have (`date_of_joining`, `phone`, `bank_account_number`, `emergency_contact_name`, …). Profile PATCH sets the same non-existent fields, so nothing is saved. | [apps/employees/views.py:30-42,124-130](apps/employees/views.py#L30-L42) |
| B2 | ✅ Attendance approval never saves the new status because `status` is missing from `update_fields`. Same bug in HR admin. | [apps/attendance/views.py:657](apps/attendance/views.py#L657), [apps/hr_admin/views.py:1413](apps/hr_admin/views.py#L1413) |
| B3 | ✅ F&F settlement crashes with NameError because `Decimal` is never imported. | [apps/hr_admin/views.py:124](apps/hr_admin/views.py#L124) |
| B4 | Employee bulk upload fails on every row because it filters `Designation.code`, a field that doesn't exist. | [apps/hr_admin/views.py:837](apps/hr_admin/views.py#L837) |
| B5 | `employee_detail` uses `emp.bank_details`; the real related name is `bank_accounts`. A bare `except` hides the error. | [apps/hr_admin/views.py:717](apps/hr_admin/views.py#L717) |
| B6 | Leave approval never reduces `LeaveBalance.availed`. Leave apply has no balance, overlap, holiday, half-day, min/max or notice check. | [apps/leave_management/views.py:127-205](apps/leave_management/views.py#L127) |
| B7 | `monthly_leave_accrual` is not in the Celery beat schedule, and it double-counts `entitled_days`. | [worksphere/celery.py:14-31](worksphere/celery.py#L14-L31) |
| B8 | `auto_punch_out` filters on `status='present'`, which clock-in never sets, so it never matches anything. It also uses UTC hours. | [apps/attendance/tasks.py:14-23](apps/attendance/tasks.py#L14-L23) |
| B9 | Workflow rules assigned by role, department or designation create zero steps, so the workflow stays pending forever. | [apps/workflow/views.py:17-18](apps/workflow/views.py#L17-L18) |
| B10 | Approving a workflow never updates the target Movement, Exit or Settlement. | [apps/workflow/views.py](apps/workflow/views.py) |
| B11 | The OD and short-time-off pages call `/api/v1/attendance/od-applications/` and `/short-time-off/`, which don't exist (404). | `templates/attendance/od.html:33`, `sto.html:35` |
| B12 | The HR payslips page imports models that don't exist (`Payslip`, `payroll_run`), so it always shows an empty list. | [apps/dashboard/hr_views.py:138](apps/dashboard/hr_views.py#L138) |
| B13 | Password reset emails link to a URL that doesn't exist. | [apps/notifications/tasks.py:71](apps/notifications/tasks.py#L71), [apps/authentication/urls.py](apps/authentication/urls.py) |
| B14 | The payroll report crashes on a non-numeric month or year. | [apps/reports/views.py:259-260](apps/reports/views.py#L259-L260) |
| B15 | Employee codes come from "last created + 1", which can collide when two are created at once. Leave application numbers are timestamp-based and can collide. | [apps/hr_admin/views.py:659-666](apps/hr_admin/views.py#L659), [apps/leave_management/models.py:183](apps/leave_management/models.py#L183) |

---

## Part 2 — Feature gaps against current HR software

Legend: 🔴 critical/missing · 🟠 partial · ⚪ later/differentiator

| Area | What the market offers | WorkSphere today | Gap |
|---|---|---|---|
| **Core HR** | Org chart, effective-dated history, custom fields, e-sign letters | Good models, but no org chart. Approved promotions and transfers never update the employee record. Statutory, bank and family records have no API or UI. | 🟠 |
| **Attendance** | Enforced geo-fence, face recognition, biometric sync, regularization, OT pay | GPS is recorded but not enforced. `SwipeLog` model only, with no device ingestion. No regularization API. OT is tracked but not paid. Clock-in ignores holidays and week-offs. | 🟠 |
| **Shifts / roster** | Rotating rosters, shift swaps, auto week-offs | Models only, empty API, 7-line stub page | 🔴 |
| **Leave** | Accrual, carry-forward/lapse, encashment, sandwich rule, comp-off, team calendar, holidays per location | Fields exist, but none of these rules are applied. Location-based holidays are ignored by the API. | 🔴 |
| **Payroll (India)** | PF ECR file, ESI return, state-wise PT, LWF, TDS with old/new regime, investment declarations and proofs, Form 16/24Q, arrears, loans, reimbursements, bonus act, bank-specific files (NEFT/H2H) | Basic calculation, PDF payslip, generic CSV bank file. Statutory compliance about 10%. `PAYROLL_STATUTORY_RULES = {}` by default, so all statutory deductions are zero. | 🔴 |
| **Exit & F&F** | Gratuity, leave encashment and notice recovery calculated automatically; clearance workflow | Every amount is typed in by hand | 🔴 |
| **Approval engine** | Multi-level, delegation, SLA escalation, mobile approvals | Generic engine with transactional decisions. Role/department rules create no steps, escalation is never automated, delegation is partial, and leave and attendance don't use the engine. | 🟠 |
| **Performance** | OKRs/goals, 360° feedback, review cycles, 1:1s, calibration | **Empty app** | 🔴 |
| **Recruitment / ATS** | Job posts, careers page, pipeline, interview scheduling, offer letters | **Empty app** | 🔴 |
| **Onboarding** | Pre-joining portal, document collection, e-sign, buddy assignment, tasks | Hard-coded 3-item checklist | 🔴 |
| **Assets** | Asset issue/return, recovery at exit | **Empty app** | 🔴 |
| **Documents** | Secure vault, expiry alerts, letter generation | **Empty app** (`EmployeeDocument` model only) | 🔴 |
| **Expenses / reimbursements** | Claims with receipt OCR, approval, paid through payroll | Not present | 🔴 |
| **Engagement** | Pulse surveys, announcements, kudos, helpdesk/tickets | Birthday/anniversary tasks only | 🔴 |
| **Learning (LMS)** | Courses, certifications, compliance training | Not present | ⚪ |
| **Notifications** | Email, push (FCM), WhatsApp, SMS, Slack/Teams | In-app model only, no list or mark-read API. Email only for password reset. No approval notifications. | 🔴 |
| **Reports & analytics** | Attrition, cost-to-company, headcount trends, custom report builder, statutory registers | 30-day analytics page; attendance/leave/employee exports. No payroll export, no statutory registers, no payroll cost analytics. N+1 queries. | 🟠 |
| **Security & compliance** | SSO (Google/Microsoft), MFA, field encryption, DPDP Act 2023 consent and data-retention | None of these | 🔴 |
| **AI features** | HR chatbot ("how many leaves do I have?"), resume screening, attrition prediction, policy Q&A | None | ⚪ Differentiator |
| **Mobile** | Full self-service and manager approvals, iOS and Android, push notifications | Flutter MVP with 6 screens (login, home, attendance, leave, payslip, profile). No iOS folder. HTTP base URL. Unused packages. | 🟠 |
| **Multi-company / SaaS** | Several legal entities and tenants on one install | Single organisation only | ⚪ If selling as SaaS |

---

## Part 3 — Engineering gaps

| Area | Finding |
|---|---|
| **Tests** | 10 tests total (8 payroll, 2 workflow) plus one trivial Flutter test. None cover LOP, proration, leave or permissions. |
| **CI/CD** | No pipeline (no `.github`, GitLab CI or Jenkinsfile). |
| **Architecture** | No service layer. Business rules live in views and are duplicated: leave approval logic exists in both the model and the view, and HR admin has its own versions of the API flows. |
| **Performance** | N+1 queries in the employee serializer, reports top-15 table and HR admin attendance list (employees × days loop). |
| **Frontend** | Tailwind Play CDN (not meant for production). CDN scripts have no SRI hashes. No `aria-*` attributes. Only 2 templates use `{% trans %}`. Stray `templates/{base,dashboard,...}` directory. |
| **Operations** | No database backups. No TLS. Logs go only to the console. No error tracking (e.g. Sentry) and no monitoring. |
| **Dependencies** | Pillow is commented out in `requirements.txt` even though `ImageField` needs it. |

---

## Part 4 — Recommended roadmap

### Phase 1 — Stop the damage (Weeks 1–2)
- [ ] Change every leaked secret; remove `.env.ec2` from git and from history; move secrets to environment variables or a secret store (S1)
- [ ] Put media behind a login check with nginx `X-Accel-Redirect` (S2)
- [ ] Add the missing approval checks: swipe requests, lifecycle actions, leave self-approval and level skipping (S3, S4, S6, S17)
- [ ] Require approval for bank detail changes (S7)
- [ ] Fix the LOP double deduction and the half-day inconsistency (P1, P2)
- [ ] Fix the crash bugs B1–B5, B12–B14
- [ ] Turn on TLS, HSTS and secure cookies; restrict CORS; close the DB, Redis and Flower ports (S5, S8, S12)
- [ ] Add DRF throttling and API login lockout (S9)
- [ ] Stop seeding demo data in production; remove hard-coded default passwords (S13)

### Phase 2 — Make payroll trustworthy (Weeks 3–6)
- [ ] Proration for joiners and leavers; shift-based week-offs (P3, P4)
- [ ] Database-backed statutory configuration: state-wise PT, correct ESI eligibility, LWF (P5, P8)
- [ ] TDS engine with old/new regime choice, investment declarations and proofs, Form 16 and 24Q
- [ ] PF ECR and ESI return files; bank-specific payment files
- [ ] Pay loans, arrears, bonus and OT through payroll (P10)
- [ ] Automatic F&F with gratuity, leave encashment and notice recovery
- [ ] Payroll reopen/reject flow; fix the stuck-period and release-bypass bugs (P6, P7)
- [ ] Encrypt and mask PAN, Aadhaar and bank numbers (S10)
- [ ] Payroll regression test suite and a CI pipeline

### Phase 3 — Policy engines (Weeks 6–10)
- [ ] Leave rules: balance check on apply, deduct on approval, accrual (scheduled), carry-forward/lapse, encashment, sandwich rule, comp-off, team calendar, holidays per location (B6, B7)
- [ ] Attendance: enforce the geo-fence, biometric device ingestion, regularization API, OD and short-time-off APIs (B11), fix auto punch-out (B8)
- [ ] Shift rostering and rotation
- [ ] Route leave and attendance through the one workflow engine; fix role/department step resolution; apply approved outcomes to their targets (B9, B10)
- [ ] Automatic SLA escalation (Celery task)
- [ ] Email and push (FCM) notifications for every approval event

### Phase 4 — Catch up on missing modules (Quarter 2)
- [ ] Onboarding portal (pre-joining, document collection, e-sign)
- [ ] Recruitment / ATS
- [ ] Performance (OKRs, review cycles, 360° feedback)
- [ ] Assets and Expenses/Reimbursements
- [ ] Helpdesk, announcements and pulse surveys
- [ ] SSO (Google/Microsoft) and MFA
- [ ] DPDP Act 2023 consent and data-retention controls

### Phase 5 — Stand out (Later)
- [ ] AI HR assistant in the web portal and on WhatsApp
- [ ] Attrition and workforce cost analytics; custom report builder
- [ ] Full mobile app including iOS, manager approvals and offline attendance
- [ ] Multi-company support (if selling as SaaS)

---

## Relationship to existing documents

[HRMS_GAP_CLOSURE_REGISTER.md](HRMS_GAP_CLOSURE_REGISTER.md) and [HRMS_DELIVERY_BACKLOG.md](HRMS_DELIVERY_BACKLOG.md) already track most of the **feature** gaps in Part 2. Most items in **Part 1** (security holes, payroll calculation errors and crash bugs) are not in them and should be added at the top of the backlog.
