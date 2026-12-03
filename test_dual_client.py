import asyncio
import os
import sys

sys.stdout.reconfigure(encoding='utf-8')
from telethon import TelegramClient

API_ID = int(os.environ.get("TELEGRAM_API_ID", "0") or 0)
API_HASH = os.environ.get("TELEGRAM_API_HASH", "").strip()
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()

if not BOT_TOKEN:
    tok_path = os.path.join(os.path.dirname(__file__), "token.txt")
    if os.path.exists(tok_path):
        with open(tok_path, "r", encoding="utf-8") as f:
            BOT_TOKEN = f.read().strip()

USER_SESSION = os.path.join(os.path.dirname(__file__), "user_session")
BOT_SESSION = os.path.join(os.path.dirname(__file__), "bot_session")

async def main():
    if not API_ID or not API_HASH or not BOT_TOKEN:
        raise SystemExit("Missing TELEGRAM_API_ID, TELEGRAM_API_HASH, or BOT_TOKEN environment variables.")
    user = TelegramClient(USER_SESSION, API_ID, API_HASH)
    bot = TelegramClient(BOT_SESSION, API_ID, API_HASH)

    await user.connect()
    await bot.start(bot_token=BOT_TOKEN)

    u_me = await user.get_me()
    b_me = await bot.get_me()

    print(f"User Connected: {u_me.first_name} (@{u_me.username})")
    print(f"Bot Connected: {b_me.first_name} (@{b_me.username})")

    await user.disconnect()
    await bot.disconnect()

if __name__ == "__main__":
    asyncio.run(main())
