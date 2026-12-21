"""One persisted activity gate for unsolicited group questions and game invites."""
import json
import time

IDLE_SECONDS = 3600
RESUME_MESSAGES = 3
# Only content sent by people, not Telegram membership/service events.
HUMAN_CONTENT = frozenset({
    "text", "photo", "video", "voice", "video_note", "audio", "document",
    "sticker", "animation", "poll", "dice", "contact", "location", "venue",
    "game", "story", "paid_media",
})


class GroupActivity:
    """Hysteresis: pause after one hour of silence; resume on three messages/hour.

    Store at most three timestamp/ID pairs and an activation time per group.
    No message bodies, extra network requests, or scans of chat history.
    """
    def __init__(self):
        self.db = None

    def bind(self, db):
        with db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS group_auto_activity (
                    chat INTEGER PRIMARY KEY,
                    recent TEXT NOT NULL,
                    resumed_at REAL
                )
            """)
        self.db = db

    def _row(self, chat):
        if self.db is None:
            return [], None
        row = self.db.execute(
            "SELECT recent,resumed_at FROM group_auto_activity WHERE chat=?", (chat,)
        ).fetchone()
        return (json.loads(row[0]), row[1]) if row else ([], None)

    def active_since(self, chat, now=None):
        """Return activation timestamp only while there is recent human activity."""
        now = time.time() if now is None else now
        recent, resumed = self._row(chat)
        if resumed is not None and recent and recent[-1][0] > now - IDLE_SECONDS:
            return resumed
        return None

    def observe(self, event, now=None):
        chat = getattr(event, "chat", None)
        user = getattr(event, "from_user", None)
        if (self.db is None or chat is None or chat.type not in ("group", "supergroup")
                or user is None or user.is_bot or getattr(event, "sender_chat", None)
                or getattr(event, "content_type", None) not in HUMAN_CONTENT):
            return False
        now = time.time() if now is None else now
        sent = min(now, event.date.timestamp())
        cutoff = now - IDLE_SECONDS
        if sent <= cutoff:
            return False  # an old retried update cannot wake a silent chat
        recent, resumed = self._row(chat.id)
        if not recent or recent[-1][0] <= cutoff:
            resumed = None
        recent = [item for item in recent if item[0] > cutoff]
        if any(item[1] == event.message_id for item in recent):
            return False
        recent = sorted(recent + [[sent, event.message_id]])[-RESUME_MESSAGES:]
        if resumed is None and len(recent) >= RESUME_MESSAGES:
            resumed = now
        with self.db:
            self.db.execute("""
                INSERT INTO group_auto_activity(chat,recent,resumed_at) VALUES (?,?,?)
                ON CONFLICT(chat) DO UPDATE SET recent=excluded.recent,resumed_at=excluded.resumed_at
            """, (chat.id, json.dumps(recent, separators=(",", ":")), resumed))
        return True

    def migrate(self, old, new):
        """Carry the latest activity to a newly migrated supergroup, if needed."""
        if self.db is None or old == new or old >= 0 or new >= 0:
            return
        recent, resumed = self._row(old)
        other, other_resumed = self._row(new)
        if not recent:
            return
        if other and other[-1][0] >= recent[-1][0]:
            recent, resumed = other, other_resumed
        else:
            # Old message IDs are from another chat namespace. Keep timestamps,
            # but avoid collisions with new Telegram message IDs.
            recent = [[stamp, -abs(mid)] for stamp, mid in recent]
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO group_auto_activity VALUES (?,?,?)",
                            (new,json.dumps(recent,separators=(",",":")),resumed))
            self.db.execute("DELETE FROM group_auto_activity WHERE chat=?",(old,))


def question_after_resume(next_at, active_since, now, delay):
    """Discard a due question predating activation; start a fresh interval."""
    return now + delay if next_at < active_since else None


group_activity = GroupActivity()
