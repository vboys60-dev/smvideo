"""同義詞庫與錯字詞庫（T14 擁有，PLAN 4.2）。

檔案位置由 ``paths.glossary_path()``／``paths.typo_dict_path()`` 決定；預設內容在 ``smartcut/data/*.tsv``。
- ``glossary.tsv``：每行一組同義詞，以 Tab 分隔（例如 ``擲杯\\t跋杯\\t博杯\\t卜杯``），第一個是書面語代表詞。
- ``typo_dict.tsv``：每行 ``錯字\\t正字``（例如 ``跋貝\\t跋杯``）。``#`` 開頭為註解。

其他內建清單（同樣在 ``smartcut/data/``，一行一個詞，``#`` 開頭為註解）：
- ``offtopic_keywords.tsv``：離題／設備調整關鍵字的預設值，內容與 ``models.DEFAULT_OFFTOPIC_KEYWORDS`` 一致
  （GUI「恢復預設」用；實際判斷一律讀 ``Settings.heuristics.offtopic_keywords``）。
- ``stopwords.tsv``：抽關鍵詞時排除的泛用詞（``match.extract_keyterms`` 等使用）。

讀檔一律 UTF-8（容忍 BOM），寫檔一律 UTF-8 無 BOM、LF、原子寫入。
"""

from __future__ import annotations

import os
import tempfile
from functools import lru_cache
from collections.abc import Iterable
from dataclasses import dataclass, field
from importlib import resources
from os import PathLike
from pathlib import Path

from smartcut.core.textnorm import normalize


@dataclass(slots=True)
class Glossary:
    groups: list[list[str]] = field(default_factory=list)
    _cache_key: tuple[tuple[str, ...], ...] | None = field(default=None, init=False, repr=False, compare=False)
    _index: dict[str, int] = field(default_factory=dict, init=False, repr=False, compare=False)
    _subs: list[tuple[str, str]] = field(default_factory=list, init=False, repr=False, compare=False)

    def _build(self) -> None:
        """依目前的 ``groups`` 建立索引（``groups`` 被改過時自動重建）。"""
        key = tuple(tuple(g) for g in self.groups)
        if key == self._cache_key:
            return
        index: dict[str, int] = {}
        subs: dict[str, str] = {}
        for gi, group in enumerate(self.groups):
            terms = [t for t in group if normalize(t)]
            if not terms:
                continue
            canon = normalize(terms[0])
            for t in terms:
                n = normalize(t)
                if n not in index:  # 同一個詞出現在多組時，以第一組為準
                    index[n] = gi
                    if n != canon:
                        subs[n] = canon
        self._index = index
        # 長的先換，避免「跋杯」被較短的詞截斷
        self._subs = sorted(subs.items(), key=lambda kv: -len(kv[0]))
        self._cache_key = key

    def _group_of(self, term: str) -> list[str] | None:
        self._build()
        gi = self._index.get(normalize(term))
        return None if gi is None else self.groups[gi]

    def canonical(self, term: str) -> str:
        """回傳 term 所屬同義詞組的代表詞；不在詞庫中時原樣回傳。"""
        group = self._group_of(term)
        if group is None:
            return term
        return next(t for t in group if normalize(t))

    def expand(self, term: str) -> list[str]:
        """回傳 term 的所有同義詞（含自己）。"""
        group = self._group_of(term)
        if group is None:
            return [term]
        out = [t for t in group if normalize(t)]
        if term not in out:
            out.insert(0, term)
        return out

    def same_group(self, a: str, b: str) -> bool:
        """兩個詞是否屬於同一組同義詞（或正規化後相同）。"""
        na, nb = normalize(a), normalize(b)
        if na == nb:
            return True
        self._build()
        ga, gb = self._index.get(na), self._index.get(nb)
        return ga is not None and ga == gb

    def canonicalize_text(self, normalized: str) -> str:
        """把**已正規化**字串裡的同義詞換成代表詞（正規化形式），比對用。長度可能改變。"""
        self._build()
        if not self._subs:
            return normalized
        out: list[str] = []
        i = 0
        n = len(normalized)
        while i < n:
            for src, dst in self._subs:
                if normalized.startswith(src, i):
                    out.append(dst)
                    i += len(src)
                    break
            else:
                out.append(normalized[i])
                i += 1
        return "".join(out)

    def terms(self) -> list[str]:
        """詞庫裡的所有詞（正規化形式，去重）。"""
        self._build()
        return list(self._index)


TypoDict = dict[str, str]
"""錯字 → 正字。"""


# ---------------------------------------------------------------------------
# 檔案讀寫
# ---------------------------------------------------------------------------


def _data_text(name: str) -> str:
    return resources.files("smartcut").joinpath("data", name).read_text(encoding="utf-8-sig")


def _user_path(kind: str) -> Path | None:
    """使用者檔的位置；``paths`` 尚未實作（平行開發中）時回傳 None，改用內建預設。"""
    from smartcut.core import paths

    try:
        return Path(paths.glossary_path() if kind == "glossary" else paths.typo_dict_path())
    except NotImplementedError:
        return None


def _resolve_write_path(path: str | PathLike[str] | None, kind: str) -> Path:
    if path is not None:
        return Path(path)
    p = _user_path(kind)
    if p is None:
        raise RuntimeError("找不到使用者設定資料夾（paths 尚未實作），請指定詞庫檔路徑")
    return p


def _read_source(path: str | PathLike[str] | None, kind: str, default_name: str) -> str:
    if path is not None:
        return Path(path).read_text(encoding="utf-8-sig")
    user = _user_path(kind)
    if user is not None and user.is_file():
        return user.read_text(encoding="utf-8-sig")
    return _data_text(default_name)


def _data_lines(text: str) -> Iterable[list[str]]:
    """TSV 的資料列（去掉空行與 ``#`` 註解，各欄去頭尾空白，空欄丟掉）。"""
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        cols = [c.strip() for c in line.split("\t")]
        cols = [c for c in cols if c]
        if cols:
            yield cols


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def parse_glossary(text: str) -> Glossary:
    """解析 glossary.tsv 的內容。"""
    return Glossary(groups=list(_data_lines(text)))


def load_glossary(path: str | PathLike[str] | None = None) -> Glossary:
    """讀取同義詞庫；``path`` 為 None 時讀使用者檔，不存在則用內建預設。"""
    return parse_glossary(_read_source(path, "glossary", "glossary.tsv"))


def save_glossary(glossary: Glossary, path: str | PathLike[str] | None = None) -> None:
    """寫回同義詞庫（UTF-8、Tab 分隔、原子寫入）；``path`` 為 None 時寫使用者檔。"""
    header = "# smartcut 同義詞庫：每行一組，以 Tab 分隔，第一個是書面語代表詞。\n"
    body = "".join("\t".join(t.strip() for t in g if t.strip()) + "\n" for g in glossary.groups if any(t.strip() for t in g))
    _atomic_write(_resolve_write_path(path, "glossary"), header + body)


def parse_typo_dict(text: str) -> TypoDict:
    """解析 typo_dict.tsv 的內容；欄數不足的列略過。重複的錯字以後面的為準。"""
    out: TypoDict = {}
    for cols in _data_lines(text):
        if len(cols) >= 2 and cols[0] != cols[1]:
            out[cols[0]] = cols[1]
    return out


def load_typo_dict(path: str | PathLike[str] | None = None) -> TypoDict:
    """讀取錯字詞庫；``path`` 為 None 時讀使用者檔，不存在則用內建預設。"""
    return parse_typo_dict(_read_source(path, "typo", "typo_dict.tsv"))


def add_typo_entries(entries: Iterable[tuple[str, str]], path: str | PathLike[str] | None = None) -> None:
    """加入錯字詞庫（GUI 修正錯字時勾「加入詞庫」）。重複的項目覆寫。

    保留原檔的註解與順序：已存在的錯字就地改正字，新的附加在檔尾。
    ``path`` 為 None 而且使用者檔還不存在時，以內建預設為底再加入（避免使用者檔遮住預設詞條）。
    """
    new: dict[str, str] = {}
    for wrong, right in entries:
        wrong, right = wrong.strip(), right.strip()
        if wrong and right and wrong != right:
            new[wrong] = right
    target = _resolve_write_path(path, "typo")
    if target.is_file():
        base = target.read_text(encoding="utf-8-sig")
    elif path is None:
        base = _data_text("typo_dict.tsv")
    else:
        base = "# smartcut 錯字詞庫：每行「錯字<Tab>正字」。\n"
    lines: list[str] = []
    for line in base.splitlines():
        cols = [c.strip() for c in line.split("\t")]
        if not line.lstrip().startswith("#") and len(cols) >= 2 and cols[0] in new:
            line = f"{cols[0]}\t{new.pop(cols[0])}"
        lines.append(line)
    lines.extend(f"{w}\t{r}" for w, r in new.items())
    _atomic_write(target, "\n".join(lines) + "\n")


def default_offtopic_keywords() -> list[str]:
    """內建的離題關鍵字（``smartcut/data/offtopic_keywords.tsv``）。"""
    return [cols[0] for cols in _data_lines(_data_text("offtopic_keywords.tsv"))]


@lru_cache(maxsize=1)
def load_stopwords() -> frozenset[str]:
    """抽關鍵詞時排除的泛用詞（``smartcut/data/stopwords.tsv``，正規化形式）。"""
    words: set[str] = set()
    for cols in _data_lines(_data_text("stopwords.tsv")):
        words.update(normalize(c) for c in cols)
    words.discard("")
    return frozenset(words)
