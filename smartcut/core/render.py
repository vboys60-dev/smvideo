"""渲染器：執行 RenderSpec（T23 擁有，PLAN 3.10；指令細節以 docs/spike-ffmpeg.md 為準）。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from smartcut.core.ffbin import FFBins
from smartcut.core.models import Cue, EnvReport, Project, RenderResult, RenderSpec
from smartcut.core.progress import CancelToken, ProgressCallback


@dataclass(frozen=True, slots=True)
class EncoderChoice:
    """``name`` 是 ``h264_videotoolbox`` 或 ``libx264``；``args`` 是視訊編碼參數（不含輸入輸出）。"""

    name: str
    args: tuple[str, ...] = ()
    fallback: "EncoderChoice | None" = None


@dataclass(slots=True)
class RenderContext:
    project: Project
    cues: Sequence[Cue]  # 原始 SRT cue（尚未套用錯字修正）
    bins: FFBins
    output_dir: Path
    work_dir: Path  # <output_dir>/.work/<key>/，完成或取消後刪除
    encoder: EncoderChoice | None = None
    benchmark_speed: float | None = None  # 重新編碼的速度倍數（快取的基準測試結果）
    extra: dict[str, object] = field(default_factory=dict)


def select_encoder(env: EnvReport, preference: str = "auto") -> EncoderChoice:
    """``auto``：videotoolbox 試跑成功就用它（``fallback`` 設為 libx264），否則 libx264 ``-preset veryfast -crf 20``。"""
    raise NotImplementedError("T23: select_encoder")


def estimate_render_seconds(spec: RenderSpec, ctx: RenderContext) -> float:
    """預估秒數：copy 依片段數與總長的經驗值；重新編碼 = 總長 / benchmark_speed ＋ 每段固定成本。"""
    raise NotImplementedError("T23: estimate_render_seconds")


def render(
    spec: RenderSpec,
    ctx: RenderContext,
    on_progress: ProgressCallback | None = None,
    cancel: CancelToken | None = None,
) -> RenderResult:
    """切片段（copy／重新編碼）→ 量測實際長度 → 串接 → 重新計時逐字字軌（套用錯字修正）→ 標題字軌 →
    外掛 SRT／ASS → mov_text 封裝（``language=zho``、handler_name「課程標題」「口語逐字稿」、不設預設顯示）→
    驗證長度（copy ±2 秒、重新編碼 ±1 影格）→ 清理 ``work_dir``。

    取消時刪除未完成的輸出並回傳 ``status=cancelled``；失敗回傳 ``status=failed`` 與 ``error``（不丟例外）。
    """
    raise NotImplementedError("T23: render")
