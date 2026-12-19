"""Unit test cho bộ lọc thô."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from src.filters import Blacklist, apply_filters, is_recent
from src.models import Article
from src.notifier import esc, split_messages

ROOT = Path(__file__).resolve().parents[1]
CFG = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
BL = Blacklist(CFG["filters"]["blacklist"])
NOW = datetime(2026, 12, 19, 7, 0, tzinfo=timezone(timedelta(hours=7)))
INCLUDE = {k: v.get("include_keywords", []) for k, v in CFG["groups"].items()}


def art(title, group="internship", days_ago=1, summary="", link=None):
    return Article(group=group, title=title, link=link or f"https://ex.com/{abs(hash(title))}",
                   published=NOW - timedelta(days=days_ago), summary=summary)


def run(items, seen=None):
    kept, stats = apply_filters(items, seen=seen or set(), blacklist=BL, max_age_days=10, now=NOW,
                                include_keywords=INCLUDE,
                                topic_keywords=CFG["filters"]["topic_keywords"],
                                topic_groups={k for k, v in CFG["groups"].items() if v.get("require_topic")})
    return kept, stats


@pytest.mark.parametrize("title", [
    "Senior Physical Design Engineer - Synopsys Vietnam",
    "Physical Design Lead at Marvell Ho Chi Minh",
    "Principal Analog IC Designer",
    "STA Engineer (5+ years) Hồ Chí Minh",
    "Java Backend Developer Intern - TP.HCM",
    "Tuyển thực tập sinh NodeJS / Node.js",
    "PHP Web Developer Fresher",
    "Fresher .NET Developer",
    "Mobile Developer Intern (Flutter)",
    "Fullstack Intern ReactJS",
    "DevOps Trainee",
    "Tuyển kỹ thuật viên PLC thực tập",
    "Thực tập sinh điện công nghiệp - lắp đặt tủ điện",
    "Nhân viên bảo trì điện lạnh",
])
def test_blacklist_blocks(title):
    assert BL.match(title) is not None, title
    kept, _ = run([art(title)])
    assert kept == []


@pytest.mark.parametrize("title", [
    "Physical Design Intern - Synopsys Vietnam (Ho Chi Minh City)",
    "Analog IC Design Intern - Renesas Vietnam",
    "Thực tập sinh Analog Layout tại TP.HCM",
    "Mixed-Signal Verification Fresher - Marvell",
    "Bosch Vietnam tuyển Thực tập sinh thiết kế vi mạch STA/Synthesis",
    "FPT Semiconductor tuyển Fresher IC Layout (Virtuoso, Calibre)",
])
def test_keeps_relevant_internships(title):
    assert BL.match(title) is None, BL.match(title)
    kept, _ = run([art(title)])
    assert len(kept) == 1


def test_word_boundary_no_false_positive():
    # "leading", "Javascript-free", "staffing" không được khớp nhầm "Lead"/"Java"/"Staff"
    assert BL.match("Leading chipmaker opens Physical Design internship") is None
    assert BL.match("Staffing update: Analog intern program") is None


def test_date_filter():
    assert is_recent(art("x", days_ago=3), 10, NOW)
    assert not is_recent(art("x", days_ago=15), 10, NOW)
    undated = Article(group="internship", title="x", link="https://a.b")
    assert is_recent(undated, 10, NOW, keep_undated=True)
    assert not is_recent(undated, 10, NOW, keep_undated=False)
    kept, stats = run([art("Physical Design Intern", days_ago=20)])
    assert kept == [] and stats["too_old"] == 1


def test_dedup_seen_and_same_title():
    a = art("Analog Layout Intern - Renesas", link="https://ex.com/a?utm_source=x")
    b = art("Analog Layout Intern - Renesas", link="https://other.com/b")
    kept, stats = run([a, b])
    assert len(kept) == 1 and stats["duplicate_title"] == 1
    kept, stats = run([art("Analog Layout Intern", link="https://ex.com/a")], seen={a.uid})
    assert kept == [] and stats["seen"] == 1


def test_include_keywords_for_group():
    kept, stats = run([art("Thị trường bán dẫn Việt Nam tăng trưởng mạnh")])
    assert kept == [] and stats["no_keyword"] == 1


def test_off_topic_internship_dropped():
    kept, stats = run([art("My internship with the children's charity - University of Aberdeen")])
    assert kept == [] and stats["off_topic"] == 1


def test_html_escape_and_split():
    assert esc('<b>"A&B"</b>') == "&lt;b&gt;&quot;A&amp;B&quot;&lt;/b&gt;"
    blocks = ["x" * 1000 for _ in range(10)]
    msgs = split_messages(blocks)
    assert len(msgs) > 1 and all(len(m) <= 4096 for m in msgs)
