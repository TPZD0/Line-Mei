import os
import hmac
import hashlib
import base64
import re
import threading
import logging

import requests
from flask import Flask, request, abort, send_from_directory
from dotenv import load_dotenv

load_dotenv()  # reads variables from the .env file in this folder

import memory  # noqa: E402  (must come after load_dotenv so DATABASE_URL is read)
import voice  # noqa: E402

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

# Public https base URL of this app, used to build links to the audio files.
# Set PUBLIC_BASE_URL in .env; otherwise it is learned from the first webhook request.
BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").strip().rstrip("/")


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


def ask_grok(chat_id: str, text: str, voice_mode: bool = False) -> str:
    """Returns Grok's raw answer (may contain speech tags when voice_mode is on)."""
    system = SYSTEM_PROMPT
    if voice_mode:
        system += voice.VOICE_HINT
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
        since = memory.add_exchange(chat_id, text, voice.strip_tags(answer))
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


def reply_line(reply_token: str, text: str, audio: tuple[str, int] | None = None) -> None:
    messages = [{"type": "text", "text": text[:5000]}]  # LINE limits a text message to 5000 chars
    if audio and BASE_URL:
        name, duration_ms = audio
        messages.append({
            "type": "audio",
            "originalContentUrl": f"{BASE_URL}/audio/{name}",
            "duration": duration_ms,
        })
    resp = requests.post(
        "https://api.line.me/v2/bot/message/reply",
        headers={
            "Authorization": f"Bearer {LINE_TOKEN}",
            "Content-Type": "application/json",
        },
        json={"replyToken": reply_token, "messages": messages},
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
    if cmd == "/myid":
        reply_line(token, f"Your chat ID:\n{chat_id}")
        return
    if cmd == "/memory":
        try:
            notes = memory.get_notes(chat_id)
        except Exception:
            log.exception("Memory read failed")
            notes = ""
        reply_line(token, notes or "I don't have any notes about you yet.")
        return

    if cmd.startswith("/voice"):
        handle_voice_command(chat_id, token, cmd)
        return

    try:
        voice_on, voice_id = memory.get_voice_settings(chat_id)
    except Exception:
        log.exception("Settings read failed")
        voice_on, voice_id = False, ""
    voice_on = voice_on and bool(BASE_URL)

    try:
        answer = ask_grok(chat_id, text, voice_mode=voice_on)
    except Exception:
        log.exception("Grok request failed")
        reply_line(token, "Sorry, I couldn't get a response from the AI right now. Please try again.")
        return

    clip = None
    if voice_on:
        try:
            clip = voice.make_voice(answer, voice_id or None)
        except Exception:
            log.exception("Voice generation failed; sending text only")
    reply_line(token, voice.strip_tags(answer), clip)


def handle_voice_command(chat_id: str, token: str, cmd: str) -> None:
    arg = cmd[len("/voice"):].strip()
    try:
        if arg == "on":
            if not BASE_URL:
                reply_line(token, "Voice isn't set up yet (the server has no public URL). Set PUBLIC_BASE_URL.")
                return
            memory.set_voice_on(chat_id, True)
            reply_line(token, "Voice replies are on. I'll send you a voice message with each reply. /voice off to stop.")
        elif arg == "off":
            memory.set_voice_on(chat_id, False)
            reply_line(token, "Voice replies are off.")
        elif arg == "list":
            ids = voice.list_voices()
            reply_line(token, "Voices: " + ", ".join(ids) if ids else "Couldn't get the voice list.")
        elif arg and re.fullmatch(r"[a-z0-9_\-]{1,40}", arg):
            memory.set_voice_id(chat_id, arg)
            reply_line(token, f"Voice set to '{arg}' and voice replies are on. If you hear nothing, check /voice list.")
        else:
            on, vid = memory.get_voice_settings(chat_id)
            reply_line(
                token,
                f"Voice replies: {'on' if on else 'off'} (voice: {vid or voice.DEFAULT_VOICE}).\n"
                "/voice on, /voice off, /voice list, or /voice <name> to pick a voice.",
            )
    except Exception:
        log.exception("Voice command failed")
        reply_line(token, "Sorry, something went wrong with the voice settings.")


@app.post("/callback")
def callback():
    body = request.get_data()
    if not verify_signature(body, request.headers.get("X-Line-Signature")):
        abort(400)

    global BASE_URL
    if not BASE_URL:
        # Behind a proxy (Render etc.) the app sees http, but LINE needs https.
        BASE_URL = request.url_root.rstrip("/").replace("http://", "https://", 1)

    payload = request.get_json(silent=True) or {}
    for event in payload.get("events", []):
        if event.get("type") == "message" and event["message"].get("type") == "text":
            # Process in the background so LINE gets a fast 200 response
            # (Grok can take several seconds; reply tokens last about a minute).
            threading.Thread(target=handle_event, args=(event,), daemon=True).start()

    return "OK", 200


@app.get("/audio/<name>")
def audio(name):
    if not voice.AUDIO_NAME.match(name):
        abort(404)
    return send_from_directory(voice.AUDIO_DIR, name, mimetype="audio/mp4")


@app.get("/")
def health():
    return "LINE + Grok bot is running."


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))