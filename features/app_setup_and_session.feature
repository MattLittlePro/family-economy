@setup
Feature: Application setup and PWA support
  As a household member using the self-hosted finance app
  I want reliable startup defaults and mobile PWA support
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

  @implemented @config
  Scenario: Household user display names are configurable via environment settings
    Given environment variables configure USER_A_NAME as "Alex" and USER_B_NAME as "Sam"
    When I open the quick-registration page "/"
    Then the account labels should display "Gemensamt konto", "Alex", and "Sam"
    And the split labels should display "50/50 (Gemensamt)", "100% Alex", and "100% Sam"

  # Covered by: tests/test_health.py::test_dark_mode_toggle_and_persistence_config
  @verified @theme
  Scenario: Users can toggle dark mode and remember their last selected mode independently of OS settings
    When I open any application page
    Then a theme toggle button should be visible in the header
    And the application should default to light mode without reading operating system color scheme preferences
    And toggling dark mode should persist the selected theme per user in browser localStorage across reloads and page navigations

  @not_implemented @pwa
  Scenario: Offline PWA caching via a service worker
    When I inspect the static PWA assets
    Then a service worker script should be registered to cache the app shell for offline access
