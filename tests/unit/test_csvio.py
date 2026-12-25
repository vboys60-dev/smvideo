"""T25：cutlist.csv 匯出與匯回。以 contracts/examples/project.example.json 為測試資料。"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import pytest

from smartcut.core.csvio import CSV_COLUMNS, export_csv, import_csv
from smartcut.core.models import Decision, GapDecision, Project, Span
from smartcut.core.timecode import parse_timecode

EXAMPLE = Path(__file__).resolve().parents[2] / "contracts" / "examples" / "project.example.json"
TIME_COLS = ("outline_start", "outline_end", "start", "end", "duration")


@pytest.fixture()
def project() -> Project:
    return Project.model_validate(json.loads(EXAMPLE.read_text(encoding="utf-8")))


@pytest.fixture()
def exported(project: Project, tmp_path: Path) -> Path:
    path = tmp_path / "cutlist.csv"
    export_csv(project.cutlist, project.outline, path)
    return path


def _load(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    text = path.read_bytes().decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text, newline="")))
    header = rows[0]
    return header, [dict(zip(header, r)) for r in rows[1:] if any(r)]


def _save(path: Path, header: list[str], rows: list[dict[str, str]]) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\r\n")
        writer.writerow(header)
        for row in rows:
            writer.writerow([row.get(col, "") for col in header])


def _edit(path: Path, row_id: str, col: str, value: str) -> None:
    header, rows = _load(path)
    for row in rows:
        if row["id"] == row_id:
            row[col] = value
            break
    else:
        raise AssertionError(f"找不到 {row_id}")
    _save(path, header, rows)


def _excel_time(ms: int) -> str:
    """模擬 Excel 改寫時間：未滿 1 小時用 ``M:SS.f``，否則用 ``H:MM:SS,mmm``。"""
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    if h:
        base = f"{h}:{m:02d}:{s:02d}"
        return f"{base},{milli:03d}" if milli else base
    base = f"{m}:{s:02d}"
    return f"{base}.{f'{milli:03d}'.rstrip('0')}" if milli else base


def _excel_rewrite(src: Path, dst: Path) -> None:
    """模擬 Excel 另存 CSV：改寫所有時間格式，儲存格內的換行存成 LF。"""
    header, rows = _load(src)
    out = []
    for row in rows:
        new = {}
        for col, cell in row.items():
            if col in TIME_COLS and cell:
                new[col] = _excel_time(parse_timecode(cell))
            else:
                new[col] = cell.replace("\r\n", "\n")
        out.append(new)
    _save(dst, header, out)


def _segment(project: Project, seg_id: str):
    return next(s for s in project.cutlist.segments if s.id == seg_id)


def _removal(project: Project, rem_id: str):
    return next(r for r in project.cutlist.removals if r.id == rem_id)


# --- 匯出 -------------------------------------------------------------------


def test_export_bom_crlf_and_fixed_columns(project: Project, exported: Path) -> None:
    raw = exported.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    # 所有換行都是 CRLF（包括儲存格內的換行）
    assert raw.count(b"\n") == raw.count(b"\r\n")
    header, rows = _load(exported)
    assert header == list(CSV_COLUMNS)
    cl = project.cutlist
    assert len(rows) == len(cl.segments) + len(cl.gaps) + len(cl.removals)
    assert [r["type"] for r in rows[: len(cl.segments)]] == ["segment"] * len(cl.segments)


def test_export_times_and_actions(project: Project, exported: Path) -> None:
    _, rows = _load(exported)
    by_id = {r["id"]: r for r in rows}
    s1 = by_id["S0001"]
    assert s1["outline_start"] == "00:00:00.000"
    assert s1["start"] == "00:00:00.000"
    assert s1["end"] == "00:00:35.000"  # 使用者調整後的範圍（user 優先）
    assert s1["duration"] == "00:00:35.000"
    assert s1["action"] == "keep"
    assert s1["note"] == project.cutlist.segments[0].note
    expected_action = {Decision.APPLY: "delete", Decision.REJECT: "keep", Decision.PENDING: "pending"}
    for rem in project.cutlist.removals:
        assert by_id[rem.id]["action"] == expected_action[rem.decision]
        assert by_id[rem.id]["flags"] == rem.kind.value
    assert by_id["G001"]["action"] == GapDecision.PENDING.value
    assert by_id["G001"]["text"].startswith("好，我們先休息一下。")


# --- 匯回：基本 ---------------------------------------------------------------


def test_roundtrip_unchanged_is_noop(project: Project, exported: Path) -> None:
    new, rep = import_csv(project, exported)
    assert rep.changed == []
    assert rep.rejected == []
    assert rep.unknown_ids == []
    assert rep.applied is True
    assert new.cutlist == project.cutlist


def test_excel_rewrite_of_time_formats_roundtrip(project: Project, exported: Path, tmp_path: Path) -> None:
    rewritten = tmp_path / "excel.csv"
    _excel_rewrite(exported, rewritten)
    _, rows = _load(rewritten)
    s3 = next(r for r in rows if r["id"] == "S0003")
    assert s3["start"] == "1:51.85"  # 確認模擬確實改寫了格式
    assert "00:01:51.850" not in rewritten.read_text(encoding="utf-8-sig")

    new, rep = import_csv(project, rewritten)
    assert rep.changed == []
    assert rep.rejected == []
    assert rep.unknown_ids == []
    assert new.cutlist == project.cutlist


def test_excel_rewritten_time_edit_is_applied(project: Project, exported: Path, tmp_path: Path) -> None:
    rewritten = tmp_path / "excel.csv"
    _excel_rewrite(exported, rewritten)
    _edit(rewritten, "S0003", "start", "1:52")  # Excel 格式的 1 分 52 秒

    new, rep = import_csv(project, rewritten)
    assert rep.rejected == []
    assert [(c.id, c.field, c.old, c.new) for c in rep.changed] == [
        ("S0003", "start", "00:01:51.850", "00:01:52.000")
    ]
    seg = _segment(new, "S0003")
    assert seg.effective == Span(start_ms=112_000, end_ms=parse_timecode("00:02:19.850"))
    assert seg.locked is True
    assert seg.user == Span(start_ms=112_000, end_ms=parse_timecode("00:02:19.850"))
    # 其他段落不受影響，輸入的專案也不被修改
    assert _segment(new, "S0004").user == _segment(project, "S0004").user
    assert _segment(project, "S0003").user is None


def test_editable_fields_are_applied(project: Project, exported: Path) -> None:
    _edit(exported, "S0001", "note", "新備註")
    _edit(exported, "R0001", "action", "keep")
    _edit(exported, "R0008", "end", "00:34:18.500")
    _edit(exported, "G001", "action", "delete")

    new, rep = import_csv(project, exported)
    assert rep.rejected == []
    fields = {(c.id, c.field) for c in rep.changed}
    assert fields == {("S0001", "note"), ("R0001", "action"), ("R0008", "end"), ("G001", "action")}
    assert _segment(new, "S0001").note == "新備註"
    assert _removal(new, "R0001").decision == Decision.REJECT
    assert _removal(new, "R0008").span.end_ms == parse_timecode("00:34:18.500")
    assert _removal(new, "R0008").span.start_ms == _removal(project, "R0008").span.start_ms
    gap = next(g for g in new.cutlist.gaps if g.id == "G001")
    assert gap.decision == GapDecision.DELETE
    # 只改 note 不會改動時間範圍（user）或鎖定狀態
    assert _segment(new, "S0001").user == _segment(project, "S0001").user
    assert _segment(new, "S0001").locked == _segment(project, "S0001").locked


# --- 非法修改 ----------------------------------------------------------------

ILLEGAL_CASES = [
    pytest.param("S0001", "outline_start", "00:00:01.000", "outline_start", id="非可編輯-大綱起點"),
    pytest.param("S0001", "duration", "00:00:10.000", "duration", id="非可編輯-長度"),
    pytest.param("S0001", "type", "gap", "type", id="非可編輯-種類"),
    pytest.param("S0001", "axis", "A99", "axis", id="非可編輯-主軸"),
    pytest.param("S0001", "item", "U01-09", "item", id="非可編輯-細項"),
    pytest.param("S0001", "text", "改了的標題", "text", id="非可編輯-文字"),
    pytest.param("S0001", "reason", "改了", "reason", id="非可編輯-原因"),
    pytest.param("S0003", "start", "abc", "start", id="時間無法解析"),
    pytest.param("S0003", "start", "", "start", id="時間空白"),
    pytest.param("S0003", "end", "00:01:00.000", "end", id="結束早於開始"),
    pytest.param("S0003", "end", "00:40:00.000", "end", id="超出影片長度"),
    pytest.param("S0001", "action", "delete", "action", id="段落不能刪除"),
    pytest.param("G001", "action", "bogus", "action", id="空檔動作不存在"),
    pytest.param("G001", "start", "00:05:00.000", "start", id="空檔時間不可編輯"),
    pytest.param("G001", "note", "備註", "note", id="空檔沒有備註"),
    pytest.param("R0001", "action", "merge_prev", "action", id="刪除候選不能合併"),
    pytest.param("R0001", "end", "00:00:01.000", "end", id="刪除候選結束早於開始"),
]


@pytest.mark.parametrize(("row_id", "col", "value", "field"), ILLEGAL_CASES)
def test_illegal_edit_is_listed_and_rejected(
    project: Project, exported: Path, row_id: str, col: str, value: str, field: str
) -> None:
    _edit(exported, row_id, col, value)
    new, rep = import_csv(project, exported)
    assert [(r.id, r.field) for r in rep.rejected] == [(row_id, field)]
    assert rep.rejected[0].reason
    assert rep.rejected[0].index > 0
    assert all(c.id != row_id for c in rep.changed)
    assert new.cutlist == project.cutlist  # 非法列不套用


def test_unknown_id_is_reported(project: Project, exported: Path) -> None:
    header, rows = _load(exported)
    rows.append({**rows[0], "id": "S9999"})
    _save(exported, header, rows)
    new, rep = import_csv(project, exported)
    assert rep.unknown_ids == ["S9999"]
    assert [(r.id, r.field) for r in rep.rejected] == [("S9999", "id")]
    assert new.cutlist == project.cutlist


def test_duplicate_id_keeps_first_row_only(project: Project, exported: Path) -> None:
    header, rows = _load(exported)
    dup = dict(rows[0])
    dup["note"] = "第二列"
    rows.insert(1, dup)
    _save(exported, header, rows)
    new, rep = import_csv(project, exported)
    assert [(r.id, r.field) for r in rep.rejected] == [("S0001", "id")]
    assert _segment(new, "S0001").note == rows[0]["note"]


def test_bad_row_is_rejected_as_a_whole(project: Project, exported: Path) -> None:
    """同一列有一個合法修改、一個非法修改：兩者都不套用。"""
    _edit(exported, "S0003", "start", "1:52")
    _edit(exported, "S0003", "end", "bad")
    new, rep = import_csv(project, exported)
    assert [(r.id, r.field) for r in rep.rejected] == [("S0003", "end")]
    assert rep.changed == []
    assert _segment(new, "S0003").user is None


def test_valid_rows_still_apply_when_another_row_is_rejected(project: Project, exported: Path) -> None:
    _edit(exported, "S0001", "note", "有效")
    _edit(exported, "S0002", "outline_end", "00:09:00.000")
    new, rep = import_csv(project, exported)
    assert [(r.id, r.field) for r in rep.rejected] == [("S0002", "outline_end")]
    assert [(c.id, c.field) for c in rep.changed] == [("S0001", "note")]
    assert _segment(new, "S0001").note == "有效"
    assert _segment(new, "S0002").user is None


def test_dry_run_reports_without_applying(project: Project, exported: Path) -> None:
    _edit(exported, "S0001", "note", "只預覽")
    same, rep = import_csv(project, exported, dry_run=True)
    assert same is project
    assert rep.applied is False
    assert [(c.id, c.field, c.new) for c in rep.changed] == [("S0001", "note", "只預覽")]
    assert project.cutlist.segments[0].note != "只預覽"


# --- 欄位與編碼 ----------------------------------------------------------------


def test_reordered_columns_are_matched_by_name(project: Project, exported: Path) -> None:
    header, rows = _load(exported)
    rows[0]["note"] = "欄位換位"
    reordered = list(reversed(header))
    _save(exported, reordered, rows)
    new, rep = import_csv(project, exported)
    assert rep.rejected == []
    assert _segment(new, "S0001").note == "欄位換位"


def test_missing_optional_column_is_not_checked(project: Project, exported: Path) -> None:
    header, rows = _load(exported)
    kept = [c for c in header if c != "reason"]
    _save(exported, kept, rows)
    _, rep = import_csv(project, exported)
    assert rep.rejected == []
    assert rep.changed == []


def test_big5_encoded_file_is_accepted(project: Project, exported: Path, tmp_path: Path) -> None:
    text = exported.read_bytes().decode("utf-8-sig")
    legacy = tmp_path / "legacy.csv"
    legacy.write_bytes(text.encode("cp950"))
    new, rep = import_csv(project, legacy)
    assert rep.rejected == []
    assert rep.changed == []
    assert new.cutlist == project.cutlist


def test_missing_id_column_raises(project: Project, tmp_path: Path) -> None:
    path = tmp_path / "bad.csv"
    path.write_text("type,start\r\nsegment,00:00:00.000\r\n", encoding="utf-8")
    with pytest.raises(ValueError, match="id"):
        import_csv(project, path)


def test_empty_file_raises(project: Project, tmp_path: Path) -> None:
    path = tmp_path / "empty.csv"
    path.write_bytes(b"")
    with pytest.raises(ValueError):
        import_csv(project, path)


def test_import_rejects_empty_range_and_clears_gap_issue(example_project: Project, tmp_path: Path):
    path = tmp_path / "x.csv"
    seg = example_project.cutlist.segments[2]
    path.write_text(f"id,start,end\n{seg.id},00:01:00.000,00:01:00.000\n", encoding="utf-8")
    updated, report = import_csv(example_project, path)
    assert [r.field for r in report.rejected] == ["end"] and updated.cutlist == example_project.cutlist
    path.write_text("id,action\nG001,delete\n", encoding="utf-8")
    updated, _ = import_csv(example_project, path)
    assert not any(i.code == "GAP_PENDING" and i.refs == ["G001"] for i in updated.cutlist.issues)


def test_export_replaces_symlink_instead_of_writing_through(project: Project, tmp_path: Path) -> None:
    victim = tmp_path / "victim"
    victim.write_text("keep", encoding="utf-8")
    path = tmp_path / "cutlist.csv"
    path.symlink_to(victim)

    export_csv(project.cutlist, project.outline, path)

    assert victim.read_text(encoding="utf-8") == "keep"
    assert not path.is_symlink()
    data = path.read_bytes()
    assert data.startswith(b"\xef\xbb\xbf") and data.endswith(b"\r\n")
    assert tuple(_load(path)[0]) == tuple(CSV_COLUMNS)
