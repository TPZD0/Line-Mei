# Line-Mei

A LINE chatbot powered by xAI's Grok. Send a message to the bot on LINE and it replies with a Grok-generated answer, remembering the recent conversation.

## Features

- Replies to LINE text messages using the xAI chat completions API (default model `grok-4.20-0309-non-reasoning`)
- Persistent memory that survives restarts: chat history plus short long-term notes about each user, stored in Postgres (Supabase) or local SQLite
- Works in 1:1 chats, groups and rooms
- Verifies the `X-Line-Signature` header so only genuine LINE requests are processed
- Handles Grok calls in a background thread so LINE gets a fast `200 OK`
- Friendly error message if Grok is unavailable
- `test_send.py` to check your LINE connection without involving Grok

## Project structure

| File | Purpose |
|---|---|
| `persona.txt` | The bot's personality (system prompt), edit freely |
| `seed_notes.py` | Loads starter notes (from `taro_notes.txt`) into the bot's memory for one chat |
| `memory.py` | Database layer for history and notes (Postgres or SQLite) |
| `app.py` | Flask app: `/callback` webhook for LINE and `/` health check |
| `test_send.py` | Sends a test message via LINE (broadcast or push to one user) |
| `requirements.txt` | Python dependencies (`flask`, `requests`, `python-dotenv`, `gunicorn`) |
| `next.md` | Planned features |
| `.env` | Your secrets (git-ignored, never commit) |

## Setup

### 1. Prerequisites

- Python 3.9+
- A LINE Official Account with the Messaging API enabled ([LINE Developers Console](https://developers.line.biz/console/))
- An xAI API key ([console.x.ai](https://console.x.ai))
- A public HTTPS URL for the webhook (a hosting service, or a tunnel such as ngrok while developing)

### 2. Install

```bash
git clone https://github.com/TPZD0/Line-Mei.git
cd Line-Mei
pip install -r requirements.txt
```

### 3. Configure

Create a `.env` file in the project folder:

```env
LINE_CHANNEL_SECRET=your_line_channel_secret
LINE_CHANNEL_ACCESS_TOKEN=your_line_channel_access_token
XAI_API_KEY=your_xai_api_key

# Optional
# XAI_MODEL=grok-4.20-0309-non-reasoning
# SYSTEM_PROMPT=You are a friendly, helpful assistant chatting with someone on LINE. Keep replies concise.
# PORT=8000
# DATABASE_URL=postgresql://...   # Supabase connection string; without it a local memory.db SQLite file is used
```

| Variable | Required | Description |
|---|---|---|
| `LINE_CHANNEL_SECRET` | Yes | Channel secret, used to verify webhook signatures |
| `LINE_CHANNEL_ACCESS_TOKEN` | Yes | Long-lived channel access token, used to send replies |
| `XAI_API_KEY` | Yes | xAI API key |
| `XAI_MODEL` | No | Grok model name (default `grok-4.20-0309-non-reasoning`; see [docs.x.ai](https://docs.x.ai)) |
| `SYSTEM_PROMPT` | No | Bot personality. Overrides `persona.txt` if set |
| `DATABASE_URL` | Recommended in production | Postgres connection string. Use Supabase's **Session pooler** string (Render can't use the IPv6-only direct one). Without it, a local `memory.db` is used and is wiped on Render redeploys |
| `PORT` | No | Port for local runs (default `8000`) |
| `PUBLIC_BASE_URL` | For voice | Public https URL of your app, e.g. `https://mei.onrender.com`. If unset it is learned from the first webhook request |
| `TTS_VOICE` | No | Default Grok voice (default `eve`) |
| `TTS_LANGUAGE` | No | BCP-47 code such as `en`, or `auto` (default) |
| `TTS_SPEED` | No | 0.7 to 1.5 (default `1.0`) |
| `MAX_VOICE_CHARS` | No | Replies longer than this stay text-only (default `1500`) |

### 4. Run

Locally:

```bash
python app.py
```

In production:

```bash
gunicorn app:app
```

Memory lives in the database, so multiple workers are fine.

### 5. Connect LINE

1. In the LINE Developers Console, open your channel's **Messaging API** tab.
2. Set the **Webhook URL** to `https://<your-domain>/callback` and click **Verify**.
3. Turn on **Use webhook**.
4. In the LINE Official Account settings, turn off auto-reply messages so they don't clash with the bot.
5. Add the bot as a friend and send a message.

## Testing the LINE connection

```bash
python test_send.py              # broadcast to all friends of the bot
python test_send.py U1234abcd... # push to a single user ID
```

If it prints `Success!`, your channel access token works. A `401` means the token is wrong or expired.

## Usage

Just chat with the bot. Commands:

| Command | Effect |
|---|---|
| `/reset` or `/clear` | Clears recent conversation history (keeps long-term notes) |
| `/memory` | Shows what the bot remembers about you |
| `/forget` | Deletes history and notes for that chat |
| `/myid` | Shows your LINE chat ID (used by `seed_notes.py`) |
| `/voice on` / `/voice off` | Turn voice-message replies on or off for that chat |
| `/voice list` / `/voice <name>` | List Grok voices / pick one (default `eve`) |

### How memory works

Each reply sends the persona, the saved notes about the user, and the last 20 messages to Grok. Every 6 new messages the bot makes an extra Grok call to update the notes (max about 150 words). Up to 200 messages per chat are stored.

### Voice replies

With `/voice on`, each reply is sent as text plus a LINE voice message. Grok's reply is converted to speech with the xAI TTS API (`voice.py`), converted to m4a with ffmpeg (installed system-wide, or via the `static-ffmpeg` pip package), and served from the app's own `/audio/<id>.m4a` route, which LINE fetches over https. Clips are deleted after an hour. If speech generation fails, the bot sends text only. Thai is not on xAI's official language list, so test its quality.

## Limitations (current version)

- Text messages only; stickers, images and incoming voice messages are ignored
- Notes are written by the AI and may occasionally be wrong; users can check them with `/memory`
- Replies are truncated at LINE's 5000-character limit

## Roadmap

See `next.md`: choosing the xAI model, personalizing the bot, and changing the LINE profile.