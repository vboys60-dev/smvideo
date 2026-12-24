"""套件骨架：所有模組可匯入、介面簽名存在、CLI 子命令齊全（T00）。"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
import subprocess
import sys

import pytest

import smartcut
from smartcut import cli

# PLAN 第 6 節各任務「介面」列出的函式（模組 -> 名稱）。這裡凍結名稱；簽名細節見各 stub 的 docstring。
INTERFACES: dict[str, list[str]] = {
    "smartcut.core.timecode": ["format_srt", "parse_srt_time", "parse_timecode", "format_ass", "format_youtube"],
    "smartcut.core.progress": ["CancelToken", "Progress", "scaled", "Cancelled"],
    "smartcut.core.timeparse": ["parse_time_ranges"],
    "smartcut.core.cnnum": ["cn_to_int"],
    "smartcut.core.docx_blocks": ["iter_blocks", "Block"],
    "smartcut.core.outline_parser": ["parse_outline", "find_outline_issues"],
    "smartcut.core.srt": ["read_srt", "write_srt"],
    "smartcut.core.snap": ["build_groups", "snap_start", "snap_end", "snap_span", "neighbor_boundary", "assert_no_mid_cue"],
    "smartcut.core.intervals": ["union", "subtract", "intersect", "merge_close", "find_overlaps", "total_ms", "clip"],
    "smartcut.core.retime": ["retime_cues", "apply_typo_fixes"],
    "smartcut.core.ffbin": ["find_ffmpeg", "env_report", "videotoolbox_works", "FFBins"],
    "smartcut.core.probe": ["probe"],
    "smartcut.core.runner": ["run_ffmpeg", "RunResult", "CancelToken"],
    "smartcut.core.keyframes": ["list_keyframes", "gop_stats"],
    "smartcut.core.audio_scan": ["scan_audio", "detect_silence", "PeaksFile"],
    "smartcut.core.cache": ["fingerprint", "cache_for", "params_hash", "Cache"],
    "smartcut.core.titles": ["build_title_cues"],
    "smartcut.core.subwriters": ["write_ass"],
    "smartcut.core.naming": ["sanitize", "default_filename", "dedupe"],
    "smartcut.core.chapters": ["build_chapters"],
    "smartcut.core.textnorm": ["normalize", "char_bigrams"],
    "smartcut.core.similarity": ["jaccard", "containment", "is_prefix_restart"],
    "smartcut.core.glossary": ["Glossary", "load_glossary", "save_glossary", "load_typo_dict", "add_typo_entries"],
    "smartcut.core.match": ["judge_match", "extract_keyterms"],
    "smartcut.core.disfluency": ["detect_restarts", "detect_offtopic"],
    "smartcut.core.typos": ["find_typo_candidates"],
    "smartcut.core.llm.schema": ["result_schema", "TASK_TO_SUGGESTION"],
    "smartcut.core.llm.bundle": ["export_bundle"],
    "smartcut.core.llm.importer": ["import_result", "import_result_data"],
    "smartcut.core.llm.client": ["run_task", "sdk_available", "estimate_chars"],
    "smartcut.core.project_io": ["load_project", "save_project", "migrate", "compute_confirm_hash"],
    "smartcut.core.recent": ["recent_list", "recent_add"],
    "smartcut.core.paths": ["cache_root", "config_dir", "glossary_path", "typo_dict_path", "default_output_dir", "project_file"],
    "smartcut.core.cutlist": ["build_cutlist", "apply_edit"],
    "smartcut.core.plan": ["plan_outputs", "estimate_lengths"],
    "smartcut.core.highlights": ["build_highlight_candidates"],
    "smartcut.core.render": ["render", "estimate_render_seconds", "select_encoder", "RenderContext", "EncoderChoice"],
    "smartcut.core.csvio": ["export_csv", "import_csv"],
    "smartcut.core.reports": ["write_report", "write_chapters"],
    "smartcut.core.pipeline": ["analyze", "render_all", "PipelineFacade", "DefaultFacade", "ConfirmRequired"],
    "smartcut.server.app": ["create_app", "serve"],
    "smartcut.server.jobs": ["JobManager"],
    "smartcut.server.media": ["range_response", "preview_path"],
    "smartcut.server.security": ["make_token", "install", "check_path_allowed"],
    "smartcut.server.picker": ["pick", "reveal"],
    "smartcut.server.routes_project": ["router"],
    "smartcut.server.routes_media": ["router"],
    "smartcut.server.routes_edit": ["router"],
    "smartcut.server.routes_jobs": ["router"],
    "smartcut.server.routes_io": ["router"],
}

SUBCOMMANDS = ["gui", "serve", "analyze", "render", "check", "export-csv", "import-csv", "llm-export", "llm-import", "llm-run"]


def test_all_modules_import() -> None:
    names = [m.name for m in pkgutil.walk_packages(smartcut.__path__, "smartcut.") if m.name != "smartcut.__main__"]
    for name in names:
        importlib.import_module(name)
    assert set(INTERFACES) <= set(names)


@pytest.mark.parametrize("module", sorted(INTERFACES))
def test_interfaces_exist(module: str) -> None:
    mod = importlib.import_module(module)
    for name in INTERFACES[module]:
        assert hasattr(mod, name), f"{module}.{name} 不存在"


def test_stub_functions_have_docstrings() -> None:
    for module, names in INTERFACES.items():
        mod = importlib.import_module(module)
        for name in names:
            obj = getattr(mod, name)
            if inspect.isfunction(obj):
                assert obj.__doc__ and obj.__doc__.strip(), f"{module}.{name} 缺少 docstring"


def test_stubs_raise_not_implemented() -> None:
    from smartcut.core import cnnum, timeparse

    with pytest.raises(NotImplementedError):
        timeparse.parse_time_ranges("00:00:00--00:00:01")
    with pytest.raises(NotImplementedError):
        cnnum.cn_to_int("十")


def test_cli_help_lists_subcommands(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    for name in SUBCOMMANDS:
        assert name in out
    sub = next(a for a in cli.build_parser()._actions if a.__class__.__name__ == "_SubParsersAction")
    assert list(sub.choices) == SUBCOMMANDS


@pytest.mark.parametrize("name", SUBCOMMANDS)
def test_cli_subcommand_help(name: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main([name, "--help"])
    assert exc.value.code == 0


def test_cli_stub_exit_code(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["check"]) == cli.EXIT_NOT_IMPLEMENTED
    assert "尚未實作" in capsys.readouterr().err
    assert cli.main([]) == cli.EXIT_USAGE


def test_cli_import_is_light() -> None:
    code = "import sys, smartcut.cli; print('fastapi' in sys.modules, 'docx' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.split()
    assert out == ["False", "False"]


def test_python_m_smartcut_help() -> None:
    res = subprocess.run([sys.executable, "-m", "smartcut", "--help"], capture_output=True, text=True)
    assert res.returncode == 0 and "analyze" in res.stdout
