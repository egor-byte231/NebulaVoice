import json
import random
import sqlite3
from pathlib import Path

ENTRIES = json.loads(Path(__file__).with_name("whoami_characters.json").read_text(encoding="utf-8"))
CATEGORIES = tuple(dict.fromkeys(entry["category"] for entry in ENTRIES))

def _connect():
    conn = sqlite3.connect(Path(__file__).with_name("whoami_settings.sqlite3"), timeout=10)
    conn.execute("CREATE TABLE IF NOT EXISTS disabled_categories (chat INTEGER NOT NULL, category TEXT NOT NULL, PRIMARY KEY(chat, category))")
    return conn

def enabled_categories(chat):
    with _connect() as conn:
        disabled = {row[0] for row in conn.execute("SELECT category FROM disabled_categories WHERE chat=?", (chat,))}
    return tuple(category for category in CATEGORIES if category not in disabled)

def set_category(chat, category, enabled):
    if category not in CATEGORIES:
        raise ValueError("Unknown category")
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if enabled:
            conn.execute("DELETE FROM disabled_categories WHERE chat=? AND category=?", (chat, category))
        else:
            disabled = {row[0] for row in conn.execute("SELECT category FROM disabled_categories WHERE chat=?", (chat,))}
            if not (set(CATEGORIES) - disabled - {category}):
                raise ValueError("At least one category must remain enabled")
            conn.execute("INSERT OR IGNORE INTO disabled_categories VALUES (?,?)", (chat, category))

def choose_characters(chat, count, exclude=()):
    enabled = set(enabled_categories(chat))
    excluded = set(exclude)
    pool = [entry for entry in ENTRIES if entry["category"] in enabled and entry["name"] not in excluded]
    return random.sample(pool, count)
