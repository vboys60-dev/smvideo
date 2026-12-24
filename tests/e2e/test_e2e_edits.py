"""驗收 7（API 層級）：修改 → 關掉伺服器 → 重新開啟 → 修改還在，重新輸出有反映修改。

用真正的 ``smartcut serve`` 子行程與合成課程影片（GOP 1 秒），不用任何替身。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

import e2e_common as common
from smartcut.core import pipeline
from smartcut.core.project_io import load_project
from smartcut.core.srt import read_srt
from test_pipeline import run_http_flow, wait_job
from test_render import ffprobe_json

pytestmark = [pytest.mark.e2e, pytest.mark.ffmpeg]

KEYS = ["unit:U01", "condensed"]
NEW_TITLE = "改過的第一單元"


@contextmanager
def server() -> Iterator[httpx.Client]:
    """啟動 ``smartcut serve``；離開時用 Ctrl-C 結束（等它把專案寫回磁碟）。"""
    process = subprocess.Popen(
        [sys.executable, "-m", "smartcut", "serve", "--no-browser"],
        cwd=common.REPO, env={**os.environ, "PYTHONPATH": str(common.REPO)},
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )  # fmt: skip
    try:
        ready = re.fullmatch(r"SMARTCUT_READY port=(\d+) token=(\S+)\n", process.stdout.readline())
        assert ready, "伺服器沒有就緒"
        port, token = ready.groups()
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", headers={"X-Smartcut-Token": token},
                          trust_env=False, timeout=120) as client:  # fmt: skip
            yield client
        process.send_signal(signal.SIGINT)
        process.wait(30)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def ok(response: httpx.Response) -> dict:
    assert response.status_code < 300, response.text
    return response.json()


def outputs(job: dict) -> dict[str, dict]:
    """``{key: {檔案種類: 路徑, "seconds": 影片長度, "texts": 逐字字幕, "titles": 標題}}``（讀完就固定下來，
    之後重新輸出會覆蓋同名檔案）。"""
    assert job["status"] == "done", job
    result = {}
    for item in job["result"]["results"]:
        assert item["status"] == "done", item
        files = {f["kind"]: Path(f["path"]) for f in item["files"]}
        result[item["key"]] = {
            "video": files["video"],
            "seconds": float(ffprobe_json(files["video"])["format"]["duration"]),
            "texts": [c.text for c in read_srt(files["speech_srt"])[0]],
            "titles": "\n".join(c.text for c in read_srt(files["title_srt"])[0]),
        }
    return result


def test_edits_survive_restart_and_show_up_in_the_new_render(tmp_path: Path) -> None:
    folder = common.lesson_folder(tmp_path, "gop1")
    project_file = folder / "HTTP輸出" / "project.smartcut.json"
    cues = read_srt(folder / "字幕.srt")[0]
    by_id = {c.id: c for c in cues}

    # 第一次：分析 → 確認 → 輸出，然後做五種修改
    with server() as client:
        before = outputs(run_http_flow(client, folder, "lesson.mp4", KEYS))
        project = ok(client.get("/api/project"))
        cutlist = project["cutlist"]

        restart = next(r for r in cutlist["removals"] if r["cue_ids"] == ["C0013"])
        ok(client.patch(f"/api/removals/{restart['id']}", json={"decision": "apply"}))
        gap = min(cutlist["gaps"], key=lambda g: g["span"]["start_ms"])
        ok(client.patch(f"/api/gaps/{gap['id']}", json={"decision": "delete"}))
        typo = next(t for t in project["typos"] if t["cue_id"] == "C0003")
        ok(client.patch(f"/api/typos/{typo['id']}", json={"decision": "fixed"}))
        ok(client.patch("/api/outline/nodes/U01", json={"title": NEW_TITLE}))
        ok(client.put("/api/selections/unit_clips", json={"U01-04": False}))
        # 手動把第一段的終點提早到第 6 句之後的空白
        first = next(s for s in cutlist["segments"] if s["unit_id"] == "U01")
        inside = [c for c in cues if c.end_ms <= first["snapped"]["end_ms"]]
        new_end = inside[5].end_ms + 200
        segment = ok(client.patch(f"/api/segments/{first['id']}",
                                  json={"user": {"start_ms": 0, "end_ms": new_end}}))["item"]  # fmt: skip
        assert "MID_CUE_MANUAL" not in segment["flags"]
        dropped_by_user = {c.text for c in inside[6:]}

        assert not ok(client.get("/api/review"))["up_to_date"]
        assert client.post("/api/render", json={}).json()["detail"]["code"] == "CONFIRM_REQUIRED"

    # 伺服器已關閉：修改在磁碟上
    saved, warnings = load_project(project_file)
    assert not warnings
    assert saved.outline.units[0].title == NEW_TITLE and saved.outline.units[0].edited
    assert saved.selections.unit_clips == {"U01-04": False}

    # 第二次：新的伺服器行程開啟同一個專案
    with server() as client:
        ok(client.post("/api/project/open", json={"path": str(project_file)}))
        project = ok(client.get("/api/project"))
        cutlist = project["cutlist"]
        assert next(r for r in cutlist["removals"] if r["id"] == restart["id"])["decision"] == "apply"
        assert next(g for g in cutlist["gaps"] if g["id"] == gap["id"])["decision"] == "delete"
        assert next(t for t in project["typos"] if t["id"] == typo["id"])["fixed_text"] == "法服"
        again = next(s for s in cutlist["segments"] if s["id"] == segment["id"])
        assert again["user"] == {"start_ms": 0, "end_ms": new_end} and again["locked"]
        assert project["outline"]["units"][0]["title"] == NEW_TITLE

        plan = {s["key"]: s for s in ok(client.get("/api/plan"))}
        assert NEW_TITLE in plan["unit:U01"]["filename_stem"]
        assert max(p["src_end_ms"] for p in plan["unit:U01"]["pieces"]) <= 182_920 + 1000  # U01-04 已排除
        assert not ok(client.get("/api/review"))["up_to_date"]

        current = ok(client.get("/api/review"))["current_hash"]
        assert ok(client.post("/api/confirm", json={"hash": current}))["up_to_date"]
        job = wait_job(client, ok(client.post("/api/render", json={"keys": KEYS})), timeout=300)
        after = outputs(job)

    # 成品反映了修改
    old_u01, new_u01 = before["unit:U01"], after["unit:U01"]
    assert NEW_TITLE in new_u01["video"].name and NEW_TITLE in new_u01["titles"]
    assert NEW_TITLE not in old_u01["titles"]
    assert new_u01["seconds"] < old_u01["seconds"] - 150  # U01-04 約 157 秒＋手動縮短
    assert dropped_by_user & set(old_u01["texts"]) and not dropped_by_user & set(new_u01["texts"])
    typo_cue = by_id["C0003"].text
    for key in KEYS:
        assert typo_cue in before[key]["texts"] and typo_cue not in after[key]["texts"], key
        assert typo_cue.replace("法符", "法服") in after[key]["texts"], key

    old, new = before["condensed"], after["condensed"]
    gone = [by_id["C0013"].text, *(by_id[c].text for c in gap["cue_ids"])]
    for text in gone:
        assert text in old["texts"] and text not in new["texts"], text
    assert new["seconds"] < old["seconds"] - 8  # 空檔約 11 秒、重來句約 3 秒

    # 重新輸出的結果也存進專案檔
    saved, _ = load_project(project_file)
    assert pipeline.is_confirmed(saved) and [r.key for r in saved.last_render] == KEYS
    assert json.loads((project_file.parent / "cutlist.json").read_text(encoding="utf-8")) == saved.cutlist.model_dump(
        mode="json"
    )
    shutil.rmtree(project_file.parent, ignore_errors=True)
