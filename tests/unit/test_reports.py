"""T25：report.md 與 chapters.txt。以 contracts/examples/project.example.json 為測試資料。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from smartcut.core.models import (
    Decision,
    Flag,
    GapDecision,
    Issue,
    IssueSeverity,
    MeasuredPiece,
    PieceLabels,
    Project,
    RemovalKind,
    RenderResult,
    RenderStatus,
    Span,
)
from smartcut.core.reports import MIN_YOUTUBE_CHAPTERS, write_chapters, write_report
from smartcut.core.timecode import format_clock

EXAMPLE = Path(__file__).resolve().parents[2] / "contracts" / "examples" / "project.example.json"

REQUIRED_SECTIONS = [
    "## 摘要",
    "## 各段長度",
    "## 輸出結果",
    "## 刪除總時間",
    "## 待確認項目",
    "## 大綱疑點",
    "## 剪輯清單提示",
    "## copy 模式未生效的刪除",
    "## 錯字修正",
    "## MID_CUE_MANUAL 清單",
    "## 章節",
]


@pytest.fixture()
def project() -> Project:
    return Project.model_validate(json.loads(EXAMPLE.read_text(encoding="utf-8")))


def _report(project: Project, results: list[RenderResult], tmp_path: Path) -> str:
    path = tmp_path / "report.md"
    write_report(project, results, path)
    return path.read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    start = text.index(heading)
    nxt = text.find("\n## ", start + len(heading))
    return text[start:] if nxt < 0 else text[start:nxt]


def _condensed(pieces: list[tuple[int, int, str]], encoder: str = "copy") -> RenderResult:
    """精簡版實測結果：pieces 是 (來源起點, 來源終點, 單元 ID)，輸出時間依序累加。"""
    measured: list[MeasuredPiece] = []
    offset = 0
    for start, end, unit in pieces:
        measured.append(
            MeasuredPiece(
                src_start_ms=start,
                src_end_ms=end,
                out_offset_ms=offset,
                out_dur_ms=end - start,
                labels=PieceLabels(unit_id=unit),
            )
        )
        offset += end - start
    return RenderResult(
        key="condensed",
        status=RenderStatus.DONE,
        measured=measured,
        duration_ms=offset,
        duration_error_ms=0,
        encoder=encoder,
    )


# --- write_report -------------------------------------------------------------


def test_report_contains_every_required_section(project: Project, tmp_path: Path) -> None:
    text = _report(project, [], tmp_path)
    for heading in REQUIRED_SECTIONS:
        assert heading in text, heading


def test_report_segment_lengths_and_total(project: Project, tmp_path: Path) -> None:
    text = _report(project, [], tmp_path)
    section = _section(text, "## 各段長度")
    for seg in project.cutlist.segments:
        assert f"| {seg.id} |" in section
    total = sum(s.effective.duration_ms for s in project.cutlist.segments)
    total_row = next(line for line in section.splitlines() if line.startswith("| 合計 |"))
    assert total_row.split("|")[6].strip() == format_clock(total, 3)


def test_report_deleted_total_counts_applied_and_policy_applied(project: Project, tmp_path: Path) -> None:
    cl = project.cutlist
    expected = sum(
        r.span.duration_ms
        for r in cl.removals
        if r.decision == Decision.APPLY or (r.decision == Decision.PENDING and r.kind == RemovalKind.SILENCE)
    ) + sum(g.span.duration_ms for g in cl.gaps if g.decision == GapDecision.DELETE)
    assert expected == 53_400  # 範例資料：已套用 42.5 秒 + 靜音（依設定套用）10.9 秒
    text = _report(project, [], tmp_path)
    assert f"刪掉的總時間（合併重疊後）：**{format_clock(expected, 3)}**" in text
    assert f"刪掉的總時間：{format_clock(expected, 3)}" in text


def test_report_pending_items_and_typos(project: Project, tmp_path: Path) -> None:
    text = _report(project, [], tmp_path)
    pending = _section(text, "## 待確認項目")
    assert "段落 S0017" not in pending  # PENDING_REVIEW 已由 I002 列出
    assert "清單提示 I002" in pending and "（S0017）" in pending
    assert "空檔 G001" in pending  # 未決定的空檔
    assert "刪除候選 R0005" in pending  # 未審核、依設定保留
    assert "錯字 T002" in pending  # 待確認的錯字
    assert "清單提示 I002" in pending  # severity=pending
    typos = _section(text, "## 錯字修正")
    assert "修正 1 處" in typos and "略過 1 處" in typos and "待確認 1 處" in typos
    assert "T001" in typos and "法符 → 法服" in typos


def test_report_counts_pending_manual_removal(project: Project, tmp_path: Path) -> None:
    rem = project.cutlist.removals[0].model_copy(
        update={"kind": RemovalKind.MANUAL, "span": Span(start_ms=10_000, end_ms=20_000), "decision": Decision.PENDING}
    )
    cutlist = project.cutlist.model_copy(update={"removals": [rem], "gaps": []})
    text = _report(project.model_copy(update={"cutlist": cutlist}), [], tmp_path)
    assert "刪掉的總時間（合併重疊後）：**00:00:10.000**" in text
    assert "| 未審核，依設定套用 | 1 | 00:00:10.000 |" in text
    assert f"| {rem.id} | 手動 | 00:00:10.000 | 00:00:20.000 | 00:00:10.000 | 未審核，依設定套用 |" in text


def test_report_excludes_orphans(project: Project, tmp_path: Path) -> None:
    segs = project.cutlist.segments
    orphan = segs[0].model_copy(update={"flags": [Flag.ORPHAN]})
    cutlist = project.cutlist.model_copy(
        update={
            "segments": [orphan, *segs[1:]],
            "issues": [*project.cutlist.issues, Issue(id="I099", severity=IssueSeverity.INFO, code="ORPHAN", message="孤兒段落", refs=[orphan.id])],
        }
    )
    text = _report(project.model_copy(update={"cutlist": cutlist}), [], tmp_path)
    live_total = sum(s.effective.duration_ms for s in segs[1:])
    assert f"內容段落：{len(segs) - 1} 段，合計 {format_clock(live_total, 3)}（另有 1 段對應的大綱已不存在，未計入）" in text
    section = _section(text, "## 各段長度")
    assert f"| {orphan.id} |" not in section
    total_row = next(line for line in section.splitlines() if line.startswith("| 合計 |"))
    assert total_row.split("|")[6].strip() == format_clock(live_total, 3)
    assert f"I099 [info] ORPHAN：孤兒段落（{orphan.id}）" in _section(text, "## 剪輯清單提示")


def test_report_pending_items_listed_once(project: Project, tmp_path: Path) -> None:
    # 一個待確認 Issue 涉及兩段 PENDING_REVIEW：只算一次、只列一次
    seg2 = project.cutlist.segments[17].model_copy(update={"flags": [Flag.PENDING_REVIEW]})  # S0018
    segments = list(project.cutlist.segments)
    segments[17] = seg2
    issue = Issue(id="I009", severity=IssueSeverity.PENDING, code="OVERLAP_PENDING", message="重疊待確認", refs=["S0017", "S0018"])
    cutlist = project.cutlist.model_copy(update={"segments": segments, "issues": [*project.cutlist.issues, issue]})
    text = _report(project.model_copy(update={"cutlist": cutlist}), [], tmp_path)
    pending = _section(text, "## 待確認項目")
    assert pending.count("I009") == 1
    assert "段落 S0017" not in pending and "段落 S0018" not in pending
    assert "G001" in pending and pending.count("G001") == 1  # 空檔只列一次（GAP_PENDING 的 Issue 不另列）
    lines = [line for line in pending.splitlines() if line.startswith("- ")]
    assert f"待確認項目：{len(lines)} 項" in text
    # 沒有對應 Issue 的 PENDING_REVIEW 段落仍要列出
    issues = [i for i in project.cutlist.issues if i.severity != IssueSeverity.PENDING]
    cutlist = project.cutlist.model_copy(update={"issues": issues})
    text = _report(project.model_copy(update={"cutlist": cutlist}), [], tmp_path)
    pending = _section(text, "## 待確認項目")
    assert pending.count("段落 S0017") == 1
    lines = [line for line in pending.splitlines() if line.startswith("- ")]
    assert f"待確認項目：{len(lines)} 項" in text


def test_report_outline_issues_and_review_notes(project: Project, tmp_path: Path) -> None:
    text = _report(project, [], tmp_path)
    section = _section(text, "## 大綱疑點")
    for issue in project.outline.outline_issues:
        assert issue.id in section
    assert "00:19:51.000" in section  # 第六／七單元重疊
    assert "第六、七單元交界" in section  # 原稿複查
    assert "ITEM_NO_TIME" in section  # 解析警告


def test_report_mid_cue_manual_list(project: Project, tmp_path: Path) -> None:
    text = _report(project, [], tmp_path)
    section = _section(text, "## MID_CUE_MANUAL 清單")
    assert "S0010" in section
    assert "S0009" not in section


def test_report_without_condensed_has_no_copy_findings(project: Project, tmp_path: Path) -> None:
    text = _report(project, [], tmp_path)
    assert "尚未輸出精簡版，無法判斷" in _section(text, "## copy 模式未生效的刪除")


def test_report_copy_mode_ineffective_deletions(project: Project, tmp_path: Path) -> None:
    rem = project.cutlist.removals[0].model_copy(
        update={"span": Span(start_ms=10_000, end_ms=20_000), "decision": Decision.APPLY}
    )
    cutlist = project.cutlist.model_copy(update={"removals": [rem], "gaps": []})
    proj = project.model_copy(update={"cutlist": cutlist})
    # 關鍵影格把切點往前移：保留的來源範圍 [0, 15000) 含有 10s–15s 的刪除區段
    result = _condensed([(0, 15_000, "U01")])
    text = _report(proj, [result], tmp_path)
    section = _section(text, "## copy 模式未生效的刪除")
    assert f"| {rem.id} | 00:00:10.000 | 00:00:20.000 | 00:00:05.000 | 已套用 |" in section
    assert "未生效比例：50.0%" in section  # 10s 刪除中有 5s 仍保留在輸出
    assert "⚠" in section


def test_report_copy_mode_effective_deletion_not_listed(project: Project, tmp_path: Path) -> None:
    rem = project.cutlist.removals[0].model_copy(
        update={"span": Span(start_ms=20_000, end_ms=30_000), "decision": Decision.APPLY}
    )
    cutlist = project.cutlist.model_copy(update={"removals": [rem], "gaps": []})
    proj = project.model_copy(update={"cutlist": cutlist})
    result = _condensed([(0, 15_000, "U01")])
    text = _report(proj, [result], tmp_path)
    section = _section(text, "## copy 模式未生效的刪除")
    assert rem.id not in section
    assert "未生效比例：0.0%" in section
    assert "⚠" not in section


def test_report_reencode_is_not_copy_mode(project: Project, tmp_path: Path) -> None:
    result = _condensed([(0, 15_000, "U01")], encoder="libx264")
    text = _report(project, [result], tmp_path)
    assert "沒有 copy 模式的切點限制" in _section(text, "## copy 模式未生效的刪除")


def test_report_render_results_table(project: Project, tmp_path: Path) -> None:
    results = [RenderResult.model_validate(x) for x in json.loads(EXAMPLE.read_text(encoding="utf-8"))["last_render"]]
    text = _report(project, results, tmp_path)
    section = _section(text, "## 輸出結果")
    assert "| unit:U01 | 完成 | 00:05:40.000 | 00:05:40.066 | 66 | copy |" in section


def test_report_without_cutlist(project: Project, tmp_path: Path) -> None:
    proj = project.model_copy(update={"cutlist": None})
    text = _report(proj, [], tmp_path)
    assert "尚未分析" in text


# --- write_chapters -----------------------------------------------------------


def _three_unit_condensed() -> list[RenderResult]:
    # 精簡版：U01 片段 0–60 秒、U02 來源 372s–432s（精簡版中接在後面）、U03 來源 570s–630s
    return [_condensed([(38_000, 98_000, "U01"), (372_000, 432_000, "U02"), (570_000, 630_000, "U03")])]


def test_chapters_both_versions_have_headings(project: Project, tmp_path: Path) -> None:
    path = tmp_path / "chapters.txt"
    write_chapters(_three_unit_condensed(), project.outline, path)
    text = path.read_text(encoding="utf-8")
    assert "【精簡版】" in text and "【原始影片版本】" in text
    assert "※ 注意" not in text
    cond, orig = text.split("【原始影片版本】")
    assert "00:00 第一單元：" in cond
    assert "01:00 第二單元：" in cond  # 精簡版時間（U01 長 60 秒）
    assert "00:38 第一單元：" not in cond


def test_chapters_original_version_uses_source_times(project: Project, tmp_path: Path) -> None:
    path = tmp_path / "chapters.txt"
    write_chapters(_three_unit_condensed(), project.outline, path)
    orig = path.read_text(encoding="utf-8").split("【原始影片版本】")[1]
    lines = [line for line in orig.splitlines() if line[:1].isdigit()]
    assert lines[0].startswith("00:00 第一單元：")
    assert lines[1].startswith("06:12 第二單元：")  # 來源 372 秒
    assert lines[2].startswith("09:30 第三單元：")  # 來源 570 秒


def test_chapters_warn_when_fewer_than_three(project: Project, tmp_path: Path) -> None:
    path = tmp_path / "chapters.txt"
    results = [_condensed([(38_000, 98_000, "U01"), (372_000, 432_000, "U02")])]
    write_chapters(results, project.outline, path)
    text = path.read_text(encoding="utf-8")
    assert text.count(f"至少需要 {MIN_YOUTUBE_CHAPTERS} 個章節") == 2  # 精簡版與原始版各一次
    assert "這裡只有 2 個" in text


def test_chapters_without_condensed_uses_unit_ranges(project: Project, tmp_path: Path) -> None:
    path = tmp_path / "chapters.txt"
    write_chapters([], project.outline, path)
    text = path.read_text(encoding="utf-8")
    assert text.startswith("※ 尚未輸出精簡版")
    assert "【精簡版】" not in text
    assert "00:00 第一單元：" in text
    assert "31:25 第十單元：" in text  # 大綱 U10 範圍起點 00:31:25
    assert "※ 注意" not in text


def test_chapters_report_section_matches_file(project: Project, tmp_path: Path) -> None:
    results = [_condensed([(38_000, 98_000, "U01"), (372_000, 432_000, "U02")])]
    text = _report(project, results, tmp_path)
    section = _section(text, "## 章節")
    assert "精簡版章節：2 個" in section
    assert "原始影片版本章節：2 個" in section
    assert section.count(f"至少需要 {MIN_YOUTUBE_CHAPTERS} 個章節") == 2


def test_exports_replace_symlinks_instead_of_writing_through(project: Project, tmp_path: Path) -> None:
    victim = tmp_path / "victim"
    victim.write_text("keep", encoding="utf-8")
    cases = [
        ("report.md", "## 章節", lambda p: write_report(project, [], p)),
        ("empty.md", "尚未分析", lambda p: write_report(project.model_copy(update={"cutlist": None}), [], p)),
        ("chapters.txt", "尚未輸出精簡版", lambda p: write_chapters([], project.outline, p)),
    ]
    for name, expected, write in cases:
        path = tmp_path / name
        path.symlink_to(victim)
        write(path)
        assert victim.read_text(encoding="utf-8") == "keep", name
        assert not path.is_symlink(), name
        assert expected in path.read_text(encoding="utf-8"), name
