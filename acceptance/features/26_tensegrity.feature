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

  # ── with both packages installed (the `tensegrity` extra) ────────────────────────────────────────────────────────

  @cap_tensegrity
  Scenario: A clean release record verifies offline
    Given the build under test has samya and dhrithi
    And the guide candidates are written to "guide/candidates"
    When I run "ananke tensegrity record --release-id guide-r7 --deployment-id guide-canary-01 --requirement-id GUIDE-17 --requirements guide/dhrithi/requirements.json --receipt guide/wire/receipt.json --decision guide/wire/decision.json --model guide/samya/model.json --scenario guide/samya/scenario-r7.json --trace guide/traces/recovered.json --case guide/candidates/recovered.json --run-id run-recovered --json"
    Then it succeeds
    And the JSON output at "record.authority.status" equals "supported"
    And the JSON output at "record.feasibility.status" equals "partial"
    And the JSON output at "record.feasibility.recovered" equals 15
    And the JSON output at "record.outcome.status" equals "pass"
    And the JSON output at "record.gate.verdict" equals "PASS"
    And the JSON output at "record_dir" equals ".ananke/tensegrity/records/guide-r7/guide-canary-01/run-recovered"
    When I run "ananke tensegrity verify .ananke/tensegrity/records/guide-r7/guide-canary-01/run-recovered --json"
    Then it succeeds
    And the JSON output at "status" equals "verified"
    And the JSON output at "record_seal" equals "verified"
    And the JSON output at "dhrithi_status" equals "verified"
    And the JSON output at "samya_status" equals "verified"
    And the JSON output at "findings" equals []

  @cap_tensegrity
  Scenario: A record whose stored bundle was changed fails verify with integrity_conflict
    Given the build under test has samya and dhrithi
    And the guide candidates are written to "guide/candidates"
    And I have run "ananke tensegrity record --release-id guide-r7 --deployment-id guide-canary-01 --requirement-id GUIDE-17 --requirements guide/dhrithi/requirements.json --receipt guide/wire/receipt.json --decision guide/wire/decision.json --trace guide/traces/recovered.json --case guide/candidates/recovered.json --run-id run-recovered"
    When I run:
      """
      python - <<'PY'
      import pathlib, re
      p = pathlib.Path(".ananke/tensegrity/records/guide-r7/guide-canary-01/run-recovered/bundle.json")
      text = p.read_text(encoding="utf-8")
      changed = re.sub(r'("limit_inclusive":\s*)3', r"\g<1>4", text, count=1)
      assert changed != text, "no limit_inclusive 3 in the stored bundle"
      p.write_text(changed, encoding="utf-8")
      PY
      """
    Then it succeeds
    When I run "ananke tensegrity verify .ananke/tensegrity/records/guide-r7/guide-canary-01/run-recovered --json"
    Then the exit code is 1
    And the JSON output at "status" equals "integrity_conflict"
    And the JSON output at "record_seal" equals "verified"
    And the JSON output at "dhrithi_status" equals "integrity_conflict"
    And the JSON output at "findings.code" contains "digest_mismatch"
    And the JSON output at "findings.code" contains "receipt_bundle_mismatch"

  @cap_tensegrity
  Scenario: With samya switched off the release is still recorded, with feasibility extra_missing
    Given the build under test has samya and dhrithi
    And the guide candidates are written to "guide/candidates"
    And the environment variable "ANANKE_TENSEGRITY_DISABLE" is "samya"
    When I run "ananke tensegrity record --release-id guide-r7 --deployment-id guide-canary-01 --requirement-id GUIDE-17 --requirements guide/dhrithi/requirements.json --receipt guide/wire/receipt.json --decision guide/wire/decision.json --model guide/samya/model.json --scenario guide/samya/scenario-r7.json --trace guide/traces/recovered.json --case guide/candidates/recovered.json --run-id run-no-samya --json"
    Then it succeeds
    And the JSON output at "record.feasibility.availability" equals "extra_missing"
    And the JSON output at "record.feasibility.error_code" equals "EXTRA_NOT_INSTALLED"
    And the JSON output at "record.feasibility.recovered" equals null
    And the JSON output at "record.feasibility.unmet" equals null
    And the JSON output at "record.feasibility.route_mask" equals {"mirror": true}
    And the JSON output at "record.authority.status" equals "supported"
    And the JSON output at "record.gate.verdict" equals "PASS"
    And the file ".ananke/tensegrity/records/guide-r7/guide-canary-01/run-no-samya/record.json" exists
    And no file matching ".ananke/tensegrity/records/guide-r7/guide-canary-01/run-no-samya/forecast.json" exists

  @cap_tensegrity
  Scenario: Importing an event, its redelivery and a changed copy reports accepted, duplicate and conflict
    Given the build under test has samya and dhrithi
    And I have run "python -c "import json; d = json.load(open('guide/wire/decision.json')); c = dict(d, action_id='action-099'); open('deliveries.jsonl', 'w').write(''.join(json.dumps(e) + chr(10) for e in (d, d, c)))""
    When I run "ananke tensegrity import-decisions --events deliveries.jsonl --run-id guide-run-1 --json"
    Then the exit code is 1
    And the JSON output at "decisions.status" equals ["accepted", "duplicate", "conflict"]
    And the JSON output at "decisions.span_id" equals ["dhrithi:fixture-runtime:evt-004", "dhrithi:fixture-runtime:evt-004", null]
    And the JSON output at "losses.code" equals ["conflict_not_imported"]
    And the JSON output at "trace.spans.span_id" equals ["dhrithi:fixture-runtime:evt-004"]
    And the file ".ananke/traces/guide-run-1.json" exists

  @cap_tensegrity
  Scenario: Paired replay grades both builds on one case input and keeps both results
    Given the build under test has samya and dhrithi
    And the guide candidates are written to "guide/candidates"
    And I have run "python -c "import json; [json.dump(json.load(open(f'guide/candidates/{n}.json'))['raw']['events'], open(f'{n}-events.json', 'w')) for n in ('stale', 'recovered')]""
    When I run "ananke tensegrity replay --case guide/candidates/stale.json --baseline-trace guide/traces/stale.json --fixed-trace guide/traces/recovered.json --baseline-events stale-events.json --fixed-events recovered-events.json --model guide/samya/model.json --baseline-scenario guide/samya/scenario-r6.json --fixed-scenario guide/samya/scenario-r7.json --json"
    Then it succeeds
    And the JSON output at "schema" equals "ananke.tensegrity.paired-replay/1"
    And the JSON output at "case_input_sha256" equals "c5d5dc55ed45252f85de7cc6cc0d1e01c9690aea6500db89d16ad18ada3187eb"
    And the JSON output at "baseline.outcome.case_input_sha256" equals "c5d5dc55ed45252f85de7cc6cc0d1e01c9690aea6500db89d16ad18ada3187eb"
    And the JSON output at "fixed.outcome.case_input_sha256" equals "c5d5dc55ed45252f85de7cc6cc0d1e01c9690aea6500db89d16ad18ada3187eb"
    And the JSON output at "baseline.outcome.status" equals "fail"
    And the JSON output at "fixed.outcome.status" equals "pass"
    And the JSON output at "forecast_comparison.same_model" equals true
    And the JSON output at "forecast_comparison.deltas" equals {"recovered": 15, "unmet": -15}
