"""Voice replies: Grok text-to-speech -> m4a file -> public URL for LINE.

Flow: grok_tts() gets MP3 bytes from xAI, to_m4a() converts them with ffmpeg
(LINE's documented audio format) and measures the length, save_audio() stores
the file where the Flask /audio/<name> route can serve it.
"""
import os
import re
import time
import uuid
import shutil
import logging
import tempfile
import subprocess

import requests

log = logging.getLogger("linebot.voice")

TTS_URL = os.environ.get("XAI_TTS_URL", "https://api.grok.com/v1/tts")
TTS_VOICES_URL = TTS_URL + "/voices"
DEFAULT_VOICE = os.environ.get("TTS_VOICE", "eve")
TTS_LANGUAGE = os.environ.get("TTS_LANGUAGE", "auto")  # BCP-47 code, or "auto"
TTS_SPEED = float(os.environ.get("TTS_SPEED", "1.0"))  # 0.7 - 1.5
MAX_VOICE_CHARS = int(os.environ.get("MAX_VOICE_CHARS", "1500"))  # longer replies stay text-only
AUDIO_DIR = os.environ.get("AUDIO_DIR") or os.path.join(tempfile.gettempdir(), "linemei_audio")
AUDIO_TTL = 60 * 60  # delete generated clips after an hour

os.makedirs(AUDIO_DIR, exist_ok=True)

_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\U0000FE0F\U0000200D]+"
)
_SPEECH_TAG = re.compile(r"\[[A-Za-z][A-Za-z \-]{1,20}\]|</?[A-Za-z]{3,12}>")
AUDIO_NAME = re.compile(r"^[0-9a-f]{32}\.m4a$")

VOICE_HINT = (
    "\n\nVOICE MODE: your reply will also be spoken aloud as a voice message. "
    "Write it the way you would say it: no lists, no markdown, no URLs. "
    "You may sprinkle in a few speech tags, sparingly: [pause], [laugh], or wrap a "
    "line in <whisper>...</whisper> for a teasing aside."
)


def strip_tags(text: str) -> str:
    """Remove speech tags so they don't show up in the written message."""
    return re.sub(r"[ \t]{2,}", " ", _SPEECH_TAG.sub("", text)).strip()


def speakable(text: str) -> str:
    """Text for the TTS call: keep speech tags, drop emojis."""
    return _EMOJI.sub("", text).strip()


def _ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if path:
        return path
    try:  # optional pip fallback: pip install static-ffmpeg
        import static_ffmpeg

        static_ffmpeg.add_paths()
        path = shutil.which("ffmpeg")
        if path:
            return path
    except Exception:
        pass
    raise RuntimeError("ffmpeg not found (install ffmpeg or `pip install static-ffmpeg`)")


def grok_tts(text: str, voice_id: str | None = None) -> bytes:
    resp = requests.post(
        TTS_URL,
        headers={"Authorization": f"Bearer {os.environ['XAI_API_KEY']}"},
        json={
            "text": text,
            "language": TTS_LANGUAGE,
            "voice_id": voice_id or DEFAULT_VOICE,
            "speed": TTS_SPEED,
            "output_format": {"codec": "mp3", "sample_rate": 24000, "bit_rate": 128000},
        },
        timeout=60,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"TTS failed: {resp.status_code} {resp.text[:200]}")
    if not resp.content:
        raise RuntimeError("TTS returned no audio")
    return resp.content


def list_voices() -> list[str]:
    """Best-effort list of voice ids from GET /v1/tts/voices."""
    resp = requests.get(
        TTS_VOICES_URL,
        headers={"Authorization": f"Bearer {os.environ['XAI_API_KEY']}"},
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, dict):
        data = data.get("voices") or data.get("data") or []
    ids = []
    for item in data:
        if isinstance(item, str):
            ids.append(item)
        elif isinstance(item, dict):
            vid = item.get("voice_id") or item.get("id") or item.get("name")
            if vid:
                ids.append(str(vid))
    return ids


def to_m4a(audio: bytes, out_path: str) -> int:
    """Convert audio bytes to m4a at out_path. Returns the duration in milliseconds."""
    ffmpeg = _ffmpeg()
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
        tmp.write(audio)
        src = tmp.name
    try:
        proc = subprocess.run(
            [ffmpeg, "-y", "-i", src, "-vn", "-c:a", "aac", "-b:a", "64k", out_path],
            capture_output=True, text=True, timeout=60,
        )
        if proc.returncode != 0:
            raise RuntimeError("ffmpeg failed: " + proc.stderr[-300:])
        probe = subprocess.run([ffmpeg, "-i", out_path], capture_output=True, text=True, timeout=30)
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", probe.stderr)
        if not m:
            raise RuntimeError("could not read audio duration")
        h, mi, s = int(m.group(1)), int(m.group(2)), float(m.group(3))
        return max(1000, int((h * 3600 + mi * 60 + s) * 1000))
    finally:
        os.unlink(src)


def cleanup_old() -> None:
    cutoff = time.time() - AUDIO_TTL
    for name in os.listdir(AUDIO_DIR):
        path = os.path.join(AUDIO_DIR, name)
        try:
            if os.path.getmtime(path) < cutoff:
                os.unlink(path)
        except OSError:
            pass


def make_voice(text: str, voice_id: str | None = None) -> tuple[str, int] | None:
    """Return (file name, duration_ms) for a spoken version of text, or None if not possible."""
    spoken = speakable(text)
    if not spoken or len(spoken) > MAX_VOICE_CHARS:
        return None
    cleanup_old()
    name = uuid.uuid4().hex + ".m4a"
    duration = to_m4a(grok_tts(spoken, voice_id), os.path.join(AUDIO_DIR, name))
    return name, duration