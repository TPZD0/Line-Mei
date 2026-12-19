"""Load starter notes from taro_notes.txt into the bot's memory for one chat.

Usage:
    python seed_notes.py <chat_id>

Get your chat ID by sending /myid to the bot on LINE. Uses DATABASE_URL from .env
(Supabase), so run it with the same .env the deployed bot uses.
Running it again replaces the notes for that chat.
"""
import os
import sys

from dotenv import load_dotenv

load_dotenv()

import memory  # noqa: E402

NOTES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "taro_notes.txt")


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("Usage: python seed_notes.py <chat_id>   (send /myid to the bot to get it)")
    chat_id = sys.argv[1].strip()

    try:
        with open(NOTES_FILE, encoding="utf-8") as f:
            notes = f.read().strip()
    except FileNotFoundError:
        sys.exit("taro_notes.txt not found")
    if not notes:
        sys.exit("taro_notes.txt is empty. Write the facts you want Mei to know, one per line.")

    memory.init_db()
    memory.set_notes(chat_id, notes)
    print(f"Saved {len(notes.split())} words of notes for {chat_id} "
          f"({'postgres' if memory.USE_PG else 'sqlite'}).")


if __name__ == "__main__":
    main()