"""同義詞庫與錯字詞庫（T14 擁有，PLAN 4.2）。

檔案位置由 ``paths.glossary_path()``／``paths.typo_dict_path()`` 決定；預設內容在 ``smartcut/data/*.tsv``。
- ``glossary.tsv``：每行一組同義詞，以 Tab 分隔（例如 ``擲杯\\t跋杯\\t博杯\\t卜杯``），第一個是書面語代表詞。
- ``typo_dict.tsv``：每行 ``錯字\\t正字``（例如 ``跋貝\\t跋杯``）。``#`` 開頭為註解。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from os import PathLike


@dataclass(slots=True)
class Glossary:
    groups: list[list[str]] = field(default_factory=list)

    def canonical(self, term: str) -> str:
        """回傳 term 所屬同義詞組的代表詞；不在詞庫中時原樣回傳。"""
        raise NotImplementedError("T14: Glossary.canonical")

    def expand(self, term: str) -> list[str]:
        """回傳 term 的所有同義詞（含自己）。"""
        raise NotImplementedError("T14: Glossary.expand")


TypoDict = dict[str, str]
"""錯字 → 正字。"""


def load_glossary(path: str | PathLike[str] | None = None) -> Glossary:
    """讀取同義詞庫；``path`` 為 None 時讀使用者檔，不存在則用內建預設。"""
    raise NotImplementedError("T14: load_glossary")


def save_glossary(glossary: Glossary, path: str | PathLike[str] | None = None) -> None:
    """寫回同義詞庫（UTF-8、Tab 分隔、原子寫入）；``path`` 為 None 時寫使用者檔。"""
    raise NotImplementedError("T14: save_glossary")


def load_typo_dict(path: str | PathLike[str] | None = None) -> TypoDict:
    """讀取錯字詞庫；``path`` 為 None 時讀使用者檔，不存在則用內建預設。"""
    raise NotImplementedError("T14: load_typo_dict")


def add_typo_entries(entries: Iterable[tuple[str, str]], path: str | PathLike[str] | None = None) -> None:
    """加入錯字詞庫（GUI 修正錯字時勾「加入詞庫」）。重複的項目覆寫。"""
    raise NotImplementedError("T14: add_typo_entries")
