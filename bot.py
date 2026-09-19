"""
ربات کوییز گیمینگ روزانه (تولید سوال با Gemini)

- هر روز سه بار (۱۱ صبح، ۶ عصر، ۱۰ شب به وقت ایران) یک کوییز گیمینگ فارسی در کانال پست می‌کند.
- سوال‌ها فقط درباره‌ی ۵۰ بازی مشهور و پرطرفدار دنیا هستند و کوتاه‌اند (حداکثر حدود ۲ خط).

متغیرهای محیطی:
    BOT_TOKEN       -> توکن ربات از @BotFather
    CHANNEL_ID      -> آیدی کانال، مثل @mychannel یا -1001234567890
    GEMINI_API_KEY  -> کلید Gemini API
    GEMINI_MODEL    -> (اختیاری) پیش‌فرض: gemini-3.1-flash-lite
    HISTORY_FILE    -> (اختیاری) مسیر فایل تاریخچه؛ روی هاست‌های موقت مسیر یک Volume بده
                       مثلاً /data/quiz_history.json
    ADMIN_CHAT_ID   -> (اختیاری) آیدی عددی چت ادمین برای گرفتن هشدار وقتی Gemini شکست می‌خورد
"""

import os
import json
import asyncio
import logging
import random
import datetime
import difflib

import requests
from telegram.ext import Application, ContextTypes

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ----------------------------------------------------------------------------
# تنظیمات
# ----------------------------------------------------------------------------

HISTORY_FILE = os.environ.get(
    "HISTORY_FILE",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "quiz_history.json"),
)

HISTORY_MAX_SIZE = 400          # حداکثر رکورد ذخیره‌شده در تاریخچه
HISTORY_PROMPT_SAME_GAME = 10   # چند سوال قبلیِ همان بازی به مدل نشان داده شود
HISTORY_PROMPT_RECENT = 10      # چند سوال اخیر (از هر بازی) به مدل نشان داده شود
RECENT_GAMES_WINDOW = 25        # این تعداد بازیِ اخیر تا حد امکان دوباره انتخاب نمی‌شوند
SIMILARITY_THRESHOLD = 0.75     # شباهت بیشتر از این یعنی سوال تکراری است

# سوال حداکثر ~۲ خط روی موبایل؛ گزینه‌ها هم کوتاه
QUESTION_TARGET_CHARS = 40
QUESTION_HARD_CAP = 55
OPTION_TARGET_CHARS = 25
OPTION_HARD_CAP = 35

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHANNEL_ID = os.environ["CHANNEL_ID"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
ADMIN_CHAT_ID = os.environ.get("ADMIN_CHAT_ID")

GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.1-flash-lite")
GEMINI_API_URL = (
    f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
)

# ۵۰ بازی مشهور و پرطرفدار دنیا
GAMES = [
    "ماینکرافت", "فورتنایت", "پابجی", "کال آو دیوتی", "جی‌تی‌ای ۵",
    "رد دد ریدمپشن ۲", "ویچر ۳", "سایبرپانک ۲۰۷۷", "الدن رینگ", "دارک سولز",
    "اسکایریم", "بالدرز گیت ۳", "گاد آو وار", "لست آو آس", "آنچارتد ۴",
    "اسپایدرمن (اینسامنیاک)", "اسسینز کرید", "فیفا (EA FC)", "فورزا هورایزن ۵", "نید فور اسپید",
    "کانتر-استرایک ۲", "والورانت", "لیگ آو لجندز", "دوتا ۲", "اورواچ ۲",
    "اپکس لجندز", "رینبو سیکس سیج", "راکت لیگ", "فال گایز", "اموانگ آس",
    "تراریا", "جنشین ایمپکت", "زلدا: نفس وحش", "سوپر ماریو", "پوکمون",
    "انیمال کراسینگ", "هالو", "گیرز آو وار", "رزیدنت اویل ۴", "سایلنت هیل ۲",
    "متال گیر سالید", "فاینال فانتزی ۷", "پرتال ۲", "هاف‌لایف ۲", "تکن ۸",
    "مورتال کامبت ۱۱", "استریت فایتر ۶", "سایمز ۴", "استاردیو ولی", "کلش رویال",
]

DIFFICULTIES = ["متوسط", "متوسط", "سخت"]

DIFFICULTY_EXAMPLES = """نمونه‌ی «بد» (ساده و طولانی): «سازنده‌ی ماریو کدام شرکت است؟»
نمونه‌ی «خوب» (کوتاه): «اولین باس اصلی دارک سولز ۱ چه نام دارد؟»
نمونه‌ی «خوب» (کوتاه): «در ویچر ۳ نام اسب گرالت چیست؟»"""

# بانک سوال پشتیبان برای زمانی که Gemini در دسترس نباشد
FALLBACK_QUESTIONS = [
    {
        "question": "«فاینال فانتزی ۷» اول روی کدام کنسول آمد؟",
        "options": ["نینتندو ۶۴", "پلی‌استیشن ۱", "سگا ساترن", "پلی‌استیشن ۲"],
        "correct_index": 1,
    },
    {
        "question": "سازنده‌ی «دارک سولز» کدام استودیو است؟",
        "options": ["فرام‌سافتور", "کپکام", "اسکوئر انیکس", "کونامی"],
        "correct_index": 0,
    },
    {
        "question": "آزمایش‌های «پرتال» در کدام شرکت انجام می‌شود؟",
        "options": ["ابرتک", "آپرچر ساینس", "بلک مسا", "وستکس"],
        "correct_index": 1,
    },
    {
        "question": "سازنده‌ی موتور «آنریل انجین» کدام شرکت است؟",
        "options": ["اپیک گیمز", "یونیتی", "والو", "کرایتک"],
        "correct_index": 0,
    },
    {
        "question": "«سولید اسنیک» قهرمان کدام مجموعه بازی است؟",
        "options": ["متال گیر", "اسپلینتر سل", "هیتمن", "کال آو دیوتی"],
        "correct_index": 0,
    },
    {
        "question": "«هالو: کامبت اوالوود» انحصاری کدام کنسول بود؟",
        "options": ["پلی‌استیشن ۲", "ایکس‌باکس اورجینال", "گیم‌کیوب", "دریم‌کست"],
        "correct_index": 1,
    },
    {
        "question": "طراح اصلی مجموعه‌ی «متال گیر» کیست؟",
        "options": ["هیدئو کوجیما", "شیگرو میاموتو", "هیروکازو یاسوهارا", "یوجی هوری"],
        "correct_index": 0,
    },
    {
        "question": "برنده‌ی بازی سال ۲۰۲۳ در Game Awards کدام بود؟",
        "options": ["بالدرز گیت ۳", "زلدا: اشک‌های پادشاهی", "اسپایدرمن ۲", "الدن رینگ"],
        "correct_index": 0,
    },
    {
        "question": "کدام استودیو بازی «ویچر ۳» را ساخته است؟",
        "options": ["سی‌دی پراجکت رد", "بتزدا", "بایوور", "یوبی‌سافت"],
        "correct_index": 0,
    },
    {
        "question": "در «زلدا» بازیکن کدام شخصیت را کنترل می‌کند؟",
        "options": ["زلدا", "لینک", "گانون", "ایپونا"],
        "correct_index": 1,
    },
]

_used_fallback_indices = set()

# ----------------------------------------------------------------------------
# تاریخچه
# ----------------------------------------------------------------------------


def _load_history() -> list:
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return [d if isinstance(d, dict) else {"question": d, "game": ""} for d in data]
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def _save_history(history: list) -> None:
    """ذخیره‌ی اتمیک: اول در فایل موقت می‌نویسد و بعد جایگزین می‌کند."""
    try:
        folder = os.path.dirname(HISTORY_FILE)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp_path = HISTORY_FILE + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(history[-HISTORY_MAX_SIZE:], f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, HISTORY_FILE)
    except OSError as e:
        logger.warning(f"ذخیره‌ی تاریخچه‌ی سوالات ناموفق بود: {e}")


def _is_duplicate(question_text: str, history: list) -> bool:
    for entry in history:
        ratio = difflib.SequenceMatcher(None, question_text, entry["question"]).ratio()
        if ratio >= SIMILARITY_THRESHOLD:
            return True
    return False


def _pick_game(history: list) -> str:
    recent_games = {e["game"] for e in history[-RECENT_GAMES_WINDOW:] if e.get("game")}
    available = [g for g in GAMES if g not in recent_games]
    if not available:
        available = GAMES
    return random.choice(available)


# ----------------------------------------------------------------------------
# پرامپت و تماس با Gemini
# ----------------------------------------------------------------------------


def _build_prompt(history: list, game: str) -> str:
    difficulty = random.choice(DIFFICULTIES)

    same_game = [e for e in history if e.get("game") == game][-HISTORY_PROMPT_SAME_GAME:]
    recent = history[-HISTORY_PROMPT_RECENT:]

    seen = set()
    shown = []
    for e in same_game + recent:
        if e["question"] not in seen:
            seen.add(e["question"])
            shown.append(e)

    if shown:
        recent_block = "\n".join(f"- {e['question']}" for e in shown)
    else:
        recent_block = "(تا الان سوالی ثبت نشده)"

    return f"""یک سوال کوییز چهارگزینه‌ای درباره‌ی بازی «{game}» بساز.

سطح سختی: {difficulty}

سوال باید برای کسی که این بازی را واقعاً بازی کرده جالب و قابل‌پاسخ باشد، نه خیلی بدیهی و نه خیلی ریزبینانه.

{DIFFICULTY_EXAMPLES}

قوانین محتوایی:
- سوال باید حتماً درباره‌ی یک جزئیات مشخص از «{game}» باشد (شخصیت، باس، آیتم، مرحله، داستان،
  تاریخ انتشار، استودیوی سازنده و مانند این‌ها).
- از سوال‌های کلی مثل ژانر بازی پرهیز کن.
- فقط سوالی بساز که ۱۰۰٪ مطمئنی جواب درستش چیست؛ اگر مطمئن نیستی، سوال دیگری انتخاب کن.
- گزینه‌های غلط باید معقول و نزدیک به موضوع باشند.

سوال‌های زیر اخیراً پرسیده شده‌اند. سوال جدید نباید شبیه هیچ‌کدام باشد:
{recent_block}

قوانین قالب‌بندی (خیلی مهم):
- همه‌چیز به فارسی روان و صحیح باشد.
- دقیقاً ۴ گزینه بده که فقط یکی درست باشد.
- سوال فقط یک جمله‌ی خیلی کوتاه باشد: حداکثر {QUESTION_TARGET_CHARS} کاراکتر (حدود یک خط).
  بدون مقدمه، بدون توضیح اضافه، بدون پرانتز، بدون کلمه‌ی اضافه؛ مستقیم بپرس.
  اگر سوالت از {QUESTION_TARGET_CHARS} کاراکتر بلندتر شد، آن را کوتاه‌تر بازنویسی کن.
- هر گزینه فقط خودِ پاسخ باشد: حداکثر {OPTION_TARGET_CHARS} کاراکتر.
- خروجی را فقط به‌صورت یک آبجکت JSON با این ساختار برگردان، بدون هیچ توضیح یا Markdown:
{{"question": "...", "options": ["...", "...", "...", "..."], "correct_index": 0}}
- correct_index عددی بین ۰ تا ۳ است (اندیس گزینه‌ی درست در options).
"""


def _call_gemini(prompt: str) -> dict:
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.6,
            "responseMimeType": "application/json",
        },
    }
    # کلید در هدر فرستاده می‌شود تا در URL (و در لاگ خطاها) دیده نشود
    resp = requests.post(
        GEMINI_API_URL,
        headers={"x-goog-api-key": GEMINI_API_KEY},
        json=payload,
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    text = data["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(text)


def _validate_question(q) -> dict:
    if isinstance(q, list) and q:
        q = q[0]

    question = str(q["question"]).strip()
    options = [str(o).strip() for o in q["options"]]
    correct_index = int(q["correct_index"])

    if not question or len(options) != 4 or not (0 <= correct_index <= 3):
        raise ValueError("ساختار سوال دریافتی از Gemini نامعتبر است")
    if any(not o for o in options):
        raise ValueError("یکی از گزینه‌ها خالی است")
    if len(set(options)) != 4:
        raise ValueError("گزینه‌ها تکراری هستند")
    if len(question) > QUESTION_HARD_CAP:
        raise ValueError(f"سوال خیلی طولانی است ({len(question)} کاراکتر)")
    if any(len(o) > OPTION_HARD_CAP for o in options):
        raise ValueError("یکی از گزینه‌ها خیلی طولانی است")

    return _shuffled({"question": question, "options": options, "correct_index": correct_index})


def _shuffled(quiz: dict) -> dict:
    """گزینه‌ها را جابه‌جا می‌کند و اندیس جواب درست را به‌روز می‌کند."""
    options = list(quiz["options"])
    correct = options[quiz["correct_index"]]
    random.shuffle(options)
    return {
        "question": quiz["question"],
        "options": options,
        "correct_index": options.index(correct),
    }


# ----------------------------------------------------------------------------
# تولید کوییز
# ----------------------------------------------------------------------------


def generate_gaming_quiz(max_attempts: int = 4):
    """برمی‌گرداند: (quiz, used_fallback, last_error)"""
    history = _load_history()
    last_error = None

    for attempt in range(1, max_attempts + 1):
        game = _pick_game(history)
        try:
            raw = _call_gemini(_build_prompt(history, game))
            quiz = _validate_question(raw)
            if _is_duplicate(quiz["question"], history):
                raise ValueError("سوال تولیدشده خیلی شبیه یکی از سوالات قبلی بود")

            history.append({"question": quiz["question"], "game": game})
            _save_history(history)
            return quiz, False, None
        except Exception as e:
            last_error = e
            logger.warning(f"تلاش {attempt} (بازی: {game}) ناموفق بود: {e}")

    logger.error(f"Gemini کاملاً شکست خورد، استفاده از بانک پشتیبان: {last_error}")

    available = [i for i in range(len(FALLBACK_QUESTIONS)) if i not in _used_fallback_indices]
    if not available:
        _used_fallback_indices.clear()
        available = list(range(len(FALLBACK_QUESTIONS)))

    idx = random.choice(available)
    _used_fallback_indices.add(idx)
    quiz = _shuffled(FALLBACK_QUESTIONS[idx])

    history.append({"question": quiz["question"], "game": ""})
    _save_history(history)
    return quiz, True, str(last_error)


# ----------------------------------------------------------------------------
# ربات
# ----------------------------------------------------------------------------


async def post_quiz(context: ContextTypes.DEFAULT_TYPE):
    """یک کوییز گیمینگ در کانال پست می‌کند."""
    try:
        # تماس شبکه در thread جدا اجرا می‌شود تا ربات بلاک نشود
        quiz, used_fallback, error = await asyncio.to_thread(generate_gaming_quiz)
    except Exception as e:
        logger.error(f"خطای غیرمنتظره در ساخت کوییز: {e}")
        return

    await context.bot.send_poll(
        chat_id=CHANNEL_ID,
        question=f"🎮 {quiz['question']}",
        options=quiz["options"],
        type="quiz",
        correct_option_id=quiz["correct_index"],
        is_anonymous=True,
    )

    if used_fallback and ADMIN_CHAT_ID:
        try:
            await context.bot.send_message(
                chat_id=ADMIN_CHAT_ID,
                text=f"⚠️ Gemini شکست خورد و از بانک پشتیبان استفاده شد:\n{(error or '')[:300]}",
            )
        except Exception as e:
            logger.warning(f"ارسال هشدار به ادمین ناموفق بود: {e}")


async def on_error(update, context: ContextTypes.DEFAULT_TYPE):
    logger.error("خطا در ربات:", exc_info=context.error)


def main():
    application = Application.builder().token(BOT_TOKEN).build()
    application.add_error_handler(on_error)
    job_queue = application.job_queue

    # ایران از سال ۱۴۰۱ ساعت تابستانی ندارد، پس ثابت UTC+3:30 است
    iran_tz = datetime.timezone(datetime.timedelta(hours=3, minutes=30))

    job_queue.run_daily(post_quiz, time=datetime.time(hour=11, minute=0, tzinfo=iran_tz), name="quiz_morning")
    job_queue.run_daily(post_quiz, time=datetime.time(hour=18, minute=0, tzinfo=iran_tz), name="quiz_evening")
    job_queue.run_daily(post_quiz, time=datetime.time(hour=22, minute=0, tzinfo=iran_tz), name="quiz_night")

    application.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
