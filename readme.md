# Line-Mei

A LINE chatbot powered by xAI's Grok. Send a message to the bot on LINE and it replies with a Grok-generated answer, remembering the recent conversation.

## Features

- Replies to LINE text messages using the xAI chat completions API (default model `grok-3-mini`)
- Per-chat memory of the last 20 messages (works in 1:1 chats, groups and rooms)
- `/reset` or `/clear` wipes the current chat's history
- Verifies the `X-Line-Signature` header so only genuine LINE requests are processed
- Handles Grok calls in a background thread so LINE gets a fast `200 OK`
- Friendly error message if Grok is unavailable
- `test_send.py` to check your LINE connection without involving Grok

## Project structure

| File | Purpose |
|---|---|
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
# XAI_MODEL=grok-3-mini
# SYSTEM_PROMPT=You are a friendly, helpful assistant chatting with someone on LINE. Keep replies concise.
# PORT=8000
```

| Variable | Required | Description |
|---|---|---|
| `LINE_CHANNEL_SECRET` | Yes | Channel secret, used to verify webhook signatures |
| `LINE_CHANNEL_ACCESS_TOKEN` | Yes | Long-lived channel access token, used to send replies |
| `XAI_API_KEY` | Yes | xAI API key |
| `XAI_MODEL` | No | Grok model name (default `grok-3-mini`; see [docs.x.ai](https://docs.x.ai)) |
| `SYSTEM_PROMPT` | No | The bot's personality and instructions |
| `PORT` | No | Port for local runs (default `8000`) |

### 4. Run

Locally:

```bash
python app.py
```

In production:

```bash
gunicorn app:app
```

Note that chat history is stored in memory. If you run several gunicorn workers, each has its own history, so use a single worker (`gunicorn -w 1 --threads 4 app:app`) for consistent memory.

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
| `/reset` or `/clear` | Clears the conversation memory for that chat |

## Limitations (current version)

- Text messages only; stickers, images and other message types are ignored
- History is in memory only and is lost on restart
- Replies are truncated at LINE's 5000-character limit

## Roadmap

See `next.md`: choosing the xAI model, personalizing the bot, and changing the LINE profile.