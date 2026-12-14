import asyncio
from functools import partial
import logging
import os
import tempfile
import time
from urllib.parse import quote_plus, urljoin
import requests
from bs4 import BeautifulSoup
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
import yt_dlp

try:
  from telethon import TelegramClient
except ImportError:
  TelegramClient = None

# ==========================================
# إعدادات البيئة (تُضبط في Railway Variables)
# ==========================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
BASE_URL = os.getenv("BASE_URL", "").strip().rstrip("/")
SEARCH_PATH = os.getenv("SEARCH_PATH", "/?k={query}").strip()
CARD_SELECTOR = os.getenv("CARD_SELECTOR", "div.thumb-block").strip()
TITLE_SELECTOR = (
    os.getenv("TITLE_SELECTOR", "p.title a, .title a, a[title]").strip()
)
RESULTS_PER_PAGE = int(os.getenv("RESULTS_PER_PAGE", "5"))
MAX_FILE_MB = float(os.getenv("MAX_FILE_MB", "2000"))
LOCAL_API_URL = os.getenv("LOCAL_API_URL", "").strip().rstrip("/")
MAX_HEIGHT = int(os.getenv("MAX_HEIGHT", "720"))
API_ID = int(os.getenv("API_ID", "0") or 0)
API_HASH = os.getenv("API_HASH", "").strip()

# عميل Telethon للرفع السريع (يُشغَّل في post_init)
tg_client = None

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9,ar;q=0.8",
}

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


# ==========================================
# البحث في الموقع
# ==========================================
def build_search_url(query: str) -> str:
  encoded_q = quote_plus(query)
  if "{query}" in SEARCH_PATH:
    rel = SEARCH_PATH.format(query=encoded_q).lstrip("/")
    return urljoin(BASE_URL + "/", rel)
  return f"{BASE_URL}{SEARCH_PATH}{encoded_q}"


def search_videos(query: str) -> list[dict]:
  if not BASE_URL:
    raise ValueError("متغير BASE_URL غير مضبوط في إعدادات Railway.")

  search_url = build_search_url(query)
  resp = requests.get(search_url, headers=HEADERS, timeout=20)
  resp.raise_for_status()

  soup = BeautifulSoup(resp.text, "html.parser")
  results = []
  seen_urls = set()

  cards = soup.select(CARD_SELECTOR) if CARD_SELECTOR else []
  candidates = cards if cards else soup.find_all("a", href=True)

  for el in candidates:
    if cards:
      title_link = el.select_one(TITLE_SELECTOR) or el.find("a", href=True)
      if not title_link:
        continue
      href = (title_link.get("href") or "").strip()
      title = (
          title_link.get("title")
          or title_link.get_text(" ", strip=True)
          or ""
      ).strip()
    else:
      href = (el.get("href") or "").strip()
      if not any(
          token in href.lower() for token in ("/video", "video", "/watch")
      ):
        continue
      title = (el.get("title") or el.get_text(" ", strip=True) or "").strip()

    if not href or href.startswith("#") or href.startswith("javascript:"):
      continue

    full_url = urljoin(BASE_URL + "/", href)
    if full_url in seen_urls or full_url.rstrip("/") == BASE_URL:
      continue

    seen_urls.add(full_url)
    clean_title = title or "فيديو بدون عنوان"
    short_title = clean_title[:52] + ("..." if len(clean_title) > 52 else "")

    results.append({
        "title": short_title,
        "full_title": clean_title,
        "url": full_url,
    })

  return results


# ==========================================
# تحميل الفيديو إلى مجلد مؤقت
# ==========================================
def _download_with_ytdlp(target_url: str, temp_dir: str) -> str:
  out_template = os.path.join(temp_dir, "video.%(ext)s")
  page_headers = dict(HEADERS)
  page_headers["Referer"] = BASE_URL + "/" if BASE_URL else target_url

  ydl_opts = {
      "outtmpl": out_template,
      "format": (
          f"best[height<={MAX_HEIGHT}][ext=mp4]/"
          f"bestvideo[height<={MAX_HEIGHT}][ext=mp4]+bestaudio[ext=m4a]/"
          f"best[height<={MAX_HEIGHT}]/best"
      ),
      "concurrent_fragment_downloads": 8,
      "merge_output_format": "mp4",
      "noplaylist": True,
      "quiet": True,
      "no_warnings": True,
      "http_headers": page_headers,
  }

  with yt_dlp.YoutubeDL(ydl_opts) as ydl:
    info = ydl.extract_info(target_url, download=True)
    path = ydl.prepare_filename(info)

  if os.path.exists(path):
    return path

  base, _ = os.path.splitext(path)
  for ext in (".mp4", ".mkv", ".webm", ".mov"):
    if os.path.exists(base + ext):
      return base + ext

  for fname in os.listdir(temp_dir):
    return os.path.join(temp_dir, fname)

  raise FileNotFoundError("لم يتم العثور على ملف الفيديو بعد التحميل.")


def download_video_to_temp(page_url: str, temp_dir: str) -> str:
  try:
    return _download_with_ytdlp(page_url, temp_dir)
  except Exception as e:
    logger.warning(f"فشل yt-dlp مباشرة، تجربة استخراج الرابط من HTML: {e}")

  page_headers = dict(HEADERS)
  page_headers["Referer"] = BASE_URL + "/" if BASE_URL else page_url
  resp = requests.get(page_url, headers=page_headers, timeout=20)
  resp.raise_for_status()

  soup = BeautifulSoup(resp.text, "html.parser")
  video_src = None

  source_tag = soup.find("source", src=True)
  if source_tag:
    video_src = source_tag["src"].strip()
  else:
    video_tag = soup.find("video", src=True)
    if video_tag:
      video_src = video_tag["src"].strip()

  if not video_src:
    raise ValueError("تعذر العثور على رابط الفيديو المباشر في صفحة المشاهدة.")

  direct_url = urljoin(page_url, video_src)
  local_path = os.path.join(temp_dir, "video_direct.mp4")

  stream_headers = dict(HEADERS)
  stream_headers["Referer"] = page_url

  with requests.get(
      direct_url, headers=stream_headers, stream=True, timeout=60
  ) as r:
    r.raise_for_status()
    with open(local_path, "wb") as f:
      for chunk in r.iter_content(chunk_size=1024 * 256):
        if chunk:
          f.write(chunk)

  return local_path


# ==========================================
# واجهة الأزرار ومعالجات تليكرام
# ==========================================
def build_results_keyboard(
    videos: list[dict], page: int
) -> InlineKeyboardMarkup:
  total_pages = max(1, (len(videos) + RESULTS_PER_PAGE - 1) // RESULTS_PER_PAGE)
  page = max(0, min(page, total_pages - 1))

  start_idx = page * RESULTS_PER_PAGE
  end_idx = start_idx + RESULTS_PER_PAGE
  page_items = videos[start_idx:end_idx]

  rows = []
  for offset, vid in enumerate(page_items):
    real_idx = start_idx + offset
    rows.append([
        InlineKeyboardButton(
            text=f"🎬 {vid['title']}", callback_data=f"dl:{real_idx}"
        )
    ])

  nav_row = []
  if page > 0:
    nav_row.append(
        InlineKeyboardButton(text="⬅️ السابق", callback_data=f"pg:{page - 1}")
    )
  nav_row.append(
      InlineKeyboardButton(
          text=f"📄 {page + 1}/{total_pages}", callback_data="noop"
      )
  )
  if page < total_pages - 1:
    nav_row.append(
        InlineKeyboardButton(text="التالي ➡️", callback_data=f"pg:{page + 1}")
    )

  if nav_row:
    rows.append(nav_row)

  return InlineKeyboardMarkup(rows)


async def send_video_fast(chat_id, path, caption, progress_msg):
  """رفع مباشر عبر MTProto (Telethon) مع نسبة تقدم."""
  last = {"t": 0.0}

  async def on_progress(sent, total):
    now = time.monotonic()
    if now - last["t"] < 4:
      return
    last["t"] = now
    try:
      await progress_msg.edit_text(f"📤 جاري الرفع... {sent * 100 // total}%")
    except Exception:
      pass

  await tg_client.send_file(
      chat_id,
      path,
      caption=caption,
      supports_streaming=True,
      progress_callback=on_progress,
  )


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
  await update.message.reply_text(
      "أهلاً بك 👋\n"
      "أرسل كلمة البحث الآن لعرض الفيديوهات، ثم اضغط على اسم الفيديو لإرساله"
      " داخل البوت."
  )


async def search_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
  if not update.message or not update.message.text:
    return

  query = update.message.text.strip()
  if not query:
    return

  msg = await update.message.reply_text(
      f"🔎 جاري البحث عن: *{query}*...", parse_mode="Markdown"
  )

  try:
    videos = search_videos(query)
  except Exception as e:
    logger.exception("خطأ أثناء البحث")
    await msg.edit_text(
        f"❌ حدث خطأ أثناء البحث:\n`{e}`", parse_mode="Markdown"
    )
    return

  if not videos:
    await msg.edit_text("😕 لم يتم العثور على أي نتائج مطابقة.")
    return

  context.user_data["videos"] = videos
  context.user_data["last_query"] = query

  await msg.edit_text(
      f"✅ نتائج البحث عن (*{query}*) — العدد: {len(videos)}\nاختر الفيديو:",
      reply_markup=build_results_keyboard(videos, page=0),
      parse_mode="Markdown",
  )


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
  query_cb = update.callback_query
  if not query_cb or not query_cb.data:
    return

  data = query_cb.data

  if data == "noop":
    await query_cb.answer()
    return

  if data.startswith("pg:"):
    await query_cb.answer()
    page = int(data.split(":", 1)[1])
    videos = context.user_data.get("videos", [])
    last_query = context.user_data.get("last_query", "")

    if not videos:
      await query_cb.edit_message_text(
          "انتهت صلاحية القائمة، أرسل كلمة البحث مجدداً."
      )
      return

    await query_cb.edit_message_text(
        f"✅ نتائج البحث عن (*{last_query}*) — العدد: {len(videos)}\nاختر"
        " الفيديو:",
        reply_markup=build_results_keyboard(videos, page=page),
        parse_mode="Markdown",
    )
    return

  if data.startswith("dl:"):
    await query_cb.answer("جاري تجهيز الفيديو...")
    idx = int(data.split(":", 1)[1])
    videos = context.user_data.get("videos", [])

    if idx < 0 or idx >= len(videos):
      await query_cb.message.reply_text(
          "⚠️ هذه النتيجة لم تعد متاحة، أعد البحث."
      )
      return

    selected = videos[idx]
    progress_msg = await query_cb.message.reply_text(
        f"⏳ جاري تحميل الفيديو:\n*{selected['full_title']}*",
        parse_mode="Markdown",
    )

    try:
      with tempfile.TemporaryDirectory() as temp_dir:
        loop = asyncio.get_running_loop()
        video_path = await loop.run_in_executor(
            None, partial(download_video_to_temp, selected["url"], temp_dir)
        )

        size_mb = os.path.getsize(video_path) / (1024 * 1024)
        if size_mb > MAX_FILE_MB:
          await progress_msg.edit_text(
              f"⚠️ حجم الفيديو ({size_mb:.1f} MB) يتجاوز الحد المسموح"
              f" ({MAX_FILE_MB:.0f} MB)."
          )
          return

        await progress_msg.edit_text("📤 جاري إرسال الفيديو...")
        chat_id = query_cb.message.chat_id
        caption = selected["full_title"][:1000]

        sent = False
        if tg_client:
          try:
            await send_video_fast(chat_id, video_path, caption, progress_msg)
            sent = True
          except Exception:
            logger.exception("فشل الرفع عبر Telethon، تجربة الطريقة العادية")

        if not sent:
          with open(video_path, "rb") as f:
            await query_cb.message.reply_video(
                video=f,
                caption=caption,
                supports_streaming=True,
                read_timeout=600,
                write_timeout=600,
            )

        await progress_msg.delete()

    except Exception as e:
      logger.exception("خطأ أثناء تحميل أو إرسال الفيديو")
      await progress_msg.edit_text(
          f"❌ تعذر إرسال الفيديو:\n`{e}`",
          parse_mode="Markdown",
      )


async def post_init(app):
  global tg_client
  if TelegramClient and API_ID and API_HASH:
    try:
      client = TelegramClient("fast_upload", API_ID, API_HASH)
      await client.start(bot_token=BOT_TOKEN)
      tg_client = client
      logger.info("Telethon جاهز للرفع السريع")
    except Exception:
      logger.exception("تعذر تشغيل Telethon، سيتم استخدام الرفع العادي")
  else:
    logger.warning("API_ID/API_HASH أو telethon غير متوفرين، الرفع عادي وبطيء")


async def post_shutdown(app):
  if tg_client:
    await tg_client.disconnect()


def main():
  if not BOT_TOKEN:
    raise ValueError("يرجى ضبط متغير البيئة BOT_TOKEN في Railway.")

  builder = (
      ApplicationBuilder()
      .token(BOT_TOKEN)
      .concurrent_updates(True)
      .post_init(post_init)
      .post_shutdown(post_shutdown)
  )
  if LOCAL_API_URL:
    builder = builder.base_url(f"{LOCAL_API_URL}/bot").base_file_url(
        f"{LOCAL_API_URL}/file/bot"
    )

  app = builder.build()
  app.add_handler(CommandHandler("start", start_cmd))
  app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, search_message))
  app.add_handler(CallbackQueryHandler(callback_handler))

  logger.info("البوت قيد التشغيل على Railway...")
  app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
  main()
