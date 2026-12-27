"""Lọc thông minh + tóm tắt tiếng Việt bằng Gemini (SDK google-genai, Interactions API)."""
from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import date, datetime
from typing import Optional

from .models import Article

log = logging.getLogger(__name__)

GROUP_LABELS = {
    "internship": "Thực tập vi mạch (Digital Back-end / Analog-Mixed Signal)",
    "training": "Khóa ngắn hạn / Workshop / Lab bán dẫn",
    "scholarship": "Học bổng / Cao học bán dẫn",
}

SYSTEM_INSTRUCTION = """Bạn là trợ lý tuyển chọn cơ hội nghề nghiệp ngành vi mạch bán dẫn cho một sinh viên
điện tử tại TP.HCM, quan tâm:
- Thực tập/fresher Digital Back-end (Physical Design, P&R, STA, Synthesis, Signoff, IC Layout) và Analog/Mixed-Signal (Analog IC, AMS, Analog/Custom Layout, LDO, ADC, DAC, PLL, Bandgap, SerDes).
- Khóa ngắn hạn, workshop, bootcamp, tuyển sinh viên vào lab bán dẫn/vi mạch.
- Học bổng & cao học Đài Loan (TaiwanICDF / ICDF, MOE Taiwan Scholarship, INTENSE Program, NSTC) và chương trình thạc sĩ/đào tạo bán dẫn trong nước.

Lưu ý: Mô tả bài từ RSS Google News thường rất ngắn (chỉ tiêu đề + tên báo), nên không hạ điểm oan chỉ vì snippet thiếu chi tiết hạn nộp/yêu cầu nếu nội dung rõ ràng là cơ hội kỳ hiện tại hoặc sắp tới.

Nhiệm vụ: chấm điểm từng bài theo thang 1–5 về mức độ "có thể ứng tuyển/đăng ký ngay":
5 = Tin tuyển thực tập/fresher vi mạch, mở lớp/workshop/tuyển sinh viên vào lab, hoặc mở đơn
    học bổng/cao học bán dẫn (đặc biệt học bổng Đài Loan: ICDF, MOE, INTENSE, NSTC) – rõ ràng,
    có cách nộp/đăng ký hoặc hạn nộp, phù hợp sinh viên tại Việt Nam.
4 = Đúng loại cơ hội có thể ứng tuyển/đăng ký cho kỳ hiện tại hoặc sắp tới (gồm cả thông báo
    mở/công bố học bổng Đài Loan ICDF/MOE/INTENSE, mở lớp đào tạo vi mạch, tuyển thực tập sinh
    vi mạch) dù mô tả RSS ngắn nên thiếu chi tiết về hạn nộp hay yêu cầu.
3 = Liên quan ngành nhưng chỉ là thông tin chung, sự kiện tham khảo hoặc học bổng dành riêng
    cho sinh viên một trường khác không mở rộng.
2 = Tin báo chí chung chung, tin vĩ mô ngành, đầu tư, khánh thành nhà máy, ký kết hợp tác, hoặc
    sự kiện/lễ trao học bổng/bế giảng đã diễn ra/kết thúc.
1 = Không liên quan, tin cổ phiếu/tài chính, tuyển vị trí cấp cao, IT web/app, điện công nghiệp.

Với mỗi bài, trả về tiếng Việt:
- summary: 1–2 câu nêu rõ vị trí/chương trình là gì, của đơn vị nào.
- skills: kiến thức hoặc EDA tool yêu cầu (vd: Innovus, ICC2, PrimeTime, Virtuoso, Calibre, SPICE); nếu bài không nói thì ghi "Không đề cập".
- conditions: GPA, ngoại ngữ (IELTS/TOEIC), hình thức Full-time/Part-time...; nếu không có ghi "Không đề cập".
- deadline: hạn nộp hồ sơ dạng chữ; nếu không có ghi "Không đề cập".
- deadline_date: hạn nộp dạng YYYY-MM-DD nếu xác định được, ngược lại để chuỗi rỗng "".
Chỉ dùng thông tin có trong bài, KHÔNG bịa. Trả về đúng JSON theo schema."""

RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "score": {"type": "integer"},
                    "reason": {"type": "string"},
                    "summary": {"type": "string"},
                    "skills": {"type": "string"},
                    "conditions": {"type": "string"},
                    "deadline": {"type": "string"},
                    "deadline_date": {"type": "string"},
                },
                "required": ["id", "score", "summary", "skills", "conditions", "deadline", "deadline_date"],
            },
        }
    },
    "required": ["items"],
}

RETRYABLE_MARKERS = ("429", "RESOURCE_EXHAUSTED", "rate limit", "quota", "503", "UNAVAILABLE",
                     "500", "INTERNAL", "overloaded", "timeout", "timed out")


def _is_retryable(err: Exception) -> bool:
    for attr in ("status_code", "code", "status"):
        val = getattr(err, attr, None)
        if isinstance(val, int):
            return val in (408, 429) or val >= 500  # có mã HTTP -> quyết định theo mã
    msg = str(err)
    return any(m.lower() in msg.lower() for m in RETRYABLE_MARKERS)


def _build_prompt(batch: list[Article], today: date) -> str:
    payload = []
    for i, a in enumerate(batch):
        payload.append({
            "id": i,
            "nhom": GROUP_LABELS.get(a.group, a.group),
            "tieu_de": a.title,
            "nguon": a.source,
            "ngay_dang": a.published.strftime("%Y-%m-%d") if a.published else "",
            "mo_ta": a.summary[:500],
        })
    return (
        f"Hôm nay là {today.isoformat()}. Hãy chấm điểm và tóm tắt {len(batch)} bài sau "
        f"(trả về đủ {len(batch)} phần tử, giữ nguyên id):\n"
        + json.dumps(payload, ensure_ascii=False, indent=1)
    )


def _parse_json(text: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    return json.loads(text)


def _parse_date(s: str) -> Optional[date]:
    try:
        return datetime.strptime((s or "").strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


class Summarizer:
    def __init__(self, cfg: dict, today: date):
        g = cfg.get("gemini", {})
        self.model = os.getenv("GEMINI_MODEL") or g.get("model", "gemini-4-hydrogen")
        self.batch_size = max(1, min(int(g.get("batch_size", 6)), 8))
        self.min_score = int(g.get("min_score", 4))
        self.sleep = float(g.get("sleep_between_batches", 5))
        self.max_retries = int(g.get("max_retries", 4))
        self.base_delay = float(g.get("retry_base_delay", 15))
        self.today = today

        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("Thiếu biến môi trường GEMINI_API_KEY (hoặc chạy với --no-ai).")
        from google import genai  # import trễ để --no-ai không cần SDK

        self.client = genai.Client(api_key=api_key)

    # --------------------------------------------------------------
    def _call(self, prompt: str) -> dict:
        last_err: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                interaction = self.client.interactions.create(
                    model=self.model,
                    system_instruction=SYSTEM_INSTRUCTION,
                    input=prompt,
                    response_format={
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": RESPONSE_SCHEMA,
                    },
                    store=False,
                )
                return _parse_json(interaction.output_text)
            except json.JSONDecodeError as e:
                last_err = e
                log.warning("Gemini trả về JSON lỗi (lần %d): %s", attempt + 1, e)
                if attempt >= 1:
                    break
            except Exception as e:  # noqa: BLE001
                last_err = e
                if not _is_retryable(e) or attempt >= self.max_retries:
                    break
                delay = self.base_delay * (2 ** attempt)
                log.warning("Gemini lỗi tạm thời (%s). Thử lại sau %.0fs (lần %d/%d)…",
                            str(e)[:160], delay, attempt + 1, self.max_retries)
                time.sleep(delay)
        raise RuntimeError(f"Gemini thất bại: {last_err}")

    # --------------------------------------------------------------
    def evaluate(self, articles: list[Article]) -> tuple[list[Article], list[Article], list[Article]]:
        """Trả về (đạt_chuẩn, đã_xử_lý, lỗi).

        - đã_xử_lý: các bài AI đã chấm (kể cả bị loại) -> đánh dấu seen.
        - lỗi: các bài thuộc batch thất bại -> KHÔNG đánh dấu seen, để thử lại lần sau.
        """
        qualified: list[Article] = []
        processed: list[Article] = []
        failed: list[Article] = []
        batches = [articles[i:i + self.batch_size] for i in range(0, len(articles), self.batch_size)]
        log.info("Gemini (%s): %d bài, %d batch", self.model, len(articles), len(batches))

        for bi, batch in enumerate(batches, 1):
            if bi > 1:
                time.sleep(self.sleep)
            try:
                data = self._call(_build_prompt(batch, self.today))
            except Exception as e:  # noqa: BLE001
                log.error("Batch %d/%d lỗi, bỏ qua: %s", bi, len(batches), e)
                failed.extend(batch)
                continue

            results = {int(r.get("id", -1)): r for r in data.get("items", []) if isinstance(r, dict)}
            for i, a in enumerate(batch):
                r = results.get(i)
                if r is None:
                    failed.append(a)  # AI bỏ sót -> thử lại lần sau
                    continue
                processed.append(a)
                try:
                    a.score = int(r.get("score", 0))
                except (TypeError, ValueError):
                    a.score = 0
                a.ai_summary = (r.get("summary") or "").strip()
                a.skills = (r.get("skills") or "Không đề cập").strip()
                a.conditions = (r.get("conditions") or "Không đề cập").strip()
                a.deadline = (r.get("deadline") or "Không đề cập").strip()
                a.deadline_date = (r.get("deadline_date") or "").strip() or None
                log.info("  [%d] %s | %s", a.score, a.group, a.title[:90])

                if a.score < self.min_score:
                    continue
                dl = _parse_date(a.deadline_date or "")
                if dl and dl < self.today:
                    log.info("    -> bỏ vì đã hết hạn (%s)", dl)
                    continue
                if dl and (dl - self.today).days < 7:
                    a.deadline = f"⚠️ {a.deadline}"
                qualified.append(a)
            log.info("Batch %d/%d xong: %d/%d đạt chuẩn", bi, len(batches),
                     sum(1 for a in batch if a in qualified), len(batch))
        return qualified, processed, failed
