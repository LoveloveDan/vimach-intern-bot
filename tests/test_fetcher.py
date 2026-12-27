"""Unit test cho Fetcher (retry 429 và parse ngày tiếng Anh)."""
from datetime import datetime, timezone

import pytest
import requests

import src.fetcher as fetcher_mod
from src.fetcher import Fetcher, parse_loose_date

SAMPLE_RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Test</title>
<item>
  <title>Physical Design Intern - Test Co</title>
  <link>https://example.com/job-1</link>
  <pubDate>Fri, 25 Dec 2026 08:00:00 GMT</pubDate>
  <description>Open internship role.</description>
</item>
</channel></rss>"""


class FakeResponse:
    def __init__(self, status_code: int, content: bytes = b"", headers: dict | None = None):
        self.status_code = status_code
        self.content = content
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            err = requests.HTTPError(f"{self.status_code} Error")
            err.response = self
            raise err


@pytest.mark.parametrize("text,expected", [
    ("2026-12-01", datetime(2026, 12, 1, tzinfo=timezone.utc)),
    ("01/12/2026", datetime(2026, 12, 1, tzinfo=timezone.utc)),
    ("14 Sep 2026", datetime(2026, 9, 14, tzinfo=timezone.utc)),
    ("21 Dec 2026", datetime(2026, 12, 21, tzinfo=timezone.utc)),
    ("September 14, 2026", datetime(2026, 9, 14, tzinfo=timezone.utc)),
    ("Posted on dec 5 2026", datetime(2026, 12, 5, tzinfo=timezone.utc)),
    ("not a date", None),
    ("", None),
])
def test_parse_loose_date(text, expected):
    assert parse_loose_date(text) == expected


def test_fetch_rss_retries_on_429(monkeypatch):
    sleeps = []
    calls = []
    responses = [
        FakeResponse(429, headers={"Retry-After": "2"}),
        FakeResponse(200, content=SAMPLE_RSS),
    ]

    def fake_get(url, timeout=20):
        calls.append(url)
        return responses.pop(0)

    monkeypatch.setattr(fetcher_mod.time, "sleep", lambda s: sleeps.append(s))
    f = Fetcher({"general": {"rss_max_retries": 2, "rss_retry_base_delay": 3}})
    monkeypatch.setattr(f.session, "get", fake_get)

    items = f.fetch_rss("internship", {"name": "Test RSS", "url": "https://example.com/rss"})
    assert len(items) == 1
    assert items[0].title == "Physical Design Intern - Test Co"
    assert len(calls) == 2
    assert sleeps == [2.0]


def test_fetch_rss_does_not_retry_on_404(monkeypatch):
    sleeps = []
    calls = []

    def fake_get(url, timeout=20):
        calls.append(url)
        return FakeResponse(404)

    monkeypatch.setattr(fetcher_mod.time, "sleep", lambda s: sleeps.append(s))
    f = Fetcher({"general": {"rss_max_retries": 2, "rss_retry_base_delay": 3}})
    monkeypatch.setattr(f.session, "get", fake_get)

    items = f.fetch_rss("internship", {"name": "Missing RSS", "url": "https://example.com/404"})
    assert items == []
    assert len(calls) == 1
    assert sleeps == []
