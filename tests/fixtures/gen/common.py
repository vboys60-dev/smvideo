"""合成測試資料產生器的共用工具（路徑、時間格式、標準答案比對、外部指令）。

刻意不 import smartcut：這裡的標準答案必須和正式程式碼彼此獨立。
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
EXPECTED_DIR = REPO_ROOT / "tests" / "fixtures" / "expected"
DEFAULT_CACHE_DIR = REPO_ROOT / ".fixtures_cache"


class CheckFailed(RuntimeError):
    """產生結果和標準答案不一致。"""


def check(condition: bool, message: str) -> None:
    if not condition:
        raise CheckFailed(message)


def hms(ms: int) -> str:
    """毫秒轉 HH:MM:SS（只用於整秒的大綱時間）。"""
    s = ms // 1000
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"


def srt_time(ms: int) -> str:
    return f"{hms(ms)},{ms % 1000:03d}"


def to_jsonable(data):
    return json.loads(json.dumps(data, ensure_ascii=False))


def dump_json(data) -> str:
    """縮排 JSON，但把短的物件／陣列收在同一行，方便人工檢視與 diff。"""

    def fmt(value, indent: int) -> str:
        flat = json.dumps(value, ensure_ascii=False)
        if len(flat) + indent <= 100 or not isinstance(value, (dict, list)) or not value:
            return flat
        pad = " " * (indent + 2)
        if isinstance(value, dict):
            body = [f"{pad}{json.dumps(k, ensure_ascii=False)}: {fmt(v, indent + 2)}"
                    for k, v in value.items()]
            open_, close = "{", "}"
        else:
            body = [pad + fmt(v, indent + 2) for v in value]
            open_, close = "[", "]"
        return open_ + "\n" + ",\n".join(body) + "\n" + " " * indent + close

    return fmt(to_jsonable(data), 0) + "\n"


def load_expected(name: str, built: dict, update: bool = False) -> dict:
    """讀取已提交的 expected/<name>.json，並確認和腳本推得的內容一致。

    update=True 時改寫檔案（只在刻意修改測試情境時使用）。
    """
    path = EXPECTED_DIR / f"{name}.json"
    if update:
        EXPECTED_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(dump_json(built), encoding="utf-8", newline="\n")
        print(f"  已更新 {path.relative_to(REPO_ROOT)}")
    check(path.exists(), f"缺少 {path}；請加上 --update-expected 產生")
    committed = json.loads(path.read_text(encoding="utf-8"))
    built = to_jsonable(built)
    if committed != built:
        keys = sorted(k for k in set(committed) | set(built) if committed.get(k) != built.get(k))
        raise CheckFailed(
            f"{path.name} 和 scenario.py 不一致（欄位：{', '.join(keys)}）；"
            "確認修改是刻意的之後，用 --update-expected 重新產生")
    return committed


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", **kwargs)
    if proc.returncode != 0:
        raise RuntimeError(f"指令失敗（{proc.returncode}）：{' '.join(cmd)}\n{proc.stderr[-3000:]}")
    return proc
