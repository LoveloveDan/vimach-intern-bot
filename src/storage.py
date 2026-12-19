"""Đọc/ghi dữ liệu: seen_links.json, state.json, opportunities.md."""
from __future__ import annotations

import json
import logging
import os
from datetime import date
from pathlib import Path
from typing import Iterable

from .models import Article

log = logging.getLogger(__name__)

OPPORTUNITIES_HEADER = (
    "# 📚 Kho cơ hội Vi mạch\n\n"
    "Tự động cập nhật bởi bot. Mỗi dòng là một tin đã được Gemini chấm ≥ 4 điểm.\n\n"
    "| Ngày thu thập | Nhóm | Tiêu đề & Link | Kỹ năng/Điều kiện | Deadline |\n"
    "|---|---|---|---|---|\n"
)


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


class Storage:
    def __init__(self, base_dir: Path, dry_run: bool = False, max_seen: int = 5000):
        self.base = Path(base_dir)
        self.dry_run = dry_run
        self.max_seen = max_seen
        self.seen_path = self.base / "seen_links.json"
        self.state_path = self.base / "state.json"
        self.opp_path = self.base / "opportunities.md"

    # ----------------------------------------------------------- seen links
    def load_seen(self) -> list[str]:
        try:
            data = json.loads(self.seen_path.read_text(encoding="utf-8"))
            return [str(x) for x in data] if isinstance(data, list) else []
        except FileNotFoundError:
            return []
        except Exception as e:  # noqa: BLE001
            log.warning("seen_links.json hỏng (%s) – dùng danh sách rỗng", e)
            return []

    def save_seen(self, seen: list[str], new_ids: Iterable[str]) -> None:
        merged = list(seen)
        existing = set(merged)
        for uid in new_ids:
            if uid not in existing:
                merged.append(uid)
                existing.add(uid)
        merged = merged[-self.max_seen:]
        if self.dry_run:
            log.info("[dry-run] bỏ qua ghi seen_links.json (%d mục)", len(merged))
            return
        _atomic_write(self.seen_path, json.dumps(merged, indent=0))

    # ---------------------------------------------------------------- state
    def load_state(self) -> dict:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except Exception as e:  # noqa: BLE001
            log.warning("state.json hỏng (%s) – khởi tạo lại", e)
            return {}

    def save_state(self, state: dict) -> None:
        if self.dry_run:
            log.info("[dry-run] bỏ qua ghi state.json: %s", state)
            return
        _atomic_write(self.state_path, json.dumps(state, indent=2, ensure_ascii=False) + "\n")

    # -------------------------------------------------------- opportunities
    @staticmethod
    def _cell(text: str) -> str:
        return (text or "").replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()

    def append_opportunities(self, articles: list[Article], group_names: dict[str, str],
                             today: date) -> None:
        if not articles:
            return
        rows = []
        for a in articles:
            title = self._cell(a.title).replace("[", "(").replace("]", ")")
            skills_cond = f"{self._cell(a.skills)} / {self._cell(a.conditions)}"
            rows.append(
                f"| {today.isoformat()} | {self._cell(group_names.get(a.group, a.group))} "
                f"| [{title}]({a.link}) | {skills_cond} | {self._cell(a.deadline)} |"
            )
        if self.dry_run:
            log.info("[dry-run] bỏ qua ghi %d dòng vào opportunities.md", len(rows))
            return
        if not self.opp_path.exists() or not self.opp_path.read_text(encoding="utf-8").strip():
            self.opp_path.write_text(OPPORTUNITIES_HEADER, encoding="utf-8")
        content = self.opp_path.read_text(encoding="utf-8")
        if not content.endswith("\n"):
            content += "\n"
        _atomic_write(self.opp_path, content + "\n".join(rows) + "\n")
