"""大綱 docx → OutlineTree（T10 擁有，PLAN 3.3）。"""

from __future__ import annotations

from os import PathLike

from smartcut.core.models import OutlineIssue, OutlineTree

PARSER_VERSION = "0.0.0-stub"
"""寫入 OutlineTree.parser_version。T10 實作時改成實際版本。"""


def parse_outline(path: str | PathLike[str], video_duration_ms: int | None = None) -> OutlineTree:
    """解析課程大綱 docx。

    依 ``iter_blocks()`` 的區塊流跑狀態機：課程名稱／日期 → 心智圖表格（主軸 01–07 與「對應原課程」）
    → 「第N單元：標題（時間）」→「單元核心：」→ 編號細項（含多段時間、自動編號）→
    「［學生版編註：…］」掛到所在或前一個細項 → 區塊 C 標題（核心科儀流程速記、對照表、原稿複查、
    修訂紀錄、課程總結）後停止解析細項；「原稿複查」內的時間存成 review_notes。

    ID：主軸 ``A01``、單元 ``U01``、細項 ``U01-01``。``source.sha1`` 是 docx 檔案的 sha1。
    最後呼叫 ``find_outline_issues`` 填入 ``outline_issues``（``video_duration_ms`` 為 None 時，
    空檔只計算到最後一個範圍的終點）。解析不到的地方記成 ``warnings``，不丟例外；
    檔案打不開或不是 docx 才丟例外。
    """
    raise NotImplementedError("T10: parse_outline")


def find_outline_issues(tree: OutlineTree, duration_ms: int | None) -> list[OutlineIssue]:
    """計算大綱層級的重疊、空檔與主軸不一致（驗收 2）。

    - overlap：所有細項範圍排序後，屬於不同細項且有交集者（例如第六／七單元 00:19:51–00:19:53）。
    - gap：``[0, duration_ms]`` 扣掉所有細項與單元範圍的聯集，≥ 0.5 秒才列出。
    - axis_mismatch：主軸範圍和其對應單元範圍的聯集對不上。
    ID 依序為 ``O001``、``O002``…（依 span.start_ms 排序）。
    """
    raise NotImplementedError("T10: find_outline_issues")
