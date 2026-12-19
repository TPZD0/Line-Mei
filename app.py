import os
import hmac
import hashlib
import base64
import threading
import logging

import requests
from flask import Flask, request, abort
from dotenv import load_dotenv

load_dotenv()  # reads variables from the .env file in this folder

import memory  # noqa: E402  (must come after load_dotenv so DATABASE_URL is read)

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
MAX_HISTORY = 20  # recent messages (user + assistant) sent to Grok each turn
NOTES_EVERY = 6  # refresh long-term notes after this many new messages
NOTES_MAX_WORDS = 150

app = Flask(__name__)
memory.init_db()


def verify_signature(body: bytes, signature: str) -> bool:
    """Check that the request really came from LINE."""
    digest = hmac.new(LINE_SECRET.encode(), body, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode()
    return hmac.compare_digest(expected, signature or "")


def grok_chat(messages: list) -> str:
    resp = requests.post(
        "https://api.x.ai/v1/chat/completions",
        headers={"Authorization": f"Bearer {XAI_KEY}"},
        json={"model": XAI_MODEL, "messages": messages},
        timeout=90,
    )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"].strip()


def ask_grok(chat_id: str, text: str) -> str:
    system = SYSTEM_PROMPT
    try:
        notes = memory.get_notes(chat_id)
        recent = memory.get_history(chat_id, MAX_HISTORY)
    except Exception:
        log.exception("Memory read failed; continuing without memory")
        notes, recent = "", []

    if notes:
        system += (
            "\n\nWhat you remember about this user from earlier chats "
            "(use naturally, don't recite it):\n" + notes
        )

    messages = [{"role": "system", "content": system}]
    messages += recent
    messages.append({"role": "user", "content": text})
    answer = grok_chat(messages)

    try:
        since = memory.add_exchange(chat_id, text, answer)
        if since >= NOTES_EVERY:
            threading.Thread(target=update_notes, args=(chat_id,), daemon=True).start()
    except Exception:
        log.exception("Memory write failed")
    return answer


def update_notes(chat_id: str) -> None:
    """Ask Grok to fold recent messages into a short list of lasting facts."""
    try:
        old = memory.get_notes(chat_id)
        recent = memory.get_history(chat_id, NOTES_EVERY + 4)
        transcript = "\n".join(f"{m['role']}: {m['content']}" for m in recent)
        prompt = (
            "You maintain short notes about a user for a chat companion.\n"
            f"Current notes:\n{old or '(none)'}\n\n"
            f"Latest messages:\n{transcript}\n\n"
            "Rewrite the notes, adding any new lasting facts (name, interests, goals, "
            "ongoing situations, preferences, important people). Remove outdated items. "
            f"Do not store sensitive data such as passwords, ID or card numbers. "
            f"Max {NOTES_MAX_WORDS} words. Use short bullet lines. Output only the notes."
        )
        notes = grok_chat([{"role": "user", "content": prompt}])
        memory.set_notes(chat_id, notes)
        log.info("Updated notes for a chat")
    except Exception:
        log.exception("Notes update failed")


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

    cmd = text.lower()
    if cmd in ("/reset", "/clear"):
        try:
            memory.clear_history(chat_id)
            reply_line(token, "Conversation cleared. I still remember the important stuff about you (use /forget to wipe that too).")
        except Exception:
            log.exception("Reset failed")
            reply_line(token, "Sorry, something went wrong clearing the chat.")
        return
    if cmd == "/forget":
        try:
            memory.forget_all(chat_id)
            reply_line(token, "Done, I've forgotten everything about you.")
        except Exception:
            log.exception("Forget failed")
            reply_line(token, "Sorry, something went wrong.")
        return
    if cmd == "/memory":
        try:
            notes = memory.get_notes(chat_id)
        except Exception:
            log.exception("Memory read failed")
            notes = ""
        reply_line(token, notes or "I don't have any notes about you yet.")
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