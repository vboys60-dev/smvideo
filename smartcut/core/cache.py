"""影片指紋與快取目錄（T12 擁有，PLAN 1.4）。"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from os import PathLike
from pathlib import Path, PurePath
from typing import Any

from pydantic import BaseModel

from smartcut.core import paths

FINGERPRINT_EDGE_BYTES = 1024 * 1024


def fingerprint(path: str | PathLike[str], mtime_ns: int | None = None) -> str:
    """影片指紋 = sha1(檔案大小 + mtime_ns + 前 1MB + 後 1MB) 的 hex 字串。不讀整支檔案。

    ``mtime_ns`` 有給時取代檔案目前的 mtime（用來和先前記錄的指紋比對內容）。
    """
    with open(path, "rb") as fh:
        stat = os.fstat(fh.fileno())
        mtime_ns = stat.st_mtime_ns if mtime_ns is None else mtime_ns
        digest = hashlib.sha1(f"{stat.st_size}:{mtime_ns}:".encode("ascii"))
        digest.update(fh.read(FINGERPRINT_EDGE_BYTES))
        fh.seek(max(0, stat.st_size - FINGERPRINT_EDGE_BYTES))
        digest.update(fh.read(FINGERPRINT_EDGE_BYTES))
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class Cache:
    """單一影片的快取資料夾：``paths.cache_root() / <fingerprint>/``。"""

    dir: Path

    def path(self, name: str) -> Path:
        """快取檔路徑（例如 ``probe.json``、``keyframes.json``、``peaks-100.bin``、``silence-<hash>.json``）。"""
        if name in ("", ".", "..") or Path(name).name != name:
            raise ValueError(f"快取檔名不可以包含路徑：{name!r}")
        return self.dir / name

    def get_json(self, name: str) -> Any | None:
        """讀取 JSON 快取；不存在或毀損時回傳 None。"""
        try:
            return json.loads(self.path(name).read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            return None

    def put_json(self, name: str, data: Any) -> None:
        """原子寫入 JSON 快取。"""
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        _write_atomic(self.path(name), text.encode("utf-8"))


def _write_atomic(target: Path, data: bytes) -> None:
    """先寫同資料夾的暫存檔再 ``os.replace``；中斷時不會留下半個目標檔。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, target)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _cache_root() -> Path:
    try:
        return paths.cache_root()
    except NotImplementedError:  # T17 尚未合併時的暫時規則（PLAN 1.4）
        if home := os.environ.get("SMARTCUT_HOME"):
            return Path(home) / "cache"
        if sys.platform == "darwin":
            return Path.home() / "Library" / "Caches" / "smartcut"
        return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "smartcut"


def cache_for(path: str | PathLike[str]) -> Cache:
    """取得（必要時建立）某支影片的快取。"""
    directory = _cache_root() / fingerprint(path)
    directory.mkdir(parents=True, exist_ok=True)
    return Cache(directory)


def _normalize(obj: Any) -> Any:
    """轉成穩定的 JSON 值：模型轉 dict、集合排序、整數值的浮點數轉 int（-35 和 -35.0 視為相同）。"""
    if isinstance(obj, BaseModel):
        return _normalize(obj.model_dump(mode="json", by_alias=True))
    if isinstance(obj, Mapping):
        return {str(k): _normalize(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_normalize(v) for v in obj]
    if isinstance(obj, (set, frozenset)):
        return sorted((_normalize(v) for v in obj), key=lambda v: json.dumps(v, sort_keys=True))
    if isinstance(obj, float) and obj.is_integer():
        return int(obj)
    if isinstance(obj, PurePath):
        return str(obj)
    return obj


def params_hash(obj: Any) -> str:
    """參數的穩定雜湊（JSON 正規化後 sha1 的前 12 碼），用於快取檔名與 Cutlist.params_hash。

    接受 pydantic 模型、dict、list 等；dict 的順序不影響結果。無法轉成 JSON 的型別丟 TypeError。
    """
    text = json.dumps(_normalize(obj), sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]
