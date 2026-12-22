"""F-021 probe: transient statuses are retried, persistent ones still fail."""

from __future__ import annotations

import importlib.util
import sys
from email.message import Message
from pathlib import Path
from types import ModuleType
from urllib.error import HTTPError

import pytest

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


class _Ok:
    status = 200

    def __enter__(self) -> _Ok:
        return self

    def __exit__(self, *_: object) -> None:
        return None


@pytest.fixture
def probe(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(_SCRIPTS))
    name = "check_live_deployment_urls"
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


def _run(
    probe: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    codes: list[int],
    retry_after: str | None = None,
) -> tuple[int | str, list[int]]:
    """Probe against scripted status codes; return the result and the sleeps."""
    sleeps: list[int] = []
    remaining = iter(codes)

    def fake_urlopen(*_: object, **__: object) -> _Ok:
        code = next(remaining)
        if code == 200:
            return _Ok()
        headers = Message()
        if retry_after is not None:
            headers["Retry-After"] = retry_after
        raise HTTPError("https://example.test", code, "error", headers, None)

    monkeypatch.setattr(probe, "urlopen", fake_urlopen)
    monkeypatch.setattr(probe.time, "sleep", sleeps.append)
    return probe._status("https://example.test"), sleeps


@pytest.mark.parametrize("code", [429, 502, 503, 504])
def test_transient_status_is_retried(
    probe: ModuleType, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    assert _run(probe, monkeypatch, [code, 200]) == (200, [5])


def test_persistent_429_still_fails(probe: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    status, sleeps = _run(probe, monkeypatch, [429] * 7)
    assert status == 429
    assert sleeps == [5, 10, 20, 40, 80, 90]


def test_404_is_not_retried(probe: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run(probe, monkeypatch, [404]) == (404, [])


@pytest.mark.parametrize(
    ("retry_after", "expected"),
    [("30", 30), ("1", 5), ("3600", 90), ("Tue, 22 Dec 2026 12:00:00 GMT", 5)],
)
def test_retry_after_is_honoured_and_capped(
    probe: ModuleType, monkeypatch: pytest.MonkeyPatch, retry_after: str, expected: int
) -> None:
    assert _run(probe, monkeypatch, [429, 200], retry_after) == (200, [expected])
