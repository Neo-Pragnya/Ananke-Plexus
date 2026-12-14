Feature: Observed topology and reconciled connector operations
  Observed spans join declared routes by deployment, environment and event time, so a span that arrives late is
  attributed to the deployment that served it, and a span that two live deployments could have served stays
  ambiguous with both candidates. A connector operation is journalled before the remote call: when the remote acts
  but the acknowledgement is lost, the next attempt finds the pull request instead of creating a second one, and an
  operation no remote can look up waits for a person's answer. All services, deployments and pull requests here are
  synthetic.

  Background:
    Given a fresh project

  @cap_observed_graph
  Scenario: A late span attaches to the deployment that was live at its event time
    Given the file "observed.yaml" with content:
      """
      deployments:
        - {deployment_id: guide-r6, logical_service: guide, environment: production, revision: r6, valid_from: "2026-12-01T11:00:00Z", valid_to: "2026-12-01T12:05:00Z"}
        - {deployment_id: guide-r7, logical_service: guide, environment: production, revision: r7, valid_from: "2026-12-01T12:05:00Z"}
      declarations:
        - {source: guide, target: primary, environment: production}
      spans:
        - {span_id: late-1, source_service: guide, target_service: primary, environment: production, event_time: "2026-12-01T12:04:58Z", ingested_at: "2026-12-01T12:06:00Z"}
      """
    When I run "ananke graph observed --input observed.yaml --json"
    Then it succeeds
    And the JSON output at "schema" equals "ananke.graph.topology-join/1"
    And the row of span "late-1" at "classification" equals "resolved"
    And the row of span "late-1" at "deployment_id" equals "guide-r6"
    And the row of span "late-1" at "candidates" equals ["guide-r6"]
    And the row of span "late-1" at "event_time" equals "2026-12-01T12:04:58Z"
    And the row of span "late-1" at "ingested_at" equals "2026-12-01T12:06:00Z"
    And the JSON output at "counts.resolved" equals 1

  @cap_observed_graph
  Scenario: During a rolling update a span without a deployment id is ambiguous and keeps both candidates
    Given the file "observed.yaml" with content:
      """
      deployments:
        - {deployment_id: guide-r6, logical_service: guide, environment: production, revision: r6, valid_from: "2026-12-01T11:00:00Z", valid_to: "2026-12-01T12:10:00Z"}
        - {deployment_id: guide-r7, logical_service: guide, environment: production, revision: r7, valid_from: "2026-12-01T12:05:00Z"}
      declarations:
        - {source: guide, target: primary, environment: production}
      spans:
        - {span_id: roll-1, source_service: guide, target_service: primary, environment: production, event_time: "2026-12-01T12:07:00Z", ingested_at: "2026-12-01T12:07:01Z"}
        - {span_id: roll-2, source_service: guide, target_service: primary, environment: production, event_time: "2026-12-01T12:07:30Z", ingested_at: "2026-12-01T12:07:31Z", deployment_id: guide-r7}
      """
    When I run "ananke graph observed --input observed.yaml --json"
    Then it succeeds
    And the row of span "roll-1" at "classification" equals "ambiguous"
    And the row of span "roll-1" at "deployment_id" equals null
    And the row of span "roll-1" at "candidates" equals ["guide-r6", "guide-r7"]
    And the row of span "roll-2" at "classification" equals "resolved"
    And the row of span "roll-2" at "deployment_id" equals "guide-r7"
    And the JSON output at "counts.ambiguous" equals 1
    And the JSON output at "counts.resolved" equals 1
    When I run "ananke graph observed --input observed.yaml"
    Then it succeeds
    And the output matches "ambiguous\s+│ 1"

  @cap_lifecycle_reconcile
  Scenario: A lost acknowledgement reconciles to the one pull request the remote created
    Given the pull request for "feature/g-17" with idempotency key "g17" lost its acknowledgement at a remote that can look it up
    When I run "ananke lifecycle operations --json"
    Then it succeeds
    And the JSON output at "state" equals ["attempted"]
    When I run "ananke lifecycle pr-create --title 'Fix G-17' --branch feature/g-17 --idempotency-key g17 --mode local"
    Then it succeeds
    And the output matches "status\s+│ idempotent_replay"
    And the output matches "pr_id\s+│ PR-1"
    And the output matches "operation_state\s+│ confirmed"
    And the local remote holds 1 pull request for "feature/g-17"
    When I run "ananke lifecycle pr-create --title 'Fix G-17' --branch feature/g-17 --idempotency-key g17 --mode local"
    Then it succeeds
    And the output matches "status\s+│ idempotent_replay"
    And the local remote holds 1 pull request for "feature/g-17"

  @cap_lifecycle_reconcile
  Scenario: An ambiguous operation waits for a person, and --resolve confirms it with its pull request
    Given the pull request for "feature/g-17" with idempotency key "g17" lost its acknowledgement at a remote without lookup
    When I run "ananke lifecycle reconcile"
    Then the exit code is 1
    And the output contains "ambiguous -> ambiguous"
    When I run "ananke lifecycle operations --state ambiguous --json"
    Then it succeeds
    And the JSON output at "fallback_key" equals ["g17"]
    When I run "ananke lifecycle reconcile --resolve g17=PR-1"
    Then it succeeds
    And the output contains "ambiguous -> confirmed (PR-1)"
    When I run "ananke lifecycle pr-create --title 'Fix G-17' --branch feature/g-17 --idempotency-key g17 --mode local"
    Then it succeeds
    And the output matches "status\s+│ idempotent_replay"
    And the output matches "pr_id\s+│ PR-1"
    And the local remote holds 1 pull request for "feature/g-17"

  @cap_lifecycle_reconcile
  Scenario: --not-created on a key that matches no operation is refused
    Given the pull request for "feature/g-17" with idempotency key "g17" lost its acknowledgement at a remote without lookup
    When I run "ananke lifecycle reconcile --not-created no-such-key"
    Then the exit code is 2
    And it fails cleanly
    And the output contains "no operation matches no-such-key (INVALID_INPUT)"
    When I run "ananke lifecycle operations --json"
    Then it succeeds
    And the JSON output at "state" equals ["ambiguous"]
