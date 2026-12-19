import os
import hmac
import hashlib
import base64
import threading
import logging
from collections import defaultdict, deque

import requests
from flask import Flask, request, abort
from dotenv import load_dotenv

load_dotenv()  # reads variables from the .env file in this folder

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("linebot")

LINE_SECRET = os.environ["LINE_CHANNEL_SECRET"]
LINE_TOKEN = os.environ["LINE_CHANNEL_ACCESS_TOKEN"]
XAI_KEY = os.environ["XAI_API_KEY"]
XAI_MODEL = os.environ.get("XAI_MODEL", "grok-4.20-0309-non-reasoning")  # check docs.x.ai for current model names
DEFAULT_PROMPT = "You are a friendly, helpful assistant chatting with someone on LINE. Keep replies concise."


def load_system_prompt() -> str:
    """Persona priority: SYSTEM_PROMPT env var > persona.txt file > default."""
    env_prompt = os.environ.get("SYSTEM_PROMPT")
    if env_prompt:
        return env_prompt
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "persona.txt")
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read().strip()
            if text:
                return text
    except FileNotFoundError:
        pass
    return DEFAULT_PROMPT


SYSTEM_PROMPT = load_system_prompt()
MAX_HISTORY = 20  # messages (user + assistant) remembered per chat

app = Flask(__name__)
history = defaultdict(lambda: deque(maxlen=MAX_HISTORY))


def verify_signature(body: bytes, signature: str) -> bool:
    """Check that the request really came from LINE."""
    digest = hmac.new(LINE_SECRET.encode(), body, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode()
    return hmac.compare_digest(expected, signature or "")


def ask_grok(chat_id: str, text: str) -> str:
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages += list(history[chat_id])
    messages.append({"role": "user", "content": text})

    resp = requests.post(
        "https://api.x.ai/v1/chat/completions",
        headers={"Authorization": f"Bearer {XAI_KEY}"},
        json={"model": XAI_MODEL, "messages": messages},
        timeout=90,
    )
    resp.raise_for_status()
    answer = resp.json()["choices"][0]["message"]["content"].strip()

    history[chat_id].append({"role": "user", "content": text})
    history[chat_id].append({"role": "assistant", "content": answer})
    return answer


def reply_line(reply_token: str, text: str) -> None:
    resp = requests.post(
        "https://api.line.me/v2/bot/message/reply",
        headers={
            "Authorization": f"Bearer {LINE_TOKEN}",
            "Content-Type": "application/json",
        },
        json={
            "replyToken": reply_token,
            # LINE limits a text message to 5000 characters
            "messages": [{"type": "text", "text": text[:5000]}],
        },
        timeout=15,
    )
    if resp.status_code != 200:
        log.error("LINE reply failed: %s %s", resp.status_code, resp.text)


def handle_event(event: dict) -> None:
    source = event["source"]
    chat_id = source.get("userId") or source.get("groupId") or source.get("roomId")
    text = event["message"]["text"].strip()
    token = event["replyToken"]

    if text.lower() in ("/reset", "/clear"):
        history.pop(chat_id, None)
        reply_line(token, "Conversation cleared.")
        return

    try:
        answer = ask_grok(chat_id, text)
    except Exception:
        log.exception("Grok request failed")
        answer = "Sorry, I couldn't get a response from the AI right now. Please try again."

    reply_line(token, answer)


@app.post("/callback")
def callback():
    body = request.get_data()
    if not verify_signature(body, request.headers.get("X-Line-Signature")):
        abort(400)

    payload = request.get_json(silent=True) or {}
    for event in payload.get("events", []):
        if event.get("type") == "message" and event["message"].get("type") == "text":
            # Process in the background so LINE gets a fast 200 response
            # (Grok can take several seconds; reply tokens last about a minute).
            threading.Thread(target=handle_event, args=(event,), daemon=True).start()

    return "OK", 200


@app.get("/")
def health():
    return "LINE + Grok bot is running."


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))