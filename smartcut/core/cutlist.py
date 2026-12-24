"""剪輯清單建構器（T20 擁有，PLAN 3.4、3.5）。"""

from __future__ import annotations

from collections.abc import Sequence

from smartcut.core.glossary import Glossary
from smartcut.core.models import Cue, Cutlist, EditOp, MediaInfo, OutlineTree, Settings, Span

GENERATOR_VERSION = "0.0.0-stub"


def build_cutlist(
    outline: OutlineTree,
    cues: Sequence[Cue],
    media: MediaInfo | None,
    silences: Sequence[Span],
    settings: Settings,
    prev: Cutlist | None = None,
    *,
    glossary: Glossary | None = None,
) -> Cutlist:
    """OutlineTree＋Cues＋原始靜音區間 → Cutlist。

    - 每個細項的每段時間範圍產生一個 Segment（沒有細項時用單元範圍），吸附＋緩衝（``snap.snap_span``）。
    - 重疊（PLAN 3.5、Q2）：重疊區的句子判給大綱原始範圍交集較多的一段，平手判給較早的一段；
      分界點設在兩組句子之間空白的中點；兩段都加 ``OVERLAP_TRIMMED`` 並記錄 ``overlap``。
      一段完全包含另一段時不裁切，標 ``PENDING_REVIEW``。
    - 空檔：``[0, duration]`` 扣掉所有段落的聯集，含字幕者建成 Gap（decision=pending）。
    - Removal：靜音（扣掉 keep_ms、裁到句間空白、不足 300ms 捨棄）＋ ``disfluency`` 的口誤／重複／離題。
    - 學生版：有 ``student_note`` 的細項其 Segment 加 ``STUDENT_NOTE``。
    - 比對：``match.judge_match``（``glossary`` 為 None 時用 ``load_glossary()``）。
    - ``prev`` 有值時合併：依 (unit_id, item_id, range_index) 沿用舊 ID；``locked`` 的 Segment 與使用者做過決定的
      Gap／Removal 保持不變；對應節點已不存在的舊 Segment 保留並標 ``ORPHAN``。
    """
    raise NotImplementedError("T20: build_cutlist")


def apply_edit(cutlist: Cutlist, op: EditOp) -> Cutlist:
    """套用一個編輯操作（伺服器 PATCH 使用），回傳新的 Cutlist（不修改輸入）。

    Segment 的 ``user`` 有改時自動 ``locked=True``；手動切點落在句子中間時由呼叫端（有 cues）加 ``MID_CUE_MANUAL``。
    找不到 ID 時丟 KeyError。
    """
    raise NotImplementedError("T20: apply_edit")
