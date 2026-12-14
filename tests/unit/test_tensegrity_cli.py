"""``ananke tensegrity``, ``ananke graph observed`` and ``ananke lifecycle reconcile|operations`` (WP0 surface).

Runs with neither ``samya`` nor ``dhrithi`` installed: help for every command, ``doctor``, the missing-extra
path of every command that needs a package, and the import graph of the CLI.
"""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from ananke.plexus.cli.app import app
from ananke.plexus.tensegrity import _optional

runner = CliRunner()

TENSEGRITY_COMMANDS = [
    "doctor",
    "import-decisions",
    "forecast",
    "record",
    "verify",
    "replay",
    "crosswalk",
]

# The smallest argument list that gets each command past argument parsing.
NEEDS_PACKAGE = {
    "import-decisions": (["--events", "e.json", "--run-id", "r"], "dhrithi"),
    "forecast": (["--model", "m.json", "--scenario", "s.json"], "samya"),
    "record": (
        [
            "--release-id",
            "guide-r7",
            "--deployment-id",
            "guide-canary-01",
            "--requirement-id",
            "GUIDE-17",
            "--requirements",
            "req.json",
            "--receipt",
            "receipt.json",
        ],
        "dhrithi",
    ),
    "verify": (["--decision", "decision.json"], "dhrithi"),
    "replay": (
        ["--case", "c.json", "--baseline-trace", "a.json", "--fixed-trace", "b.json"],
        "dhrithi",
    ),
}


def test_importing_the_cli_loads_neither_package() -> None:
    code = (
        "import sys; import ananke.plexus.cli.app, ananke.plexus.cli.tensegrity_cli, ananke.plexus.tensegrity; "
        "print(sorted(n for n in ('samya', 'dhrithi') if n in sys.modules))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_tensegrity_help_lists_every_command() -> None:
    result = runner.invoke(app, ["tensegrity", "--help"])
    assert result.exit_code == 0
    for name in TENSEGRITY_COMMANDS:
        assert name in result.stdout
    assert "ananke-plexus[tensegrity]" in result.stdout


@pytest.mark.parametrize(
    "argv",
    [["tensegrity", name] for name in TENSEGRITY_COMMANDS]
    + [["graph", "observed"], ["lifecycle", "reconcile"], ["lifecycle", "operations"]],
    ids=lambda argv: " ".join(argv),
)
def test_every_new_command_has_help(argv: list[str]) -> None:
    result = runner.invoke(app, [*argv, "--help"])
    assert result.exit_code == 0, result.output
    assert "Usage:" in result.stdout


@pytest.mark.parametrize("command", sorted(NEEDS_PACKAGE))
def test_missing_extra_is_a_typed_error_with_exit_2(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    args, package = NEEDS_PACKAGE[command]
    monkeypatch.setenv(_optional.DISABLE_ENV, "all")
    result = runner.invoke(app, ["tensegrity", command, *args])
    assert result.exit_code == 2, result.output
    assert "EXTRA_NOT_INSTALLED" in result.stderr
    assert f'pip install "ananke-plexus[{package}]"' in result.stderr


@pytest.mark.parametrize("command", sorted(NEEDS_PACKAGE))
def test_missing_extra_when_not_installed(command: str, monkeypatch: pytest.MonkeyPatch) -> None:
    args, package = NEEDS_PACKAGE[command]
    monkeypatch.delenv(_optional.DISABLE_ENV, raising=False)
    monkeypatch.setitem(sys.modules, package, None)
    result = runner.invoke(app, ["tensegrity", command, *args])
    assert result.exit_code == 2, result.output
    assert "EXTRA_NOT_INSTALLED" in result.stderr and package in result.stderr


def test_verify_needs_exactly_one_target() -> None:
    assert runner.invoke(app, ["tensegrity", "verify"]).exit_code == 2
    assert (
        runner.invoke(app, ["tensegrity", "verify", "rec", "--decision", "d.json"]).exit_code == 2
    )


def test_doctor_reports_each_package(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(_optional.DISABLE_ENV, raising=False)
    result = runner.invoke(app, ["tensegrity", "doctor", "--json"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report["schema"] == "ananke.tensegrity.doctor/1"
    assert report["disable_env"] is None
    assert [p["name"] for p in report["packages"]] == ["samya", "dhrithi"]
    for pin in report["packages"]:
        assert pin["requirement"] == _optional.REQUIREMENTS[pin["name"]]
        if pin["installed"]:
            assert pin["version"] and pin["importable"] is True and pin["files_sha256"]
        else:
            assert pin["version"] is None and pin["importable"] is None
    text = runner.invoke(app, ["tensegrity", "doctor"])
    assert text.exit_code == 0
    assert "samya" in text.stdout and "dhrithi" in text.stdout


def test_doctor_honours_the_disable_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(_optional.DISABLE_ENV, "samya")
    result = runner.invoke(app, ["tensegrity", "doctor", "--json"])
    report = json.loads(result.stdout)
    assert report["disable_env"] == "samya"
    by_name = {p["name"]: p for p in report["packages"]}
    assert by_name["samya"]["disabled"] is True and by_name["samya"]["importable"] is None
    assert by_name["dhrithi"]["disabled"] is False
    strict = runner.invoke(app, ["tensegrity", "doctor", "--strict"])
    assert strict.exit_code == 2


def test_doctor_strict_passes_only_with_both_packages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(_optional.DISABLE_ENV, raising=False)
    usable = all(p.usable for p in _optional.probe_all(check_import=True))
    result = runner.invoke(app, ["tensegrity", "doctor", "--strict"])
    assert result.exit_code == (0 if usable else 2)


@pytest.mark.tensegrity
def test_doctor_shows_installed_versions(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("samya")
    pytest.importorskip("dhrithi")
    monkeypatch.delenv(_optional.DISABLE_ENV, raising=False)
    report = json.loads(runner.invoke(app, ["tensegrity", "doctor", "--json"]).stdout)
    for pin in report["packages"]:
        assert pin["installed"] and pin["importable"] and pin["in_range"] is not None
