"""Các kiểu dữ liệu và tiện ích dùng chung."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

_TRACKING_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
                    "fbclid", "gclid", "oc"}


@dataclass
class Article:
    group: str                      # khóa nhóm: internship / training / scholarship
    title: str
    link: str
    source: str = ""                # tên feed / trang
    published: Optional[datetime] = None
    summary: str = ""               # đoạn mô tả thô
    # Các trường do AI điền
    score: Optional[int] = None
    ai_summary: str = ""
    skills: str = ""
    conditions: str = ""
    deadline: str = ""
    deadline_date: Optional[str] = None
    extra: dict = field(default_factory=dict)

    @property
    def uid(self) -> str:
        return link_hash(self.link)


def local_tz(offset_hours: float = 7) -> timezone:
    return timezone(timedelta(hours=offset_hours))


def now_local(offset_hours: float = 7) -> datetime:
    return datetime.now(local_tz(offset_hours))


def normalize_url(url: str) -> str:
    """Bỏ tham số tracking và fragment để hash ổn định."""
    try:
        p = urlparse(url.strip())
        query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
                 if k.lower() not in _TRACKING_PARAMS]
        return urlunparse((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"),
                           p.params, urlencode(query), ""))
    except Exception:
        return url.strip()


def link_hash(url: str) -> str:
    return hashlib.sha1(normalize_url(url).encode("utf-8")).hexdigest()[:16]


def normalize_title(title: str) -> str:
    """Dùng để khử trùng lặp cùng 1 tin xuất hiện ở nhiều feed."""
    t = re.sub(r"\s+-\s+[^-]{2,60}$", "", title)  # bỏ " - Tên báo" của Google News
    t = re.sub(r"[^\w]+", " ", t.lower())
    return " ".join(t.split())
