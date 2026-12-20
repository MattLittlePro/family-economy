@fr-5 @loans
Feature: Loan tracking and amortization
  As a household member
  I want to track mortgages, car loans, and interest-free private loans in one place
  So that we can monitor remaining debt, repayment progress, and optionally record matching expense transactions

  # Covered by: tests/test_loans.py::test_zero_interest_private_loan_dynamic_remaining_debt
  @verified
  Scenario: Track a 0.0% interest private loan with dynamic remaining debt and repayment percentage
    Given a loan "Privatlån föräldrar" from "Mamma & Pappa" with initial amount 100000.00 kr and interest rate 0.000%
    When I record a loan payment on "2026-02-01" with amortization 10000.00 kr and interest 0.00 kr
    And I record a loan payment on "2026-03-01" with amortization 15000.00 kr and interest 0.00 kr
    Then the loan summary should show total amortized 25000.00 kr
    And total interest paid should be 0.00 kr
    And remaining debt should be 75000.00 kr
    And paid percentage should be 25.0%

  # Covered by: tests/test_loans.py::test_loan_payment_creates_matching_expense_transactions
  @verified
  Scenario: Logging a loan payment with create_transactions checked creates matching expense transactions
    Given a loan "Bostadslån" from "SBAB" with initial amount 2000000.00 kr and interest rate 3.450%
    When I submit a payment on "/loans/{id}/payments" with:
      | date                | 2026-05-28   |
      | amortization        | 4000         |
      | interest            | 5750         |
      | account             | shared       |
      | split_type          | 50/50        |
      | note                | Majbetalning |
      | create_transactions | checked      |
    Then I should be redirected to "/loans"
    And two expense transactions should be created for 4000.00 kr ("Amortering") and 5750.00 kr ("Ränta")
    When I open "/loans"
    Then "Bostadslån" should show remaining debt "1 996 000 kr"

  @implemented
  Scenario: Create a loan via the UI and validate initial amount and uniqueness
    When I create a loan "Billån" from "Santander" with initial amount 150000 kr, interest rate 4.95%, and start date "2026-01-15"
    Then I should be redirected to "/loans"
    And "Billån" should appear in the active loans list with 0.0% paid progress
    When I submit a loan with initial amount "0"
    Then I should be redirected to "/loans" with an error indicating initial amount must be greater than 0
    When I submit another loan named "Billån"
    Then I should be redirected to "/loans" with a duplicate-name error

  @implemented
  Scenario: Reject loan payments with negative values or zero total payment
    Given an active loan "Billån" exists
    When I record a payment with amortization 0.00 kr and interest 0.00 kr
    Then the payment should be rejected with a validation error
    When I record a payment with amortization -500.00 kr and interest 0.00 kr
    Then the payment should be rejected with a validation error

  @implemented
  Scenario: Deleting a loan payment recalculates remaining debt dynamically
    Given a loan "Billån" with initial amount 100000.00 kr has a payment with amortization 5000.00 kr
    When I delete that payment via POST "/loans/payments/{payment_id}/delete"
    Then remaining debt for "Billån" should return to 100000.00 kr

  @implemented
  Scenario: Remaining debt is floored at 0 kr and paid percentage is capped at 100.0% on overpayment
    Given a loan "Smålån" with initial amount 10000.00 kr
    When amortization payments totaling 12000.00 kr are recorded
    Then remaining debt should be 0.00 kr
    And paid percentage should be 100.0%

  @implemented
  Scenario: Toggle loan active status via API route and filter inactive loans on /loans
    Given an active loan "Avbetalt lån" exists
    When I POST to "/loans/{loan_id}/toggle-active"
    Then "Avbetalt lån" should be marked inactive
    When I open "/loans"
    Then "Avbetalt lån" should be hidden from the active list
    When I open "/loans?show_inactive=true"
    Then "Avbetalt lån" should be visible

  @not_implemented
  Scenario: Archive or close a loan directly from the /loans UI
    # Backend route POST /loans/{loan_id}/toggle-active exists, and /loans has a "Visa avslutade" toggle,
    # but the loan card in app/templates/loans.html does not yet render a button to toggle a loan's active status.
    Given an active loan "Avbetalt lån" exists on "/loans"
    When I click the archive/close button on the loan card
    Then the loan should be marked inactive

  @not_implemented
  Scenario: Edit an existing loan's details such as updated interest rate
    Given a loan "Bostadslån" exists with interest rate 3.450%
    When I edit "Bostadslån" to change the interest rate to 3.100%
    Then the loan should save and display the new interest rate 3.100%

  @not_implemented
  Scenario: Select split_type in the loan payment UI form
    # POST /loans/{loan_id}/payments accepts split_type (defaulting to "50/50"),
    # but the payment form in app/templates/loans.html does not expose a split_type selector.
    Given an active loan "Billån" exists on "/loans"
    When I log a loan payment with create_transactions enabled
    Then I should be able to choose "50/50", "100_a", or "100_b" as the split type in the form
