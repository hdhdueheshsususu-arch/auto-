# Versora Telegram Bot

Luxury movie management & group automation bot built with `aiogram 3` and `aiosqlite`.

## Quick Setup
1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and add your `BOT_TOKEN`, `BOT_USERNAME`, and `OWNER_ID`.
3. Drop your exported animated banner GIF at `assets/versora_banner.gif`.
4. Start the bot:
   ```bash
   python main.py
   ```

## Keyless IMDb & Optional OTT Keys
- Works immediately **even with `OMDB_API_KEY` and `WATCHMODE_API_KEY` blank** using IMDb's public suggestion JSON + Apple iTunes + JustWatch + verified RSS.
- Add a free `OMDB_API_KEY` later to unlock full IMDb ratings and runtime.
- Add `WATCHMODE_API_KEY` (from https://api.watchmode.com/) in your host's Environment Variables to include Watchmode OTT streaming releases (supports both paid `/v1/releases/` and free-tier `/v1/list-titles/` fallback automatically with hourly quota protection).

## MongoDB (Old Members for /stats & /broadcast)
Paste your MongoDB connection string in `.env` (or your host's Environment Variables):
```env
MONGO_URI=mongodb+srv://username:password@cluster.mongodb.net/?retryWrites=true&w=majority
MONGO_DB_NAME=
MONGO_USERS_COLLECTION=users
```
- Leave `MONGO_DB_NAME` blank to auto-detect your existing database.
- `/stats` shows the combined unique total (old MongoDB + new SQLite).
- `/broadcast` sends your promotion notice to **all** unique members and keeps DM broadcasts protected from deletion.

## Instant Banner Speed
Send your GIF to your bot in Telegram, reply with `/fileid`, and paste that string into `BANNER_FILE_ID` in `.env`.

## Auto Join Request + Mandatory DM
- Add the bot as **Admin** in your channel/group with **Invite Users via Link** permission ON.
- Turn on **Approve new members / Request to join** on your invite link.
- The bot automatically sends a DM via Telegram's temporary `user_chat_id` **before** approving the request so the bot chat appears in the member's Telegram list without needing `/start` first.
