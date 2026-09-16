import random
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
    def test_story_has_eight_categories_with_twenty_unique_cards(self) -> None:
        self.assertEqual(len(STORY_DECK), 8)
        for cards in STORY_DECK.values():
            self.assertEqual(len(cards), 20)
            self.assertEqual(len(set(cards)), 20)

    def test_story_presets_draw_expected_categories(self) -> None:
        for _, counts in STORY_PRESETS.values():
            result = draw_story_cards(counts, "built_in", {}, random.Random(1))
            self.assertEqual(set(result), set(counts))
            self.assertEqual(sum(map(len, result.values())), sum(counts.values()))

    def test_custom_only_reports_insufficient_cards(self) -> None:
        with self.assertRaisesRegex(ValueError, "牌不足"):
            draw_story_cards({"character": 1}, "custom", {}, random.Random(1))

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
        card_id = self.store.add_story(1, "character", "甲", 10)
        self.store.add_story(2, "character", "乙", 20)
        self.assertEqual([card.content for card in self.store.list_story(1)], ["甲"])
        self.assertFalse(self.store.delete_story(2, card_id))
        self.assertTrue(self.store.delete_story(1, card_id))

    def test_oracle_upsert_and_guild_isolation(self) -> None:
        self.store.add_oracle(1, 123, "star", False, "星", "custom", ("希望",), 10)
        self.store.add_oracle(1, 123, "star2", True, "新星", "nature", ("改變",), 11)
        self.store.add_oracle(2, 123, "star", False, "別桌", "custom", ("不同",), 20)
        guild_one = self.store.list_oracle(1)
        self.assertEqual(len(guild_one), 1)
        self.assertEqual(guild_one[0].display_name, "新星")
        self.assertEqual(guild_one[0].emoji, "<a:star2:123>")
        self.assertEqual(len(self.store.list_oracle(2)), 1)


if __name__ == "__main__":
    unittest.main()
