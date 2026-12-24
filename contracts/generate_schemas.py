"""由 smartcut/core/models.py 產生 contracts/schemas/*.json。

用法：
    python contracts/generate_schemas.py          # 重新產生
    python contracts/generate_schemas.py --check  # 只檢查是否與 models.py 一致（不一致時結束碼 1）

每個頂層模型一個檔案（validation 模式的 JSON Schema，Draft 2020-12），另有 index.json 列出所有檔案與契約版本。
修改 models.py 後務必重新產生並一起提交。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from smartcut.core import models as m

SCHEMA_DIR = Path(__file__).resolve().parent / "schemas"

# 檔名（不含 .json） -> 型別
EXPORTS: dict[str, Any] = {
    # 專案檔與其主要部分
    "Project": m.Project,
    "OutlineTree": m.OutlineTree,
    "Cutlist": m.Cutlist,
    "Settings": m.Settings,
    "Outputs": m.Outputs,
    "Selections": m.Selections,
    "StudentSettings": m.StudentSettings,
    "Cue": m.Cue,
    "SentenceGroup": m.SentenceGroup,
    # 輸出規劃與結果
    "RenderSpec": m.RenderSpec,
    "RenderResult": m.RenderResult,
    "MeasuredPiece": m.MeasuredPiece,
    # 背景工作與 API 回應
    "Job": m.Job,
    "EnvReport": m.EnvReport,
    "RecentEntry": m.RecentEntry,
    "ProjectWarning": m.ProjectWarning,
    "LengthEstimates": m.LengthEstimates,
    "ImportReport": m.ImportReport,
    "DiffReport": m.DiffReport,
    "ReviewStatus": m.ReviewStatus,
    "ProjectOpened": m.ProjectOpened,
    "EditResponse": m.EditResponse,
    "SavedResponse": m.SavedResponse,
    "PathResponse": m.PathResponse,
    # API 請求本文
    "NewProjectRequest": m.NewProjectRequest,
    "OpenProjectRequest": m.OpenProjectRequest,
    "PickRequest": m.PickRequest,
    "AnalyzeRequest": m.AnalyzeRequest,
    "RenderRequest": m.RenderRequest,
    "ConfirmRequest": m.ConfirmRequest,
    "OrderRequest": m.OrderRequest,
    "OutlineNodePatch": m.OutlineNodePatch,
    "SegmentPatch": m.SegmentPatch,
    "GapPatch": m.GapPatch,
    "RemovalPatch": m.RemovalPatch,
    "RemovalCreate": m.RemovalCreate,
    "HighlightPatch": m.HighlightPatch,
    "TypoPatch": m.TypoPatch,
    "EditOp": m.EditOp,
}


def build_schema(name: str, tp: Any) -> dict[str, Any]:
    schema = TypeAdapter(tp).json_schema(by_alias=True, ref_template="#/$defs/{model}")
    out: dict[str, Any] = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": f"https://smartcut.local/contracts/schemas/{name}.json",
        "x-contract-version": m.CONTRACT_VERSION,
    }
    if "title" not in schema:
        out["title"] = name
    out.update(schema)
    return out


def render_all() -> dict[str, str]:
    files: dict[str, str] = {}
    for name, tp in EXPORTS.items():
        files[f"{name}.json"] = json.dumps(build_schema(name, tp), ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    index = {
        "contract_version": m.CONTRACT_VERSION,
        "project_schema": m.PROJECT_SCHEMA,
        "project_schema_version": m.PROJECT_SCHEMA_VERSION,
        "schemas": sorted(files),
    }
    files["index.json"] = json.dumps(index, ensure_ascii=False, indent=2) + "\n"
    return files


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="只檢查，不寫檔")
    args = ap.parse_args(argv)

    files = render_all()
    if args.check:
        stale = []
        for fname, content in files.items():
            p = SCHEMA_DIR / fname
            if not p.exists() or p.read_text(encoding="utf-8") != content:
                stale.append(fname)
        extra = sorted(p.name for p in SCHEMA_DIR.glob("*.json") if p.name not in files)
        if stale or extra:
            print("JSON Schema 與 models.py 不一致，請執行 python contracts/generate_schemas.py", file=sys.stderr)
            for f in stale:
                print(f"  過期：{f}", file=sys.stderr)
            for f in extra:
                print(f"  多餘：{f}", file=sys.stderr)
            return 1
        print(f"OK：{len(files)} 個檔案皆為最新")
        return 0

    SCHEMA_DIR.mkdir(parents=True, exist_ok=True)
    for old in SCHEMA_DIR.glob("*.json"):
        if old.name not in files:
            old.unlink()
    for fname, content in files.items():
        (SCHEMA_DIR / fname).write_text(content, encoding="utf-8")
    print(f"已寫出 {len(files)} 個檔案到 {SCHEMA_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
