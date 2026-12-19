"""Bot Telegram săn tin Thực tập Vi mạch / Workshop / Học bổng bán dẫn.

Cách dùng:
    python main.py                       # chạy thật (gửi Telegram, ghi file)
    python main.py --dry-run             # chạy đủ luồng, chỉ in ra terminal
    python main.py --dry-run --no-ai     # chỉ test RSS + bộ lọc Python
    python main.py --force-all           # chạy cả nhóm Học bổng dù không phải T4/CN
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

import yaml

from src.fetcher import Fetcher
from src.filters import Blacklist, apply_filters
from src.models import WEEKDAYS, Article, now_local
from src.notifier import TelegramNotifier, build_digest, esc
from src.storage import Storage

BASE_DIR = Path(__file__).resolve().parent
log = logging.getLogger("bot")


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Bot săn tin vi mạch bán dẫn")
    p.add_argument("--dry-run", action="store_true", help="Chỉ in bản tin, không gửi Telegram, không ghi file")
    p.add_argument("--no-ai", action="store_true", help="Bỏ qua Gemini (chỉ test RSS + bộ lọc)")
    p.add_argument("--force-all", action="store_true", help="Chạy cả 3 nhóm bất kể lịch")
    p.add_argument("--config", default=str(BASE_DIR / "config.yaml"))
    p.add_argument("-v", "--verbose", action="store_true", help="Log chi tiết (in cả tin bị chặn)")
    return p.parse_args(argv)


def setup_logging(verbose: bool) -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # emoji/tiếng Việt trên Windows console
        except Exception:  # noqa: BLE001
            pass
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    for noisy in ("urllib3", "httpx", "httpcore", "google_genai", "httpx2", "httpcore2"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def load_config(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    if not cfg.get("groups"):
        raise SystemExit("config.yaml thiếu mục 'groups'.")
    return cfg


def group_runs_today(group_cfg: dict, weekday: str) -> bool:
    days = group_cfg.get("days", "daily")
    if days in (None, "daily", "all"):
        return True
    if isinstance(days, str):
        days = [d.strip() for d in days.split(",")]
    return weekday in [str(d).lower()[:3] for d in days]


def select_top(items: list[Article], limit: int, group_order: list[str]) -> dict[str, list[Article]]:
    ranked = sorted(
        items,
        key=lambda a: (-(a.score or 0), -(a.published.timestamp() if a.published else 0)),
    )[:limit]
    grouped: dict[str, list[Article]] = {k: [] for k in group_order}
    for a in ranked:
        grouped.setdefault(a.group, []).append(a)
    return grouped


def print_messages(messages: list[str]) -> None:
    bar = "=" * 70
    for i, m in enumerate(messages, 1):
        print(f"\n{bar}\n📨 TIN NHẮN {i}/{len(messages)} ({len(m)} ký tự)\n{bar}\n{m}")
    print(bar)


def main(argv=None) -> int:
    args = parse_args(argv)
    setup_logging(args.verbose)
    try:
        from dotenv import load_dotenv

        load_dotenv(BASE_DIR / ".env")
    except ImportError:
        pass

    if args.no_ai and not args.dry_run:
        log.warning("--no-ai chỉ dùng để thử nghiệm -> tự bật --dry-run.")
        args.dry_run = True

    cfg = load_config(args.config)
    g = cfg.get("general", {})
    tz_off = g.get("timezone_offset_hours", 7)
    now = now_local(tz_off)
    today = now.date()
    weekday = WEEKDAYS[today.weekday()]
    tg_cfg = cfg.get("telegram", {})
    groups_cfg: dict = cfg["groups"]
    group_names = {k: v.get("name", k) for k, v in groups_cfg.items()}

    storage = Storage(BASE_DIR, dry_run=args.dry_run, max_seen=g.get("max_seen_links", 5000))
    seen_list = storage.load_seen()
    seen = set(seen_list)
    state = storage.load_state()

    log.info("=== Chạy ngày %s (%s) | dry_run=%s no_ai=%s force_all=%s ===",
             today, weekday, args.dry_run, args.no_ai, args.force_all)

    # ---------------------------------------------------------------- 1. Fetch
    active = [k for k, v in groups_cfg.items() if args.force_all or group_runs_today(v, weekday)]
    skipped = [k for k in groups_cfg if k not in active]
    if skipped:
        log.info("Bỏ qua theo lịch hôm nay: %s", ", ".join(skipped))
    fetcher = Fetcher(cfg)
    raw: list[Article] = []
    for key in active:
        log.info("--- Nhóm: %s ---", group_names[key])
        raw.extend(fetcher.fetch_group(key, groups_cfg[key]))
    log.info("Tổng số bài thô: %d", len(raw))

    # --------------------------------------------------------------- 2. Filter
    fcfg = cfg.get("filters", {})
    kept, stats = apply_filters(
        raw,
        seen=seen,
        blacklist=Blacklist(fcfg.get("blacklist", {})),
        max_age_days=g.get("max_age_days", 10),
        now=now,
        keep_undated=g.get("keep_undated", True),
        blacklist_scope=fcfg.get("blacklist_scope", "title_summary"),
        include_keywords={k: v.get("include_keywords", []) for k, v in groups_cfg.items()},
        topic_keywords=fcfg.get("topic_keywords"),
        topic_groups={k for k, v in groups_cfg.items() if v.get("require_topic")},
    )
    log.info("Bộ lọc thô: %s", dict(stats))

    # ------------------------------------------------------------ 3. AI / no-AI
    limit = int(tg_cfg.get("max_items_per_digest", 7))
    if args.no_ai:
        by_group: dict[str, list[Article]] = {k: [] for k in active}
        for a in kept:
            by_group.setdefault(a.group, []).append(a)
        messages = build_digest(by_group, group_names, today, ai=False,
                                extra_note=f"[--no-ai] {len(kept)} bài qua bộ lọc thô (chưa chấm AI).")
        print_messages(messages)
        log.info("Hoàn tất (--no-ai, không ghi file).")
        return 0

    qualified: list[Article] = []
    processed: list[Article] = []
    if kept:
        from src.summarizer import Summarizer

        summarizer = Summarizer(cfg, today)
        qualified, processed, failed = summarizer.evaluate(kept)
        if failed:
            log.warning("%d bài lỗi AI – sẽ thử lại ở lần chạy sau.", len(failed))
    log.info("Đạt chuẩn: %d / %d bài", len(qualified), len(kept))

    # -------------------------------------------------------------- 4. Notify
    sent_ok = False
    if qualified:
        top = select_top(qualified, limit, active)
        n_top = sum(len(v) for v in top.values())
        note = ""
        if len(qualified) > n_top:
            note = f"+{len(qualified) - n_top} tin khác đã lưu trong opportunities.md"
        messages = build_digest(top, group_names, today, ai=True, extra_note=note)
        if args.dry_run:
            print_messages(messages)
            sent_ok = True
        else:
            sent_ok = TelegramNotifier().send_all(messages)
            log.info("Gửi Telegram: %s", "OK" if sent_ok else "THẤT BẠI")
        if sent_ok:
            state["last_sent_date"] = today.isoformat()

    # ------------------------------------------------------------ 5. Heartbeat
    hb_day = str(tg_cfg.get("heartbeat_weekday", "sun")).lower()[:3]
    silence = int(tg_cfg.get("heartbeat_silence_days", 7))
    if weekday == hb_day and not sent_ok and state.get("last_heartbeat_date") != today.isoformat():
        last = state.get("last_sent_date")
        days_silent = (today - date.fromisoformat(last)).days if last else None
        if days_silent is None or days_silent >= silence:
            hb = (f"💓 <b>Bot vi mạch vẫn hoạt động bình thường</b>\n"
                  f"{esc(str(silence))} ngày qua chưa có tin nào đạt chuẩn ≥ 4 điểm. "
                  f"Hôm nay đã quét {len(raw)} bài, {len(kept)} bài qua lọc thô.")
            if args.dry_run:
                print_messages([hb])
            elif TelegramNotifier().send(hb):
                log.info("Đã gửi heartbeat.")
            state["last_heartbeat_date"] = today.isoformat()

    # --------------------------------------------------------------- 6. Save
    to_mark: list[str] = []
    for a in processed:
        if a not in qualified or sent_ok:
            to_mark.append(a.uid)
            to_mark.extend(a.extra.get("dup_uids", []))
    storage.save_seen(seen_list, to_mark)
    if sent_ok:
        storage.append_opportunities(
            sorted(qualified, key=lambda a: -(a.score or 0)), group_names, today)
    state["last_run"] = now.isoformat(timespec="seconds")
    storage.save_state(state)
    log.info("Hoàn tất.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
