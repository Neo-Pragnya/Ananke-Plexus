"""The ``ananke`` command on a stream that cannot encode its output (a redirected Windows console in cp1252)."""

from __future__ import annotations

import io
import sys

import pytest

from ananke.plexus.cli.app import tolerant_streams


def _stream(encoding: str) -> tuple[io.BytesIO, io.TextIOWrapper]:
    raw = io.BytesIO()
    return raw, io.TextIOWrapper(raw, encoding=encoding, newline="")


def test_a_code_page_stream_prints_a_question_mark_instead_of_failing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out_raw, out = _stream("cp1252")
    err_raw, err = _stream("cp1252")
    with pytest.raises(UnicodeEncodeError):
        out.write("✓ samya 0.1.1")
        out.flush()
    out_raw, out = _stream("cp1252")
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)

    tolerant_streams()

    out.write("✓ samya 0.1.1")
    out.flush()
    err.write("✗ dhrithi: not installed")
    err.flush()
    assert out_raw.getvalue() == b"? samya 0.1.1"
    assert err_raw.getvalue() == b"? dhrithi: not installed"


def test_a_utf8_stream_is_left_strict_and_prints_the_character(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw, out = _stream("utf-8")
    monkeypatch.setattr(sys, "stdout", out)

    tolerant_streams()

    assert out.errors == "strict"
    out.write("✓ ok")
    out.flush()
    assert raw.getvalue() == "✓ ok".encode()


def test_a_stream_without_reconfigure_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    monkeypatch.setattr(sys, "stderr", None)

    tolerant_streams()  # no error: StringIO has no usable encoding, and a missing stream is skipped
