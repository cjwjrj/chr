import os
import logging
import tempfile
from urllib.parse import quote_plus, urlparse
import requests
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    ContextTypes, filters
)

TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not TOKEN:
    raise RuntimeError("Missing BOT_TOKEN environment variable")

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO
)
log = logging.getLogger(__name__)

SITES = {
    "pornhub": ("Pornhub", "pornhub.com"),
    "xhamster": ("xHamster", "xhamster.com"),
    "xvideos": ("XVideos", "xvideos.com"),
    "onlyfans": ("OnlyFans", "onlyfans.com"),
    "chaturbate": ("Chaturbate", "chaturbate.com"),
    "general": ("بحث عام", ""),
}

def home_keyboard():
    rows = [
        [InlineKeyboardButton("Pornhub", callback_data="site:pornhub"),
         InlineKeyboardButton("xHamster", callback_data="site:xhamster")],
        [InlineKeyboardButton("XVideos", callback_data="site:xvideos"),
         InlineKeyboardButton("OnlyFans", callback_data="site:onlyfans")],
        [InlineKeyboardButton("Chaturbate", callback_data="site:chaturbate"),
         InlineKeyboardButton("بحث عام", callback_data="site:general")],
        [InlineKeyboardButton("إرسال رابط فيديو مباشر", callback_data="direct")]
    ]
    return InlineKeyboardMarkup(rows)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text(
        "هلا بيك. اختار الموقع حتى تبحث عن صفحات عامة، أو اختار إرسال رابط فيديو مباشر تملك حق تنزيله ومشاركته.",
        reply_markup=home_keyboard()
    )

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "1) اختار الموقع من الأزرار.\\n"
        "2) اكتب كلمات البحث.\\n"
        "3) البوت يعرض روابط صفحات عامة من نتائج البحث.\\n"
        "زر الرابط المباشر يقبل رابط ملف فيديو مباشر مصرح لك بمشاركته.\\n\\n"
        "ملاحظة: البوت لا يستخرج الفيديو من صفحات المشاهدة ولا يتجاوز تسجيل الدخول أو الاشتراكات أو DRM."
    )

async def choose(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    data = q.data or ""
    if data.startswith("site:"):
        key = data.split(":", 1)[1]
        context.user_data["site"] = key
        context.user_data["mode"] = "search"
        await q.message.reply_text(f"اكتب كلمات البحث في {SITES[key][0]}.")
    elif data == "direct":
        context.user_data["mode"] = "direct"
        await q.message.reply_text("أرسل رابط ملف فيديو مباشر بصيغة MP4 أو WEBM تملك حق تنزيله ومشاركته.")

def search_links(term, site_key):
    """Parse Google's RSS response tolerantly; malformed XML won't crash the bot."""
    from html.parser import HTMLParser
    from html import unescape

    domain = SITES.get(site_key, ("", ""))[1]
    query = term if not domain else f"site:{domain} {term}"
    url = "https://www.google.com/search?output=rss&q=" + quote_plus(query)
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 Chrome/120.0 Safari/537.36",
        "Accept": "application/rss+xml, application/xml, text/xml, text/html;q=0.9, */*;q=0.8",
    }
    resp = requests.get(url, headers=headers, timeout=20)
    resp.raise_for_status()

    class RSSParser(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.items = []
            self.current = None
            self.field = None
            self.parts = []

        def handle_starttag(self, tag, attrs):
            tag = tag.lower()
            if tag == "item":
                self.current = {"title": "", "link": ""}
            elif self.current is not None and tag in ("title", "link"):
                self.field = tag
                self.parts = []

        def handle_data(self, data):
            if self.current is not None and self.field:
                self.parts.append(data)

        def handle_endtag(self, tag):
            tag = tag.lower()
            if self.current is not None and self.field == tag:
                self.current[self.field] = "".join(self.parts).strip()
                self.field = None
                self.parts = []
            elif tag == "item" and self.current is not None:
                title = unescape(self.current.get("title", "")).strip() or "نتيجة"
                link = unescape(self.current.get("link", "")).strip()
                if link.startswith(("http://", "https://")):
                    self.items.append((title[:180], link))
                self.current = None
                self.field = None
                self.parts = []

    parser = RSSParser()
    parser.feed(resp.text)
    parser.close()

    found, seen = [], set()
    for title, link in parser.items:
        if link not in seen:
            seen.add(link)
            found.append((title, link))
        if len(found) >= 8:
            break
    return found

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    mode = context.user_data.get("mode")
    value = (update.message.text or "").strip()
    if not mode:
        await update.message.reply_text("اختار موقع أولاً:", reply_markup=home_keyboard())
        return
    if mode == "search":
        key = context.user_data.get("site", "general")
        await update.message.reply_text("جاري البحث...")
        try:
            results = search_links(value, key)
        except Exception as e:
            log.exception("Search failed")
            await update.message.reply_text("تعذر إكمال البحث حالياً. جرّب مرة ثانية.")
            return
        if not results:
            await update.message.reply_text("ما حصلت نتائج. جرّب كلمات ثانية أو البحث العام.")
            return
        for title, link in results:
            keyboard = InlineKeyboardMarkup([[InlineKeyboardButton("فتح الصفحة", url=link)]])
            await update.message.reply_text(title, reply_markup=keyboard, disable_web_page_preview=True)
    elif mode == "direct":
        await send_direct_video(update, value, context)

async def send_direct_video(update, url, context):
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        await update.message.reply_text("الرابط غير صحيح. أرسل رابط يبدأ بـ http أو https.")
        return
    await update.message.reply_text("أفحص الرابط...")
    tmp_path = None
    try:
        with requests.get(url, stream=True, timeout=30, headers={"User-Agent": "Mozilla/5.0"}) as r:
            r.raise_for_status()
            content_type = r.headers.get("Content-Type", "").lower()
            length = int(r.headers.get("Content-Length", "0") or 0)
            if length and length > 49 * 1024 * 1024:
                await update.message.reply_text("حجم الملف أكبر من الحد المسموح (حوالي 49MB).")
                return
            if not (content_type.startswith("video/") or url.lower().split("?")[0].endswith((".mp4", ".webm", ".mov", ".m4v"))):
                await update.message.reply_text("هذا لا يبدو رابط ملف فيديو مباشر. أرسل رابط MP4 أو WEBM مباشر.")
                return
            fd, tmp_path = tempfile.mkstemp(suffix=".mp4")
            os.close(fd)
            total = 0
            with open(tmp_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=1024 * 256):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > 49 * 1024 * 1024:
                        raise ValueError("الملف أكبر من 49MB")
                    f.write(chunk)
        with open(tmp_path, "rb") as f:
            await update.message.reply_video(video=f, supports_streaming=True, read_timeout=120, write_timeout=120)
        await update.message.reply_text("تم الإرسال.")
    except Exception as e:
        log.exception("Direct video send failed")
        await update.message.reply_text(f"ما كدرت أرسل الفيديو: {str(e)[:180]}")
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)

def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CallbackQueryHandler(choose))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    log.info("Bot started")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
