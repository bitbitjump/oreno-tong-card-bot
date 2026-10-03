import random
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from card_party_bot.content_cards import (
    ORACLE_DECK,
    STORY_DECK,
    STORY_PRESETS,
    draw_oracle_cards,
    draw_story_cards,
)
from card_party_bot.content_store import CardContentStore


class BuiltInContentTest(unittest.TestCase):
    def test_story_has_ten_categories_with_unique_cards(self) -> None:
        self.assertEqual(
            set(STORY_DECK),
            {"person", "person_trait", "event", "time", "location", "object",
             "conflict", "mood", "goal", "secret"},
        )
        self.assertEqual(len(STORY_DECK["time"]), 18)
        self.assertEqual(len(STORY_DECK["conflict"]), 30)
        for category, cards in STORY_DECK.items():
            if category not in {"time", "conflict"}:
                self.assertEqual(len(cards), 32)
            self.assertEqual(len(set(cards)), len(cards))

    def test_story_presets_draw_expected_categories(self) -> None:
        for _, counts in STORY_PRESETS.values():
            result = draw_story_cards(counts, "built_in", {}, random.Random(1))
            self.assertEqual(set(result), set(counts))
            self.assertEqual(sum(map(len, result.values())), sum(counts.values()))

    def test_custom_only_reports_insufficient_cards(self) -> None:
        with self.assertRaisesRegex(ValueError, "牌不足"):
            draw_story_cards({"person": 1}, "guild_custom", {}, random.Random(1))

    def test_oracle_has_forty_unique_cards(self) -> None:
        self.assertEqual(len(ORACLE_DECK), 40)
        self.assertEqual(len({card.emoji for card in ORACLE_DECK}), 40)
        self.assertEqual(len(draw_oracle_cards(10, "built_in", [], random.Random(1))), 10)


class ContentStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.store = CardContentStore(Path(self.temp.name) / "test.sqlite3")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_story_cards_are_guild_scoped(self) -> None:
        card_id = self.store.add_story(1, "person", "甲", 10)
        self.store.add_story(2, "person", "乙", 20)
        self.assertEqual([card.content for card in self.store.list_story(1)], ["甲"])
        self.assertFalse(self.store.delete_story(2, card_id))
        self.assertTrue(self.store.delete_story(1, card_id))

    def test_oracle_upsert_and_guild_isolation(self) -> None:
        original_id = self.store.add_oracle(1, 123, "star", False, 10)
        updated_id = self.store.add_oracle(1, 123, "star2", True, 11)
        self.store.add_oracle(2, 123, "star", False, 20)
        self.assertEqual(updated_id, original_id)
        guild_one = self.store.list_oracle(1)
        self.assertEqual(len(guild_one), 1)
        self.assertEqual(guild_one[0].created_by, 11)
        self.assertEqual(guild_one[0].emoji, "<a:star2:123>")
        self.assertFalse(hasattr(guild_one[0], "keywords"))
        self.assertEqual(len(self.store.list_oracle(2)), 1)

    def test_legacy_oracle_schema_and_story_category_are_migrated(self) -> None:
        legacy_path = Path(self.temp.name) / "legacy.sqlite3"
        with closing(sqlite3.connect(legacy_path)) as connection:
            connection.executescript(
                """
                CREATE TABLE story_cards (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL,
                    category TEXT NOT NULL, content TEXT NOT NULL,
                    created_by INTEGER NOT NULL, created_at TEXT NOT NULL
                );
                INSERT INTO story_cards
                    (guild_id, category, content, created_by, created_at)
                VALUES (1, 'character', '舊故事卡', 7, '2026-01-01');
                CREATE TABLE oracle_cards (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL,
                    emoji_id INTEGER NOT NULL, emoji_name TEXT NOT NULL,
                    animated INTEGER NOT NULL, display_name TEXT NOT NULL,
                    category TEXT NOT NULL, keywords TEXT NOT NULL,
                    created_by INTEGER NOT NULL, created_at TEXT NOT NULL,
                    UNIQUE(guild_id, emoji_id)
                );
                INSERT INTO oracle_cards
                    (guild_id, emoji_id, emoji_name, animated, display_name, category,
                     keywords, created_by, created_at)
                VALUES (1, 99, 'old', 0, '舊名', 'nature', '["舊牌義"]', 8, '2026-01-01');
                """
            )

        migrated = CardContentStore(legacy_path)

        self.assertEqual(migrated.list_story(1)[0].category, "person")
        self.assertEqual(migrated.list_oracle(1)[0].emoji, "<:old:99>")
        with closing(sqlite3.connect(legacy_path)) as connection:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(oracle_cards)")}
        self.assertNotIn("display_name", columns)
        self.assertNotIn("keywords", columns)


if __name__ == "__main__":
    unittest.main()
