"""Định dạng bản tin HTML và gửi Telegram."""
from __future__ import annotations

import html
import logging
import os
import time
from datetime import date

import requests

from .models import Article

log = logging.getLogger(__name__)

TELEGRAM_LIMIT = 4096
SAFE_LIMIT = 3900  # chừa khoảng trống an toàn


def esc(text: str) -> str:
    return html.escape(text or "", quote=True)


def format_article(a: Article, idx: int, ai: bool = True) -> str:
    title = esc(a.title)
    link = esc(a.link)
    lines = [f'<b>{idx}. <a href="{link}">{title}</a></b>']
    meta = []
    if a.source:
        meta.append(esc(a.source))
    if a.published:
        meta.append(a.published.strftime("%d/%m/%Y"))
    if ai and a.score is not None:
        meta.append(f"⭐ {a.score}/5")
    if meta:
        lines.append(f"<i>{' · '.join(meta)}</i>")
    if ai:
        lines.append(f"📝 <b>Tóm tắt:</b> {esc(a.ai_summary or 'Không đề cập')}")
        lines.append(f"🛠 <b>Kỹ năng / Tool:</b> {esc(a.skills or 'Không đề cập')}")
        lines.append(f"📋 <b>Điều kiện:</b> {esc(a.conditions or 'Không đề cập')}")
        lines.append(f"⏰ <b>Deadline:</b> {esc(a.deadline or 'Không đề cập')}")
    elif a.summary and not _same_as_title(a.summary, a.title):
        lines.append(esc(a.summary[:250]))
    return "\n".join(lines)


def _same_as_title(summary: str, title: str) -> bool:
    """Google News thường lặp lại tiêu đề trong phần mô tả -> bỏ để gọn."""
    s = " ".join(summary.split()).lower()
    t = " ".join(title.split()).lower()
    head = t.rsplit(" - ", 1)[0]
    return s.startswith(head[:60])


def build_digest(groups: dict[str, list[Article]], group_names: dict[str, str], today: date,
                 ai: bool = True, extra_note: str = "") -> list[str]:
    """Tạo danh sách tin nhắn (đã tách theo giới hạn 4096 ký tự)."""
    header = f"🔔 <b>BẢN TIN VI MẠCH – {today.strftime('%d/%m/%Y')}</b>"
    blocks: list[str] = [header]
    idx = 1
    for key, items in groups.items():
        if not items:
            continue
        group_header = f"\n<b>━━ {esc(group_names.get(key, key))} ({len(items)}) ━━</b>"
        for j, a in enumerate(items):
            block = format_article(a, idx, ai)
            # Gắn tiêu đề nhóm vào bài đầu tiên để không bị tách rời khi chia tin nhắn
            blocks.append(f"{group_header}\n\n{block}" if j == 0 else block)
            idx += 1
    if extra_note:
        blocks.append(f"\n<i>{esc(extra_note)}</i>")
    return split_messages(blocks)


def split_messages(blocks: list[str], limit: int = SAFE_LIMIT) -> list[str]:
    """Ghép các khối thành tin nhắn, không cắt ngang khối (trừ khi 1 khối quá dài)."""
    messages: list[str] = []
    cur = ""
    for b in blocks:
        if len(b) > limit:  # khối quá dài: cắt cứng phần text (hiếm khi xảy ra)
            b = b[: limit - 10] + "…"
        candidate = f"{cur}\n\n{b}" if cur else b
        if len(candidate) > limit:
            messages.append(cur)
            cur = b
        else:
            cur = candidate
    if cur:
        messages.append(cur)
    return messages


class TelegramNotifier:
    def __init__(self, timeout: int = 20):
        self.token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        self.chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        self.timeout = timeout
        if not self.token or not self.chat_id:
            raise RuntimeError("Thiếu TELEGRAM_BOT_TOKEN hoặc TELEGRAM_CHAT_ID.")

    def send(self, text: str) -> bool:
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        payload = {
            "chat_id": self.chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        for attempt in range(3):
            try:
                r = requests.post(url, json=payload, timeout=self.timeout)
                if r.status_code == 429:
                    wait = r.json().get("parameters", {}).get("retry_after", 5)
                    log.warning("Telegram 429, chờ %ss", wait)
                    time.sleep(wait)
                    continue
                if r.ok:
                    return True
                log.error("Telegram lỗi %s: %s", r.status_code, r.text[:300])
                if r.status_code == 400 and attempt == 0:
                    # HTML lỗi -> gửi lại dạng text thường
                    payload.pop("parse_mode", None)
                    continue
                return False
            except requests.RequestException as e:
                log.warning("Telegram lỗi mạng: %s", e)
                time.sleep(3)
        return False

    def send_all(self, messages: list[str]) -> bool:
        ok = True
        for m in messages:
            ok = self.send(m) and ok
            time.sleep(1)
        return ok
