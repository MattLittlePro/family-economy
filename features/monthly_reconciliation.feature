@fr-2 @fr-3 @monthly @reconciliation
Feature: Monthly reconciliation, fixed posts, allowance, and settlements
  As a household member
  I want to generate fixed monthly posts, calculate 50/50 reconciliation and pocket money transfers, and log settlements
  So that both household members get fair monthly transfers without private outlays reducing their pocket money

  # Covered by: tests/test_transactions.py::test_generate_fixed_monthly_posts_is_idempotent
  @verified @fr-2
  Scenario: Generate fixed monthly transactions idempotently
    Given the following categories exist:
      | name              | type    | cadence  | default_amount | is_active |
      | Hyra              | expense | fixed    | 12000.00       | true      |
      | El                | expense | fixed    |                | true      |
      | Mat               | expense | variable |                | true      |
      | Arkiverad stående | expense | fixed    | 500.00         | false     |
    When I generate fixed monthly transactions for June 2026
    Then 2 generated transactions should be created dated "2026-06-01"
    And the generated transaction amounts should be 12000.00 kr for "Hyra" and 0.00 kr for "El"
    And variable and archived categories should not be generated
    When I trigger "Generera månadens stående poster" again via POST "/month/2026/6/generate-fixed"
    Then I should be redirected to "/month/2026/6?generated=0"
    And the total number of transactions for June 2026 should still be 2

  # Covered by: tests/test_reconciliation.py::test_ac3_transfer_to_user_a_adds_private_outlays_to_allowance
  @verified @ac-3
  Scenario: Private outlays for shared 50/50 expenses are added on top of pocket money allowance
    Given March 2026 has the following transactions:
      | date       | category | type    | cadence  | amount   | account | split_type |
      | 2026-03-25 | Lön      | income  | fixed    | 50000.00 | shared  | 50/50      |
      | 2026-03-28 | Boende   | expense | fixed    | 40750.00 | shared  | 50/50      |
      | 2026-03-14 | Bil      | expense | variable | 1250.00  | user_a  | 50/50      |
    When monthly reconciliation is calculated for March 2026
    Then fixed expenses should be 40750.00 kr and variable expenses should be 1250.00 kr
    And disposable shared surplus should be 8000.00 kr
    And allowance per person should be 4000.00 kr
    And User A's shared outlay should be 1250.00 kr and User B's shared outlay should be 0.00 kr
    And transfer to User A should be 5250.00 kr
    And transfer to User B should be 4000.00 kr
    And the direct net A/B balance should be 625.00 kr owed by User B to User A
    When monthly reconciliation is calculated for March 2026 with an allowance override of 4000.00 kr
    Then transfer to User A should remain 5250.00 kr

  # Covered by: tests/test_reconciliation.py::test_personal_expenses_and_settlements
  @verified
  Scenario: Personal expenses and settlements adjust transfers and direct A/B balance
    Given April 2026 has the following transactions:
      | date       | category    | type    | cadence  | amount   | account | split_type |
      | 2026-04-25 | Lön         | income  | fixed    | 40000.00 | shared  | 50/50      |
      | 2026-04-28 | Boende      | expense | fixed    | 30000.00 | shared  | 50/50      |
      | 2026-04-05 | Privat nöje | expense | variable | 800.00   | user_a  | 100_a      |
      | 2026-04-06 | Privat nöje | expense | variable | 300.00   | shared  | 100_a      |
      | 2026-04-10 | Bil         | expense | variable | 1000.00  | user_b  | 50/50      |
    And April 2026 has the following settlements:
      | date       | from_user | to_user | amount  | note             |
      | 2026-04-29 | shared    | user_a  | 2000.00 | Delöverföring    |
      | 2026-04-30 | user_a    | user_b  | 500.00  | Swish avstämning |
    When monthly reconciliation is calculated for April 2026
    Then allowance per person should be 4500.00 kr
    And User A's private expense from account "user_a" should not affect transfer to User A
    And User A's private expense of 300.00 kr from "shared" should reduce transfer to User A to 4200.00 kr
    And User B's shared outlay of 1000.00 kr should increase transfer to User B to 5500.00 kr
    And remaining transfer to User A after the 2000.00 kr settlement should be 2200.00 kr
    And the direct net A/B balance should be 0.00 kr

  @implemented
  Scenario: Direct outlays where one user pays for the other user's 100% personal expense
    Given May 2026 has a 100_b expense of 600.00 kr paid from account "user_a"
    When monthly reconciliation is calculated for May 2026
    Then a_paid_for_b should be 600.00 kr
    And transfer to User A should increase by 600.00 kr while transfer to User B decreases by 600.00 kr
    And net A/B balance should increase by 600.00 kr in User A's favor

  @implemented
  Scenario: Navigate monthly views across year boundaries and reject invalid dates
    When I send a GET request to "/month"
    Then I should be redirected (302) to the current year and month view
    When I open "/month/2026/1"
    Then the previous month link should point to "/month/2025/12"
    And the next month link should point to "/month/2026/2"
    When I send a GET request to "/month/2026/13"
    Then the response status code should be 400

  @implemented
  Scenario: Override pocket money allowance via query parameter on the monthly view
    Given March 2026 has shared income and expenses
    When I open "/month/2026/3?allowance=3500"
    Then the monthly view should calculate transfers using 3 500 kr as allowance per person

  @implemented
  Scenario: Log and delete a settlement from the monthly view
    When I submit a settlement on "/month/2026/5/settlements" from "shared" to "user_a" for 1500 kr with note "Månadsöverföring"
    Then I should be redirected to "/month/2026/5"
    And the settlement should be listed on the May 2026 monthly view
    When I delete that settlement via POST "/month/2026/5/settlements/{id}/delete"
    Then the settlement should be removed from the database

  @implemented
  Scenario: Reject invalid settlements where sender equals recipient or amount is not positive
    When I submit a settlement on "/month/2026/5/settlements" from "user_a" to "user_a" for 500 kr
    Then the response status code should be 400
    When I submit a settlement on "/month/2026/5/settlements" from "user_a" to "user_b" for 0 kr
    Then the response status code should be 400

  @not_implemented
  Scenario: Persist a custom monthly allowance override per month
    # Currently ?allowance=3500 is only a URL query parameter and resets on navigation.
    Given I set a custom pocket money allowance of 3500 kr for March 2026
    When I reload "/month/2026/3" without query parameters
    Then March 2026 should retain the saved allowance of 3500 kr
