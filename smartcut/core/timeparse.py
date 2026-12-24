"""大綱時間的寬鬆解析（T10 擁有，PLAN 3.1）。

T00 只提供介面 stub；實作由 T10 完成。
"""

from __future__ import annotations

from smartcut.core.models import ParseWarning, TimeRange


def parse_time_ranges(text: str, video_duration_ms: int | None = None) -> tuple[list[TimeRange], list[ParseWarning]]:
    """從一段文字中找出所有時間區間。

    1. 先 ``unicodedata.normalize("NFKC")``（全形數字／冒號／括號 → 半形）。
    2. 時間 token：``HH:MM:SS``、``H:MM:SS``、``MM:SS``，可帶小數秒。
    3. 區間分隔：``--``、``-``、``–``、``—``、``~``、``〜``、``～``、``至``、``到``，前後允許任意空白。
    4. 多段分隔：``、``、``；``、``;``、``，``、``,``、``／``、``/``、``及``、``和``。
    5. 回傳依原文順序的 TimeRange（``raw`` = 該區間的原文片段）與警告：
       沒有配對到的單獨時間 → ``LONE_TIME_TOKEN``；起點 > 終點 → ``RANGE_INVERTED``（不建 TimeRange）；
       ``video_duration_ms`` 有值且終點超出 → ``RANGE_OUT_OF_VIDEO``（仍保留 TimeRange）。

    範例：``"00:00:00--00:00:37、00:02:20--00:03:02"`` → 兩個 TimeRange。
    """
    raise NotImplementedError("T10: parse_time_ranges")
