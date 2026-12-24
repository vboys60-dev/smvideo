"""依文件順序走訪 docx，產出文字區塊流（T10 擁有，PLAN 3.3）。"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from os import PathLike

from smartcut.core.models import SourceLoc


@dataclass(frozen=True, slots=True)
class Block:
    """docx 中的一個文字單位（段落或儲存格內的段落）。

    - ``text``：自行擷取的文字（收集 ``w:t``、排除 ``w:del``，等同「接受所有修訂」）。
    - ``loc``：來源位置；``loc.block_index`` 等於這個 Block 在串流中的流水號。
    - ``style``：段落樣式名稱（例如 ``Heading 2``），沒有時為 None。
    - ``num_label``：Word 自動編號補出的標籤（例如 ``"1."``），沒有自動編號時為 None。
    """

    text: str
    loc: SourceLoc
    style: str | None = None
    num_label: str | None = None


def iter_blocks(path: str | PathLike[str]) -> Iterator[Block]:
    """依文件順序產出 Block。

    - ``document.element.body`` 的 ``w:p``、``w:tbl`` 都要處理；表格遞迴到儲存格內的段落與巢狀表格，
      合併儲存格用 ``cell._tc`` 去重。
    - 不用 ``Paragraph.text``（會漏掉 ``w:ins``），改用 xpath 收集 ``w:t``，排除 ``w:del`` 底下的內容。
    - 讀 ``w:numPr``（numId／ilvl）自己計數，補上 ``num_label``。
    - 另外掃描 ``.//w:txbxContent//w:p``（文字方塊，``loc.kind="textbox"``）。
    """
    raise NotImplementedError("T10: iter_blocks")
