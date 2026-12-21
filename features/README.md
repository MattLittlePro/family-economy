# Behavior Specifications (Gherkin)

This directory documents the behavior of **Hushållsekonomi** in Gherkin `.feature` files so the app's behavior can be tracked over time and wired into automated BDD tests (for example with `pytest-bdd` or `behave`).

## Status Tags

Every scenario is tagged with one of three status tags:

| Tag | Meaning |
| --- | --- |
| `@verified` | Implemented in `app/` and covered by existing automated tests in `tests/`. Each `@verified` scenario includes a comment referencing the covering test. |
| `@implemented` | Implemented in `app/`, but not yet covered by automated tests. |
| `@not_implemented` | Documented in `SPEC.md`, partially wired (e.g., backend route without UI control), or planned behavior not yet implemented. |

## Feature Overview

| Feature File | Spec Area | Verified | Implemented | Not Implemented |
| --- | --- | ---: | ---: | ---: |
| `app_setup_and_session.feature` | Setup, PWA, DB, Session | 4 | 3 | 2 |
| `categories.feature` | FR-1 Dynamic Categories & Envelopes | 2 | 5 | 0 |
| `transactions.feature` | FR-2 Quick Registration, Payment Method & CRUD | 4 | 5 | 0 |
| `monthly_reconciliation.feature` | FR-2 Fixed Posts & FR-3 Reconciliation & Envelopes | 4 | 5 | 0 |
| `loans.feature` | FR-5 Loans & Full CRUD | 2 | 5 | 0 |
| `insights.feature` | FR-6 Periodic Insights & Allocations | 1 | 5 | 0 |

## Automating Later

When you are ready to bind these feature files to automated tests:

- **With `pytest-bdd`:** install `pytest-bdd`, add step modules under `tests/bdd/`, and filter by tags via pytest markers (e.g. `pytest -m "not not_implemented"`).
- **With `behave`:** install `behave`, add `features/steps/`, and filter by tags (e.g. `behave --tags=~@not_implemented`).
