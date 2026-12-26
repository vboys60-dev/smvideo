"""伺服器的記憶體狀態與自動存檔（T24 擁有）。

規則：
- ``_project`` 只整份替換，不在外面原地修改。編輯端點先 ``draft()`` 複本、改完再 ``commit()``，
  失敗時原本的專案不受影響；背景工作拿到的快照也不會被編輯改到。
- 讀寫專案一律持有 ``lock``（FastAPI 的同步端點在多個執行緒上跑）。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from smartcut.core.models import (
    Cue,
    JobKind,
    JobStatus,
    LengthEstimates,
    Product,
    ProductEstimate,
    Project,
    ProjectWarning,
    ProjectWarningCode,
    ReviewState,
)
from smartcut.core.project_io import ensure_serializable, file_stamp, outline_warning, save_project

if TYPE_CHECKING:
    from smartcut.core.audio_scan import PeaksFile
    from smartcut.core.llm.local_cli import ToolInfo
    from smartcut.core.pipeline import PipelineFacade
    from smartcut.server.jobs import JobManager

log = logging.getLogger("smartcut.server")

AUTOSAVE_DELAY_S = 1.0
_ACTIVE = (JobStatus.QUEUED, JobStatus.RUNNING)


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


class ServerState:
    """目前開啟的專案、背景工作與自動存檔。"""

    def __init__(self, facade: "PipelineFacade", jobs: "JobManager", autosave_delay: float = AUTOSAVE_DELAY_S) -> None:
        self.facade = facade
        self.jobs = jobs
        self.autosave_delay = autosave_delay
        self.lock = threading.RLock()
        self.generation = 0
        """換專案（新建／開啟）時遞增；背景工作完成時用它判斷結果還能不能寫回。"""
        self.peaks_memo: dict[str, "PeaksFile"] = {}
        self.peaks_jobs: dict[str, str] = {}
        self.cli_tools: list["ToolInfo"] | None = None
        """訂閱版 CLI 的偵測結果快取（和專案無關）；讀寫持有 ``cli_lock``，不要持有 ``lock``（偵測很慢）。"""
        self.cli_lock = threading.Lock()
        self._project: Project | None = None
        self._path: Path | None = None
        self._dirty = False
        self._content_dirty = False  # 距上次存檔有沒有內容（ui 以外）的變更；沒有就不更新 .bak
        self._timer: threading.Timer | None = None
        self._stamp: tuple[int, int] | None = None  # 上次讀寫專案檔之後的檔案狀態
        self._save_error: str | None = None
        self.warnings: list[ProjectWarning] = []
        """開啟專案時的警告；重新分析成功後移除「內容已變更」類。"""

    # -- 讀取 --------------------------------------------------------------

    @property
    def has_project(self) -> bool:
        return self._project is not None

    def require(self) -> Project:
        """目前的專案（只讀，不要原地修改）；沒有時 404 ``NO_PROJECT``。"""
        with self.lock:
            if self._project is None:
                raise _error(404, "NO_PROJECT", "還沒有開啟專案")
            return self._project

    def require_path(self) -> Path:
        with self.lock:
            self.require()
            assert self._path is not None
            return self._path

    def draft(self) -> Project:
        """可以自由修改的完整複本。"""
        return self.require().model_copy(deep=True)

    def has_active_job(self, *kinds: JobKind) -> bool:
        return any(j.kind in kinds and j.status in _ACTIVE for j in self.jobs.list())

    def ensure_not_analyzing(self) -> None:
        if self.has_active_job(JobKind.ANALYZE):
            raise _error(409, "JOB_RUNNING", "分析工作執行中，暫時不能使用這個功能")

    def ensure_switchable(self) -> None:
        """分析／輸出／LLM 工作的結果要寫回目前的專案，執行中不能換專案。"""
        if self.has_active_job(JobKind.ANALYZE, JobKind.RENDER, JobKind.LLM):
            raise _error(409, "JOB_RUNNING", "還有背景工作在執行，請等它完成或取消後再開啟其他專案")

    def load_cues(self) -> list[Cue]:
        """``facade.load_cues``。SRT 內容變了時 facade 會更新 ``inputs.srt``，這裡把它寫回專案
        （確認 hash 隨之改變，需要重新確認）。"""
        with self.lock:
            project = self.require()
            probe = project.model_copy(update={"inputs": project.inputs.model_copy(deep=True)})
            cues = self.facade.load_cues(probe)
            if probe.inputs.srt != project.inputs.srt:
                update: dict = {"inputs": probe.inputs}
                if project.cutlist is not None:  # 換了字幕，剪輯清單還是用舊字幕算的
                    update.update(reanalyze_needed=True, review=ReviewState())
                self.commit(project.model_copy(update=update))
            return cues

    def try_load_cues(self) -> list[Cue] | None:
        """讀得到字幕就回傳；SRT 不見或壞掉時回傳 None（不影響和字幕無關的操作）。"""
        try:
            return self.load_cues()
        except (OSError, ValueError):
            log.warning("讀取字幕失敗", exc_info=True)
            return None

    def estimates(self) -> LengthEstimates:
        """目前專案的長度預估；尚未分析時全部是 0。估算失敗只記錄，不讓已成功的編輯變成錯誤。"""
        project = self.require()
        if project.cutlist is None:
            return {product: ProductEstimate() for product in Product}
        try:
            return self.facade.estimate(project)
        except Exception:
            log.warning("長度預估失敗", exc_info=True)
            return {}

    # -- 寫入與存檔 --------------------------------------------------------

    def open(self, project: Project, path: Path, warnings: Sequence[ProjectWarning] = ()) -> None:
        """換成另一個專案（呼叫端先 ``flush()``）。"""
        with self.lock:
            self._cancel_timer()
            self._project, self._path, self._dirty = project, path, False
            self._content_dirty = False
            self._stamp, self._save_error, self.warnings = file_stamp(path), None, list(warnings)
            self.generation += 1

    def commit(self, project: Project, *, save_now: bool = False, backup: bool = True) -> None:
        """換上修改後的專案並排定自動存檔（debounce）。含有存不進檔案的文字時丟 ValueError，原本的專案不變。
        ``backup=False``：只改了介面狀態，這次修改本身不需要更新 ``.bak``。"""
        ensure_serializable(project)
        with self.lock:
            self._project = project
            self._dirty = True
            self._content_dirty = self._content_dirty or backup
            self._cancel_timer()
            if save_now:
                self._autosave()
            else:
                self._timer = threading.Timer(self.autosave_delay, self._autosave)
                self._timer.daemon = True
                self._timer.start()

    def save_now(self) -> str:
        """立即存檔，回傳 ``updated_at``。失敗時丟 OSError 或 ValueError。"""
        with self.lock:
            project = self.require()
            assert self._path is not None
            self._cancel_timer()
            self._write(project)
            return project.updated_at

    def _write(self, project: Project) -> None:
        """存檔。專案檔在上次讀寫後被別的程式（CLI）改過時不覆寫：這裡的版本另存一份，丟 OSError。"""
        assert self._path is not None
        try:
            if self.changed_on_disk():
                aside = self._path.with_name(f"{self._path.stem}.未存的修改{self._path.suffix}")
                save_project(project, aside)
                raise OSError(f"專案檔已被其他程式修改，沒有覆寫；這裡的修改另存在 {aside.name}，請重新載入專案")
            save_project(project, self._path, backup=self._content_dirty)
        except (OSError, ValueError) as exc:
            self._save_error = str(exc)
            raise
        self._dirty, self._save_error, self._stamp = False, None, file_stamp(self._path)
        self._content_dirty = False

    def changed_on_disk(self) -> bool:
        now = file_stamp(self._path) if self._path is not None else None
        return now is not None and now != self._stamp

    def ensure_current_on_disk(self) -> None:
        """專案檔被別的程式改過時擋下確認與輸出：畫面上的內容已不是磁碟上的版本。"""
        with self.lock:  # 自己存檔到一半（檔案換了、_stamp 還沒更新）不算外部修改
            if self.changed_on_disk():
                raise _error(409, "PROJECT_CHANGED_ON_DISK", "專案檔已被其他程式修改，請先重新載入專案再確認輸出")

    def status(self) -> dict[str, Any]:
        """``GET /api/project/status``：存檔是否完成、專案檔是否被外部改過、目前仍有效的警告。"""
        with self.lock:
            project = self.require()
            outline = outline_warning(project)
            kept = [w for w in self.warnings if not (w.code == ProjectWarningCode.INPUT_CHANGED and w.path == project.inputs.outline.path)]
            return {
                "dirty": self._dirty,
                "save_error": self._save_error,
                "changed_on_disk": self.changed_on_disk(),
                "warnings": [*kept, *([outline] if outline else [])],
            }

    def flush(self) -> None:
        """有還沒寫出的修改就立刻寫；存檔失敗時丟 OSError 或 ValueError。"""
        with self.lock:
            if self._dirty and self._project is not None:
                self.save_now()

    def _autosave(self) -> None:
        with self.lock:
            if not self._dirty or self._project is None or self._path is None:
                return
            try:
                self._write(self._project)
            except (OSError, ValueError):
                log.error("自動存檔失敗：%s", self._path, exc_info=True)

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def close(self) -> None:
        """伺服器結束：取消背景工作並寫出尚未存的修改。"""
        self.jobs.shutdown()
        try:
            self.flush()
        except (OSError, ValueError):
            log.error("關閉伺服器時存檔失敗：%s", self._path, exc_info=True)
