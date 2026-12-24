"""contracts/schemas 與 models.py 一致性的測試（T00）。

只比對結構（$defs 名稱、各模型的屬性與必填欄位），不比對逐字內容，
避免不同 pydantic 小版本的描述格式差異造成誤報。要逐字檢查請執行
``python contracts/generate_schemas.py --check``。
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def generator(repo_root: Path):
    spec = importlib.util.spec_from_file_location("generate_schemas", repo_root / "contracts" / "generate_schemas.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _shape(schema: dict) -> dict:
    def one(s: dict) -> tuple:
        return (tuple(sorted(s.get("properties", {}))), tuple(sorted(s.get("required", []))), tuple(s.get("enum", [])))

    defs = {k: one(v) for k, v in schema.get("$defs", {}).items()}
    return {"root": one(schema), "defs": defs}


def test_schema_files_up_to_date(generator, repo_root: Path) -> None:
    fresh = generator.render_all()
    on_disk = {p.name for p in (repo_root / "contracts/schemas").glob("*.json")}
    assert on_disk == set(fresh), "請執行 python contracts/generate_schemas.py"
    for name, content in fresh.items():
        disk = json.loads((repo_root / "contracts/schemas" / name).read_text(encoding="utf-8"))
        new = json.loads(content)
        if name == "index.json":
            assert disk == new
        else:
            assert _shape(disk) == _shape(new), f"{name} 過期，請重新產生"


def test_project_schema_accepts_example(repo_root: Path) -> None:
    """不依賴 jsonschema 套件：至少確認範例的頂層欄位都在 schema 中、必填欄位都有出現。"""
    schema = json.loads((repo_root / "contracts/schemas/Project.json").read_text(encoding="utf-8"))
    example = json.loads((repo_root / "contracts/examples/project.example.json").read_text(encoding="utf-8"))
    assert set(example) <= set(schema["properties"])
    assert set(schema["required"]) <= set(example)
    assert schema["additionalProperties"] is False
