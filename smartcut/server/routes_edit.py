"""編輯端點（T24 擁有）：outline nodes、segments、gaps、removals、selections、highlights、typos、
settings、outputs、student、suggestions、plan、review、confirm。規格見 docs/api.md「編輯」。

所有端點在分析工作執行中回 409；所有修改專案的端點都回 ``EditResponse``（docs/api.md 1.2）。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from fastapi import APIRouter
from pydantic import Field

from smartcut.core import glossary
from smartcut.core.models import (
    ConfirmRequest,
    Decision,
    EditOp,
    EditResponse,
    Flag,
    GapDecision,
    GapEditOp,
    GapPatch,
    HighlightPatch,
    Model,
    OrderRequest,
    OutlineNodePatch,
    Outputs,
    PendingCounts,
    Product,
    Project,
    RemovalAddOp,
    RemovalCreate,
    RemovalEditOp,
    RemovalKind,
    RemovalPatch,
    ReviewState,
    ReviewStatus,
    SegmentEditOp,
    SegmentPatch,
    Settings,
    StudentSettings,
    SuggestionStatus,
    TypoDecision,
    TypoPatch,
)
from smartcut.core.project_io import compute_confirm_hash
from smartcut.server import edits
from smartcut.server.common import State, api_error, reply
from smartcut.server.state import ServerState

router = APIRouter()

MAX_BATCH_OPS = 50_000


class BatchEditRequest(Model):
    ops: list[EditOp] = Field(min_length=1, max_length=MAX_BATCH_OPS)


@contextmanager
def _locked(state: ServerState) -> Iterator[None]:
    """整個請求持有專案鎖：有開啟的專案，而且沒有分析工作在跑。"""
    with state.lock:
        state.require()
        state.ensure_not_analyzing()
        yield


def _done(state: ServerState, item: Any, *, reanalyze: bool = False, status: int = 200):
    response = EditResponse(estimates=state.estimates(), reanalyze_needed=reanalyze)
    response.item = item
    return reply(response, status=status)


def _commit(state: ServerState, draft: Project, item: Any, *, reanalyze: bool = False, status: int = 200):
    if reanalyze:  # 只設不清：分析成功才清除（routes_jobs、pipeline.analyze）
        draft.reanalyze_needed = True
        draft.review = ReviewState()  # 有些觸發條件不在確認 hash 裡，舊的確認要一起作廢，否則仍可直接輸出
    state.commit(draft)
    return _done(state, item, reanalyze=reanalyze, status=status)


# ---------------------------------------------------------------------------
# 大綱與剪輯清單
# ---------------------------------------------------------------------------


@router.patch("/api/outline/nodes/{node_id}")
def patch_outline_node(node_id: str, patch: OutlineNodePatch, state: State):
    with _locked(state):
        cues = state.try_load_cues()
        draft = state.draft()
        node, reanalyze = edits.patch_outline_node(draft, node_id, patch, cues)
        return _commit(state, draft, node, reanalyze=reanalyze)


@router.patch("/api/segments/{segment_id}")
def patch_segment(segment_id: str, patch: SegmentPatch, state: State):
    with _locked(state):
        cues = state.try_load_cues()
        draft = state.draft()
        edits.apply_edit(draft, SegmentEditOp(target_id=segment_id, patch=patch))
        reanalyze = False
        if patch.model_fields_set & {"user", "locked"}:
            reanalyze = edits.sync_segments(draft, cues)
        else:
            edits.refresh_cues(draft, cues)
        return _commit(state, draft, edits.find(draft.cutlist.segments, segment_id), reanalyze=reanalyze)


@router.patch("/api/gaps/{gap_id}")
def patch_gap(gap_id: str, patch: GapPatch, state: State):
    with _locked(state):
        draft = state.draft()
        edits.apply_edit(draft, GapEditOp(target_id=gap_id, patch=patch))
        return _commit(state, draft, edits.find(draft.cutlist.gaps, gap_id))


@router.patch("/api/removals/{removal_id}")
def patch_removal(removal_id: str, patch: RemovalPatch, state: State):
    with _locked(state):
        cues = state.try_load_cues()
        draft = state.draft()
        edits.apply_edit(draft, RemovalEditOp(target_id=removal_id, patch=patch))
        edits.refresh_cues(draft, cues)
        return _commit(state, draft, edits.find(draft.cutlist.removals, removal_id))


@router.post("/api/removals", status_code=201)
def add_removal(create: RemovalCreate, state: State):
    with _locked(state):
        cues = state.try_load_cues()
        draft = state.draft()
        before = {r.id for r in edits.require_cutlist(draft).removals}
        # 新增沒有目標 ID；清單裡多出來的那一筆就是它
        edits.apply_edit(draft, RemovalAddOp(create=create))
        edits.refresh_cues(draft, cues)
        removal = next(r for r in draft.cutlist.removals if r.id not in before)
        return _commit(state, draft, removal, status=201)


@router.post("/api/cutlist/batch")
def batch_edit(request: BatchEditRequest, state: State):
    """一次套用多個操作（全有全無），回傳整份剪輯清單。"""
    with _locked(state):
        cues = state.try_load_cues()
        draft = state.draft()
        reanalyze = edits.apply_edits(draft, request.ops, cues)
        return _commit(state, draft, draft.cutlist, reanalyze=reanalyze)


# ---------------------------------------------------------------------------
# 勾選、精華、錯字
# ---------------------------------------------------------------------------


@router.put("/api/selections/{product}")
def put_selections(product: str, selection: dict[str, bool], state: State):
    with _locked(state):
        if product not in [p.value for p in Product]:
            raise api_error(400, "BAD_REQUEST", f"未知的成品：{product}")
        draft = state.draft()
        setattr(draft.selections, product, selection)
        return _commit(state, draft, draft.selections)


# 固定路徑要宣告在 /{highlight_id} 之前
@router.put("/api/highlights/order")
def put_highlight_order(request: OrderRequest, state: State):
    with _locked(state):
        draft = state.draft()
        for highlight_id in request.order:
            edits.find(draft.highlights.candidates, highlight_id)
        if len(set(request.order)) != len(request.order):
            raise api_error(400, "BAD_REQUEST", "order 有重複的 ID")
        draft.highlights.order = list(request.order)
        return _commit(state, draft, draft.highlights)


@router.post("/api/highlights/regenerate")
def regenerate_highlights(state: State):
    with _locked(state):
        cues = state.load_cues()
        draft = state.draft()
        edits.regenerate_highlights(draft, cues)
        return _commit(state, draft, draft.highlights)


@router.patch("/api/highlights/{highlight_id}")
def patch_highlight(highlight_id: str, patch: HighlightPatch, state: State):
    with _locked(state):
        cues = state.try_load_cues()
        draft = state.draft()
        candidate = edits.find(draft.highlights.candidates, highlight_id)
        edits.reject_null(patch, "selected")
        if "user" in patch.model_fields_set:
            if patch.user is not None:
                edits.check_span(draft, patch.user)
            candidate.user = patch.user
            if cues is not None:
                edits.update_highlight_cues(candidate, cues)
        if patch.selected is not None:
            candidate.selected = patch.selected
            order = draft.highlights.order
            if not patch.selected:
                draft.highlights.order = [i for i in order if i != highlight_id]
            elif highlight_id not in order:
                draft.highlights.order = [*order, highlight_id]
        return _commit(state, draft, candidate)


@router.patch("/api/typos/{typo_id}")
def patch_typo(typo_id: str, patch: TypoPatch, state: State):
    with _locked(state):
        draft = state.draft()
        typo = edits.find(draft.typos, typo_id)
        fixed = None
        if patch.decision == TypoDecision.FIXED:
            fixed = patch.fixed_text if patch.fixed_text is not None else typo.suggestion
            if fixed is None:
                raise api_error(400, "BAD_REQUEST", "沒有建議字詞，請提供 fixed_text")
        if fixed is not None:
            other = next(
                (
                    t
                    for t in draft.typos
                    if t.id != typo.id
                    and t.cue_id == typo.cue_id
                    and t.decision == TypoDecision.FIXED
                    and t.char_start < typo.char_end
                    and t.char_end > typo.char_start
                ),
                None,
            )
            if other is not None:
                message = f"和已修正的錯字 {other.id}（{other.original}→{other.fixed_text}）範圍重疊，請先把 {other.id} 還原為待處理"
                raise api_error(409, "CONFLICT", message)
        typo.decision, typo.fixed_text = patch.decision, fixed
        if patch.add_to_dict and fixed is not None:
            try:
                glossary.add_typo_entries([(typo.original, fixed)])
            except OSError as exc:
                raise api_error(500, "SAVE_FAILED", f"無法寫入錯字詞庫：{exc}") from exc
        return _commit(state, draft, typo)


# ---------------------------------------------------------------------------
# 設定與輸出
# ---------------------------------------------------------------------------


def _analysis_params(settings: Settings) -> tuple[Any, ...]:
    """改了要重新分析的設定。``unreviewed_policy`` 在規劃時即時套用，不必重新分析。
    ``snap``（前後緩衝）算進剪輯清單與精華的邊界，與 ``cutlist.params_hash`` 一致。"""
    return settings.silence, settings.snap, settings.heuristics.model_dump(exclude={"unreviewed_policy"})


@router.put("/api/settings")
def put_settings(settings: Settings, state: State):
    with _locked(state):
        draft = state.draft()
        # 尚未分析時本來就要分析，不必提示
        reanalyze = draft.cutlist is not None and _analysis_params(draft.settings) != _analysis_params(settings)
        draft.settings = settings
        return _commit(state, draft, settings, reanalyze=reanalyze)


@router.put("/api/outputs")
def put_outputs(outputs: Outputs, state: State):
    with _locked(state):
        draft = state.draft()
        draft.outputs = outputs
        return _commit(state, draft, outputs)


@router.put("/api/student")
def put_student(student: StudentSettings, state: State):
    with _locked(state):
        draft = state.draft()
        draft.student = student
        return _commit(state, draft, student)


# ---------------------------------------------------------------------------
# 建議
# ---------------------------------------------------------------------------


@router.post("/api/suggestions/{suggestion_id}/accept")
def accept_suggestion(suggestion_id: str, state: State):
    with _locked(state):
        cues = state.load_cues()
        draft = state.draft()
        suggestion = edits.find(draft.suggestions, suggestion_id)
        if suggestion.status == SuggestionStatus.REJECTED:
            raise api_error(409, "CONFLICT", "建議已經拒絕，無法改為接受")
        if suggestion.status != SuggestionStatus.ACCEPTED:  # 重複接受不重做
            edits.accept_suggestion(draft, suggestion, cues)
            suggestion.status = SuggestionStatus.ACCEPTED
        return _commit(state, draft, suggestion)


@router.post("/api/suggestions/{suggestion_id}/reject")
def reject_suggestion(suggestion_id: str, state: State):
    with _locked(state):
        draft = state.draft()
        suggestion = edits.find(draft.suggestions, suggestion_id)
        if suggestion.status == SuggestionStatus.ACCEPTED:
            raise api_error(409, "CONFLICT", "建議已經套用，無法改為拒絕")
        suggestion.status = SuggestionStatus.REJECTED
        return _commit(state, draft, suggestion)


# ---------------------------------------------------------------------------
# 預估、規劃、確認
# ---------------------------------------------------------------------------


@router.get("/api/estimates")
def get_estimates(state: State):
    with _locked(state):
        return reply(state.estimates())


@router.get("/api/plan")
def get_plan(state: State):
    with _locked(state):
        state.try_load_cues()
        edits.require_cutlist(state.require())
        return reply(state.facade.plan(state.draft()))


def _pending(project: Project) -> PendingCounts:
    cutlist = project.cutlist
    issues = cutlist.issues if cutlist else []
    return PendingCounts(
        issues=sum(i.severity == "pending" for i in issues),
        gaps=sum(g.decision == GapDecision.PENDING for g in (cutlist.gaps if cutlist else [])),
        removals=sum(
            r.decision == Decision.PENDING and r.kind != RemovalKind.SILENCE
            for r in (cutlist.removals if cutlist else [])
        ),
        typos=sum(t.decision == TypoDecision.PENDING for t in project.typos),
        suggestions=sum(s.status == SuggestionStatus.OPEN for s in project.suggestions),
        mid_cue_manual=sum(Flag.MID_CUE_MANUAL in s.flags for s in (cutlist.segments if cutlist else [])),
    )


def _review_status(project: Project) -> ReviewStatus:
    current = compute_confirm_hash(project)
    return ReviewStatus(
        current_hash=current,
        confirmed_hash=project.review.confirmed_hash,
        confirmed_at=project.review.confirmed_at,
        up_to_date=project.review.confirmed_hash == current,
        pending=_pending(project),
    )


@router.get("/api/review")
def get_review(state: State):
    with _locked(state):
        state.try_load_cues()  # SRT 換過的話 hash 要反映出來
        return reply(_review_status(state.require()))


@router.post("/api/confirm")
def confirm(request: ConfirmRequest, state: State):
    with _locked(state):
        state.ensure_current_on_disk()
        state.try_load_cues()
        edits.require_cutlist(state.require())
        draft = state.draft()
        if draft.reanalyze_needed:
            raise api_error(409, "REANALYZE_REQUIRED", "大綱或分析參數改過，剪輯清單還是舊的結果，請先重新分析再確認")
        if request.hash != compute_confirm_hash(draft):
            raise api_error(409, "HASH_MISMATCH", "確認後內容又有修改，請重新確認")
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        draft.review = ReviewState(confirmed_at=now, confirmed_hash=request.hash)
        state.commit(draft)
        return reply(_review_status(state.require()))
