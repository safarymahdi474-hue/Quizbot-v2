"""
ربات کوییز گیمینگ روزانه (نسخه‌ی جدید - تولید سوال با Gemini)
- هر روز سه بار (۱۱ صبح، ۶ عصر، ۱۰ شب به وقت ایران) یک کوییز گیمینگ فارسی در کانال پست می‌کنه
- برخلاف نسخه‌ی قبلی، دیگه از OpenTDB سوال نمی‌گیره و ترجمه نمی‌کنه؛ خود Gemini
  مستقیماً سوال، گزینه‌ها و پاسخ درست رو به فارسی می‌سازه (خروجی JSON ساختاریافته)

متغیرهای محیطی:
    BOT_TOKEN        -> توکن ربات از @BotFather
    CHANNEL_ID       -> آیدی کانال، مثل @mychannel یا -1001234567890
    GEMINI_API_KEY   -> کلید Gemini API
    GEMINI_MODEL     -> (اختیاری) پیش‌فرض: gemini-3.1-flash-lite (ارزون‌ترین/جدیدترین مدل فعال)
"""

import os
import json
import logging
import random
import datetime
import requests

from telegram.ext import Application, ContextTypes

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHANNEL_ID = os.environ["CHANNEL_ID"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
# توجه: gemini-2.0-flash-lite دیگه در دسترس نیست (بازنشسته شده)، پیش‌فرض جدید ارزون‌تره
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.1-flash-lite")
GEMINI_API_URL = (
    f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
)

TOPICS = [
    "تاریخچه بازی‌های ویدیویی",
    "شخصیت‌های معروف بازی‌ها",
    "کنسول‌های بازی",
    "بازی‌های استراتژی",
    "بازی‌های اکشن و ماجراجویی",
    "بازی‌های نقش‌آفرینی (RPG)",
    "ورزش‌های الکترونیکی (eSports)",
    "استودیوها و سازندگان بازی",
    "بازی‌های موبایل",
    "بازی‌های ایندی",
    "موسیقی و صداگذاری بازی‌ها",
    "بازی‌های چندنفره آنلاین",
    "رکوردها و اتفاقات عجیب در دنیای بازی",
]
DIFFICULTIES = ["easy", "medium", "hard"]

# بانک سوال پشتیبان (fallback محلی) برای زمانی که Gemini کلاً در دسترس نباشد
FALLBACK_QUESTIONS = [
    {
        "question": "کدام شرکت سازنده‌ی مجموعه بازی «سوپر ماریو» است؟",
        "options": ["نینتندو", "سونی", "سگا", "اکتیویژن"],
        "correct_index": 0,
    },
    {
        "question": "بازی «مینکرفت» در چه سالی منتشر شد؟",
        "options": ["۲۰۰۹", "۲۰۱۱", "۲۰۱۳", "۲۰۰۵"],
        "correct_index": 1,
    },
    {
        "question": "کدام یک از این‌ها یک کنسول بازی نیست؟",
        "options": ["پلی‌استیشن", "ایکس‌باکس", "دراپ‌باکس", "نینتندو سوییچ"],
        "correct_index": 2,
    },
    {
        "question": "شخصیت اصلی مجموعه بازی «زلدا» چه نام دارد؟",
        "options": ["زلدا", "لینک", "گانون", "ایمپا"],
        "correct_index": 1,
    },
    {
        "question": "کدام بازی پرفروش‌ترین بازی ویدیویی تاریخ محسوب می‌شود؟",
        "options": ["ماینکرفت", "فورتنایت", "تتریس", "جی‌تی‌ای ۵"],
        "correct_index": 0,
    },
]

_used_fallback_indices = set()


def _build_prompt() -> str:
    topic = random.choice(TOPICS)
    difficulty = random.choice(DIFFICULTIES)
    return f"""یک سوال کوییز چهارگزینه‌ای درباره‌ی بازی‌های ویدیویی بساز.
موضوع: {topic}
سطح سختی: {difficulty}

قوانین مهم:
- سوال و همه‌ی گزینه‌ها باید کاملاً به زبان فارسی روان و صحیح باشند.
- دقیقاً ۴ گزینه بده که فقط یکی از آن‌ها درست باشد.
- سوال باید حداکثر ۲۵۰ کاراکتر و هر گزینه حداکثر ۹۰ کاراکتر باشد.
- خروجی را فقط و فقط به‌صورت یک آبجکت JSON با این ساختار برگردان، بدون هیچ توضیح اضافه یا Markdown:
{{"question": "...", "options": ["...", "...", "...", "..."], "correct_index": 0}}
- correct_index باید عدد صحیح بین ۰ تا ۳ باشد که اندیس گزینه‌ی درست در آرایه‌ی options است.
"""


def _call_gemini(prompt: str) -> dict:
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 1.0,
            "responseMimeType": "application/json",
        },
    }
    resp = requests.post(
        GEMINI_API_URL,
        params={"key": GEMINI_API_KEY},
        json=payload,
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    text = data["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(text)


def _validate_question(q: dict) -> dict:
    question = str(q["question"]).strip()
    options = [str(o).strip() for o in q["options"]]
    correct_index = int(q["correct_index"])

    if not question or len(options) != 4 or not (0 <= correct_index <= 3):
        raise ValueError("ساختار سوال دریافتی از Gemini نامعتبر است")
    if any(not o for o in options):
        raise ValueError("یکی از گزینه‌ها خالی است")

    return {
        "question": question[:290],
        "options": [o[:95] for o in options],
        "correct_index": correct_index,
    }


def generate_gaming_quiz(max_attempts: int = 2) -> dict:
    """با Gemini یک سوال کوییز گیمینگ فارسی می‌سازد. در صورت شکست، از بانک محلی استفاده می‌کند."""
    last_error = None
    for attempt in range(1, max_attempts + 1):
        try:
            raw = _call_gemini(_build_prompt())
            return _validate_question(raw)
        except Exception as e:
            last_error = e
            logger.warning(f"تلاش {attempt} برای تولید سوال با Gemini ناموفق بود: {e}")

    logger.error(f"Gemini کاملاً شکست خورد، استفاده از بانک سوال پشتیبان: {last_error}")
    available = [i for i in range(len(FALLBACK_QUESTIONS)) if i not in _used_fallback_indices]
    if not available:
        _used_fallback_indices.clear()
        available = list(range(len(FALLBACK_QUESTIONS)))
    idx = random.choice(available)
    _used_fallback_indices.add(idx)
    return FALLBACK_QUESTIONS[idx]


async def post_quiz(context: ContextTypes.DEFAULT_TYPE):
    """یک کوییز گیمینگ فارسی تولیدشده توسط Gemini در کانال پست می‌کند."""
    try:
        quiz = generate_gaming_quiz()
    except Exception as e:
        logger.error(f"خطای غیرمنتظره در ساخت کوییز: {e}")
        return

    await context.bot.send_poll(
        chat_id=CHANNEL_ID,
        question=f"🎮 کوییز گیمینگ: {quiz['question']}",
        options=quiz["options"],
        type="quiz",
        correct_option_id=quiz["correct_index"],
        is_anonymous=True,
    )


def main():
    application = Application.builder().token(BOT_TOKEN).build()

    job_queue = application.job_queue

    # ۱۱:۰۰ صبح ایران = 7:30 UTC
    job_queue.run_daily(post_quiz, time=datetime.time(hour=7, minute=30), name="quiz_morning")
    # ۶:۰۰ عصر ایران = 14:30 UTC
    job_queue.run_daily(post_quiz, time=datetime.time(hour=14, minute=30), name="quiz_evening")
    # ۱۰:۰۰ شب ایران = 18:30 UTC
    job_queue.run_daily(post_quiz, time=datetime.time(hour=18, minute=30), name="quiz_night")

    application.run_polling()


if __name__ == "__main__":
    main()
