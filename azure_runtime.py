"""Shared runtime primitives with host-specific resource ceilings."""
import asyncio
import os
import sqlite3
from contextlib import asynccontextmanager

def enabled():
    return os.getenv("NEBULA_RUNTIME", "").lower() == "azure"

class RuntimeSettings:
    DEFAULTS = {"audio": (20, 40), "text": (20, 50)}
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        role = os.getenv("NEBULA_RUNTIME", "azure").lower()
        self.DEFAULTS = type(self).DEFAULTS if role == "azure" else {"audio": (1, 2), "text": (2, 4)}
        self.table = "azure_slots" if role == "azure" else "backup_slots_" + role
        if role not in ("azure", "fadehost", "wispbyte"):
            raise ValueError("Invalid runtime role")
        db.execute(f"CREATE TABLE IF NOT EXISTS {self.table} (kind TEXT PRIMARY KEY, slots INTEGER NOT NULL)")
        for kind, (default, _) in self.DEFAULTS.items():
            db.execute(f"INSERT OR IGNORE INTO {self.table} VALUES (?, ?)", (kind, default))
        db.commit()

    def get(self, kind):
        return min(self.DEFAULTS[kind][1], self.db.execute(f"SELECT slots FROM {self.table} WHERE kind=?", (kind,)).fetchone()[0])

    def set(self, kind, slots):
        if kind not in self.DEFAULTS or type(slots) is not int or not 1 <= slots <= self.DEFAULTS[kind][1]:
            raise ValueError("Invalid Azure slot limit")
        self.db.execute(f"UPDATE {self.table} SET slots=? WHERE kind=?", (slots, kind))
        self.db.commit()

class SlotGate:
    def __init__(self, settings, kind):
        self.settings = settings
        self.kind = kind
        self.active = 0
        self.waiting = 0
        self.condition = asyncio.Condition()

    @asynccontextmanager
    async def slot(self):
        async with self.condition:
            self.waiting += 1
            try:
                await self.condition.wait_for(lambda: self.active < self.settings.get(self.kind))
                self.active += 1
            finally:
                self.waiting -= 1
        try:
            yield
        finally:
            async with self.condition:
                self.active -= 1
                self.condition.notify_all()

    async def resize(self, slots):
        async with self.condition:
            self.settings.set(self.kind, slots)
            self.condition.notify_all()
