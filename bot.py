"""
Telegram bot for Python 3 on Android (e.g. Pydroid 3).

1) Install requirements.txt packages.
2) Paste your BotFather token into BOT_TOKEN.
3) Run: python bot.py

Note:
- A normal Telegram bot does NOT need API_ID or API_HASH.
- This uses Telegram's official cloud Bot API, not your private Railway
  Local Bot API server.
- Telegram cloud Bot API has a 50 MB bot upload limit.
"""

import logging
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

# Paste your BotFather token between the quotes:
BOT_TOKEN = "PASTE_YOUR_BOT_TOKEN_HERE"

# API_ID and API_HASH are for Telegram client apps / Local Bot API server.
# They are not needed for this simple Telegram bot:
API_ID = "34582806"
API_HASH = "77006c731ca804e9dbf02af4c972db45"


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "هلا بيك! البوت اشتغل على أندرويد.\nاكتب /help للمساعدة."
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "الأوامر المتاحة:\n/start - تشغيل البوت\n/help - المساعدة"
    )


def main() -> None:
    if BOT_TOKEN == "9140564206:AAFmuqhxgGFpTZEcbWaDg5qyfZ9BN7rHbC0" or not BOT_TOKEN.strip():
        raise RuntimeError("حط توكن البوت داخل BOT_TOKEN أولاً.")

    logging.basicConfig(level=logging.INFO)
    app = Application.builder().token(BOT_TOKEN.strip()).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    print("Bot is running. Stop with Ctrl+C.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
