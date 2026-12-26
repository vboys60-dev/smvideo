"""smartcut 命令列介面（T00 凍結子命令與參數，T30 實作）。

匯入本模組不得載入 FastAPI、python-docx 或其他重量級套件，``smartcut --help`` 要能立即回應，
所以各子命令在執行時才匯入需要的模組。

輸出慣例：結果與摘要印在 stdout，進度、警告與錯誤印在 stderr。
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from smartcut import __version__

if TYPE_CHECKING:
    from smartcut.core.models import Cue, ImportReport, Project, RenderSpec
    from smartcut.core.progress import CancelToken, Progress

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_CANCELLED = 130  # 和 shell 對 Ctrl-C 的慣例相同

LLM_TASKS = ("match", "typos", "disfluency", "highlights")
LLM_TOOLS = ("claude", "codex", "agy")


class CliError(Exception):
    """要直接顯示給使用者的錯誤（繁體中文），結束碼 1。"""


# ---------------------------------------------------------------------------
# 共用工具
# ---------------------------------------------------------------------------


def _note(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _ask(question: str) -> bool:
    """詢問 y/N；沒有輸入（管線、背景執行）一律當成 N。"""
    try:
        print(f"{question} [y/N] ", end="", flush=True)
        return input().strip().lower() in ("y", "yes")
    except EOFError:
        print()
        return False


class _ProgressLine:
    """進度顯示：終端機上更新同一行，其他情況（寫到檔案）只在訊息改變時印一行。"""

    def __init__(self, keys: Sequence[str] = ()) -> None:
        self.tty = sys.stderr.isatty()
        self.done = dict.fromkeys(keys, 0.0)  # 多支輸出時，各支的進度
        self.fraction = 0.0
        self.last = ""
        self.width = 0

    def __call__(self, p: Progress) -> None:
        message = p.message
        if p.key in self.done:
            self.done[p.key] = p.fraction
            self.fraction = max(self.fraction, sum(self.done.values()) / len(self.done))
            position = list(self.done).index(p.key) + 1
            message = f"[{position}/{len(self.done)}] {p.key} {p.fraction:4.0%} {message}"
        else:
            self.fraction = max(self.fraction, min(1.0, p.fraction))
        if self.tty:
            text = f"{self.fraction:4.0%} {message}"
            pad = " " * max(0, self.width - len(text))
            self.width = len(text)
            print(f"\r{text}{pad}", end="", file=sys.stderr, flush=True)
        else:
            step = p.key if p.key in self.done else p.message
            if step and step != self.last:
                self.last = step
                _note(f"{self.fraction:4.0%} {message}")

    def close(self) -> None:
        if self.tty and self.width:
            print(file=sys.stderr, flush=True)


@contextmanager
def _cancel_on_ctrl_c() -> Iterator[CancelToken]:
    """Ctrl-C 先走正常的取消流程（停掉 ffmpeg、清掉暫存檔）；再按一次才強制中斷。"""
    from smartcut.core.progress import CancelToken

    token = CancelToken()

    def handler(signum: int, frame: object) -> None:
        if token.is_cancelled:
            raise KeyboardInterrupt
        token.cancel()
        _note("\n取消中…（再按一次 Ctrl-C 強制結束）")

    if threading.current_thread() is not threading.main_thread():
        yield token
        return
    previous = signal.signal(signal.SIGINT, handler)
    try:
        yield token
    finally:
        signal.signal(signal.SIGINT, previous)


def _load(path: str) -> tuple[Project, Path]:
    """讀取專案檔。輸出一律以專案檔所在資料夾為準（和伺服器相同），警告印在 stderr。"""
    from smartcut.core.project_io import load_project

    project_path = Path(os.path.abspath(os.path.expanduser(path)))
    if not project_path.is_file():
        raise CliError(f"找不到專案檔：{project_path}")
    try:
        project, warnings = load_project(project_path)
    except (ValueError, OSError) as exc:
        raise CliError(f"無法開啟專案檔：{exc}") from exc
    for warning in warnings:
        _note(f"警告：{warning.message}")
    project.output_dir = str(project_path.parent)
    return project, project_path


def _cues_of(project: Project) -> list[Cue]:
    """讀字幕；內容和專案記錄不同時更新 ``inputs.srt``（呼叫端存檔後需要重新確認）。"""
    from smartcut.core import pipeline

    return pipeline.load_cues(project)


def _require_cutlist(project: Project) -> None:
    if project.cutlist is None or project.outline is None:
        raise CliError("專案還沒有分析過，沒有剪輯清單；請先執行 smartcut analyze 或在 GUI 按「分析」。")


def _pending_lines(project: Project) -> list[str]:
    """還沒處理的項目（和 GUI 的「待確認」相同的算法）。"""
    cutlist = project.cutlist
    assert cutlist is not None
    counts = {
        "待確認的問題": sum(i.severity == "pending" for i in cutlist.issues),
        "未決定的空檔": sum(g.decision == "pending" for g in cutlist.gaps),
        "未審核的刪除候選（不含靜音）": sum(r.decision == "pending" and r.kind != "silence" for r in cutlist.removals),
        "未處理的錯字候選": sum(t.decision == "pending" for t in project.typos),
        "未處理的建議": sum(s.status == "open" for s in project.suggestions),
    }
    return [f"  {name}：{count}" for name, count in counts.items() if count]


def _update_latest(project_path: Path, mutate: Callable[[Project], None]) -> bool:
    """重新讀最新的專案檔、套用 mutate(latest)、存檔。讀取到寫入之間檔案又被改過就重來，最多 3 次；仍不行回傳 False，不覆寫。"""
    from smartcut.core.project_io import file_stamp, load_project, save_project

    for _ in range(3):
        stamp = file_stamp(project_path)
        latest, _warnings = load_project(project_path)
        mutate(latest)
        if file_stamp(project_path) == stamp:
            save_project(latest, project_path)
            return True
    return False


# ---------------------------------------------------------------------------
# gui／serve／check
# ---------------------------------------------------------------------------


def _cmd_gui(args: argparse.Namespace) -> int:
    from smartcut.server.app import serve

    serve(port=args.port, open_browser=True, project_path=args.project, window=args.window)
    return EXIT_OK


def _cmd_serve(args: argparse.Namespace) -> int:
    from smartcut.server.app import serve

    serve(port=args.port, open_browser=not args.no_browser, project_path=args.project)
    return EXIT_OK


def _cmd_check(args: argparse.Namespace) -> int:
    from smartcut.core.ffbin import env_report

    report = env_report()

    def mark(ok: bool) -> str:
        return "可用" if ok else "無法使用"

    for name, info in (("ffmpeg", report.ffmpeg), ("ffprobe", report.ffprobe)):
        if info.path is None:
            print(f"{name}：找不到")
        else:
            state = "" if info.ok else "（版本過舊或無法執行）"
            print(f"{name}：{info.version or '未知版本'} {info.path}{state}")
    print("編碼器：" + "、".join(f"{name} {mark(ok)}" for name, ok in report.encoders.items()))
    print(f"硬體編碼（videotoolbox）試跑：{mark(report.videotoolbox_ok)}")
    print(f"Python：{report.python}（{report.platform}）")
    installed = "已安裝" if report.llm_sdk_installed else "未安裝"
    key = "有" if report.llm_key_present else "沒有"
    print(f"Claude API（選用）：套件{installed}，{key}金鑰")
    if report.install_hint:
        print(f"\n{report.install_hint}")
        return EXIT_ERROR
    print("\n環境檢查通過。")
    return EXIT_OK


# ---------------------------------------------------------------------------
# analyze／render
# ---------------------------------------------------------------------------


def _existing_project(fresh: Project, project_path: Path) -> Project | None:
    """輸出資料夾裡已有同一組輸入檔的專案時沿用它，重新分析才會保留使用者的修改。"""
    from smartcut.core.project_io import load_project

    if not project_path.is_file():
        return None
    try:
        project, _ = load_project(project_path)
    except (ValueError, OSError):
        return None
    same = all(
        os.path.realpath(getattr(project.inputs, name).path) == os.path.realpath(getattr(fresh.inputs, name).path)
        for name in ("video", "srt", "outline")
    )
    return project if same else None


def _cmd_analyze(args: argparse.Namespace) -> int:
    from smartcut.core import paths, pipeline
    from smartcut.core.project_io import file_stamp, save_project
    from smartcut.core.recent import recent_add
    from smartcut.core.timecode import format_duration

    project = pipeline.create_project(args.video, args.srt, args.outline, args.out)
    project_path = paths.project_file(project.output_dir)
    stamp = file_stamp(project_path)
    existing = _existing_project(project, project_path)
    if existing is not None:
        _note("輸出資料夾已有同一組檔案的專案：重新分析，並保留先前的修改。")
        existing.output_dir = project.output_dir
        project = existing

    line = _ProgressLine()
    with _cancel_on_ctrl_c() as cancel:
        try:
            project = pipeline.analyze(project, line, cancel)
        finally:
            line.close()
    project_path.parent.mkdir(parents=True, exist_ok=True)
    if project_path.exists() and (existing is None or file_stamp(project_path) != stamp):
        # 同一個資料夾裡是別的專案，或分析期間 GUI 存過檔：改名保留，不直接蓋掉（和 GUI 建立專案相同）
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = project_path.with_name(f"{project_path.stem}.{stamp}{project_path.suffix}")
        project_path.rename(backup)
        _note(f"原有的專案檔已改名保留：{backup}")
    save_project(project, project_path)
    try:
        recent_add(project_path, project.name)
    except OSError as exc:
        _note(f"警告：無法更新最近開啟清單：{exc}")

    outline, cutlist, media = project.outline, project.cutlist, project.media
    assert outline is not None and cutlist is not None and media is not None
    print(f"分析完成：{project.name}（{format_duration(media.duration_ms)}）")
    print(f"  大綱：{len(outline.units)} 個單元、{len(outline.axes)} 個主軸，{len(outline.outline_issues)} 個時間疑點")
    print(
        f"  剪輯清單：{len(cutlist.segments)} 段、{len(cutlist.gaps)} 個空檔、{len(cutlist.removals)} 個刪除候選；"
        f"精華候選 {len(project.highlights.candidates)} 段、錯字候選 {len(project.typos)} 個"
    )
    for text in _pending_lines(project):
        print(text)
    print(f"專案檔：{project_path}")
    print(f"接著用 GUI 檢查並確認：smartcut gui \"{project_path}\"")
    return EXIT_OK


def _print_render_summary(project: Project, specs: Sequence[RenderSpec]) -> None:
    from smartcut.core.timecode import format_duration

    print(f"即將輸出 {len(specs)} 支影片到 {project.output_dir}：")
    for spec in specs:
        mode = "copy" if spec.encode == "copy" else "重新編碼"
        print(f"  {spec.key}  {spec.display_title}  {format_duration(spec.expected_duration_ms)}（{mode}）")
        for warning in spec.warnings:
            print(f"    注意：{warning}")
    known = [s.est_seconds for s in specs if s.est_seconds is not None]
    if known:
        print(f"預估時間：約 {max(1, round(sum(known)))} 秒")
    pending = _pending_lines(project)
    if pending:
        print("還沒處理的項目（會依設定的預設規則輸出）：")
        print("\n".join(pending))


def _cmd_render(args: argparse.Namespace) -> int:
    from smartcut.core import pipeline
    from smartcut.core.models import RenderStatus, ReviewState
    from smartcut.core.project_io import compute_confirm_hash, file_stamp, save_project
    from smartcut.core.timecode import format_duration

    # 讀取前記下檔案狀態：之後專案檔被改過（例如 GUI 存檔）就不能拿手上的舊內容存回去或輸出
    stamp = file_stamp(os.path.abspath(os.path.expanduser(args.project)))
    project, project_path = _load(args.project)
    _require_cutlist(project)
    _cues_of(project)
    if project.reanalyze_needed:
        raise CliError("字幕、大綱或分析參數改過，剪輯清單還是舊的結果；請先在 GUI 按「重新分析（保留我的修改）」，或重新執行 smartcut analyze。")
    planned = pipeline.plan(project)
    specs = pipeline.select_specs(planned, args.only)
    confirmed = pipeline.is_confirmed(project)
    shown: dict[str, list[str]] = {}  # 摘要已印過的警告
    if not confirmed:
        _print_render_summary(project, specs)
        shown = {s.key: s.warnings for s in specs}
        if args.only:
            print(f"注意：這次確認適用整個專案（共 {len(planned)} 支），之後不加 --only 也會直接輸出其他成品。")
        reason = "確認後又有修改" if project.review.confirmed_hash else "剪輯清單尚未確認"
        if args.yes:
            _note(f"{reason}；已使用 --yes 略過詢問，並記錄確認時間。")
        elif not _ask(f"{reason}。確認以上內容並開始輸出？"):
            _note("沒有確認，未輸出任何檔案。")
            return EXIT_ERROR
    if file_stamp(project_path) != stamp:
        raise CliError("專案檔在等待期間被修改過（可能是 GUI 存檔），沒有輸出；請重新執行一次。")
    if not confirmed:
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        project.review = ReviewState(confirmed_at=now, confirmed_hash=compute_confirm_hash(project))
        save_project(project, project_path)

    line = _ProgressLine([s.key for s in specs])
    with _cancel_on_ctrl_c() as cancel:
        try:
            results = pipeline.render_all(project, args.only, line, cancel)
        finally:
            line.close()
    # 輸出可能跑很久，期間 GUI 可能存過檔：重新讀取最新的專案檔，只更新輸出結果
    def record(latest: Project) -> None:
        if latest.id != project.id:
            raise CliError("專案檔已換成別的專案")
        latest.last_render = pipeline.merge_results(latest.last_render, results)

    try:
        saved = _update_latest(project_path, record)
    except (CliError, ValueError, OSError) as exc:
        _note(f"警告：{exc}")
        saved = False
    if not saved:
        _note("影片已輸出，但專案檔沒有更新輸出紀錄")

    labels = {RenderStatus.DONE: "完成", RenderStatus.FAILED: "失敗", RenderStatus.CANCELLED: "已取消"}
    for result in results:
        detail = f"  {format_duration(result.duration_ms)}" if result.status == RenderStatus.DONE else ""
        if result.status == RenderStatus.FAILED:
            detail = f"：{result.error}"
        print(f"[{labels[result.status]}] {result.key}{detail}")
        for file in result.files:
            print(f"    {file.path}")
        for warning in result.warnings:
            if warning not in shown.get(result.key, []):
                print(f"    注意：{warning}")
    count = sum(r.status == RenderStatus.DONE for r in results)
    print(f"{count}／{len(results)} 支完成，輸出資料夾：{project.output_dir}")
    if any(r.status == RenderStatus.CANCELLED for r in results):
        return EXIT_CANCELLED
    return EXIT_OK if count == len(results) else EXIT_ERROR


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------


def _cmd_export_csv(args: argparse.Namespace) -> int:
    from smartcut.core.csvio import export_csv
    from smartcut.core.render import is_input_file

    project, project_path = _load(args.project)
    _require_cutlist(project)
    target = Path(args.out).expanduser() if args.out else project_path.parent / "cutlist.csv"
    target.parent.mkdir(parents=True, exist_ok=True)
    project_files = (project_path, project_path.with_name(project_path.name + ".bak"))
    if is_input_file(project, target) or (
        target.exists() and any(p.exists() and os.path.samefile(p, target) for p in project_files)
    ):
        raise CliError(f"匯出目標是專案的輸入檔或專案檔，沒有寫入：{target}")
    export_csv(project.cutlist, project.outline, target)
    print(f"已匯出：{target}")
    return EXIT_OK


def _cmd_import_csv(args: argparse.Namespace) -> int:
    from smartcut.core.csvio import import_csv
    from smartcut.core.cutlist import rebuild_gaps, refresh_with_cues
    from smartcut.core.project_io import save_project

    project, project_path = _load(args.project)
    _require_cutlist(project)
    updated, report = import_csv(project, Path(args.csv).expanduser(), args.dry_run)
    for change in report.changed:
        print(f"{change.id}  {change.field}：{change.old} → {change.new}")
    for item in report.rejected:
        print(f"拒絕（第 {item.index} 列 {item.id or ''} {item.field or ''}）：{item.reason}")
    if report.unknown_ids:
        print(f"專案裡沒有這些 ID：{'、'.join(report.unknown_ids)}")
    print(f"{len(report.changed)} 處修改、{len(report.rejected)} 處拒絕、{len(report.unknown_ids)} 個不認得的 ID")
    if args.dry_run:
        print("--dry-run：沒有寫回專案。")
    elif report.changed:
        cues = _cues_of(updated)
        cutlist = refresh_with_cues(updated.cutlist, cues)
        updated.cutlist = rebuild_gaps(cutlist, updated.outline, cues, updated.media, updated.settings)
        save_project(updated, project_path)
        print(f"已更新專案：{project_path}（輸出前需要重新確認）")
    return EXIT_OK


# ---------------------------------------------------------------------------
# LLM
# ---------------------------------------------------------------------------


def _store_suggestions(project: Project, project_path: Path, report: ImportReport) -> None:
    """把通過驗證的建議加入專案、存檔並印出報告。"""
    # 呼叫端已跑過 _cues_of(project)，所以這是分析實際看到的專案與字幕
    analyzed = (project.id, project.inputs.srt.sha1)

    def add(latest: Project) -> None:
        _cues_of(latest)  # sha1 更新成現在磁碟上的字幕
        if (latest.id, latest.inputs.srt.sha1) != analyzed:
            raise CliError("專案或字幕在分析期間換過，建議沒有寫入；請重新執行一次。")
        first = max((int(s.id[2:]) for s in latest.suggestions if s.id[2:].isdigit()), default=0) + 1
        added = [s.model_copy(update={"id": f"SG{first + n:03d}"}) for n, s in enumerate(report.accepted)]
        latest.suggestions = [*latest.suggestions, *added]

    # 分析可能跑很久，期間 GUI 可能存過檔：加到最新的專案檔上，建議的編號接在現有的後面
    if report.accepted and not _update_latest(project_path, add):
        raise CliError("專案檔一直被其他程式修改，建議沒有寫入；請稍後重新執行一次。")
    print(f"共 {report.total} 筆，{len(report.accepted)} 筆成為待接受的建議（在 GUI 接受後才生效）")
    if report.skipped_locked:
        print(f"已手動鎖定而略過：{'、'.join(report.skipped_locked)}")
    for label, items in (("拒絕", report.rejected), ("未判斷", report.undetermined)):
        for item in items:
            print(f"{label}（第 {item.index + 1} 筆 {item.id or ''} {item.field or ''}）：{item.reason}")


def _cmd_llm_export(args: argparse.Namespace) -> int:
    from smartcut.core.llm.bundle import export_bundle
    from smartcut.core.models import LlmTask

    project, _ = _load(args.project)
    written = export_bundle(project, _cues_of(project), LlmTask(args.task), Path(args.out).expanduser())
    for path in written:
        print(path)
    folder = written[0].parent
    print(
        f"在 Claude Code 輸入：讀 {written[0]}，依指示分析 {written[1].name}，寫出 {args.task}_result.json\n"
        f"完成後匯入：smartcut llm-import \"{args.project}\" \"{folder / f'{args.task}_result.json'}\""
    )
    return EXIT_OK


def _cmd_llm_import(args: argparse.Namespace) -> int:
    from smartcut.core.llm.importer import import_result

    project, project_path = _load(args.project)
    _cues_of(project)
    _store_suggestions(project, project_path, import_result(project, Path(args.result).expanduser()))
    return EXIT_OK


def _cmd_llm_run(args: argparse.Namespace) -> int:
    from smartcut.core.llm import client
    from smartcut.core.models import LlmTask

    project, project_path = _load(args.project)
    task = LlmTask(args.task)
    model = args.model or project.settings.llm.model
    if not project.settings.llm.api_enabled:
        raise CliError("這個專案沒有啟用 Claude API 分析（預設停用）。請先在 GUI「大綱與選用」分頁開啟。")
    cues = _cues_of(project)
    print(f"將送出約 {client.estimate_chars(project, cues, task)} 個字元的字幕與大綱到 Claude API（模型 {model}）。")
    if not args.yes and not _ask("確定送出？"):
        _note("沒有確認，未送出任何資料。")
        return EXIT_ERROR
    line = _ProgressLine()
    with _cancel_on_ctrl_c() as cancel:
        try:
            report = client.run_task(project, cues, task, model=args.model, cancel=cancel, on_progress=line)
        finally:
            line.close()
    _store_suggestions(project, project_path, report)
    return EXIT_OK


def _cmd_llm_tools(args: argparse.Namespace) -> int:
    from smartcut.core.llm import local_cli

    for info in local_cli.detect_all():
        if info.path is None:
            print(f"{info.name}：未安裝")
            continue
        print(f"{info.name}：{info.version or '版本未知'}  {info.path}")
        print("  自動分析：支援" if info.auto else f"  自動分析：未支援。{info.reason}")
        if info.models:
            print("  模型：")
            for choice in info.models:
                note = f"（{choice.note}）" if choice.note else ""
                levels = f" 檔位：{'／'.join(choice.efforts)}" if choice.efforts else ""
                print(f"    {choice.name}{note}{levels}")
        if info.models_note:
            print(f"    {info.models_note}")
        if not any(c.efforts for c in info.models):  # 有的話各模型的檔位已列在上面
            if info.efforts:
                print(f"  檔位：{'／'.join(info.efforts)}（是否生效依模型而定）")
            else:
                print("  檔位：不支援指定")
        if info.auto:
            model = info.default_model or "無法決定，需用 --model 指定"
            print(f"  llm-auto 預設：模型 {model}、檔位 {info.default_effort or '不指定'}")
    return EXIT_OK


def _cmd_llm_auto(args: argparse.Namespace) -> int:
    from smartcut.core.llm import local_cli
    from smartcut.core.models import LlmTask

    project, project_path = _load(args.project)
    task = LlmTask(args.task)
    info = local_cli.choose_tool(args.tool)
    model, effort = local_cli.resolve_choice(info, args.model, args.effort)
    cues = _cues_of(project)
    calls, chars = local_cli.estimate_chars(project, cues, task)
    print(
        f"將用 {info.name}（模型 {model}、檔位 {effort or '不指定'}）分 {calls} 次送出約 {chars} 個字元的字幕與大綱，"
        "使用你在這個 CLI 登入帳號的用量。"
    )
    if not args.yes and not _ask("確定送出？"):
        _note("沒有確認，未送出任何資料。")
        return EXIT_ERROR
    line = _ProgressLine()
    with _cancel_on_ctrl_c() as cancel:
        try:
            report = local_cli.run_task(
                project, cues, task, info, model, effort, timeout=args.timeout, cancel=cancel, on_progress=line
            )
        finally:
            line.close()
    _store_suggestions(project, project_path, report)
    return EXIT_OK


# ---------------------------------------------------------------------------
# 進入點
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="smartcut",
        description="課程影片智能剪片工具：依大綱與逐字稿產生剪輯清單，在 GUI 確認後輸出章節短片、精簡版與重點精華。",
    )
    parser.add_argument("--version", action="version", version=f"smartcut {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<子命令>")

    p = sub.add_parser("gui", help="開啟 GUI（啟動本機伺服器並開啟瀏覽器）")
    p.add_argument("project", nargs="?", help="要開啟的專案檔（選用）")
    p.add_argument("--port", type=int, default=0, help="埠號，0 表示自動選擇（預設 0）")
    p.add_argument("--window", action="store_true", help="用 pywebview 開原生視窗，不開瀏覽器（需要 smartcut[desktop]）")
    p.set_defaults(func=_cmd_gui)

    p = sub.add_parser("serve", help="只啟動本機伺服器（給 Electron 等宿主程式使用）")
    p.add_argument("--port", type=int, default=0, help="埠號，0 表示自動選擇（預設 0）")
    p.add_argument("--no-browser", action="store_true", help="不要自動開啟瀏覽器")
    p.add_argument("--project", help="啟動時開啟的專案檔")
    p.set_defaults(func=_cmd_serve)

    p = sub.add_parser("analyze", help="分析影片、逐字稿與大綱，產生剪輯清單（專案檔）")
    p.add_argument("video", help="影片檔（mp4／mov／mkv…）")
    p.add_argument("--srt", required=True, help="逐字稿 SRT")
    p.add_argument("--outline", required=True, help="課程大綱 .docx")
    p.add_argument("--out", help="輸出資料夾（預設：影片旁的 <影片名>_剪輯輸出/）")
    p.set_defaults(func=_cmd_analyze)

    p = sub.add_parser("render", help="依專案設定輸出影片與字幕（需要先確認剪輯清單）")
    p.add_argument("project", help="專案檔 project.smartcut.json")
    p.add_argument("--only", nargs="+", metavar="KEY", help="只輸出這些 render key（例如 unit:U01 condensed）")
    p.add_argument("--yes", action="store_true", help="略過確認詢問（批次處理用；會記錄確認時間）")
    p.set_defaults(func=_cmd_render)

    p = sub.add_parser("check", help="檢查 ffmpeg／ffprobe 與可用編碼器，缺少時印出安裝說明")
    p.set_defaults(func=_cmd_check)

    p = sub.add_parser("export-csv", help="匯出剪輯清單 CSV（可用 Excel 修改後匯回）")
    p.add_argument("project", help="專案檔")
    p.add_argument("--out", help="CSV 路徑（預設：輸出資料夾內的 cutlist.csv）")
    p.set_defaults(func=_cmd_export_csv)

    p = sub.add_parser("import-csv", help="匯回修改過的剪輯清單 CSV，並列出差異")
    p.add_argument("project", help="專案檔")
    p.add_argument("csv", help="CSV 檔")
    p.add_argument("--dry-run", action="store_true", help="只列出差異，不寫回專案")
    p.set_defaults(func=_cmd_import_csv)

    p = sub.add_parser("llm-export", help="匯出給 Claude Code 分析的 prompt 與資料（路徑 B）")
    p.add_argument("project", help="專案檔")
    p.add_argument("--task", required=True, choices=LLM_TASKS, help="分析任務")
    p.add_argument("--out", default="llm", help="輸出資料夾（預設 llm/）")
    p.set_defaults(func=_cmd_llm_export)

    p = sub.add_parser("llm-import", help="匯入 LLM 分析結果 JSON，成為待接受的建議")
    p.add_argument("project", help="專案檔")
    p.add_argument("result", help="結果 JSON 檔")
    p.set_defaults(func=_cmd_llm_import)

    p = sub.add_parser("llm-run", help="直接呼叫 Claude API 分析（路徑 C，需要 smartcut[llm] 與金鑰）")
    p.add_argument("project", help="專案檔")
    p.add_argument("--task", required=True, choices=LLM_TASKS, help="分析任務")
    p.add_argument("--model", help="模型（預設：專案設定的 settings.llm.model）")
    p.add_argument("--yes", action="store_true", help="略過送出前的字元數確認")
    p.set_defaults(func=_cmd_llm_run)

    p = sub.add_parser("llm-tools", help="列出已安裝的 claude／codex／agy CLI、可選模型與檔位")
    p.set_defaults(func=_cmd_llm_tools)

    p = sub.add_parser("llm-auto", help="呼叫已登入的訂閱版 CLI 分析，結果成為待接受的建議")
    p.add_argument("project", help="專案檔")
    p.add_argument("--task", required=True, choices=LLM_TASKS, help="分析任務")
    p.add_argument("--tool", choices=LLM_TOOLS, help="CLI（預設：第一個能自動執行的 claude 或 codex）")
    p.add_argument("--model", help="模型名稱或別名（預設：claude 用 sonnet，codex 用清單中的平價模型）")
    p.add_argument("--effort", help="檔位（預設 medium；可用值見 llm-tools）")
    p.add_argument("--timeout", type=float, default=600, help="每個單元的逾時秒數（預設 600）")
    p.add_argument("--yes", action="store_true", help="略過送出前的確認")
    p.set_defaults(func=_cmd_llm_auto)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        return EXIT_USAGE

    from smartcut.core.ffbin import FFmpegNotFound
    from smartcut.core.llm.client import LlmUnavailable
    from smartcut.core.llm.local_cli import LocalCliError
    from smartcut.core.progress import Cancelled
    from smartcut.core.runner import FFmpegError

    try:
        return int(func(args))
    except (Cancelled, KeyboardInterrupt):
        _note("已取消。")
        return EXIT_CANCELLED
    except (CliError, FFmpegNotFound, FFmpegError, LlmUnavailable, LocalCliError, ValueError, OSError) as exc:
        _note(f"錯誤：{exc}")
        return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
