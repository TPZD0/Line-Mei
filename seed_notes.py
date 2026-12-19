"""Load starter notes into the bot's memory for one chat.

Usage:
  python seed_notes.py <chat_id> [notes_file]

chat_id is your LINE user ID: send /myid to the bot to get it.
Uses DATABASE_URL from .env (Supabase) or the local memory.db if not set.
Run it with the same DATABASE_URL the deployed bot uses.
Existing notes for that chat are replaced.
"""
import sys

from dotenv import load_dotenv

load_dotenv()

import memory  # noqa: E402

if len(sys.argv) < 2:
    sys.exit(__doc__)

chat_id = sys.argv[1]
path = sys.argv[2] if len(sys.argv) > 2 else "taro_notes.txt"
with open(path, encoding="utf-8") as f:
    notes = f.read().strip()

memory.init_db()
old = memory.get_notes(chat_id)
if old:
    print("Replacing existing notes:\n" + old + "\n")
memory.set_notes(chat_id, notes)
print(f"Saved {len(notes.split())} words of notes for {chat_id} ({'postgres' if memory.USE_PG else 'sqlite'}).")