"""T14：同義詞庫、錯字詞庫與內建清單。"""

from __future__ import annotations

from pathlib import Path

import pytest

from smartcut.core import glossary as gmod
from smartcut.core.glossary import (
    Glossary,
    add_typo_entries,
    default_offtopic_keywords,
    load_glossary,
    load_stopwords,
    load_typo_dict,
    save_glossary,
)
from smartcut.core.models import DEFAULT_OFFTOPIC_KEYWORDS


def test_default_glossary_divination() -> None:
    g = load_glossary()
    assert g.canonical("跋杯") == "擲杯"
    assert g.canonical("博杯") == "擲杯"
    assert g.canonical("卜杯") == "擲杯"
    assert set(g.expand("擲杯")) >= {"擲杯", "跋杯", "博杯", "卜杯"}
    assert g.canonical("不存在的詞") == "不存在的詞"
    assert g.expand("不存在的詞") == ["不存在的詞"]
    assert g.same_group("跋杯", "博杯")
    assert not g.same_group("跋杯", "法服")


def test_canonicalize_text_longest_first() -> None:
    g = Glossary(groups=[["擲杯", "跋杯"], ["聖杯", "聖筊"]])
    assert g.canonicalize_text("咱台語講跋杯就是擲杯") == "咱台語講擲杯就是擲杯"
    assert g.canonicalize_text("聖筊") == "聖杯"
    # groups 改了要自動重建索引
    g.groups.append(["法服", "法衣"])
    assert g.canonical("法衣") == "法服"


def test_glossary_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "glossary.tsv"
    g = Glossary(groups=[["擲杯", "跋杯", "博杯"], ["師父", "師傅"]])
    save_glossary(g, path)
    text = path.read_text(encoding="utf-8")
    assert "擲杯\t跋杯\t博杯\n" in text
    assert "\r" not in text
    assert load_glossary(path).groups == g.groups


def test_glossary_tolerates_bom_comments_blank(tmp_path: Path) -> None:
    path = tmp_path / "g.tsv"
    path.write_bytes("\ufeff# 註解\n\n擲杯\t 跋杯 \t\n".encode("utf-8"))
    assert load_glossary(path).groups == [["擲杯", "跋杯"]]


def test_user_files_take_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from smartcut.core import paths

    user_g = tmp_path / "glossary.tsv"
    user_t = tmp_path / "typo_dict.tsv"
    monkeypatch.setattr(paths, "glossary_path", lambda: user_g)
    monkeypatch.setattr(paths, "typo_dict_path", lambda: user_t)
    # 使用者檔不存在：用內建預設
    assert load_glossary().canonical("跋杯") == "擲杯"
    assert load_typo_dict()["跋貝"] == "跋杯"
    # 寫入使用者檔後改讀使用者檔
    save_glossary(Glossary(groups=[["法服", "法衣"]]))
    assert load_glossary().groups == [["法服", "法衣"]]
    # 使用者錯字詞庫還不存在時，以內建預設為底再加入
    add_typo_entries([("法符", "法服")])
    d = load_typo_dict()
    assert d["法符"] == "法服"
    assert d["跋貝"] == "跋杯"


def test_paths_not_implemented_falls_back_to_default(monkeypatch: pytest.MonkeyPatch) -> None:
    from smartcut.core import paths

    def boom():
        raise NotImplementedError("T17")

    monkeypatch.setattr(paths, "glossary_path", boom)
    monkeypatch.setattr(paths, "typo_dict_path", boom)
    assert load_glossary().canonical("跋杯") == "擲杯"
    assert "跋貝" in load_typo_dict()
    with pytest.raises(RuntimeError):
        save_glossary(Glossary())


def test_add_typo_entries_preserves_comments_and_overrides(tmp_path: Path) -> None:
    path = tmp_path / "typo.tsv"
    path.write_text("# 我的詞庫\n跋貝\t跋杯\n法符\t法福\n", encoding="utf-8")
    add_typo_entries([("法符", "法服"), ("營安", "安營"), ("x", "x"), ("", "y")], path)
    text = path.read_text(encoding="utf-8")
    assert text.splitlines() == ["# 我的詞庫", "跋貝\t跋杯", "法符\t法服", "營安\t安營"]
    assert load_typo_dict(path) == {"跋貝": "跋杯", "法符": "法服", "營安": "安營"}


def test_add_typo_entries_new_explicit_file(tmp_path: Path) -> None:
    path = tmp_path / "new" / "typo.tsv"
    add_typo_entries([("法符", "法服")], path)
    assert load_typo_dict(path) == {"法符": "法服"}


def test_explicit_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_glossary(tmp_path / "nope.tsv")
    with pytest.raises(FileNotFoundError):
        load_typo_dict(tmp_path / "nope.tsv")


def test_default_typo_dict_entries_are_not_identity() -> None:
    d = load_typo_dict()
    assert d and all(k != v for k, v in d.items())
    # 錯字詞庫不包含刻意留給「貼近大綱詞彙」測試的法符（避免繞過該規則）
    assert "法符" not in d


def test_offtopic_tsv_matches_contract_default() -> None:
    assert default_offtopic_keywords() == list(DEFAULT_OFFTOPIC_KEYWORDS)


def test_stopwords_are_generic() -> None:
    stop = load_stopwords()
    assert {"方式", "認識", "我們"} <= stop
    for term in ("法服", "擲杯", "拜師", "法器"):
        assert term not in stop


def test_data_files_are_utf8_lf() -> None:
    root = Path(gmod.__file__).resolve().parents[1] / "data"
    for p in sorted(root.glob("*.tsv")):
        raw = p.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), p
        assert b"\r" not in raw, p
        raw.decode("utf-8")
