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
import difflib
import requests

from telegram.ext import Application, ContextTypes

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# فایلی که تاریخچه‌ی سوالات اخیر رو نگه می‌داره تا سوال تکراری ساخته نشه
HISTORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "quiz_history.json")
HISTORY_MAX_SIZE = 400          # حداکثر تعداد رکورد ذخیره‌شده در تاریخچه
HISTORY_PROMPT_SAMPLE = 20      # چند سوال اخیر در پرامپت به Gemini نشون داده بشه تا تکرار نکنه
RECENT_GAMES_WINDOW = 25        # این تعداد بازیِ اخیر، تا حد امکان دوباره انتخاب نمی‌شن
SIMILARITY_THRESHOLD = 0.6      # اگه شباهت متن سوال جدید به یکی از قبلی‌ها از این بیشتر بشه، رد می‌شه

# محدودیت طول برای اینکه سوال حداکثر ۲-۳ خط و قابل‌خوندن بمونه (نه یه پاراگراف طولانی)
QUESTION_TARGET_CHARS = 130     # طول هدف که توی پرامپت به مدل گفته می‌شه
QUESTION_HARD_CAP = 170         # اگه سوال از این طولانی‌تر بشه، رد و دوباره تولید می‌شه
OPTION_TARGET_CHARS = 40        # طول هدف هر گزینه
OPTION_HARD_CAP = 60            # اگه گزینه از این طولانی‌تر بشه، رد و دوباره تولید می‌شه

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHANNEL_ID = os.environ["CHANNEL_ID"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
# توجه: gemini-2.0-flash-lite دیگه در دسترس نیست (بازنشسته شده)، پیش‌فرض جدید ارزون‌تره
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.1-flash-lite")
GEMINI_API_URL = (
    f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
)

# به‌جای اینکه بذاریم خود Gemini آزادانه موضوع/بازی رو انتخاب کنه (که همیشه سراغ چندتا بازی خیلی
# معروف مثل ماریو/ماینکرفت می‌ره)، هر بار یک بازی مشخص از این استخر بزرگ و متنوع رو به‌صورت رندوم
# انتخاب می‌کنیم و مجبورش می‌کنیم دقیقاً درباره‌ی همون بازی سوال بسازه. این خودش تکرار رو به‌شدت کم می‌کنه.
GAMES = [
    "الدن رینگ", "دارک سولز ۳", "بلادبورن", "سکیرو", "دموع سولز",
    "فاینال فانتزی ۷", "فاینال فانتزی ۱۴", "کرونو تریگر", "کینگدام هارتز",
    "متال گیر سالید", "رزیدنت اویل ۴", "سایلنت هیل ۲", "دِد اسپیس",
    "پرتال ۲", "هاف‌لایف ۲", "هاف‌لایف: الیکس", "بایوشاک", "دیس‌آنرد",
    "دث استرندینگ", "کنترل", "الکس هازارد", "تایتان‌فال ۲",
    "زلدا: نفس وحش", "زلدا: اشک‌های پادشاهی", "سوپر ماریو اودیسه",
    "اسپلاتون ۳", "انیمال کراسینگ: نیو هورایزنز", "پوکمون اسکارلت و وایلت",
    "فایر امبلم: سه خاندان", "زنوبلید کرانیکلز ۳", "متروید درد",
    "هالو: کامبت اوالوود", "گیرز آو وار", "فورتزا هورایزن ۵",
    "مای‌کرافت", "فورتنایت", "پابجی", "اپکس لجندز", "والورانت",
    "اورواچ ۲", "لیگ آو لجندز", "دوتا ۲", "کانتر-استرایک ۲",
    "رینبو سیکس سیج", "راکت لیگ", "اگِینگ آس", "فال گایز",
    "آندرتیل", "کاپ‌هد", "اوری اند د بلایند فارست", "جورنی",
    "اینساید", "لیمبو", "فایرواچ", "هر چه از ادیت فینچ باقی ماند",
    "بازگشت اوبرا دین", "دنیای بیرونی", "ساب‌ناتیکا", "نو منز اسکای",
    "تراریا", "استاردیو ولی", "فکتوریو", "سیویلیزیشن ۶",
    "ایج آو امپایرز ۲", "استارکرفت ۲", "وارکرفت ۳", "ورلد آو وارکرفت",
    "بالدرز گیت ۳", "دیوینیتی: اورجینال سین ۲", "ویچر ۳", "سایبرپانک ۲۰۷۷",
    "رد دد ریدمپشن ۲", "جی‌تی‌ای سن آندریاس", "جی‌تی‌ای ۵",
    "هالو کینگدام هالو نایت", "دیسکو الیزیوم", "هیدیز", "سلست",
    "پرسونا ۵", "نی‌یر: اتوماتا", "مانستر هانتر: ورلد",
    "گوست آو تسوشیما", "اسپایدرمن ۲ (اینسامنیاک)", "جنشین ایمپکت",
    "هونکای: استار ریل", "کلش رویال", "کلش آو کلنز",
]

# سطوح سختی - سطح "easy" کلاً حذف شده و "hard" وزن بیشتری داره
DIFFICULTIES = ["medium", "hard", "hard", "hard"]

DIFFICULTY_EXAMPLES = """نمونه‌ی سوال «بد» (خیلی ساده و رد می‌شود): «سازنده‌ی ماریو کدام شرکت است؟»
نمونه‌ی سوال «بد» (خیلی ساده و رد می‌شود): «مای‌کرافت در چه ژانری است؟»
نمونه‌ی سوال «خوب» (سطح مناسب): «در نسخه‌ی اول دارک سولز، نام NPC‌ای که کوره‌ی آهنگری فایراسپارک را نگهبانی می‌کند چیست؟»
نمونه‌ی سوال «خوب» (سطح مناسب): «موتور بازی‌سازی اختصاصیِ استفاده‌شده در ساخت فاینال فانتزی ۷ ریمیک چه نام دارد؟»"""

# بانک سوال پشتیبان (fallback محلی) برای زمانی که Gemini کلاً در دسترس نباشد
FALLBACK_QUESTIONS = [
    {
        "question": "استودیوی سازنده‌ی بازی «الدن رینگ» که با میازاکی همکاری داشت، سازنده‌ی کدام مجموعه‌ی داستانی افسانه‌ای بود؟",
        "options": ["جورج آر. آر. مارتین برای دنیای بازی", "تالکین برای شخصیت‌ها", "نیل گیمن برای روایت", "استیون کینگ برای فضا"],
        "correct_index": 0,
    },
    {
        "question": "نسخه‌ی اصلی «فاینال فانتزی ۷» برای اولین بار روی کدام کنسول عرضه شد؟",
        "options": ["نینتندو ۶۴", "پلی‌استیشن یک", "سگا ساترن", "پلی‌استیشن ۲"],
        "correct_index": 1,
    },
    {
        "question": "کدام استودیو سازنده‌ی مجموعه بازی «دارک سولز» است؟",
        "options": ["فرام‌سافتور", "کپکام", "اسکوئر اینیکس", "کونامی"],
        "correct_index": 0,
    },
    {
        "question": "در بازی «پرتال»، نام شرکتی که آزمایش‌ها در آن انجام می‌شود چیست؟",
        "options": ["ابرتک", "آپرچر ساینس", "بلک مسا", "وستکس"],
        "correct_index": 1,
    },
    {
        "question": "موتور بازی‌سازی «آنریل انجین» توسط کدام شرکت توسعه داده شده؟",
        "options": ["اپیک گیمز", "یونیتی تکنولوژیز", "والو", "کرایتک"],
        "correct_index": 0,
    },
    {
        "question": "شخصیت «سولید اسنیک» قهرمان کدام مجموعه بازی است؟",
        "options": ["متال گیر", "اسپلینتر سل", "هیتمن", "کال آو دیوتی"],
        "correct_index": 0,
    },
    {
        "question": "بازی «هالو: کامبت اوالوود» در ابتدا انحصاری کدام کنسول بود؟",
        "options": ["پلی‌استیشن ۲", "ایکس‌باکس اورجینال", "گیم‌کیوب", "دریم‌کست"],
        "correct_index": 1,
    },
    {
        "question": "طراح اصلی مجموعه بازی‌های «متال گیر» چه نام دارد؟",
        "options": ["هیدئو کوجیما", "شیگرو میاموتو", "هیروکازو یاسوهارا", "یوجی هوری"],
        "correct_index": 0,
    },
    {
        "question": "در بازی «مای‌کرافت»، برای ساخت یک «نتریت اینگات» ابتدا باید کدام ماده را ذوب کرد؟",
        "options": ["آهن خام", "طلای خام", "قطعه‌ی قدیمی نتریت", "کوارتز"],
        "correct_index": 2,
    },
    {
        "question": "کدام بازی برنده‌ی عنوان «بازی سال» (GOTY) در مراسم Game Awards سال ۲۰۲۳ شد؟",
        "options": ["بالدرز گیت ۳", "زلدا: اشک‌های پادشاهی", "اسپایدرمن ۲", "الدن رینگ"],
        "correct_index": 0,
    },
]

_used_fallback_indices = set()


def _load_history() -> list:
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            # سازگاری با نسخه‌ی قبلی که فقط رشته ذخیره می‌کرد
            return [d if isinstance(d, dict) else {"question": d, "game": ""} for d in data]
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def _save_history(history: list) -> None:
    try:
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(history[-HISTORY_MAX_SIZE:], f, ensure_ascii=False, indent=2)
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


def _build_prompt(history: list, game: str) -> str:
    difficulty = random.choice(DIFFICULTIES)

    recent_sample = random.sample(history, min(len(history), HISTORY_PROMPT_SAMPLE))
    if recent_sample:
        recent_block = "\n".join(f"- {e['question']}" for e in recent_sample)
    else:
        recent_block = "(تا الان سوالی ثبت نشده)"

    return f"""یک سوال کوییز چهارگزینه‌ای «سخت» درباره‌ی دقیقاً همین بازی بساز: «{game}»
سطح سختی: {difficulty}

این سوال باید طوری باشد که فقط کسی که واقعاً این بازی را بازی کرده یا اخبار و جزئیات صنعت گیم را
پیگیری می‌کند بتواند جوابش را بدهد؛ نه یک طرفدار عادی بازی که فقط اسم بازی را شنیده.

{DIFFICULTY_EXAMPLES}

قوانین محتوایی:
- سوال باید حتماً درباره‌ی جزئیات خاص «{game}» باشد: مثلاً نام یک شخصیت فرعی، مکانیزم خاص گیم‌پلی،
  آیتم یا سلاح خاص، اسم مرحله یا منطقه، جزئیات داستانی، تاریخ دقیق انتشار یک نسخه یا DLC، نام
  کارگردان/استودیوی سازنده، یا رکورد/اتفاق خاص مرتبط با همین بازی.
- از سوالات کلی و پیش‌پاافتاده درباره‌ی این بازی (مثل ژانر بازی یا ناشرش) پرهیز کن.
- گزینه‌های غلط باید معقول و نزدیک به موضوع باشند تا حدس زدن آسون نباشد.

سوالات زیر اخیراً در همین کانال پرسیده شده‌اند (چه درباره‌ی این بازی و چه بازی‌های دیگر). سوال جدید
نباید هیچ‌کدام از این‌ها یا خیلی شبیه به آن‌ها باشد:
{recent_block}

قوانین قالب‌بندی (خیلی مهم):
- سوال و همه‌ی گزینه‌ها باید کاملاً به زبان فارسی روان و صحیح باشند.
- دقیقاً ۴ گزینه بده که فقط یکی از آن‌ها درست باشد.
- سوال باید خیلی کوتاه و مستقیم باشد: حداکثر {QUESTION_TARGET_CHARS} کاراکتر (یعنی حداکثر ۲ تا ۳ خط
  کوتاه). هیچ زمینه‌سازی یا توضیح اضافه نده؛ مستقیم بپرس.
- هر گزینه هم باید کوتاه باشد: حداکثر {OPTION_TARGET_CHARS} کاراکتر، فقط خودِ پاسخ، بدون توضیح اضافه.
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
    if len(question) > QUESTION_HARD_CAP:
        raise ValueError(f"سوال خیلی طولانی است ({len(question)} کاراکتر)")
    if any(len(o) > OPTION_HARD_CAP for o in options):
        raise ValueError("یکی از گزینه‌ها خیلی طولانی است")

    return {
        "question": question,
        "options": options,
        "correct_index": correct_index,
    }


def generate_gaming_quiz(max_attempts: int = 4) -> dict:
    """با Gemini یک سوال کوییز گیمینگ فارسی (سخت و غیرتکراری) درباره‌ی یک بازی مشخص می‌سازد.
    در صورت شکست کامل، از بانک محلی (که خودش هم تکرار رو کم می‌کنه) استفاده می‌کند."""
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
            return quiz
        except Exception as e:
            last_error = e
            logger.warning(f"تلاش {attempt} (بازی: {game}) برای تولید سوال با Gemini ناموفق بود: {e}")

    logger.error(f"Gemini کاملاً شکست خورد، استفاده از بانک سوال پشتیبان: {last_error}")
    available = [i for i in range(len(FALLBACK_QUESTIONS)) if i not in _used_fallback_indices]
    if not available:
        _used_fallback_indices.clear()
        available = list(range(len(FALLBACK_QUESTIONS)))
    idx = random.choice(available)
    _used_fallback_indices.add(idx)
    quiz = FALLBACK_QUESTIONS[idx]
    history.append({"question": quiz["question"], "game": ""})
    _save_history(history)
    return quiz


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
