"""編輯端點：每個修改專案的端點都回 EditResponse。"""

from __future__ import annotations

import csv
import io
from contextlib import contextmanager

import pytest

from smartcut.core import cutlist as cutlist_mod
from smartcut.core.audio_scan import _store_silence
from smartcut.core.cache import cache_for
from smartcut.core.glossary import load_typo_dict
from smartcut.core.llm.schema import CUES_KEY, cue_signature
from smartcut.core.models import Cue, EditResponse, ReviewState, SilenceSettings, Span, Suggestion, TypoCandidate
from smartcut.core.snap import build_groups, snap_span
from smartcut.core.srt import write_srt
from test_server_support import (  # noqa: F401
    client,
    example,
    facade,
    fake_core,
    make_client,
    opened,
    project_path,
)


def _ok(response, status: int = 200) -> dict:
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"item", "estimates", "reanalyze_needed"}
    EditResponse.model_validate(body)
    assert set(body["estimates"]) == {"unit_clips", "axis_clips", "condensed", "highlights"}
    return body


def _project(api) -> dict:
    return api.get("/api/project").json()


def _by_id(items: list[dict], item_id: str) -> dict:
    return next(i for i in items if i["id"] == item_id)


def _groups():
    return build_groups([Cue.model_validate(c) for c in example("cues.example.json")])


def _issues(api, code: str) -> list[str]:
    return [ref for i in _project(api)["cutlist"]["issues"] if i["code"] == code for ref in i["refs"]]


# ---------------------------------------------------------------------------
# 大綱
# ---------------------------------------------------------------------------


def test_patch_outline_title(opened):  # noqa: F811
    for node_id in ("A01", "U01", "U01-01"):
        body = _ok(opened.patch(f"/api/outline/nodes/{node_id}", json={"title": "新標題"}))
        assert body["item"]["id"] == node_id and body["item"]["title"] == "新標題" and body["item"]["edited"] is True
        assert body["reanalyze_needed"] is False


def test_patch_outline_time_without_silence_cache(opened):  # noqa: F811
    body = _ok(opened.patch("/api/outline/nodes/U01", json={"range": {"start_ms": 38000, "end_ms": 90000}}))
    assert body["reanalyze_needed"] is True
    assert body["item"]["range"]["end_ms"] == 90000


def test_patch_outline_time_rebuilds_from_cached_silences(opened, project_path):  # noqa: F811
    from smartcut.core.audio_scan import _store_silence
    from smartcut.core.cache import cache_for
    from smartcut.core.models import SilenceSettings, Span

    video = project_path.parent.parent / "小法課程.mp4"
    _store_silence(cache_for(video), SilenceSettings(), [Span(start_ms=0, end_ms=3000)])
    item = _project(opened)["outline"]["units"][0]["items"][0]
    body = _ok(opened.patch(f"/api/outline/nodes/{item['id']}", json={"ranges": item["ranges"]}))
    assert body["reanalyze_needed"] is False
    assert _project(opened)["cutlist"]["params_hash"] == "rebuilt-1"


def test_patch_axis_unit_nos_without_silence_cache(opened):  # noqa: F811
    body = _ok(opened.patch("/api/outline/nodes/A01", json={"unit_nos": [1, 4]}))
    assert body["reanalyze_needed"] is True
    assert body["item"]["unit_nos"] == [1, 4]


def test_patch_axis_unit_nos_rebuilds_segment_axis_ids(facade, project_path):  # noqa: F811
    from smartcut.core.audio_scan import _store_silence
    from smartcut.core.cache import cache_for
    from smartcut.core.models import SilenceSettings, Span

    video = project_path.parent.parent / "小法課程.mp4"
    _store_silence(cache_for(video), SilenceSettings(), [Span(start_ms=0, end_ms=3000)])
    with make_client(facade) as api:
        assert api.post("/api/project/open", json={"path": str(project_path)}).status_code == 200
        before_u09 = [s for s in _project(api)["cutlist"]["segments"] if s["unit_id"] == "U09"]
        assert before_u09 and any("A01" in s["axis_ids"] for s in before_u09)

        body = _ok(api.patch("/api/outline/nodes/A01", json={"unit_nos": [1, 4]}))
        assert body["reanalyze_needed"] is False
        assert body["item"]["unit_nos"] == [1, 4]

        segments = _project(api)["cutlist"]["segments"]
        after_u09 = [s for s in segments if s["unit_id"] == "U09"]
        after_u04 = [s for s in segments if s["unit_id"] == "U04"]
        assert after_u09 and all("A01" not in s["axis_ids"] for s in after_u09)
        assert any("A01" in s["axis_ids"] for s in after_u04)


@pytest.mark.parametrize(
    ("node_id", "patch", "status"),
    [
        ("U99", {"title": "x"}, 404),
        ("A01", {"desc": "x"}, 400),
        ("U01", {"ranges": []}, 400),
        ("U01-01", {"title": None}, 400),
        ("U01", {"range": {"start_ms": 0, "end_ms": 99_000_000}}, 400),
        ("U01", {"nope": 1}, 422),
    ],
)
def test_patch_outline_errors(opened, node_id, patch, status):  # noqa: F811
    assert opened.patch(f"/api/outline/nodes/{node_id}", json=patch).status_code == status


# ---------------------------------------------------------------------------
# 剪輯清單
# ---------------------------------------------------------------------------


def test_patch_segment_user_span(opened):  # noqa: F811
    group = next(g for g in _groups() if g.start_ms > 100_000 and g.end_ms - g.start_ms > 1000)
    inside = group.start_ms + 500
    body = _ok(opened.patch("/api/segments/S0001", json={"user": {"start_ms": inside, "end_ms": inside + 60_000}}))
    segment = body["item"]
    assert segment["locked"] is True and "MID_CUE_MANUAL" in segment["flags"]
    assert segment["cue_ids"][0] == group.cue_ids[0]
    assert "S0001" in _issues(opened, "MID_CUE_MANUAL")

    # 切在句子邊界：旗標和 Issue 消失
    body = _ok(opened.patch("/api/segments/S0001", json={"user": {"start_ms": group.start_ms, "end_ms": group.end_ms}}))
    assert "MID_CUE_MANUAL" not in body["item"]["flags"] and "S0001" not in _issues(opened, "MID_CUE_MANUAL")

    # 明確送 null：清除手動調整
    body = _ok(opened.patch("/api/segments/S0001", json={"user": None}))
    assert body["item"]["user"] is None and body["item"]["locked"] is False


def test_patch_segment_verdict_and_note(opened):  # noqa: F811
    assert "S0017" in _issues(opened, "MISMATCH_SUSPECT")
    body = _ok(opened.patch("/api/segments/S0017", json={"verdict": "match", "note": "聽過了"}))
    assert body["item"]["match"]["method"] == "user" and body["item"]["match"]["verdict"] == "match"
    assert body["item"]["note"] == "聽過了" and body["item"]["user"] is None
    assert not {"MISMATCH_SUSPECT", "PENDING_REVIEW"} & set(body["item"]["flags"])
    assert "S0017" not in _issues(opened, "MISMATCH_SUSPECT")


def test_patch_segment_errors(opened):  # noqa: F811
    for patch, status in (
        ({"user": {"start_ms": 5, "end_ms": 5}}, 400),
        ({"user": {"start_ms": 5, "end_ms": 9_000_000_000}}, 400),
        ({"note": None}, 400),
        ({"user": {"start_ms": 9, "end_ms": 1}}, 422),
    ):
        assert opened.patch("/api/segments/S0001", json=patch).status_code == status, patch
    assert opened.patch("/api/segments/S9999", json={"note": "x"}).status_code == 404


def test_patch_gap(opened):  # noqa: F811
    gap = next(g for g in _project(opened)["cutlist"]["gaps"] if g["decision"] == "pending")
    assert gap["id"] in _issues(opened, "GAP_PENDING")
    body = _ok(opened.patch(f"/api/gaps/{gap['id']}", json={"decision": "delete"}))
    assert body["item"]["decision"] == "delete" and gap["id"] not in _issues(opened, "GAP_PENDING")
    _ok(opened.patch(f"/api/gaps/{gap['id']}", json={"decision": "pending"}))
    assert _issues(opened, "GAP_PENDING").count(gap["id"]) == 1
    assert opened.patch("/api/gaps/G999", json={"decision": "delete"}).status_code == 404
    assert opened.patch(f"/api/gaps/{gap['id']}", json={}).status_code == 422


def test_patch_removal(opened):  # noqa: F811
    group = _groups()[10]
    span = {"start_ms": group.start_ms, "end_ms": group.end_ms}
    body = _ok(opened.patch("/api/removals/R0001", json={"decision": "reject", "span": span, "reason": "改過"}))
    item = body["item"]
    assert (item["decision"], item["span"], item["reason"]) == ("reject", span, "改過")
    assert item["cue_ids"] == group.cue_ids and item["removed_text"]
    assert opened.patch("/api/removals/R0001", json={"span": None}).status_code == 400
    assert opened.patch("/api/removals/R9999", json={}).status_code == 404


def test_add_removal(opened):  # noqa: F811
    group = _groups()[20]
    span = {"start_ms": group.start_ms, "end_ms": group.end_ms}
    body = _ok(opened.post("/api/removals", json={"span": span}), 201)
    item = body["item"]
    assert (item["kind"], item["source"], item["decision"], item["reason"]) == ("manual", "user", "apply", "手動刪除")
    assert item["cue_ids"] == group.cue_ids
    assert _by_id(_project(opened)["cutlist"]["removals"], item["id"]) == item
    assert opened.post("/api/removals", json={"span": {"start_ms": 1, "end_ms": 1}}).status_code == 400
    assert opened.post("/api/removals", json={"span": span, "kind": "silence"}).status_code == 422


def _batch_ops(project: dict) -> list[dict]:
    segments, removals = project["cutlist"]["segments"], project["cutlist"]["removals"]
    start = segments[2]["snapped"]["start_ms"]
    user = {"start_ms": start + 700, "end_ms": segments[2]["snapped"]["end_ms"]}
    return [
        *({"kind": "gap", "target_id": g["id"], "patch": {"decision": "delete"}} for g in project["cutlist"]["gaps"]),
        *({"kind": "removal", "target_id": r["id"], "patch": {"decision": "apply"}} for r in removals),
        *({"kind": "segment", "target_id": s["id"], "patch": {"verdict": "match"}} for s in segments),
        {"kind": "segment", "target_id": segments[2]["id"], "patch": {"user": user}},
        {"kind": "removal_add", "create": {"span": {"start_ms": 1000, "end_ms": 5000}}},
        {"kind": "removal", "target_id": removals[0]["id"], "patch": {"span": removals[0]["span"], "reason": "改過"}},
    ]


def test_batch_edit_equals_single_edits(opened):  # noqa: F811
    before = _project(opened)
    ops = _batch_ops(before)
    body = _ok(opened.post("/api/cutlist/batch", json={"ops": ops}))
    batched = _project(opened)["cutlist"]
    assert body["item"] == batched != before["cutlist"]

    # 還原後逐一送出，結果要完全相同
    server = opened.app.state.server
    with server.lock:
        server.commit(type(server.require()).model_validate(before))
    paths = {"gap": "gaps", "removal": "removals", "segment": "segments"}
    for op in ops:
        if op["kind"] == "removal_add":
            _ok(opened.post("/api/removals", json=op["create"]), 201)
        else:
            _ok(opened.patch(f"/api/{paths[op['kind']]}/{op['target_id']}", json=op["patch"]))
    # 逐一送出時中途也會重算字幕與空檔，Issue 的編號與順序不同，內容要相同
    def content(cutlist: dict) -> dict:
        issues = sorted(({**i, "id": ""} for i in cutlist["issues"]), key=str)
        return {**cutlist, "issues": issues}

    assert content(_project(opened)["cutlist"]) == content(batched)


@pytest.mark.parametrize(
    ("bad", "status"),
    [
        ({"kind": "gap", "target_id": "G999", "patch": {"decision": "delete"}}, 404),
        ({"kind": "removal", "target_id": "R0001", "patch": {"decision": None}}, 400),
        ({"kind": "segment", "target_id": "S0001", "patch": {"user": {"start_ms": 5, "end_ms": 5}}}, 400),
        ({"kind": "unknown", "target_id": "S0001", "patch": {}}, 422),
    ],
)
def test_batch_edit_is_all_or_nothing(opened, bad, status):  # noqa: F811
    before = _project(opened)
    good = {"kind": "gap", "target_id": before["cutlist"]["gaps"][0]["id"], "patch": {"decision": "delete"}}
    assert opened.post("/api/cutlist/batch", json={"ops": [good, bad]}).status_code == status
    assert opened.post("/api/cutlist/batch", json={"ops": []}).status_code == 422
    assert _project(opened)["cutlist"] == before["cutlist"]


# ---------------------------------------------------------------------------
# 勾選、精華、錯字
# ---------------------------------------------------------------------------


def test_put_selections(opened):  # noqa: F811
    before = opened.get("/api/estimates").json()["condensed"]["total_ms"]
    body = _ok(opened.put("/api/selections/condensed", json={"U01": False}))
    assert body["item"]["condensed"] == {"U01": False}
    assert body["estimates"]["condensed"]["total_ms"] < before
    body = _ok(opened.put("/api/selections/condensed", json={}))
    assert body["item"]["condensed"] == {}
    assert opened.put("/api/selections/nope", json={}).status_code == 400
    assert opened.put("/api/selections/condensed", json={"U01": "maybe"}).status_code == 422


def test_patch_highlight(opened):  # noqa: F811
    state = _project(opened)["highlights"]
    candidate = next(c for c in state["candidates"] if not c["selected"])
    body = _ok(opened.patch(f"/api/highlights/{candidate['id']}", json={"selected": True}))
    assert body["item"]["selected"] is True
    assert _project(opened)["highlights"]["order"][-1] == candidate["id"]
    group = _groups()[30]
    span = {"start_ms": group.start_ms, "end_ms": group.end_ms}
    body = _ok(opened.patch(f"/api/highlights/{candidate['id']}", json={"user": span, "selected": False}))
    assert body["item"]["user"] == span and body["item"]["cue_ids"] == [group.cue_ids[0], group.cue_ids[-1]]
    assert candidate["id"] not in _project(opened)["highlights"]["order"]
    assert _ok(opened.patch(f"/api/highlights/{candidate['id']}", json={"user": None}))["item"]["user"] is None
    assert opened.patch("/api/highlights/H999", json={}).status_code == 404


def test_put_highlight_order_returns_edit_response(opened):  # noqa: F811
    order = list(reversed(_project(opened)["highlights"]["order"]))
    body = _ok(opened.put("/api/highlights/order", json={"order": order}))
    assert body["item"]["order"] == order and body["item"]["candidates"]
    assert opened.put("/api/highlights/order", json={"order": ["H999"]}).status_code == 404
    assert opened.put("/api/highlights/order", json={"order": order[:1] * 2}).status_code == 400


def test_regenerate_highlights_returns_edit_response(opened):  # noqa: F811
    first, second = _project(opened)["highlights"]["candidates"][:2]
    span = {"start_ms": first["span"]["start_ms"], "end_ms": first["span"]["end_ms"] - 100}
    opened.patch(f"/api/highlights/{first['id']}", json={"user": span})
    body = _ok(opened.post("/api/highlights/regenerate"))
    ids = [c["id"] for c in body["item"]["candidates"]]
    assert first["id"] in ids and second["id"] not in ids  # 調整過的保留，其他換新
    assert len(ids) == len(set(ids))
    fresh = [c for c in body["item"]["candidates"] if c["reason"] == "新產生"]
    before = {c["id"] for c in example("project.example.json")["highlights"]["candidates"]}
    assert len(fresh) == 1 and fresh[0]["id"] not in before
    assert set(body["item"]["order"]) <= set(ids)
    # 再按一次：同範圍的候選沿用 ID
    again = _ok(opened.post("/api/highlights/regenerate"))["item"]
    assert [c["id"] for c in again["candidates"]] == ids


def _pending_typo(api) -> dict:
    return next(t for t in _project(api)["typos"] if t["decision"] == "pending")


def test_patch_typo_and_add_to_dict(opened):  # noqa: F811
    typo = _pending_typo(opened)
    assert load_typo_dict().get(typo["original"]) != "正字詞"
    patch = {"decision": "fixed", "fixed_text": "正字詞", "add_to_dict": True}
    body = _ok(opened.patch(f"/api/typos/{typo['id']}", json=patch))
    assert (body["item"]["decision"], body["item"]["fixed_text"]) == ("fixed", "正字詞")
    assert load_typo_dict()[typo["original"]] == "正字詞"

    body = _ok(opened.patch(f"/api/typos/{typo['id']}", json={"decision": "ignored", "add_to_dict": True}))
    assert body["item"]["fixed_text"] is None
    body = _ok(opened.patch(f"/api/typos/{typo['id']}", json={"decision": "fixed"}))
    assert body["item"]["fixed_text"] == typo["suggestion"]
    assert opened.patch("/api/typos/T999", json={"decision": "fixed"}).status_code == 404


# ---------------------------------------------------------------------------
# 設定與輸出
# ---------------------------------------------------------------------------


def test_put_settings(opened):  # noqa: F811
    settings = _project(opened)["settings"]
    settings["title_track"]["first_n_ms"] = 3000
    assert _ok(opened.put("/api/settings", json=settings))["reanalyze_needed"] is False
    settings["silence"]["noise_db"] = -40
    body = _ok(opened.put("/api/settings", json=settings))
    assert body["reanalyze_needed"] is True and body["item"]["silence"]["noise_db"] == -40
    settings["heuristics"]["repeat_sim"] = 0.9
    assert _ok(opened.put("/api/settings", json=settings))["reanalyze_needed"] is True
    settings["silence"]["typo"] = 1
    assert opened.put("/api/settings", json=settings).status_code == 422


def test_put_outputs_and_student(opened):  # noqa: F811
    outputs = _project(opened)["outputs"]
    outputs["ass"] = True
    assert _ok(opened.put("/api/outputs", json=outputs))["item"]["ass"] is True
    student = _project(opened)["student"]
    student["mode"] = "cut"
    assert _ok(opened.put("/api/student", json=student))["item"]["mode"] == "cut"
    assert _project(opened)["student"]["mode"] == "cut"
    assert opened.put("/api/student", json={"mode": "x"}).status_code == 422


# ---------------------------------------------------------------------------
# 建議
# ---------------------------------------------------------------------------


def _signed(state, payload: dict, evidence: list[str]) -> dict:
    return {**payload, CUES_KEY: cue_signature(state.load_cues(), evidence, payload)}


def _sign_sample(api) -> None:
    """範例專案的建議沒有簽章：補上和目前字幕相符的。"""
    state = api.app.state.server
    project = state.draft()
    for suggestion in project.suggestions:
        suggestion.payload = _signed(state, suggestion.payload, suggestion.evidence_cue_ids)
    state.commit(project)


def _add_suggestion(api, *, sign: bool = True, **values) -> str:
    state = api.app.state.server
    if sign:
        values["payload"] = _signed(state, values["payload"], values.get("evidence_cue_ids", []))
    suggestion = Suggestion.model_validate({"id": "SG900", "source": "llm", **values})
    project = state.require()
    state.commit(project.model_copy(update={"suggestions": [*project.suggestions, suggestion]}))
    return suggestion.id


def test_accept_match_suggestion(opened):  # noqa: F811
    _sign_sample(opened)
    suggestion = next(s for s in _project(opened)["suggestions"] if s["task"] == "match")
    body = _ok(opened.post(f"/api/suggestions/{suggestion['id']}/accept"))
    assert body["item"]["status"] == "accepted"
    segment = _by_id(_project(opened)["cutlist"]["segments"], suggestion["target_id"])
    assert segment["match"]["method"] == "llm" and segment["match"]["verdict"] == suggestion["payload"]["verdict"]
    assert segment["match"]["suggestion_id"] == suggestion["id"]
    _ok(opened.post(f"/api/suggestions/{suggestion['id']}/accept"))  # 重複接受沒有副作用
    response = opened.post(f"/api/suggestions/{suggestion['id']}/reject")
    assert response.status_code == 409


def test_accept_match_on_locked_segment(opened):  # noqa: F811
    _sign_sample(opened)
    suggestion = next(s for s in _project(opened)["suggestions"] if s["task"] == "match")
    opened.patch(f"/api/segments/{suggestion['target_id']}", json={"locked": True})
    response = opened.post(f"/api/suggestions/{suggestion['id']}/accept")
    assert response.status_code == 409 and response.json()["detail"]["code"] == "CONFLICT"
    assert _by_id(_project(opened)["suggestions"], suggestion["id"])["status"] == "open"


def test_accept_typo_suggestion(opened):  # noqa: F811
    _sign_sample(opened)
    suggestion = next(s for s in _project(opened)["suggestions"] if s["task"] == "typo")
    _ok(opened.post(f"/api/suggestions/{suggestion['id']}/accept"))
    typo = _by_id(_project(opened)["typos"], suggestion["target_id"])
    assert typo["decision"] == "fixed" and typo["fixed_text"] == suggestion["payload"]["suggestion"]


def test_accept_typo_on_cue_disfluency_and_highlight(opened):  # noqa: F811
    cues = example("cues.example.json")
    cue = cues[100]
    payload = {"suggestion": "改", "char_start": 0, "char_end": 1, "original": cue["text"][0], "reason": "r"}
    sid = _add_suggestion(opened, task="typo", target_id=cue["id"], payload=payload)
    count = len(_project(opened)["typos"])
    _ok(opened.post(f"/api/suggestions/{sid}/accept"))
    typos = _project(opened)["typos"]
    assert len(typos) == count + 1 and typos[-1]["cue_id"] == cue["id"] and typos[-1]["source"] == "llm"

    group = _groups()[40]
    span = {"start_ms": group.start_ms, "end_ms": group.end_ms}
    state = opened.app.state.server
    state.commit(state.require().model_copy(update={"suggestions": []}))
    sid = _add_suggestion(opened, task="disfluency", target_id=group.cue_ids[0],
                          payload={"kind": "restart", "span": span, "reason": "口誤"})  # fmt: skip
    before = len(_project(opened)["cutlist"]["removals"])
    _ok(opened.post(f"/api/suggestions/{sid}/accept"))
    removals = _project(opened)["cutlist"]["removals"]
    added = next(r for r in removals if r["span"] == span and r["source"] == "llm")
    assert len(removals) == before + 1 and added["decision"] == "apply" and added["cue_ids"] == group.cue_ids
    assert removals == sorted(removals, key=lambda r: (r["span"]["start_ms"], r["id"]))

    state.commit(state.require().model_copy(update={"suggestions": []}))
    sid = _add_suggestion(opened, task="highlight", target_id="U01",
                          payload={"span": span, "reason": "精彩", "score": 0.9})  # fmt: skip
    _ok(opened.post(f"/api/suggestions/{sid}/accept"))
    highlights = _project(opened)["highlights"]
    new = highlights["candidates"][-1]
    assert new["source"] == "llm" and new["selected"] and highlights["order"][-1] == new["id"]


def test_old_suggestion_does_not_override_user_decisions(opened):  # noqa: F811
    """建議產生之後使用者才做的決定，接受舊建議時不能被推翻。"""
    state = opened.app.state.server
    project = state.draft()
    removal = next(r for r in project.cutlist.removals if r.kind != "silence")
    removal.decision = "reject"
    silence = next(r for r in project.cutlist.removals if r.kind == "silence" and r.decision == "pending")
    untouched = next(
        r for r in project.cutlist.removals
        if r.kind in ("restart", "repeat", "offtopic")
        and r.decision == "pending"
        and r.source != "user"
        and r.span.start_ms > removal.span.end_ms
    )
    typo = project.typos[0]
    typo.decision, typo.fixed_text = "ignored", None
    segment = next(s for s in project.cutlist.segments if not s.locked)
    segment.match.method = "user"
    project.suggestions = []
    state.commit(project)
    span = removal.span.model_dump()
    cut = {"kind": "restart", "span": span, "reason": "r"}
    fix = {
        "suggestion": "改",
        "char_start": typo.char_start,
        "char_end": typo.char_end,
        "original": typo.original,
        "reason": "r",
    }
    for task, target, payload in (
        ("disfluency", removal.id, cut),
        ("disfluency", removal.cue_ids[0], cut),
        ("disfluency", silence.id, {**cut, "span": silence.span.model_dump()}),  # 修復前匯入、指到靜音候選的建議
        ("disfluency", untouched.id, {**cut, "span": {"start_ms": 0, "end_ms": 1000}}),  # 時間對不上的候選
        ("typo", typo.id, fix),
        ("typo", typo.cue_id, fix),
        ("match", segment.id, {"verdict": "match", "reason": "r"}),
    ):
        state.commit(state.require().model_copy(update={"suggestions": []}))
        sid = _add_suggestion(opened, task=task, target_id=target, payload=payload)
        before = _project(opened)
        response = opened.post(f"/api/suggestions/{sid}/accept")
        assert response.status_code == 409 and response.json()["detail"]["code"] == "CONFLICT", (task, target)
        assert _project(opened) == before


def test_reject_suggestion(opened):  # noqa: F811
    suggestion = _project(opened)["suggestions"][0]
    body = _ok(opened.post(f"/api/suggestions/{suggestion['id']}/reject"))
    assert body["item"]["status"] == "rejected"
    assert opened.post(f"/api/suggestions/{suggestion['id']}/accept").status_code == 409  # 拒絕過的不能再套用
    for action in ("accept", "reject"):
        assert opened.post(f"/api/suggestions/SG999/{action}").status_code == 404


# ---------------------------------------------------------------------------
# 預估、規劃、確認
# ---------------------------------------------------------------------------


def test_estimates_and_plan(opened):  # noqa: F811
    estimates = opened.get("/api/estimates").json()
    assert estimates["condensed"]["count"] == 1 and estimates["condensed"]["total_ms"] > 0
    plan = opened.get("/api/plan").json()
    assert [s["key"] for s in plan] == [s["key"] for s in example("render_specs.example.json")]


def test_review_and_confirm(opened):  # noqa: F811
    review = opened.get("/api/review").json()
    assert review["up_to_date"] is False and review["confirmed_hash"] is None
    assert review["pending"]["gaps"] == 1 and review["pending"]["suggestions"] == 2
    assert review["pending"]["typos"] > 0 and review["pending"]["mid_cue_manual"] == 1
    assert review["pending"]["issues"] > 0 and review["pending"]["removals"] > 0

    response = opened.post("/api/confirm", json={"hash": "0" * 40})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "HASH_MISMATCH"
    confirmed = opened.post("/api/confirm", json={"hash": review["current_hash"]}).json()
    assert confirmed["up_to_date"] is True and confirmed["confirmed_at"]
    assert _project(opened)["review"]["confirmed_hash"] == review["current_hash"]

    _ok(opened.put("/api/selections/unit_clips", json={"U01": False}))
    assert opened.get("/api/review").json()["up_to_date"] is False
    assert opened.post("/api/confirm", json={}).status_code == 422


@pytest.mark.parametrize(
    ("method", "url", "body"),
    [
        ("patch", "/api/outline/nodes/U01", {"title": "x"}),
        ("patch", "/api/segments/S0001", {}),
        ("patch", "/api/gaps/G001", {"decision": "delete"}),
        ("patch", "/api/removals/R0001", {}),
        ("post", "/api/removals", {"span": {"start_ms": 0, "end_ms": 10}}),
        ("put", "/api/selections/condensed", {}),
        ("patch", "/api/highlights/H001", {}),
        ("put", "/api/highlights/order", {"order": []}),
        ("post", "/api/highlights/regenerate", None),
        ("patch", "/api/typos/T001", {"decision": "ignored"}),
        ("put", "/api/settings", {}),
        ("put", "/api/outputs", {}),
        ("put", "/api/student", {}),
        ("post", "/api/suggestions/SG001/accept", None),
        ("post", "/api/suggestions/SG001/reject", None),
        ("get", "/api/estimates", None),
        ("get", "/api/plan", None),
        ("get", "/api/review", None),
        ("post", "/api/confirm", {"hash": "x"}),
    ],
)
def test_edit_without_project(client, method, url, body):  # noqa: F811
    response = client.request(method.upper(), url, json=body)
    assert response.status_code == 404 and response.json()["detail"]["code"] == "NO_PROJECT"


# ---------------------------------------------------------------------------
# 還原切點、字幕讀不到、重疊錯字、確認、接受建議
# ---------------------------------------------------------------------------


def _store_silences(project_path) -> None:
    video = project_path.parent.parent / "小法課程.mp4"
    _store_silence(cache_for(video), SilenceSettings(), [Span(start_ms=0, end_ms=3000)])


@contextmanager
def _real(facade, project_path, *, silences: bool = True):
    """不用 ``fake_core``：真實的 cutlist 與 csvio。"""
    if silences:
        _store_silences(project_path)
    with make_client(facade) as api:
        assert api.post("/api/project/open", json={"path": str(project_path)}).status_code == 200
        yield api


def _segment(api, segment_id: str) -> dict:
    return _by_id(_project(api)["cutlist"]["segments"], segment_id)


def _edit_segment(api, segment_id: str, patch: dict, batch: bool) -> dict:
    if batch:
        op = {"kind": "segment", "target_id": segment_id, "patch": patch}
        return _ok(api.post("/api/cutlist/batch", json={"ops": [op]}))
    return _ok(api.patch(f"/api/segments/{segment_id}", json=patch))


def _set_item_range(api, item_id: str, index: int, span: dict) -> dict:
    item = next(i for u in _project(api)["outline"]["units"] for i in u["items"] if i["id"] == item_id)
    ranges = item["ranges"]
    ranges[index] = span
    return _ok(api.patch(f"/api/outline/nodes/{item_id}", json={"ranges": ranges}))


def _confirmed(api) -> None:
    """假裝剛確認過、不需要重新分析。"""
    state = api.app.state.server
    review = ReviewState(confirmed_at="2026-01-01T00:00:00+08:00", confirmed_hash="x")
    state.commit(state.require().model_copy(update={"reanalyze_needed": False, "review": review}))


def _needs_reanalysis(api) -> tuple[bool, str | None]:
    project = _project(api)
    return project["reanalyze_needed"], project["review"]["confirmed_hash"]


@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize("cache", [True, False])
@pytest.mark.parametrize(
    ("lock", "restore"),
    [({"user": {"start_ms": 141000, "end_ms": 181000}}, {"user": None}), ({"locked": True}, {"locked": False})],
)
def test_restore_after_outline_change_uses_new_time(facade, project_path, lock, restore, cache, batch):  # noqa: F811
    new = {"start_ms": 150000, "end_ms": 170000}
    with _real(facade, project_path, silences=cache) as api:
        _edit_segment(api, "S0004", lock, batch)  # U01-01 的第二段時間
        _set_item_range(api, "U01-01", 1, new)
        old = _segment(api, "S0004")
        assert (old["range_index"], old["outline"]["start_ms"]) == (1, 140000)
        _confirmed(api)

        body = _edit_segment(api, "S0004", restore, batch)
        segment = _segment(api, "S0004")
        assert segment["locked"] is False and segment["user"] is None
        assert body["reanalyze_needed"] is (not cache)
        if cache:
            assert segment["outline"] == new
            assert segment["snapped"] == snap_span(Span(**new), _groups(), 300, 500).model_dump()
        else:
            assert _needs_reanalysis(api) == (True, None)


def test_unlock_keeping_user_span_requires_reanalysis(facade, project_path):  # noqa: F811
    user = {"start_ms": 141000, "end_ms": 181000}
    with _real(facade, project_path) as api:
        _edit_segment(api, "S0004", {"user": user}, False)
        _set_item_range(api, "U01-01", 1, {"start_ms": 150000, "end_ms": 170000})
        assert _edit_segment(api, "S0004", {"locked": False}, False)["reanalyze_needed"] is True
        assert _segment(api, "S0004")["user"] == user


def test_normal_nudge_does_not_rebuild(opened, project_path, monkeypatch):  # noqa: F811
    _store_silences(project_path)
    calls: list[int] = []
    monkeypatch.setattr(cutlist_mod, "build_cutlist", lambda *a, **k: calls.append(1) or k["prev"])
    state = opened.app.state.server
    project = state.draft()
    for item in project.outline.units[0].items:  # 大綱時間只有原文片段不同
        for rng in item.ranges:
            rng.raw = "改過的原文"
    state.commit(project)
    patch = {"user": {"start_ms": 39000, "end_ms": 111000}}
    for batch in (False, True):
        assert _edit_segment(opened, "S0002", patch, batch)["reanalyze_needed"] is False
    assert _edit_segment(opened, "S0002", {"user": None}, False)["reanalyze_needed"] is False
    assert not calls


def test_mixed_batch_rebuild_keeps_other_edits(facade, project_path):  # noqa: F811
    nudge = {"start_ms": 373000, "end_ms": 429000}
    with _real(facade, project_path) as api:
        _edit_segment(api, "S0002", {"user": {"start_ms": 39000, "end_ms": 111000}}, False)
        _set_item_range(api, "U01-02", 0, {"start_ms": 40000, "end_ms": 100000})
        group = _groups()[200]
        manual = _ok(api.post("/api/removals", json={"span": {"start_ms": group.start_ms, "end_ms": group.end_ms}}), 201)
        order = list(reversed(_project(api)["highlights"]["order"]))
        assert len(order) > 1
        _ok(api.put("/api/highlights/order", json={"order": order}))
        state = api.app.state.server
        state.commit(state.require().model_copy(update={"reanalyze_needed": True}))

        before = _project(api)
        cutlist = before["cutlist"]
        removal = next(r for r in cutlist["removals"] if r["span"]["start_ms"] > 400_000 and r["decision"] == "pending")
        gap = next(g for g in cutlist["gaps"] if g["span"]["start_ms"] > 400_000 and g["decision"] == "pending")
        ops = [
            {"kind": "segment", "target_id": "S0002", "patch": {"user": None}},
            {"kind": "segment", "target_id": "S0006", "patch": {"user": nudge}},
            {"kind": "removal", "target_id": removal["id"], "patch": {"decision": "reject"}},
            {"kind": "gap", "target_id": gap["id"], "patch": {"decision": "delete"}},
        ]
        _ok(api.post("/api/cutlist/batch", json={"ops": ops}))
        after = _project(api)
        segments, removals = after["cutlist"]["segments"], after["cutlist"]["removals"]
        assert after["reanalyze_needed"] is True  # 重建成功也不清掉
        assert _by_id(segments, "S0002")["outline"] == {"start_ms": 40000, "end_ms": 100000}
        assert {s["id"] for s in segments} == {s["id"] for s in cutlist["segments"]}
        assert _by_id(segments, "S0001") == _by_id(cutlist["segments"], "S0001")
        assert _by_id(segments, "S0006")["user"] == nudge and _by_id(segments, "S0006")["locked"] is True
        assert _by_id(removals, manual["item"]["id"])["source"] == "user"
        assert _by_id(removals, removal["id"])["decision"] == "reject"
        assert _by_id(after["cutlist"]["gaps"], gap["id"])["decision"] == "delete"
        assert after["highlights"]["order"] == order
        assert {c["id"] for c in after["highlights"]["candidates"] if c["selected"]} == set(order)


def test_edit_without_subtitles_requires_reanalysis(facade, project_path):  # noqa: F811
    srt = project_path.parent.parent / "小法課程.srt"
    with _real(facade, project_path) as api:
        srt.rename(srt.with_suffix(".bak"))
        for batch, segment_id, start in ((False, "S0002", 39000), (True, "S0003", 112000)):
            _confirmed(api)
            user = {"start_ms": start, "end_ms": start + 20000}
            assert _edit_segment(api, segment_id, {"user": user}, batch)["reanalyze_needed"] is True
            assert _segment(api, segment_id)["user"] == user
            assert _needs_reanalysis(api) == (True, None)

        def upload(column: str, value: str, dry_run: int = 0) -> None:
            text = api.get("/api/export/cutlist.csv").content.decode("utf-8-sig")
            reader = csv.DictReader(io.StringIO(text, newline=""))
            rows = list(reader)
            next(r for r in rows if r["id"] == "S0004")[column] = value
            out = io.StringIO(newline="")
            writer = csv.DictWriter(out, reader.fieldnames)
            writer.writeheader()
            writer.writerows(rows)
            url = f"/api/import/cutlist.csv?dry_run={dry_run}"
            report = api.post(url, content=out.getvalue().encode("utf-8-sig")).json()
            assert [c["field"] for c in report["changed"]] == [column] and not report["rejected"], report

        _confirmed(api)
        upload("note", "只改備註")
        upload("start", "00:02:25.000", dry_run=1)
        assert _needs_reanalysis(api) == (False, "x")
        upload("start", "00:02:25.000")
        assert _segment(api, "S0004")["user"]["start_ms"] == 145000
        assert _needs_reanalysis(api) == (True, None)


def test_overlapping_typo_fix_is_rejected(opened):  # noqa: F811
    cue = example("cues.example.json")[100]
    state = opened.app.state.server

    def typo(typo_id: str, start: int, end: int, decision: str) -> TypoCandidate:
        return TypoCandidate(
            id=typo_id, cue_id=cue["id"], char_start=start, char_end=end, original=cue["text"][start:end],
            suggestion="正", reason="r", source="dict", decision=decision,
            fixed_text="正" if decision == "fixed" else None,
        )  # fmt: skip

    def fix(other: str):
        typos = [typo("T901", 0, 2, other), typo("T902", 1, 3, "pending")]
        state.commit(state.require().model_copy(update={"typos": typos}))
        return opened.patch("/api/typos/T902", json={"decision": "fixed", "fixed_text": "乙", "add_to_dict": True})

    response = fix("fixed")
    assert response.status_code == 409 and response.json()["detail"]["code"] == "CONFLICT"
    assert "T901" in response.json()["detail"]["message"]
    assert load_typo_dict().get(cue["text"][1:3]) != "乙"
    assert _by_id(_project(opened)["typos"], "T902")["decision"] == "pending"
    for other in ("ignored", "pending"):
        _ok(fix(other))
    # 只是相鄰：可以
    typos = [typo("T901", 0, 2, "fixed"), typo("T903", 2, 4, "pending")]
    state.commit(state.require().model_copy(update={"typos": typos}))
    _ok(opened.patch("/api/typos/T903", json={"decision": "fixed"}))


def test_confirm_refused_when_file_changed_on_disk(opened, project_path):  # noqa: F811
    current = opened.get("/api/review").json()["current_hash"]
    project_path.write_bytes(project_path.read_bytes() + b"\n")
    response = opened.post("/api/confirm", json={"hash": current})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "PROJECT_CHANGED_ON_DISK"
    assert _project(opened)["review"] == {"confirmed_at": None, "confirmed_hash": None}


def test_accept_highlight_pads_and_sets_item(opened):  # noqa: F811
    groups = _groups()
    i = next(
        i for i in range(1, len(groups) - 1)
        if 50_000 < groups[i].start_ms and groups[i].end_ms < 100_000 and groups[i].end_ms - groups[i].start_ms > 500
        and groups[i].start_ms > groups[i - 1].end_ms
    )  # fmt: skip
    before, group, after = groups[i - 1 : i + 2]
    span = {"start_ms": group.start_ms + 100, "end_ms": group.end_ms - 100}
    sid = _add_suggestion(opened, task="highlight", target_id="U01", payload={"span": span, "reason": "精彩"})
    _ok(opened.post(f"/api/suggestions/{sid}/accept"))
    new = _project(opened)["highlights"]["candidates"][-1]
    assert new["span"] == snap_span(Span(**span), groups, 300, 500).model_dump()
    assert before.end_ms <= new["span"]["start_ms"] < group.start_ms
    assert group.end_ms <= new["span"]["end_ms"] <= after.start_ms
    assert new["cue_ids"] == [group.cue_ids[0], group.cue_ids[-1]] and new["item_id"] == "U01-02"

    count = len(_project(opened)["highlights"]["candidates"])
    sid = _add_suggestion(opened, id="SG901", task="highlight", target_id="U99", payload={"span": span, "reason": "r"})
    response = opened.post(f"/api/suggestions/{sid}/accept")
    assert response.status_code == 409 and response.json()["detail"]["code"] == "CONFLICT"
    assert len(_project(opened)["highlights"]["candidates"]) == count


@pytest.mark.parametrize("review_first", [False, True])
def test_stale_or_unsigned_suggestion_is_rejected(opened, project_path, review_first):  # noqa: F811
    group = _groups()[40]
    span = {"start_ms": group.start_ms, "end_ms": group.end_ms}
    payloads = [
        ("highlight", "U01", {"span": span, "reason": "r"}),
        ("disfluency", group.cue_ids[0], {"kind": "restart", "span": span, "reason": "r"}),
    ]
    state = opened.app.state.server

    def rejected(message: str, *, sign: bool) -> None:
        state.commit(state.require().model_copy(update={"suggestions": []}))
        ids = [
            _add_suggestion(opened, sign=sign, id=f"SG90{n}", task=task, target_id=target, payload=payload)
            for n, (task, target, payload) in enumerate(payloads)
        ]
        if sign:  # 簽章建立之後字幕整個平移 4 秒
            cues = [Cue.model_validate(c) for c in example("cues.example.json")]
            moved = [c.model_copy(update={"start_ms": c.start_ms + 4000, "end_ms": c.end_ms + 4000}) for c in cues]
            write_srt(moved, project_path.parent.parent / "小法課程.srt")
            if review_first:
                assert opened.get("/api/review").status_code == 200
        before = _project(opened)
        for sid in ids:
            response = opened.post(f"/api/suggestions/{sid}/accept")
            assert response.status_code == 409 and response.json()["detail"]["code"] == "CONFLICT", response.text
            assert message in response.json()["detail"]["message"]
        after = _project(opened)
        for key in ("cutlist", "highlights", "typos", "suggestions"):
            assert after[key] == before[key], key

    rejected("舊的字幕", sign=True)
    rejected("舊版匯入", sign=False)


def test_reset_llm_removal_survives_reanalysis(facade, project_path):  # noqa: F811
    with _real(facade, project_path) as api:
        removal = next(
            r for r in _project(api)["cutlist"]["removals"]
            if r["kind"] in ("restart", "repeat", "offtopic") and r["decision"] == "pending" and r["source"] != "user"
        )  # fmt: skip
        following = next(g for g in _groups() if g.start_ms >= removal["span"]["end_ms"])
        span = {"start_ms": removal["span"]["start_ms"], "end_ms": following.end_ms}
        payload = {"kind": removal["kind"], "span": span, "reason": "口誤"}
        sid = _add_suggestion(api, task="disfluency", target_id=removal["id"], payload=payload)
        _ok(api.post(f"/api/suggestions/{sid}/accept"))
        _ok(api.patch(f"/api/removals/{removal['id']}", json={"decision": "pending"}))
        assert _set_item_range(api, "U01-02", 0, {"start_ms": 40000, "end_ms": 100000})["reanalyze_needed"] is False
        kept = _by_id(_project(api)["cutlist"]["removals"], removal["id"])
        assert (kept["span"], kept["source"], kept["decision"]) == (span, "llm", "pending")
