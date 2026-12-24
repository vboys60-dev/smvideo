"""ffprobe 讀取媒體資訊（T12 擁有）。"""

from __future__ import annotations

from os import PathLike

from smartcut.core.models import MediaInfo


def probe(path: str | PathLike[str]) -> MediaInfo:
    """用 ffprobe 讀取第一條視訊與第一條音訊串流的資訊。

    ``duration_ms`` 取 format duration；``fps_num/fps_den`` 取 avg_frame_rate，和 r_frame_rate 明顯不同時
    ``vfr=True``。``gop_max_ms``／``gop_median_ms`` 留空（由 keyframes 掃描後填入）。
    沒有視訊串流時丟 ValueError。
    """
    raise NotImplementedError("T12: probe")
