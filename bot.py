import os
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.ext import Application, CommandHandler, ContextTypes

BOT_TOKEN = os.getenv("BOT_TOKEN")
APP_URL = os.getenv("APP_URL", "").rstrip("/")
BOT_USERNAME = os.getenv("BOT_USERNAME", "").lstrip("@")

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not APP_URL:
        await update.message.reply_text("آدرس نسخه آنلاین بازی هنوز تنظیم نشده است.")
        return
    room = None
    if context.args and context.args[0].startswith("join_"):
        room = context.args[0][5:]
    url = APP_URL + (f"/?room={room}" if room else "")
    keyboard = [[InlineKeyboardButton("🎮 ورود به بازی دوز", web_app=WebAppInfo(url=url))]]
    await update.message.reply_text(
        "به بازی دوز ۷×۷ خوش اومدی!\n\n"
        "دو نفره بازی کن؛ چهار مهره هم‌رنگ رو افقی، عمودی یا مورب ردیف کن و برنده شو.",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN تنظیم نشده است.")
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.run_polling()

if __name__ == "__main__":
    main()
