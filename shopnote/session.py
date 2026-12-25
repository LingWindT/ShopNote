"""本次速记的操作记录与跨启动的本地草稿。"""

from __future__ import annotations

from collections import deque
import json
import math
from pathlib import Path

from .publish import _write_json


class Journal:
    """只存商品数据，不持有控件、截图或账号。连续编辑同一行算一步。"""

    def __init__(self):
        self.past = deque(maxlen=50)
        self.future = deque(maxlen=50)
        self.current = []
        self.can_cancel = False
        self.editing = None

    def record(self, items, editing=None):
        if items == self.current:
            return False
        if editing is None or editing != self.editing:
            self.past.append(self.current)
        self.current = [item.copy() for item in items]
        self.future.clear()
        self.can_cancel = False
        self.editing = editing
        return True

    def action_count(self):
        """新增按实际收录数，删除按移除数，纯编辑按发生变化的行数。"""
        if self.can_cancel:
            before, after = self.current, self.future[-1]
        elif self.past:
            before, after = self.past[-1], self.current
        else:
            return 0
        previous = {row["id"]: row for row in before}
        added = sum(row["id"] not in previous for row in after)
        if added:
            return added
        if len(before) > len(after):
            return len(before) - len(after)
        return sum(previous[row["id"]] != row for row in after)

    def move(self, redo=False):
        source, target = (self.future, self.past) if redo else (self.past, self.future)
        if not source:
            return None
        target.append(self.current)
        self.current = source.pop()
        self.can_cancel = not redo
        self.editing = None
        return [item.copy() for item in self.current]


class DraftStore:
    def __init__(self, path: Path):
        self.path = path

    def load(self):
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return [], []
        if not isinstance(doc, dict) or doc.get("version") != 1:
            return [], []
        items, rows = [], []
        if isinstance(doc.get("items"), list):
            for item in doc["items"]:
                if not isinstance(item, dict):
                    continue
                name, score = item.get("text"), item.get("score")
                if (isinstance(name, str) and name.strip() and type(score) in (int, float)
                        and 0 <= score <= 1 and math.isfinite(score)):
                    restored = {"text": name.strip(), "score": score}
                    if isinstance(item.get("batch"), str) and type(item.get("position")) is int:
                        restored.update(batch=item["batch"], position=item["position"])
                    items.append(restored)
        if isinstance(doc.get("shelf"), list):
            for row in doc["shelf"][:200]:
                if isinstance(row, list) and len(row) == 3 and all(isinstance(x, str) for x in row):
                    rows.append(row)
        return items, rows

    def save(self, items, rows):
        names = []
        for item in items:
            if item["text"].strip():
                row = {"text": item["text"], "score": item.get("score", 1.0)}
                if "batch" in item:
                    row.update(batch=item["batch"], position=item["position"])
                names.append(row)
        shelf = [row for row in rows if row[0].strip() or row[2].strip() or row[1].strip() not in ("", "1")]
        if names or shelf:
            _write_json(self.path, {"version": 1, "items": names, "shelf": shelf})
        else:
            self.path.unlink(missing_ok=True)
