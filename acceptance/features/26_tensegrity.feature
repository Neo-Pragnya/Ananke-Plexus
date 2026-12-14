Feature: SAMYA and Dhrithi are optional extras
  Ananke Plexus imports, runs and passes without samya and dhrithi. A command that needs one of them fails with
  EXTRA_NOT_INSTALLED, exit 2 and the install command; everything else keeps working. ANANKE_TENSEGRITY_DISABLE makes
  an installed package behave exactly as if it were absent, so these scenarios hold whether or not the build under
  test has the extras. The guide inputs in fixtures/tensegrity/guide are synthetic.

  Background:
    Given a fresh project
    And the fixture "tensegrity/guide" is copied to "guide"

  @cap_tensegrity_optional
  Scenario: Without dhrithi, importing, recording, verifying and replaying name the extra to install
    Given the environment variable "ANANKE_TENSEGRITY_DISABLE" is "all"
    When I run "ananke tensegrity import-decisions --events guide/wire/decision.json --run-id run-1"
    Then the exit code is 2
    And it fails cleanly
    And the output contains "(EXTRA_NOT_INSTALLED)"
    And the output contains "hint: pip install "ananke-plexus[dhrithi]""
    When I run "ananke tensegrity record --release-id r7 --deployment-id prod-r7 --requirement-id GUIDE-17 --requirements guide/dhrithi/requirements.json --receipt guide/wire/receipt.json --decision guide/wire/decision.json --json"
    Then the exit code is 2
    And it fails cleanly
    And the output contains "(EXTRA_NOT_INSTALLED)"
    And the output contains "hint: pip install "ananke-plexus[dhrithi]""
    When I run "ananke tensegrity verify --decision guide/wire/decision.json"
    Then the exit code is 2
    And the output contains "(EXTRA_NOT_INSTALLED)"
    When I run "ananke tensegrity replay --case guide/lab/cases/recovered.json --baseline-trace guide/traces/stale.json --fixed-trace guide/traces/recovered.json"
    Then the exit code is 2
    And the output contains "(EXTRA_NOT_INSTALLED)"
    And the output contains "hint: pip install "ananke-plexus[dhrithi]""
    And no file matching ".ananke/tensegrity/**/*.json" exists

  @cap_tensegrity_optional
  Scenario: Without samya, a forecast names the samya extra and nothing else
    Given the environment variable "ANANKE_TENSEGRITY_DISABLE" is "samya"
    When I run "ananke tensegrity forecast --model guide/samya/model.json --scenario guide/samya/scenario-r7.json"
    Then the exit code is 2
    And it fails cleanly
    And the output contains "(EXTRA_NOT_INSTALLED)"
    And the output contains "hint: pip install "ananke-plexus[samya]""
    And the output does not contain "ananke-plexus[dhrithi]"
    And no file matching ".ananke/tensegrity/**/*.json" exists

  @cap_tensegrity_optional
  Scenario: doctor reports both packages unusable, and --strict refuses
    Given the environment variable "ANANKE_TENSEGRITY_DISABLE" is "all"
    When I run "ananke tensegrity doctor --json"
    Then it succeeds
    And the JSON output at "schema" equals "ananke.tensegrity.doctor/1"
    And the JSON output at "disable_env" equals "all"
    And the JSON output at "packages.name" equals ["samya", "dhrithi"]
    And the JSON output at "packages.disabled" equals [true, true]
    And the JSON output at "packages.requirement" equals ["samya>=0.1.1,<0.2", "dhrithi>=0.1.1,<0.2"]
    When I run "ananke tensegrity doctor"
    Then it succeeds
    And the output matches "✗ samya: (not installed|\S+ installed, disabled by ANANKE_TENSEGRITY_DISABLE)"
    And the output matches "✗ dhrithi: (not installed|\S+ installed, disabled by ANANKE_TENSEGRITY_DISABLE)"
    When I run "ananke tensegrity doctor --strict"
    Then the exit code is 2

  @cap_tensegrity_optional
  Scenario: In a build without the extras, doctor says not installed and gives the install command
    Given the build under test has neither samya nor dhrithi
    When I run "ananke tensegrity doctor --json"
    Then it succeeds
    And the JSON output at "packages.installed" equals [false, false]
    And the JSON output at "packages.disabled" equals [false, false]
    And the JSON output at "packages.version" equals [null, null]
    When I run "ananke tensegrity doctor"
    Then the output contains "✗ samya: not installed"
    And the output contains "✗ dhrithi: not installed"
    And the output contains "pip install "ananke-plexus[samya]""
    And the output contains "pip install "ananke-plexus[dhrithi]""
    When I run "ananke tensegrity forecast --model guide/samya/model.json --scenario guide/samya/scenario-r7.json"
    Then the exit code is 2
    And the output contains "(EXTRA_NOT_INSTALLED)"

  @cap_tensegrity_optional
  Scenario: The rest of Plexus works with both packages switched off
    Given the environment variable "ANANKE_TENSEGRITY_DISABLE" is "all"
    When I run "ananke version"
    Then it succeeds
    And the output is the package version
    When I run "ananke init"
    Then it succeeds
    When I run "ananke graph build"
    Then it succeeds
    When I run "ananke tensegrity --help"
    Then it succeeds
    And the output contains "pip install "ananke-plexus[tensegrity]""
    When I run "ananke tensegrity doctor"
    Then it succeeds
