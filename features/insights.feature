@fr-6 @insights
Feature: Periodic financial insights (Month, Quarter, Year)
  As a household member
  I want to review spending and income summaries across months, quarters, and years with period-over-period comparisons
  So that we can spot cost trends and understand our fixed versus variable expenses

  # Covered by: tests/test_insights.py::test_insights_month_quarter_and_year_comparison
  @verified
  Scenario: Compare monthly, quarterly, and yearly totals, fixed vs variable shares, and render the Insights page
    Given the following transactions exist in 2026:
      | date       | category | type    | cadence  | group_name | amount   |
      | 2026-03-25 | Lön      | income  | fixed    | Inkomst    | 50000.00 |
      | 2026-03-10 | El       | expense | fixed    | Drift      | 2000.00  |
      | 2026-03-15 | Mat      | expense | variable | Hushåll    | 6000.00  |
      | 2026-04-25 | Lön      | income  | fixed    | Inkomst    | 52000.00 |
      | 2026-04-10 | El       | expense | fixed    | Drift      | 1500.00  |
      | 2026-04-15 | Mat      | expense | variable | Hushåll    | 4500.00  |
    When insights are calculated for month April 2026
    Then total income should be 52000.00 kr compared to 50000.00 kr in March 2026
    And total expenses should be 6000.00 kr compared to 8000.00 kr in March 2026
    And fixed expenses should be 1500.00 kr (25.0%) and variable expenses should be 4500.00 kr (75.0%)
    When insights are calculated for quarter Q2 2026
    Then the period label should be "Q2 2026" and previous label should be "Q1 2026"
    And current expenses should be 6000.00 kr compared to 8000.00 kr in Q1 2026
    When insights are calculated for year 2026
    Then total expenses should be 14000.00 kr and the monthly trend should contain 12 points
    When I open "/insights?period=quarter&year=2026&quarter=2"
    Then the response status code should be 200
    And the page should display "Q2 2026" and the group "Drift"

  @implemented
  Scenario: Compare across year boundaries for January and Q1
    When insights are calculated for month January 2026
    Then the previous comparison period should be December 2025 ("2025-12-01" to "2025-12-31")
    When insights are calculated for quarter Q1 2026
    Then the previous comparison period should be Q4 2025 ("2025-10-01" to "2025-12-31")

  @implemented
  Scenario: Trend series spans 6 months for monthly view, 3 months for quarterly view, and 12 months for yearly view
    When insights are calculated for month May 2026
    Then the trend series should contain 6 monthly data points ending in "Maj 2026"
    When insights are calculated for quarter Q2 2026
    Then the trend series should contain 3 monthly data points for April, May, and June 2026
    When insights are calculated for year 2026
    Then the trend series should contain 12 monthly data points from January to December 2026

  @implemented
  Scenario: Group breakdown sorts by current amount descending and computes delta and share percentages
    Given April 2026 has expenses of 4500.00 kr in "Hushåll" and 1500.00 kr in "Drift"
    And March 2026 has expenses of 6000.00 kr in "Hushåll" and 2000.00 kr in "Drift"
    When insights are calculated for month April 2026
    Then group "Hushåll" should appear before "Drift"
    And "Hushåll" should show a delta of -1500.00 kr (-25.0%) and share 75.0%
    And "Drift" should show a delta of -500.00 kr (-25.0%) and share 25.0%

  @implemented
  Scenario: Render Chart.js data payloads for group comparison, cadence split, and trend over time
    When I open "/insights?period=month&year=2026&month=4"
    Then the page should embed JSON chart data containing "groups", "cadence", and "trend" datasets
    And render canvas elements for "groupChart", "cadenceChart", and "trendChart"

  @implemented
  Scenario: Handle periods with no transactions gracefully without division-by-zero errors
    Given no transactions exist in January 2025 or December 2024
    When insights are calculated for month January 2025
    Then total income and total expenses should be 0.00 kr
    And income and expense percentage deltas should be undefined
    And fixed and variable share percentages should be 0.0%
    When I open "/insights?period=month&year=2025&month=1"
    Then the group table should display "Ingen utgiftsdata för vald period."

  @not_implemented
  Scenario: Filter insights by paying account or split type
    Given transactions exist across shared and personal accounts
    When I filter insights on "/insights" by split type "50/50"
    Then KPIs, charts, and group breakdowns should include only 50/50 transactions

  @not_implemented
  Scenario: Export an insights period summary
    When I request an export of the Q2 2026 insights report
    Then I should receive a downloadable summary report for Q2 2026
