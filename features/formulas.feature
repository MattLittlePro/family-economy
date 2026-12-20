@fr-4 @formulas
Feature: Configurable formula engine (Excel-like calculated fields)
  As a household member
  I want to define custom calculated fields combining categories, groups, filters, constants, and other formulas
  So that I can track household KPIs automatically on the monthly view without spreadsheets

  # Covered by: tests/test_formula_engine.py::test_ac4_netto_efter_drift_and_month_view
  @verified @ac-4
  Scenario: Evaluate a formula combining filtered income and an expense group and display it on the monthly view
    Given May 2026 has transactions:
      | category | type    | group_name | amount   |
      | Lön      | income  | Inkomst    | 60000.00 |
      | El       | expense | Drift      | 2400.00  |
      | Bredband | expense | Drift      | 600.00   |
      | Mat      | expense | Hushåll    | 5000.00  |
    And a formula "Netto efter drift" with divisor 1.0 and show_on_month enabled has terms:
      | operator | source_type | target                  |
      | +        | filter      | filter_type=income      |
      | -        | group       | target_group_name=Drift |
    When the formula "Netto efter drift" is evaluated for May 2026
    Then the calculated value should be 57000.00 kr
    When I open the monthly view "/month/2026/5"
    Then "Netto efter drift" should be displayed with value "57 000 kr"

  # Covered by: tests/test_formula_engine.py::test_chained_formulas_constant_category_and_divisor
  @verified
  Scenario: Evaluate chained formulas using category, constant, formula reference, and divisor
    Given May 2026 has income "Lön" of 50000.00 kr and expense "Hyra" of 14000.00 kr
    And a formula "Kvar efter hyra och fast spar" with divisor 1.0 has terms:
      | operator | source_type | target         |
      | +        | category    | Lön            |
      | -        | category    | Hyra           |
      | -        | constant    | 6000.00        |
    And a formula "Per person" with divisor 2.0 adds formula "Kvar efter hyra och fast spar"
    When both formulas are evaluated for May 2026
    Then "Kvar efter hyra och fast spar" should equal 30000.00 kr
    And "Per person" should equal 15000.00 kr

  # Covered by: tests/test_formula_engine.py::test_ac4_cycle_detection_rejects_direct_and_indirect_cycles
  @verified @ac-4
  Scenario: Detect and reject direct and indirect circular references between formulas
    Given formulas "Formel X", "Formel Y", and "Formel Z" exist
    When I attempt to add a term making "Formel X" reference "Formel X"
    Then a circular reference error should be raised
    Given "Formel X" references "Formel Y" and "Formel Y" references "Formel Z"
    When I attempt to add a term making "Formel Y" reference "Formel X"
    Then a circular reference error should be raised
    When I attempt to add a term making "Formel Z" reference "Formel X"
    Then a circular reference error should be raised
    When I POST to "/formulas/{z_id}/terms" referencing "Formel X" with header "Accept: application/json"
    Then the response status code should be 400
    And the error detail should mention "Cirkelreferens"

  @implemented
  Scenario: Create a formula field via the UI with validation on name and divisor
    When I submit a new formula named "Halva driftkostnaden" with divisor "2" and show_on_month checked
    Then I should be redirected to "/formulas"
    And the formula "Halva driftkostnaden" should be stored with divisor 2.0
    When I submit a new formula with divisor "0"
    Then I should be redirected to "/formulas" with an error indicating divisor cannot be zero
    When I submit a duplicate formula named "Halva driftkostnaden"
    Then I should be redirected to "/formulas" with a duplicate-name error

  @implemented
  Scenario: Evaluate filter terms using type, cadence, account, and split criteria
    Given a formula has a filter term matching type "expense", cadence "variable", account "user_a", and split "50/50"
    When the formula is evaluated for a date range
    Then only transactions matching all specified filter criteria should be summed

  @implemented
  Scenario: Hide formulas from the monthly view when show_on_month is disabled
    Given a formula "Intern mellansumma" exists with show_on_month disabled
    When I open "/month/2026/5"
    Then "Intern mellansumma" should not appear on the monthly view
    But "Intern mellansumma" should still appear on "/formulas"

  @implemented
  Scenario: Deleting a formula also removes incoming formula terms that reference it
    Given formula "Parent" references formula "Child"
    When I delete formula "Child" via POST "/formulas/{child_id}/delete"
    Then formula "Child" should be deleted without foreign key errors
    And the term in "Parent" that referenced "Child" should also be removed

  @implemented
  Scenario: Delete an individual term from a formula and preview formulas for a specific month
    Given formula "Netto efter drift" has two terms
    When I delete one term via POST "/formulas/{formula_id}/terms/{term_id}/delete"
    Then only the remaining term should belong to "Netto efter drift"
    When I open "/formulas?year=2026&month=5"
    Then all formulas should preview their evaluated values for May 2026

  @not_implemented
  Scenario: Edit an existing formula field's name, description, divisor, sort order, or monthly visibility
    # Currently only creation and deletion of FormulaField records are implemented;
    # users must delete and recreate a formula to change its divisor or show_on_month flag.
    Given a formula "Netto efter drift" exists with divisor 1.0 and show_on_month enabled
    When I update its divisor to 2.0 and disable show_on_month
    Then the updated settings should be saved without recreating the formula or its terms

  @not_implemented
  Scenario: Display evaluated custom formulas on the Insights page for quarters and years
    # SPEC.md FR-4 states formulas evaluate for any time period; the service supports arbitrary
    # date ranges, but currently only monthly views and /formulas render evaluated formulas.
    Given a formula "Netto efter drift" exists
    When I open "/insights?period=quarter&year=2026&quarter=2"
    Then the evaluated value of "Netto efter drift" for Q2 2026 should be displayed
