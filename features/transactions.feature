@fr-2 @transactions
Feature: Quick transaction registration and management
  As a household member
  I want to quickly log, edit, and delete income and expense transactions on mobile or desktop
  So that our household ledger stays accurate with minimal friction

  # Covered by: tests/test_transactions.py::test_ac1_create_category_available_in_registration_form
  @verified @htmx
  Scenario: Selecting a category dynamically prefills account, split type, and default amount hint
    Given an active category "Försäkring bil" exists with default account "user_a", default split "50/50", and default amount 650.00
    When I request "/transactions/category-defaults" for category "Försäkring bil"
    Then the returned form fields should pre-select account "user_a" and split "50/50"
    And the default amount hint "650 kr" should be displayed

  # Covered by: tests/test_transactions.py::test_htmx_quick_registration_edit_and_delete
  @verified @htmx
  Scenario: Quick-register a transaction via HTMX with Swedish decimal formatting
    Given an active category "Mat" exists
    When I submit a transaction via HTMX with:
      | date       | 2026-05-10 |
      | amount     | 1 250,50   |
      | category   | Mat        |
      | account    | user_a     |
      | split_type | 50/50      |
      | note       | ICA Maxi   |
    Then the response status code should be 200
    And a transaction with amount 1250.50 kr and note "ICA Maxi" should be stored
    And the response should contain the updated recent transactions list including "ICA Maxi"
    And the response should include an out-of-band update for the current month summary strip

  # Covered by: tests/test_transactions.py::test_htmx_quick_registration_edit_and_delete
  @verified @htmx
  Scenario: Edit a transaction inline via HTMX on the home page
    Given a transaction exists on "2026-05-10" for category "Mat" with amount 1250.50 kr, account "user_a", and note "ICA Maxi"
    When I request the inline edit form for that transaction
    Then the edit form should display amount "1250.50"
    When I submit updated values via HTMX from source "home":
      | date       | 2026-05-11 |
      | amount     | 999        |
      | account    | shared     |
      | split_type | 50/50      |
      | note       | Willys     |
    Then the response status code should be 200
    And the transaction should be updated to amount 999.00 kr, account "shared", and note "Willys"
    And the response should render the updated row and an out-of-band summary strip update

  # Covered by: tests/test_transactions.py::test_htmx_quick_registration_edit_and_delete
  @verified @htmx
  Scenario: Delete a transaction via HTMX on the home page
    Given a transaction exists on "2026-05-10" for category "Mat" with amount 999.00 kr
    When I delete that transaction via HTMX from source "home"
    Then the response status code should be 200
    And the transaction should no longer exist in the database
    And the response should refresh the recent transactions list and summary strip

  @implemented @htmx
  Scenario: Cancel inline editing of a transaction restores the read-only row
    Given a transaction exists for category "Mat" with amount 450.00 kr
    When I request the read-only row partial for that transaction
    Then the response status code should be 200
    And the read-only transaction row should be rendered without saving changes

  @implemented @htmx
  Scenario: Editing or deleting a transaction from the monthly view triggers a full page refresh
    Given a transaction exists on "2026-05-10" for category "Mat" with amount 500.00 kr
    When I update that transaction via HTMX with source "month"
    Then the response should include header "HX-Refresh" set to "true"
    When I delete that transaction via HTMX with source "month"
    Then the response should include header "HX-Refresh" set to "true"

  @implemented
  Scenario: Non-HTMX transaction creation, update, and deletion redirect cleanly
    Given an active category "Mat" exists
    When I submit a standard form POST to "/transactions" with amount "300" for "Mat"
    Then the response status code should be 303 and redirect to "/"
    When I update that transaction via standard form POST with redirect_to "/month/2026/5"
    Then the response status code should be 303 and redirect to "/month/2026/5"
    When I delete that transaction via POST "/transactions/{id}/delete" with redirect_to "/month/2026/5"
    Then the response status code should be 303 and redirect to "/month/2026/5"

  @implemented
  Scenario: Editing a transaction whose category was archived still retains its category option
    Given an archived category "Gammal prenumeration" exists
    And a transaction exists in category "Gammal prenumeration"
    When I request the inline edit form for that transaction
    Then "Gammal prenumeration" should remain available and selected in the category dropdown

  @implemented
  Scenario Outline: Reject invalid transaction submissions with HTTP 400
    Given an active category "Mat" exists
    When I submit a transaction with amount "<amount>", account "<account>", and split "<split>"
    Then the response status code should be 400
    And no transaction should be saved

    Examples:
      | amount | account | split   |
      | -100   | shared  | 50/50   |
      | abc    | shared  | 50/50   |
      | 100    | invalid | 50/50   |
      | 100    | shared  | invalid |

  @not_implemented
  Scenario: Search and filter transactions by note, category, or paying account
    Given multiple transactions exist across different categories and accounts
    When I filter transactions by account "user_a" and search term "ICA"
    Then only matching transactions should be displayed

  @not_implemented
  Scenario: Export transactions to CSV
    Given transactions exist in May 2026
    When I request a CSV export for May 2026
    Then I should receive a downloadable CSV file containing the month's transactions
