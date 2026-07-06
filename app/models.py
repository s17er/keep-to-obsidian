"""変換に必要な最小データの中間表現。

gkeepapi のノードからこの ``KeepNote`` を抽出することで、Markdown 変換を
gkeepapi へ非依存にし、認証なしで単体テストできるようにする。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


@dataclass
class KeepNote:
    id: str
    title: str = ""
    text: str = ""
    is_list: bool = False
    items: list[tuple[str, bool]] = field(default_factory=list)  # (text, checked)
    labels: list[str] = field(default_factory=list)
    color: str = ""
    pinned: bool = False
    created: Optional[datetime] = None
    updated: Optional[datetime] = None
