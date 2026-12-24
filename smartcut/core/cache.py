"""影片指紋與快取目錄（T12 擁有，PLAN 1.4）。"""

from __future__ import annotations

from dataclasses import dataclass
from os import PathLike
from pathlib import Path
from typing import Any

FINGERPRINT_EDGE_BYTES = 1024 * 1024


def fingerprint(path: str | PathLike[str]) -> str:
    """影片指紋 = sha1(檔案大小 + mtime_ns + 前 1MB + 後 1MB) 的 hex 字串。不讀整支檔案。"""
    raise NotImplementedError("T12: fingerprint")


@dataclass(frozen=True, slots=True)
class Cache:
    """單一影片的快取資料夾：``paths.cache_root() / <fingerprint>/``。"""

    dir: Path

    def path(self, name: str) -> Path:
        """快取檔路徑（例如 ``probe.json``、``keyframes.json``、``peaks-100.bin``、``silence-<hash>.json``）。"""
        raise NotImplementedError("T12: Cache.path")

    def get_json(self, name: str) -> Any | None:
        """讀取 JSON 快取；不存在或毀損時回傳 None。"""
        raise NotImplementedError("T12: Cache.get_json")

    def put_json(self, name: str, data: Any) -> None:
        """原子寫入 JSON 快取。"""
        raise NotImplementedError("T12: Cache.put_json")


def cache_for(path: str | PathLike[str]) -> Cache:
    """取得（必要時建立）某支影片的快取。"""
    raise NotImplementedError("T12: cache_for")


def params_hash(obj: Any) -> str:
    """參數的穩定雜湊（JSON 正規化後 sha1 的前 12 碼），用於快取檔名與 Cutlist.params_hash。"""
    raise NotImplementedError("T12: params_hash")
