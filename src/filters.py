"""Bộ lọc thô bằng Python – chạy TRƯỚC khi gọi AI."""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

from .models import Article, normalize_title

log = logging.getLogger(__name__)


def _term_regex(term: str) -> re.Pattern:
    """Khớp nguyên từ, không phân biệt hoa thường.

    Dùng lookaround (?<!\\w) / (?!\\w) thay cho \\b để hoạt động đúng với
    các từ bắt đầu/kết thúc bằng ký tự đặc biệt như '.NET', '3+ years'.
    """
    return re.compile(r"(?<!\w)" + re.escape(term.strip()) + r"(?!\w)", re.IGNORECASE)


class Blacklist:
    def __init__(self, categories: dict[str, list[str]]):
        self.rules: list[tuple[str, str, re.Pattern]] = []
        for cat, terms in (categories or {}).items():
            for t in terms or []:
                if t and t.strip():
                    self.rules.append((cat, t, _term_regex(t)))

    def match(self, text: str) -> Optional[tuple[str, str]]:
        """Trả về (nhóm, từ khóa) đầu tiên bị khớp, hoặc None."""
        for cat, term, rx in self.rules:
            if rx.search(text or ""):
                return cat, term
        return None


def is_recent(article: Article, max_age_days: int, now: datetime, keep_undated: bool = True) -> bool:
    if article.published is None:
        return keep_undated
    pub = article.published
    if pub.tzinfo is None:
        pub = pub.replace(tzinfo=timezone.utc)
    return pub >= now - timedelta(days=max_age_days)


def has_any_keyword(text: str, keywords: Iterable[str]) -> bool:
    kws = [k for k in (keywords or []) if k]
    if not kws:
        return True
    low = (text or "").lower()
    return any(k.lower() in low for k in kws)


class FilterStats(dict):
    def bump(self, key: str) -> None:
        self[key] = self.get(key, 0) + 1


def apply_filters(
    articles: list[Article],
    *,
    seen: set[str],
    blacklist: Blacklist,
    max_age_days: int,
    now: datetime,
    keep_undated: bool = True,
    blacklist_scope: str = "title_summary",
    include_keywords: Optional[dict[str, list[str]]] = None,
    topic_keywords: Optional[list[str]] = None,
    topic_groups: Optional[set[str]] = None,
) -> tuple[list[Article], FilterStats]:
    """Lọc ngày đăng, trùng lặp, blacklist, từ khóa nhóm và chủ đề bán dẫn."""
    stats = FilterStats(input=len(articles))
    topic = Blacklist({"topic": topic_keywords}) if topic_keywords else None
    topic_groups = topic_groups or set()
    kept: list[Article] = []
    run_links: set[str] = set()
    run_titles: dict[str, Article] = {}
    include_keywords = include_keywords or {}

    for a in articles:
        if not is_recent(a, max_age_days, now, keep_undated):
            stats.bump("too_old")
            continue
        if a.uid in seen:
            stats.bump("seen")
            continue
        if a.uid in run_links:
            stats.bump("duplicate_link")
            continue
        nt = normalize_title(a.title)
        if nt in run_titles:
            stats.bump("duplicate_title")
            # ghi nhận để đánh dấu "đã xem" cùng bài gốc, tránh lần sau bật lại
            run_titles[nt].extra.setdefault("dup_uids", []).append(a.uid)
            continue
        text = a.title if blacklist_scope == "title" else f"{a.title} {a.summary}"
        hit = blacklist.match(text)
        if hit:
            stats.bump(f"blacklist:{hit[0]}")
            log.debug("Chặn [%s:%s] %s", hit[0], hit[1], a.title)
            continue
        if not has_any_keyword(f"{a.title} {a.summary}", include_keywords.get(a.group, [])):
            stats.bump("no_keyword")
            log.debug("Thiếu từ khóa [%s] %s", a.group, a.title)
            continue
        if topic is not None and a.group in topic_groups and topic.match(f"{a.title} {a.summary}") is None:
            stats.bump("off_topic")
            log.debug("Lệch chủ đề [%s] %s", a.group, a.title)
            continue
        run_links.add(a.uid)
        run_titles[nt] = a
        kept.append(a)

    stats["kept"] = len(kept)
    return kept, stats
