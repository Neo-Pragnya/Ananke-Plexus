"""The optional boundary on the WP-B side (feature A): pins in run evidence, and what each module does without the
packages.

``write_run_evidence`` needs neither package. With nothing to pin (neither package installed and no records), an
evidence bundle is byte for byte what it was before the hook existed.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tensegrity_record_support import FakeStore, authority_supported, metrics_for, read

from ananke.plexus.evidence import bundle as bundle_mod
from ananke.plexus.tensegrity import _optional
from ananke.plexus.tensegrity import evidence as ev
from ananke.plexus.tensegrity import models as m
from ananke.plexus.tensegrity import record as rec
from ananke.plexus.tensegrity.errors import ExtraNotInstalledError


def _absent(name: str) -> m.PackagePin:
    return m.PackagePin(
        name=name,  # type: ignore[arg-type]
        requirement=_optional.REQUIREMENTS[name],  # type: ignore[index]
        installed=False,
        disabled=False,
    )


def _present(name: str) -> m.PackagePin:
    return m.PackagePin(
        name=name,  # type: ignore[arg-type]
        requirement=_optional.REQUIREMENTS[name],  # type: ignore[index]
        installed=True,
        disabled=False,
        version="0.1.1",
        in_range=True,
        files_sha256="f" * 64,
    )


@pytest.fixture
def neither(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_optional, "probe_all", lambda **_: [_absent("samya"), _absent("dhrithi")])


def test_wp_b_modules_import_neither_package() -> None:
    code = (
        "import sys\n"
        "import ananke.plexus.tensegrity.samya_adapter, ananke.plexus.tensegrity.record\n"
        "import ananke.plexus.tensegrity.evidence, ananke.plexus.tensegrity.replay\n"
        "import ananke.plexus.evidence.bundle, ananke.plexus.app\n"
        "print(sorted(n for n in ('samya', 'dhrithi') if n in sys.modules))\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout
    assert out.strip() == "[]"


def test_nothing_to_pin_writes_nothing(tmp_path: Path, neither: None) -> None:
    assert ev.write_run_evidence(tmp_path, tmp_path / "bundle") is None
    assert not (tmp_path / "bundle").exists()


def test_pins_list_the_packages_and_the_latest_record_per_release_and_deployment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_optional, "probe_all", lambda **_: [_present("samya"), _absent("dhrithi")])
    store = FakeStore(tmp_path)
    rows = [
        ("guide-r7", "guide-canary-01", "run-1"),
        ("guide-r7", "guide-canary-01", "run-2"),
        ("guide-r6", "guide-canary-01", "run-0"),
    ]
    for release, deployment, run in rows:
        store.entries.append(
            m.StoreIndexEntry(
                release_id=release,
                deployment_id=deployment,
                run_id=run,
                record_sha256=run.replace("run-", "") * 64,
                record_path=f"records/{release}/{deployment}/{run}",
                bundle_sha256=None,
                receipt_sha256=None,
            )
        )
    (tmp_path / ".ananke" / "tensegrity").mkdir(parents=True)
    (tmp_path / ".ananke" / "tensegrity" / "index.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(ev, "TensegrityStore", FakeStore)
    monkeypatch.setattr(FakeStore, "index", lambda self: list(store.entries))
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    path = ev.write_run_evidence(tmp_path, bundle)
    assert path == bundle / ev.PINS_FILE
    pins = m.TensegrityPins.model_validate_json(path.read_text(encoding="utf-8"))
    assert [p.name for p in pins.packages] == ["samya", "dhrithi"]
    assert pins.packages[0].files_sha256 == "f" * 64 and not pins.packages[1].installed
    assert [(r.release_id, r.run_id) for r in pins.records] == [
        ("guide-r6", "run-0"),
        ("guide-r7", "run-2"),
    ]
    assert json.loads(path.read_text(encoding="utf-8"))["schema"] == "ananke.tensegrity.pins/1"


def test_an_evidence_manifest_lists_tensegrity_pins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        _optional, "probe_all", lambda **_: [_present("samya"), _present("dhrithi")]
    )
    bundle = bundle_mod.create_evidence_bundle(tmp_path, {"lint": "pass"})
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    pins = bundle / ev.PINS_FILE
    from ananke.plexus.evidence.hash import sha256_file

    assert manifest["files"][ev.PINS_FILE] == sha256_file(pins)
    assert f"{sha256_file(pins)}  {ev.PINS_FILE}" in (bundle / "checksums.sha256").read_text()


def _frozen_bundle(root: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    class _Clock:
        @staticmethod
        def now(tz: object = None) -> datetime:
            return datetime(2026, 12, 13, 12, 0, 0, tzinfo=UTC)

    class _Uuid:
        hex = "0123456789abcdef"

    from ananke.plexus.evidence import sarif

    monkeypatch.setattr(bundle_mod, "datetime", _Clock)
    monkeypatch.setattr(sarif, "datetime", _Clock)
    monkeypatch.setattr(bundle_mod, "uuid4", lambda: _Uuid())
    folder = bundle_mod.create_evidence_bundle(
        root, {"lint": "pass"}, [{"gate_id": "lint", "status": "pass"}], [{"rule": "r"}]
    )
    return {
        p.relative_to(folder).as_posix(): p.read_bytes()
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    }


def test_without_tensegrity_data_or_packages_the_bundle_is_byte_for_byte_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, neither: None
) -> None:
    before = tmp_path / "before"
    after = tmp_path / "after"
    before.mkdir()
    after.mkdir()
    with (
        monkeypatch.context() as mp
    ):  # the bundle as it was before the hook: the module cannot be imported
        mp.setitem(sys.modules, "ananke.plexus.tensegrity.evidence", None)
        old = _frozen_bundle(before, mp)
    new = _frozen_bundle(after, monkeypatch)
    assert new == old
    assert ev.PINS_FILE not in new


def test_a_failing_pin_writer_never_breaks_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom(project_root: Path, bundle_dir: Path) -> Path | None:
        raise RuntimeError("store unreadable")

    monkeypatch.setattr(ev, "write_run_evidence", _boom)
    bundle = bundle_mod.create_evidence_bundle(tmp_path, {"lint": "pass"})
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    assert ev.PINS_FILE not in manifest["files"]


# ── without the packages ────────────────────────────────────────────────────────────────────────


def test_forecast_without_samya_names_the_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    from ananke.plexus.tensegrity import samya_adapter as sa

    monkeypatch.setenv(_optional.DISABLE_ENV, "samya")
    for call in (
        lambda: sa.forecast(read("samya/model.json"), read("samya/scenario-r7.json")),
        lambda: sa.check_seal({}),
        lambda: sa.compare_forecasts({}, {}),
    ):
        with pytest.raises(ExtraNotInstalledError) as info:
            call()
        assert info.value.hint == 'pip install "ananke-plexus[samya]"'


def test_record_without_dhrithi_still_builds_a_sealed_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_optional.DISABLE_ENV, "all")
    outcome = m.OutcomeVerdict(
        availability="recorded",
        status="pass",
        evidence_class="executed_fixture",
        metrics=metrics_for("recovered"),
    )
    record = rec.build_record(
        release_id="guide-r7",
        deployment_id="guide-canary-01",
        run_id="run-x",
        requirement=m.RequirementRef(id="GUIDE-17"),
        authority=authority_supported(),
        feasibility=m.FeasibilityVerdict(availability="extra_missing"),
        outcome=outcome,
    )
    assert record.seal_ok()
    assert (record.gate.verdict, record.gate.availability) == ("REVIEW", "extra_missing")
    assert all(p.disabled for p in record.packages)


def test_replay_needs_dhrithi(monkeypatch: pytest.MonkeyPatch) -> None:
    from tensegrity_record_support import candidate, trace

    from ananke.plexus.tensegrity.replay import paired_replay

    monkeypatch.setenv(_optional.DISABLE_ENV, "dhrithi")
    with pytest.raises(ExtraNotInstalledError) as info:
        paired_replay(candidate("stale"), trace("stale"), trace("recovered"))
    assert info.value.extra == "dhrithi"
