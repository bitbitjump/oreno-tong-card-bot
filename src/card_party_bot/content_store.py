from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3


@dataclass(frozen=True, slots=True)
class StoryRecord:
    id: int
    guild_id: int
    category: str
    content: str
    created_by: int


@dataclass(frozen=True, slots=True)
class OracleRecord:
    id: int
    guild_id: int
    emoji_id: int
    emoji_name: str
    animated: bool
    created_by: int
    created_at: str

    @property
    def emoji(self) -> str:
        marker = "a" if self.animated else ""
        return f"<{marker}:{self.emoji_name}:{self.emoji_id}>"


class CardContentStore:
    """Small guild-scoped SQLite store for custom card content."""

    def __init__(self, path: str | Path | None = None) -> None:
        if path is None:
            configured = os.getenv("CARD_BOT_DB_PATH")
            path = (
                Path(configured).expanduser()
                if configured
                else Path(__file__).resolve().parents[2] / "data" / "card_bot.sqlite3"
            )
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS story_cards (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER NOT NULL,
                    category TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_by INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_story_guild_category
                    ON story_cards(guild_id, category);

                CREATE TABLE IF NOT EXISTS oracle_cards (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER NOT NULL,
                    emoji_id INTEGER NOT NULL,
                    emoji_name TEXT NOT NULL,
                    animated INTEGER NOT NULL,
                    created_by INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(guild_id, emoji_id)
                );
                CREATE INDEX IF NOT EXISTS idx_oracle_guild
                    ON oracle_cards(guild_id);
                """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(oracle_cards)").fetchall()
            }
            if {"display_name", "category", "keywords"} & columns:
                connection.executescript(
                    """
                    DROP INDEX IF EXISTS idx_oracle_guild;
                    DROP INDEX IF EXISTS idx_oracle_guild_category;
                    ALTER TABLE oracle_cards RENAME TO oracle_cards_legacy;
                    CREATE TABLE oracle_cards (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        guild_id INTEGER NOT NULL,
                        emoji_id INTEGER NOT NULL,
                        emoji_name TEXT NOT NULL,
                        animated INTEGER NOT NULL,
                        created_by INTEGER NOT NULL,
                        created_at TEXT NOT NULL,
                        UNIQUE(guild_id, emoji_id)
                    );
                    INSERT INTO oracle_cards
                        (id, guild_id, emoji_id, emoji_name, animated, created_by, created_at)
                    SELECT id, guild_id, emoji_id, emoji_name, animated, created_by, created_at
                    FROM oracle_cards_legacy;
                    DROP TABLE oracle_cards_legacy;
                    CREATE INDEX idx_oracle_guild ON oracle_cards(guild_id);
                    """
                )
            # The old story deck combined people and traits. Keep those custom
            # cards available by moving them into the new Person category.
            connection.execute(
                "UPDATE story_cards SET category = 'person' WHERE category = 'character'"
            )

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat()

    def add_story(self, guild_id: int, category: str, content: str, created_by: int) -> int:
        with self._connection() as connection:
            cursor = connection.execute(
                "INSERT INTO story_cards "
                "(guild_id, category, content, created_by, created_at) VALUES (?, ?, ?, ?, ?)",
                (guild_id, category, content, created_by, self._now()),
            )
            return int(cursor.lastrowid)

    def add_story_many(
        self,
        guild_id: int,
        cards: list[tuple[str, str]],
        created_by: int,
    ) -> int:
        now = self._now()
        with self._connection() as connection:
            connection.executemany(
                "INSERT INTO story_cards "
                "(guild_id, category, content, created_by, created_at) VALUES (?, ?, ?, ?, ?)",
                [(guild_id, category, content, created_by, now) for category, content in cards],
            )
        return len(cards)

    def list_story(self, guild_id: int, category: str | None = None) -> list[StoryRecord]:
        query = "SELECT id, guild_id, category, content, created_by FROM story_cards WHERE guild_id = ?"
        params: list[object] = [guild_id]
        if category is not None:
            query += " AND category = ?"
            params.append(category)
        query += " ORDER BY id"
        with self._connection() as connection:
            rows = connection.execute(query, params).fetchall()
        return [StoryRecord(**dict(row)) for row in rows]

    def delete_story(self, guild_id: int, card_id: int) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM story_cards WHERE guild_id = ? AND id = ?",
                (guild_id, card_id),
            )
            return cursor.rowcount == 1

    def add_oracle(
        self,
        guild_id: int,
        emoji_id: int,
        emoji_name: str,
        animated: bool,
        created_by: int,
    ) -> int:
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO oracle_cards
                (guild_id, emoji_id, emoji_name, animated, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(guild_id, emoji_id) DO UPDATE SET
                    emoji_name = excluded.emoji_name,
                    animated = excluded.animated,
                    created_by = excluded.created_by,
                    created_at = excluded.created_at
                """,
                (
                    guild_id,
                    emoji_id,
                    emoji_name,
                    int(animated),
                    created_by,
                    self._now(),
                ),
            )
            row = connection.execute(
                "SELECT id FROM oracle_cards WHERE guild_id = ? AND emoji_id = ?",
                (guild_id, emoji_id),
            ).fetchone()
            assert row is not None
            return int(row["id"])

    def list_oracle(self, guild_id: int) -> list[OracleRecord]:
        query = (
            "SELECT id, guild_id, emoji_id, emoji_name, animated, created_by, created_at "
            "FROM oracle_cards WHERE guild_id = ?"
        )
        query += " ORDER BY id"
        with self._connection() as connection:
            rows = connection.execute(query, (guild_id,)).fetchall()
        return [
            OracleRecord(
                id=row["id"],
                guild_id=row["guild_id"],
                emoji_id=row["emoji_id"],
                emoji_name=row["emoji_name"],
                animated=bool(row["animated"]),
                created_by=row["created_by"],
                created_at=row["created_at"],
            )
            for row in rows
        ]

    def delete_oracle(self, guild_id: int, card_id: int) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM oracle_cards WHERE guild_id = ? AND id = ?",
                (guild_id, card_id),
            )
            return cursor.rowcount == 1
