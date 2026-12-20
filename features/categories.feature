@fr-1 @categories
Feature: Dynamic categories and fields
  As a household member
  I want to create, edit, and archive income and expense categories without code changes
  So that our budget structure matches our household's real expenses and income sources

  # Covered by: tests/test_transactions.py::test_ac1_create_category_available_in_registration_form
  @verified @ac-1
  Scenario: Create a new fixed expense category and use it immediately in quick registration
    When I create a category with:
      | name            | Försäkring bil |
      | type            | expense        |
      | cadence         | fixed          |
      | group_name      | Bil            |
      | default_account | user_a         |
      | default_split   | 50/50          |
      | default_amount  | 650            |
    Then the response should redirect to "/categories"
    And the category "Försäkring bil" should exist with group "Bil", default account "user_a", default split "50/50", and default amount 650.00
    When I open the quick-registration page "/"
    Then "Försäkring bil" should be selectable in the category dropdown
    When I request the category defaults for "Försäkring bil"
    Then account "user_a" and split "50/50" should be pre-selected

  # Covered by: tests/test_transactions.py::test_archive_category_hides_from_form_but_keeps_history
  @verified
  Scenario: Archiving a category hides it from the registration form while preserving history
    Given an active category "Gammal prenumeration" exists
    And a transaction of 199.00 kr exists in category "Gammal prenumeration" on "2026-04-01"
    When I toggle the active status of category "Gammal prenumeration"
    Then the category "Gammal prenumeration" should be marked inactive
    When I open the quick-registration page "/"
    Then "Gammal prenumeration" should not appear in the category dropdown
    But "Gammal prenumeration" should still appear in the recent transactions list
    When I open the monthly view for April 2026
    Then "Gammal prenumeration" should still appear in the month's transaction history

  @implemented
  Scenario: Toggle visibility of archived categories and restore an archived category
    Given an inactive category "Gammal prenumeration" exists
    When I open "/categories"
    Then "Gammal prenumeration" should not be listed
    When I open "/categories?show_archived=true"
    Then "Gammal prenumeration" should be listed with an "Arkiverad" badge
    When I toggle the active status of category "Gammal prenumeration" with show_archived enabled
    Then the category "Gammal prenumeration" should be marked active
    And I should be redirected to "/categories?show_archived=true"

  @implemented
  Scenario: Edit an existing category's attributes
    Given an active category "El" exists with group "Drift" and default amount 1000.00
    When I open "/categories" in edit mode for "El"
    And I update category "El" with:
      | name            | Elnät & Elhandel |
      | type            | expense          |
      | cadence         | fixed            |
      | group_name      | Drift            |
      | default_account | shared           |
      | default_split   | 50/50            |
      | default_amount  | 1250,50          |
    Then the category should be saved with name "Elnät & Elhandel" and default amount 1250.50

  @implemented
  Scenario: Reject creating a category with an empty name
    When I submit a new category with an empty name
    Then I should be redirected to "/categories" with an error indicating the name cannot be empty

  @implemented
  Scenario: Reject creating or renaming a category to a duplicate name
    Given an active category "El" exists
    When I create a category named "El"
    Then I should be redirected to "/categories" with a duplicate-name error

  @implemented
  Scenario: Reject creating a category with an invalid or negative default amount
    When I create a category named "Testavgift" with default amount "-50"
    Then I should be redirected to "/categories" with an error message
    And no category named "Testavgift" should be created

  @not_implemented
  Scenario: Gracefully display a validation error when updating a category with an invalid default amount
    # Currently POST /categories/{cat_id} calls parse_decimal() without catching ValueError,
    # unlike POST /categories which catches ValueError and redirects with ?error=...
    Given an active category "El" exists
    When I update category "El" with default amount "abc"
    Then I should be redirected to "/categories" with a validation error message instead of an unhandled server error
