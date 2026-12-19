"""Test Summarizer với client Gemini giả (không cần API key thật / mạng)."""
import json
from datetime import date, datetime, timezone
from types import SimpleNamespace

from src.models import Article
from src.summarizer import Summarizer, _is_retryable

TODAY = date(2026, 12, 19)


class FakeInteractions:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def create(self, **kwargs):
        self.calls += 1
        assert kwargs["response_format"]["mime_type"] == "application/json"
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return SimpleNamespace(output_text=json.dumps(r))


def make(monkeypatch, responses, batch_size=6):
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    cfg = {"gemini": {"batch_size": batch_size, "sleep_between_batches": 0, "retry_base_delay": 0,
                      "max_retries": 2, "min_score": 4}}
    s = Summarizer(cfg, TODAY)
    s.client = SimpleNamespace(interactions=FakeInteractions(responses))
    return s


def arts(n):
    return [Article(group="internship", title=f"Physical Design Intern {i}", link=f"https://x.com/{i}",
                    published=datetime(2026, 12, 18, tzinfo=timezone.utc)) for i in range(n)]


def item(i, score, deadline_date=""):
    return {"id": i, "score": score, "summary": "Tóm tắt", "skills": "ICC2", "conditions": "GPA 3.0",
            "deadline": deadline_date or "Không đề cập", "deadline_date": deadline_date}


def test_scoring_deadline_and_expired(monkeypatch):
    s = make(monkeypatch, [{"items": [item(0, 5, "2026-12-22"), item(1, 3), item(2, 4, "2026-12-01"),
                                      item(3, 4, "2027-02-01")]}])
    q, processed, failed = s.evaluate(arts(4))
    assert [a.title[-1] for a in q] == ["0", "3"]
    assert q[0].deadline.startswith("⚠️")          # còn 3 ngày
    assert not q[1].deadline.startswith("⚠️")
    assert len(processed) == 4 and failed == []


def test_batching_and_failed_batch_not_crash(monkeypatch):
    err = RuntimeError("400 INVALID_ARGUMENT")
    s = make(monkeypatch, [{"items": [item(i, 4) for i in range(6)]}, err], batch_size=6)
    q, processed, failed = s.evaluate(arts(8))
    assert len(q) == 6 and len(failed) == 2


def test_retry_on_429(monkeypatch):
    class RateErr(Exception):
        status_code = 429
    s = make(monkeypatch, [RateErr("rate"), {"items": [item(0, 5)]}])
    q, _, failed = s.evaluate(arts(1))
    assert len(q) == 1 and failed == [] and s.client.interactions.calls == 2


def test_is_retryable():
    class E(Exception):
        def __init__(self, code):
            self.status_code = code
    assert _is_retryable(E(429)) and _is_retryable(E(503))
    assert not _is_retryable(E(400))
    assert _is_retryable(Exception("RESOURCE_EXHAUSTED quota"))
