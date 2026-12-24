"""progress.py（CancelToken、Progress、scaled）的測試（T00）。"""

from __future__ import annotations

import threading

import pytest

from smartcut.core.progress import Cancelled, CancelToken, Progress, noop_progress, scaled
from smartcut.core.runner import CancelToken as RunnerCancelToken


def test_cancel_token() -> None:
    tok = CancelToken()
    assert not tok.is_cancelled
    tok.raise_if_cancelled()
    assert tok.wait(0.01) is False
    threading.Timer(0.01, tok.cancel).start()
    assert tok.wait(2.0) is True
    assert tok.is_cancelled
    with pytest.raises(Cancelled):
        tok.raise_if_cancelled()


def test_runner_reexports_same_class() -> None:
    assert RunnerCancelToken is CancelToken


def test_scaled_maps_and_clamps() -> None:
    seen: list[Progress] = []
    cb = scaled(seen.append, 0.2, 0.6, message="音訊掃描")
    cb(Progress(0.0, "x"))
    cb(Progress(0.5, "x", eta_s=3.0))
    cb(Progress(1.5, "x"))
    assert [round(p.fraction, 6) for p in seen] == [0.2, 0.4, 0.6]
    assert all(p.message == "音訊掃描" for p in seen)
    assert seen[1].eta_s == 3.0


def test_scaled_keeps_message_and_nests() -> None:
    seen: list[Progress] = []
    outer = scaled(seen.append, 0.5, 1.0)
    inner = scaled(outer, 0.0, 0.5)
    inner(Progress(1.0, "子步驟"))
    assert seen[0].fraction == 0.75 and seen[0].message == "子步驟"


def test_scaled_none_callback_and_bad_range() -> None:
    scaled(None, 0, 1)(Progress(0.5))
    noop_progress(Progress(0.1))
    with pytest.raises(ValueError):
        scaled(None, 0.8, 0.2)
