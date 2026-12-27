"""Kéo tin từ RSS (Google News hoặc link bất kỳ) và trang web tĩnh."""
from __future__ import annotations

import calendar
import logging
import re
import time
from datetime import datetime, timezone
from typing import Iterable, Optional
from urllib.parse import quote_plus, urljoin

import feedparser
import requests
from bs4 import BeautifulSoup

from .models import Article

log = logging.getLogger(__name__)

GOOGLE_NEWS_LOCALES = {
    "en": ("en-US", "US", "US:en"),
    "vi": ("vi", "VN", "VN:vi"),
}

# Tuyệt đối không cào các mạng xã hội này
FORBIDDEN_DOMAINS = ("linkedin.com", "facebook.com", "fb.com", "fb.watch", "instagram.com")


def build_google_news_url(query: str, lang: str = "en", max_age_days: Optional[int] = None) -> str:
    hl, gl, ceid = GOOGLE_NEWS_LOCALES.get(lang, GOOGLE_NEWS_LOCALES["en"])
    q = query.strip()
    if max_age_days and "when:" not in q:
        q = f"{q} when:{int(max_age_days)}d"
    return f"https://news.google.com/rss/search?q={quote_plus(q)}&hl={hl}&gl={gl}&ceid={ceid}"


def _is_forbidden(url: str) -> bool:
    u = url.lower()
    return any(d in u for d in FORBIDDEN_DOMAINS)


def _clean_html(text: str) -> str:
    if not text:
        return ""
    return " ".join(BeautifulSoup(text, "html.parser").get_text(" ").split())


def _entry_datetime(entry) -> Optional[datetime]:
    for key in ("published_parsed", "updated_parsed"):
        st = entry.get(key)
        if st:
            return datetime.fromtimestamp(calendar.timegm(st), tz=timezone.utc)
    return None


class Fetcher:
    def __init__(self, cfg: dict):
        g = cfg.get("general", {})
        self.timeout = g.get("request_timeout", 20)
        self.max_items = g.get("max_items_per_feed", 40)
        self.max_age_days = g.get("max_age_days", 10)
        self.feed_delay = float(g.get("sleep_between_feeds", 0.4))
        self.rss_max_retries = int(g.get("rss_max_retries", 2))
        self.rss_retry_base_delay = float(g.get("rss_retry_base_delay", 3.0))
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": g.get("user_agent", "Mozilla/5.0")})

    def _get(self, url: str, name: str) -> requests.Response:
        for attempt in range(self.rss_max_retries + 1):
            try:
                resp = self.session.get(url, timeout=self.timeout)
            except requests.RequestException as e:
                is_non_retryable_http = (
                    isinstance(e, requests.HTTPError)
                    and e.response is not None
                    and e.response.status_code != 429
                    and e.response.status_code < 500
                )
                if is_non_retryable_http or attempt >= self.rss_max_retries:
                    raise
                delay = self.rss_retry_base_delay * (2 ** attempt)
                log.warning("[%s] Lỗi kết nối (%s) – thử lại sau %.1fs (%d/%d)",
                            name, str(e)[:120], delay, attempt + 1, self.rss_max_retries)
                time.sleep(delay)
                continue

            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt < self.rss_max_retries:
                    retry_after = resp.headers.get("Retry-After", "").strip()
                    if retry_after.isdigit():
                        delay = min(float(retry_after), 30.0)
                    else:
                        delay = self.rss_retry_base_delay * (2 ** attempt)
                    log.warning("[%s] HTTP %d – thử lại sau %.1fs (%d/%d)",
                                name, resp.status_code, delay, attempt + 1, self.rss_max_retries)
                    time.sleep(delay)
                    continue
                resp.raise_for_status()
            resp.raise_for_status()
            return resp
        raise RuntimeError(f"[{name}] Không thể tải URL sau {self.rss_max_retries + 1} lần thử")

    # ------------------------------------------------------------------ RSS
    def resolve_rss_url(self, src: dict) -> Optional[str]:
        if src.get("url"):
            return src["url"]
        gn = src.get("google_news")
        if gn and gn.get("query"):
            return build_google_news_url(gn["query"], gn.get("lang", "en"), self.max_age_days)
        return None

    def fetch_rss(self, group: str, src: dict) -> list[Article]:
        name = src.get("name", "RSS")
        url = self.resolve_rss_url(src)
        if not url:
            log.warning("[%s] thiếu 'url' hoặc 'google_news.query' – bỏ qua", name)
            return []
        if _is_forbidden(url):
            log.warning("[%s] nguồn bị cấm (LinkedIn/Facebook) – bỏ qua", name)
            return []
        try:
            resp = self._get(url, name)
        except Exception as e:  # noqa: BLE001
            log.warning("[%s] lỗi tải RSS: %s", name, e)
            return []
        feed = feedparser.parse(resp.content)
        if feed.bozo and not feed.entries:
            log.warning("[%s] RSS không hợp lệ: %s", name, feed.get("bozo_exception"))
            return []
        items: list[Article] = []
        for entry in feed.entries[: self.max_items]:
            title = _clean_html(entry.get("title", ""))
            link = entry.get("link", "")
            if not title or not link or _is_forbidden(link):
                continue
            src_title = ""
            if entry.get("source") and isinstance(entry.get("source"), dict):
                src_title = entry["source"].get("title", "")
            items.append(Article(
                group=group,
                title=title,
                link=link,
                source=src_title or name,
                published=_entry_datetime(entry),
                summary=_clean_html(entry.get("summary", ""))[:600],
                extra={"feed": name},
            ))
        log.info("[%s] %d bài", name, len(items))
        return items

    # ----------------------------------------------------------- Static web
    def fetch_static(self, group: str, src: dict) -> list[Article]:
        name = src.get("name", src.get("url", "web"))
        url = src.get("url")
        if not url or not src.get("enabled", True):
            return []
        if _is_forbidden(url):
            log.warning("[%s] nguồn bị cấm (LinkedIn/Facebook) – bỏ qua", name)
            return []
        try:
            resp = self.session.get(url, timeout=self.timeout)
            resp.raise_for_status()
            resp.encoding = resp.apparent_encoding or resp.encoding
            soup = BeautifulSoup(resp.text, "html.parser")
        except Exception as e:  # noqa: BLE001
            log.warning("[%s] lỗi tải trang tĩnh: %s – bỏ qua an toàn", name, e)
            return []

        items: list[Article] = []
        try:
            nodes = soup.select(src.get("item_selector", "article"))
            for node in nodes[: self.max_items]:
                title_el = node.select_one(src.get("title_selector", "a")) or node
                link_el = node.select_one(src.get("link_selector", "a"))
                if link_el is None and node.name == "a":
                    link_el = node
                title = " ".join(title_el.get_text(" ").split())
                href = link_el.get("href") if link_el is not None else None
                if not title or not href:
                    continue
                link = urljoin(url, href)
                if _is_forbidden(link):
                    continue
                published = None
                if src.get("date_selector"):
                    d_el = node.select_one(src["date_selector"])
                    if d_el is not None:
                        published = parse_loose_date(d_el.get("datetime") or d_el.get_text(" "))
                items.append(Article(
                    group=group, title=title[:300], link=link, source=name,
                    published=published,
                    summary=" ".join(node.get_text(" ").split())[:600],
                    extra={"feed": name},
                ))
        except Exception as e:  # noqa: BLE001
            log.warning("[%s] lỗi phân tích HTML: %s – bỏ qua an toàn", name, e)
            return []
        log.info("[%s] %d mục", name, len(items))
        return items

    # ---------------------------------------------------------------- Group
    def fetch_group(self, group_key: str, group_cfg: dict) -> list[Article]:
        out: list[Article] = []
        for idx, src in enumerate(group_cfg.get("rss") or []):
            if src.get("enabled", True):
                if idx > 0 and self.feed_delay > 0:
                    time.sleep(self.feed_delay)
                out.extend(self.fetch_rss(group_key, src))
        for src in group_cfg.get("static_web") or []:
            out.extend(self.fetch_static(group_key, src))
        return out


_DATE_PATTERNS: Iterable[tuple[str, str]] = (
    (r"(\d{4})-(\d{1,2})-(\d{1,2})", "ymd"),
    (r"(\d{1,2})/(\d{1,2})/(\d{4})", "dmy"),
    (r"(\d{1,2})-(\d{1,2})-(\d{4})", "dmy"),
    (r"(\d{1,2})\.(\d{1,2})\.(\d{4})", "dmy"),
)

_EN_MONTHS: dict[str, int] = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}


def parse_loose_date(text: str) -> Optional[datetime]:
    """Đọc ngày dạng 2026-12-01, 01/12/2026, 14 Sep 2026 hoặc September 14, 2026."""
    if not text:
        return None
    for pat, order in _DATE_PATTERNS:
        m = re.search(pat, text)
        if not m:
            continue
        a, b, c = (int(x) for x in m.groups())
        try:
            if order == "ymd":
                return datetime(a, b, c, tzinfo=timezone.utc)
            return datetime(c, b, a, tzinfo=timezone.utc)
        except ValueError:
            continue
    m = re.search(r"\b(\d{1,2})\s+([A-Za-z]+),?\s+(\d{4})\b", text)
    if m:
        day, mon_str, year = int(m.group(1)), m.group(2).lower(), int(m.group(3))
        month = _EN_MONTHS.get(mon_str)
        if month:
            try:
                return datetime(year, month, day, tzinfo=timezone.utc)
            except ValueError:
                pass
    m = re.search(r"\b([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})\b", text)
    if m:
        mon_str, day, year = m.group(1).lower(), int(m.group(2)), int(m.group(3))
        month = _EN_MONTHS.get(mon_str)
        if month:
            try:
                return datetime(year, month, day, tzinfo=timezone.utc)
            except ValueError:
                pass
    return None
