"""T15：Claude API 呼叫（以假的 ``anthropic`` 模組測試，不需要安裝 SDK、不連網路）。"""

from __future__ import annotations

import json
import sys
import threading
import types

import pytest

from smartcut.core.llm import client as llm
from smartcut.core.llm.importer import UNDETERMINED
from smartcut.core.models import LlmTask
from smartcut.core.progress import Cancelled, CancelToken


class APIError(Exception):
    pass


class BadRequestError(APIError):
    pass


class AuthenticationError(APIError):
    pass


class APIConnectionError(APIError):
    pass


def _message(text, stop_reason="end_turn"):
    blocks = [types.SimpleNamespace(type="thinking", thinking="")]
    if text is not None:
        blocks.append(types.SimpleNamespace(type="text", text=text))
    return types.SimpleNamespace(stop_reason=stop_reason, content=blocks)


class _Stream:
    def __init__(self, result, block: threading.Event | None = None):
        self.result = result
        self.block = block
        self.closed = threading.Event()

    def __enter__(self):
        if isinstance(self.result, BaseException):
            raise self.result
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        if self.block is not None:
            self.block.set()
            self.closed.wait(5)  # 模擬模型久久沒有輸出
        yield object()

    def close(self):
        self.closed.set()

    def get_final_message(self):
        return self.result


@pytest.fixture
def fake_sdk(monkeypatch):
    """``fake_sdk.reply(kwargs)`` 決定每次呼叫的回應；``fake_sdk.calls`` 記錄請求。"""
    sdk = types.ModuleType("anthropic")
    sdk.calls = []
    sdk.streams = []
    sdk.reply = lambda kwargs: _message(json.dumps({"task": "match", "items": []}))
    sdk.block = None

    def opener(endpoint):
        def stream(**kwargs):
            sdk.calls.append((endpoint, kwargs))
            s = _Stream(sdk.reply(kwargs), sdk.block)
            sdk.streams.append(s)
            return s

        return types.SimpleNamespace(stream=stream)

    class Anthropic:
        def __init__(self):
            self.messages = opener("ga")
            self.beta = types.SimpleNamespace(messages=opener("beta"))

    sdk.Anthropic = Anthropic
    for cls in (APIError, BadRequestError, AuthenticationError, APIConnectionError):
        setattr(sdk, cls.__name__, cls)
    monkeypatch.setitem(sys.modules, "anthropic", sdk)
    return sdk


@pytest.fixture
def project(example_project):
    example_project.settings.llm.api_enabled = True
    example_project.suggestions = []
    return example_project


def _chunk(kwargs):
    return json.loads(kwargs["messages"][0]["content"])["chunks"][0]


def _good_match(kwargs):
    chunk = _chunk(kwargs)
    items = []
    for seg in chunk["segments"]:
        cue = next(c for c in chunk["cues"] if c["start_ms"] < seg["end_ms"] and c["end_ms"] > seg["start_ms"])
        items.append(
            {
                "segment_id": seg["segment_id"],
                "verdict": "match",
                "best_span": None,
                "reason": "符合",
                "evidence_cue_ids": [cue["id"]],
                "confidence": 0.9,
            }
        )
    return _message(json.dumps({"task": "match", "items": items}))


def _segment_ids(calls):
    return [s["segment_id"] for _, kwargs in calls for s in _chunk(kwargs)["segments"]]


def test_success_sends_structured_request_per_unit(fake_sdk, project, example_cues):
    fake_sdk.reply = _good_match
    events = []
    report = llm.run_task(project, example_cues, LlmTask.MATCH, on_progress=events.append)

    assert len(fake_sdk.calls) > 1
    assert [s.target_id for s in report.accepted] == _segment_ids(fake_sdk.calls)
    assert [s.id for s in report.accepted][:2] == ["SG001", "SG002"]
    assert not report.rejected
    assert events[0].fraction == 0 and events[-1].fraction == 1
    endpoint, kwargs = fake_sdk.calls[0]
    assert endpoint == "beta" and kwargs["fallbacks"] == "default" and kwargs["betas"] == [llm.FALLBACK_BETA]
    assert kwargs["model"] == project.settings.llm.model
    assert kwargs["output_config"]["effort"] == project.settings.llm.effort
    assert kwargs["output_config"]["format"]["type"] == "json_schema"
    sent = sum(
        len(k["system"]) + len(k["messages"][0]["content"]) + len(json.dumps(k["output_config"]["format"]["schema"], ensure_ascii=False))
        for _, k in fake_sdk.calls
    )
    assert llm.estimate_chars(project, example_cues, LlmTask.MATCH) == sent


def test_model_argument_overrides_settings(fake_sdk, project, example_cues):
    llm.run_task(project, example_cues, LlmTask.MATCH, model="test-model")
    assert {k["model"] for _, k in fake_sdk.calls} == {"test-model"}


@pytest.mark.parametrize(
    "message",
    [
        _message(None, "refusal"),
        _message('{"task": "match", "items": [', "max_tokens"),
        _message("{}", "schema_enforcement_failed"),
        _message("不是 JSON"),
        _message('{"task": "typos", "items": []}'),
        _message(None),
    ],
    ids=["refusal", "max_tokens", "schema_stop", "bad_json", "wrong_shape", "empty"],
)
def test_failures_become_undetermined_without_retry(fake_sdk, project, example_cues, message):
    fake_sdk.reply = lambda kwargs: message
    report = llm.run_task(project, example_cues, LlmTask.MATCH)

    targets = _segment_ids(fake_sdk.calls)
    assert not report.accepted
    assert not report.rejected
    assert [r.id for r in report.undetermined] == targets
    assert all(r.reason.startswith(UNDETERMINED) for r in report.undetermined)
    assert len(fake_sdk.calls) == len({_chunk(k)["unit_id"] for _, k in fake_sdk.calls})


def test_one_failed_unit_does_not_stop_others(fake_sdk, project, example_cues):
    def reply(kwargs):
        if _chunk(kwargs)["unit_id"] == "U02":
            return APIConnectionError("連線中斷")
        return _good_match(kwargs)

    fake_sdk.reply = reply
    report = llm.run_task(project, example_cues, LlmTask.MATCH)
    assert report.accepted
    assert report.undetermined and all("連線中斷" in r.reason for r in report.undetermined)


def test_ids_outside_the_request_are_rejected(fake_sdk, project, example_cues):
    def reply(kwargs):
        item = {
            "segment_id": "S0001",  # 已鎖定，從未送出
            "verdict": "match",
            "best_span": None,
            "reason": "x",
            "evidence_cue_ids": ["C0001"],
            "confidence": 0.5,
        }
        return _message(json.dumps({"task": "match", "items": [item]}))

    fake_sdk.reply = reply
    report = llm.run_task(project, example_cues, LlmTask.MATCH)
    assert not report.accepted
    assert report.skipped_locked == ["S0001"]


def test_match_rejects_segment_from_another_chunk(fake_sdk, project, example_cues):
    def reply(kwargs):
        items = []
        if _chunk(kwargs)["unit_id"] == "U01":
            items.append({
                "segment_id": "S0006",  # U02 未鎖定段落
                "verdict": "match",
                "best_span": None,
                "reason": "內容符合",
                "evidence_cue_ids": ["C0110"],
                "confidence": 0.9,
            })
        return _message(json.dumps({"task": "match", "items": items}))

    fake_sdk.reply = reply
    report = llm.run_task(project, example_cues, LlmTask.MATCH)
    assert not report.accepted
    assert [(r.id, r.field) for r in report.rejected] == [("S0006", "segment_id")]


def test_json_split_by_mid_stream_fallback(fake_sdk, project, example_cues):
    def reply(kwargs):
        message = _message('{"task": "match", ')
        message.content += [types.SimpleNamespace(type="fallback"), types.SimpleNamespace(type="text", text='"items": []}')]
        return message

    fake_sdk.reply = reply
    assert not llm.run_task(project, example_cues, LlmTask.MATCH).rejected


def test_fallback_not_supported_retries_without_it(fake_sdk, project, example_cues):
    def reply(kwargs):
        if "fallbacks" in kwargs:
            return BadRequestError("fallbacks is not supported for this model")
        return _good_match(kwargs)

    fake_sdk.reply = reply
    report = llm.run_task(project, example_cues, LlmTask.MATCH)
    assert report.accepted and not report.rejected
    assert [e for e, _ in fake_sdk.calls].count("beta") == 1


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (AuthenticationError("401"), "金鑰"),
        (BadRequestError("model: not found"), "模型設定"),
        (TypeError('"Could not resolve authentication method."'), "ANTHROPIC_API_KEY"),
        (TypeError("stream() got an unexpected keyword argument 'output_config'"), "版本過舊"),
    ],
    ids=["auth", "bad_model", "no_key", "old_sdk"],
)
def test_configuration_errors_raise_unavailable(fake_sdk, project, example_cues, error, text):
    fake_sdk.reply = lambda kwargs: error
    with pytest.raises(llm.LlmUnavailable, match=text):
        llm.run_task(project, example_cues, LlmTask.MATCH)
    assert len(fake_sdk.calls) == 1


def test_very_old_sdk_without_streaming(fake_sdk, project, example_cues):
    class Anthropic:
        def __init__(self):
            self.messages = object()
            self.beta = types.SimpleNamespace(messages=object())

    fake_sdk.Anthropic = Anthropic
    with pytest.raises(llm.LlmUnavailable, match="版本過舊"):
        llm.run_task(project, example_cues, LlmTask.MATCH)


def test_disabled_by_default(fake_sdk, example_project, example_cues):
    assert example_project.settings.llm.api_enabled is False
    with pytest.raises(llm.LlmUnavailable, match="未啟用"):
        llm.run_task(example_project, example_cues, LlmTask.MATCH)
    assert not fake_sdk.calls


def test_without_sdk(monkeypatch, project, example_cues, tmp_path):
    monkeypatch.setitem(sys.modules, "anthropic", None)  # import anthropic 會失敗
    assert llm.sdk_available() is False
    with pytest.raises(llm.LlmUnavailable, match="smartcut\\[llm\\]"):
        llm.run_task(project, example_cues, LlmTask.MATCH)
    # 其他功能照常
    assert llm.estimate_chars(project, example_cues, LlmTask.TYPOS) > 0


def test_cancel_before_start(fake_sdk, project, example_cues):
    cancel = CancelToken()
    cancel.cancel()
    with pytest.raises(Cancelled):
        llm.run_task(project, example_cues, LlmTask.MATCH, cancel=cancel)
    assert not fake_sdk.calls


def test_cancel_while_waiting_for_model(fake_sdk, project, example_cues):
    cancel = CancelToken()
    fake_sdk.block = threading.Event()
    canceller = threading.Thread(target=lambda: (fake_sdk.block.wait(5), cancel.cancel()))
    canceller.start()
    with pytest.raises(Cancelled):
        llm.run_task(project, example_cues, LlmTask.MATCH, cancel=cancel)
    canceller.join()
    assert len(fake_sdk.calls) == 1 and fake_sdk.streams[0].closed.is_set()


def test_runs_with_cancel_token_not_cancelled(fake_sdk, project, example_cues):
    fake_sdk.reply = _good_match
    assert llm.run_task(project, example_cues, LlmTask.MATCH, cancel=CancelToken()).accepted
