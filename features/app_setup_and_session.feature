@setup
Feature: Application setup, PWA support, and user session
  As a household member using the self-hosted finance app
  I want reliable startup defaults, mobile PWA support, and a lightweight user switcher
  So that both household members can quickly access the app over a private network

  # Covered by: tests/test_health.py::test_health_endpoint
  @verified @health
  Scenario: Health check endpoint reports service availability
    When I send a GET request to "/health"
    Then the response status code should be 200
    And the JSON response should be:
      | status | ok |

  # Covered by: tests/test_health.py::test_pwa_manifest_and_icon
  @verified @pwa
  Scenario: PWA web manifest and application icon are served
    When I send a GET request to "/static/manifest.json"
    Then the response status code should be 200
    And the manifest should configure display mode "standalone"
    And the manifest should configure start URL "/"
    When I send a GET request to "/static/icons/icon.svg"
    Then the response status code should be 200

  # Covered by: tests/test_health.py::test_sqlite_wal_mode_and_seed
  @verified @database
  Scenario: File-backed SQLite database initializes with WAL mode, foreign keys, and default seed data
    Given a new file-backed SQLite database
    When the application initializes the database with seeding enabled
    Then SQLite journal mode should be "wal"
    And SQLite foreign key enforcement should be enabled
    And the 12 default household categories should be seeded
    And the default formula "Netto efter drift" should be seeded with its terms

  @implemented @database
  Scenario: Database seeding is idempotent when categories already exist
    Given the database already contains at least one category
    When the application initializes the database with seeding enabled
    Then no duplicate default categories or formulas should be created

  # Covered by: tests/test_health.py::test_user_selector_cookie
  @verified @session
  Scenario: Switching the active user stores a cookie and redirects back
    When I submit the user switcher with user "user_b" and next URL "/categories"
    Then the response status code should be 303
    And the redirect location should be "/categories"
    And the "active_user" cookie should be set to "user_b"

  @implemented @session
  Scenario: Invalid user or unsafe redirect URL falls back safely when switching user
    When I submit the user switcher with user "unknown_user" and next URL "https://example.com"
    Then the response status code should be 303
    And the redirect location should be "/"
    And the "active_user" cookie should be set to "user_a"

  @implemented @config
  Scenario: Household user display names are configurable via environment settings
    Given environment variables configure USER_A_NAME as "Alex" and USER_B_NAME as "Sam"
    When I open the quick-registration page "/"
    Then the account labels should display "Gemensamt konto", "Alex", and "Sam"
    And the split labels should display "50/50 (Gemensamt)", "100% Alex", and "100% Sam"

  @not_implemented @session
  Scenario: Active user selector overrides the default paying account for new transactions
    # SPEC.md section 2 notes that the cookie pre-selects the right account in forms.
    # Currently, the selected category's default_account always takes precedence when categories exist;
    # active_user is only used as a fallback when no category is selected.
    Given the active user cookie is set to "user_b"
    And a category "Mat & Dagligvaror" has default account "shared"
    When I open the quick-registration page "/"
    Then the paying account selector should offer or pre-select "user_b" according to the active user preference

  @not_implemented @pwa
  Scenario: Offline PWA caching via a service worker
    When I inspect the static PWA assets
    Then a service worker script should be registered to cache the app shell for offline access
