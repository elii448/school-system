# School Management System

## Problem

The registrar and accounting officer of a small church-run school (primary through tertiary) maintain enrollment and tuition twice: a dated legacy application used for tracking, and a formula-driven spreadsheet used for auditing. The duplication consumes staff time on enrollment days, keeps each student's balance in two places that must be reconciled by hand, and leaves the school with no backup — if the legacy system is lost, the community has no way to recreate its records.

## Evidence

- Direct observation (requester, unmeasured): during enrollment periods, registration and enrollment take materially longer than they should because the same data is entered and maintained in both the legacy application and the spreadsheet.
- Current process split, confirmed by requester: legacy application for tracking, dated formula-driven spreadsheet for auditing.
- No backup exists for the legacy application's data. Requester has no access to that data and is unsure whether it still exists.
- Assumption — needs validation via enrollment-period time observation and a reconciliation count: that double-entry is the dominant cause of the delay, rather than queueing, document verification, or understaffing.

## Users

- **Primary**: Registrar — works the enrollment desk during enrollment periods; triggered when a student registers or re-enrolls for a school year; needs one record that accounting can see without re-keying.
- **Primary**: Accounting officer — triggered when a payment is received or a balance is questioned; needs a tuition ledger that already matches enrollment.
- **Secondary**: Administrator / community leadership — sets tuition per level per school year, creates accounts and assigns roles; an occasional operator, not a daily one.
- **Not for**: students, parents, and teachers as system users in the MVP (no student, parent, or teacher logins); multi-school or multi-campus operators; mobile-only workflows.

## Hypothesis

We believe **a single system in which the registrar enrolls a student once and the accounting officer immediately sees and updates that student's tuition balance** will **eliminate the double-entry between the dated application and the formula-driven spreadsheet** for **the registrar and accounting officer**. We'll know we're right when **a complete enrollment-day registration happens in one system with no re-keying into a second, and period-close balances reconcile without manual cross-checking**.

## Success Metrics

| Metric | Target | How measured |
|---|---|---|
| Registration time per student on enrollment day | TBD — needs baseline from the next enrollment period | Stopwatch observation of registrar, before and after |
| Manual balance corrections at period close | 0 | Count of adjustment entries in the system plus accounting officer's own log |
| Enrolled students whose tuition balance is computed from the system alone | 100% | System report compared against the existing spreadsheet for the same cohort |
| Verified restore of records from backup | One successful restore test per school year | Documented restore drill |

## Scope

**MVP** — the minimum to test the hypothesis:

- School year creation, with tuition defined per level for that year.
- Student records; levels, subjects, sections, and teacher records.
- Enrollment: a student's level and section placement for a given school year.
- Grades: a student's grade per subject.
- Tuition ledger: charges, payments, and a computable balance per student.
- Progression and transfers recorded as manual status decisions (promoted, retained, graduated, transferred out, transferred in), with a transcript of records derived from enrollment, grades, and status.
- Accounts and roles for administrator, registrar, and accounting.
- Backup and restore of the school's records.

**One shape now, extensibility later**: the MVP models a school year as a single annual period with levels, even though the school spans primary to tertiary. Terms, semesters, and other calendar shapes are not modeled now, but must be addable later without redefining what a school year, a level, or a tuition rate means.

**Out of scope**

- Attendance — deferred; not required to test the enrollment/tuition hypothesis. Whether day-one operation needs it is an open question.
- Teacher schedules and lesson plans — deferred; they belong with teacher-facing workflows.
- Student, parent, and teacher logins/portals — deferred; the MVP is operated by registrar, accounting, and administrator.
- Report cards — deferred; grades are captured, card generation and formatting come later.
- Online payments / payment gateway — deferred; the MVP records payments, it does not process them.
- SMS/email notifications — out of scope per requester.
- Multi-school / multi-campus — out of scope per requester.
- Mobile app — out of scope per requester.
- Legacy data migration — deferred per requester; the legacy data is not accessible and its survival is uncertain. Consequence: the MVP starts from a clean record set and historical enrollment/tuition history remains in the legacy systems.
- Semester/term segmentation — one annual shape now; different calendar shapes later.

## Delivery Milestones

| # | Milestone | Outcome | Status | Plan |
|---|---|---|---|---|
| 1 | Accounts and roles | Administrator can create registrar and accounting users; each sees only their role's work | pending | — |
| 2 | School year and tuition | Administrator defines a school year and its tuition per level | pending | — |
| 3 | Single-record enrollment | Registrar enrolls a student into a level and section; accounting sees that student immediately, with no re-keying | pending | — |
| 4 | Tuition ledger | Accounting records charges and payments; a student's balance is computable from the system alone | pending | — |
| 5 | Grades, progression, transcript | Grades are recorded per subject; progression/transfer status is recorded; a student's transcript reflects their history | pending | — |
| 6 | Data durability | The school's records are backed up and a restore has been verified | pending | — |

## Open Questions

- [ ] Does the registrar encode grades, or must teachers have accounts to enter their own grades in the MVP? Working assumption: the registrar encodes; teacher accounts are deferred pending validation with the school.
- [ ] Is attendance required for day-one operation even though it is deferred? Needs validation with the registrar during enrollment observation.
- [ ] What does tuition pricing actually consist of — flat rate per level, per-subject or per-unit rates, discounts and scholarships, installment plans, miscellaneous fees? Unknown; the spreadsheet's formulas must be inspected before the ledger's scope is final.
- [ ] Can the primary-to-tertiary school genuinely run on one annual calendar for now, or does tertiary already need semesters? TBD — needs validation with the school's academic head.
- [ ] Is the legacy system's data recoverable at all — can anyone produce an export, a database file, or even printed records? Determines whether a one-time rescue is conceivable later.
- [ ] Who has authority to decide progression (promote/retain) and transfers — the registrar alone, or is an approval step required? TBD — needs validation with school leadership.
- [ ] What is the school's enrollment volume and currency/locale? Needed to set acceptance targets, not to change structure.
- [ ] What happens operationally when the system is unavailable on an enrollment day? No fallback is assumed today.

## Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Grades added to the MVP late delay validation of the core enrollment/tuition hypothesis | Medium | Medium | Milestones 1–4 test the hypothesis without grades; keep grade work sequenced last before durability |
| No access to legacy data leaves no historical continuity; school runs two systems indefinitely | High | Medium | Treat the legacy system as a permanent archive; confirm whether any export exists before milestone 3 |
| Tuition rules are more complex than assumed (discounts, installments, fees), under-scoping the ledger | High | High | Inspect the spreadsheet formulas with the accounting officer before finalizing milestone 4 |
| Low technical capacity in the community leaves the system unmaintainable after handover | High | High | TBD — needs validation via an agreed maintenance/support arrangement with the community |
| Process knowledge lives with one registrar and one accounting officer, undocumented | Medium | High | Validate this PRD in sessions with both; record their current workflow as part of requirements validation |
| Scope creep toward teacher/student features before the core hypothesis is tested | Medium | Medium | Out-of-scope list is explicit; new requests are reviewed at milestone boundaries, not absorbed mid-milestone |

---
*Status: DRAFT — requirements only. Implementation planning pending via /plan.*
