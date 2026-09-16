import random
import tempfile
import unittest
from pathlib import Path

from card_party_bot.games import BigTwoGame, CheatGame, NinetyNineGame, OldMaidGame, Phase
from card_party_bot.session_store import (
    SessionStore,
    deserialize_game,
    deserialize_tarot,
    serialize_game,
    serialize_tarot,
)
from card_party_bot.tarot import TAROT_SPREADS, TarotSession


class SessionSerializationTest(unittest.TestCase):
    def test_all_poker_games_round_trip(self) -> None:
        games = [
            BigTwoGame(1, include_jokers=True, rng=random.Random(1)),
            OldMaidGame(1, rng=random.Random(2)),
            NinetyNineGame(1, party_mode=True, rng=random.Random(3)),
            CheatGame(1, mode="same", rng=random.Random(4)),
            CheatGame(1, mode="sequence", rng=random.Random(5)),
        ]
        counts = (3, 3, 2, 3, 3)
        for game, count in zip(games, counts, strict=True):
            for user_id in range(1, count + 1):
                game.join(user_id, f"P{user_id}")
            game.start(1)
            game_type, state = serialize_game(game)
            restored = deserialize_game(game_type, state)
            self.assertEqual(restored.phase, Phase.PLAYING)
            self.assertEqual(restored.host_id, game.host_id)
            self.assertEqual(restored.players, game.players)
            self.assertEqual(restored.hands, game.hands)
            self.assertEqual(restored.turn_index, game.turn_index)

    def test_tarot_round_trip_keeps_deck_and_drawn_cards(self) -> None:
        reading = TarotSession(
            42, TAROT_SPREADS["three"], "問題", True, False, random.Random(4)
        )
        reading.begin()
        reading.draw()
        restored = deserialize_tarot(serialize_tarot(reading))
        self.assertEqual([card.id for card in restored.deck], [card.id for card in reading.deck])
        self.assertEqual(restored.drawn[0].card.id, reading.drawn[0].card.id)
        self.assertEqual(restored.drawn[0].reversed, reading.drawn[0].reversed)
        self.assertTrue(restored.started)


class SessionStoreTest(unittest.TestCase):
    def test_saved_session_survives_new_store_instance(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.sqlite3"
            game = NinetyNineGame(10, party_mode=True)
            game.join(10, "房主")
            game.join(20, "玩家")
            first = SessionStore(path)
            first.save_table(
                channel_id=100,
                guild_id=200,
                game=game,
                thread_id=100,
                message_id=300,
                order_message_id=None,
                confirming=True,
                ready_ids={10},
            )

            records = SessionStore(path).load_all()
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].channel_id, 100)
            self.assertEqual(records[0].ready_ids, (10,))
            restored = deserialize_game(records[0].game_type, records[0].state)
            self.assertTrue(isinstance(restored, NinetyNineGame))
            self.assertTrue(restored.party_mode)

            SessionStore(path).delete(100)
            self.assertEqual(SessionStore(path).load_all(), [])

    def test_guild_module_settings_are_independent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = SessionStore(Path(directory) / "state.sqlite3")
            defaults = {"big_two": True, "old_maid": True, "werewolf": False}
            store.set_module_settings(
                100, {"big_two": False, "old_maid": True}, updated_by=1
            )
            store.set_module_settings(
                200, {"big_two": True, "old_maid": False}, updated_by=2
            )

            self.assertEqual(
                store.module_settings(100, defaults),
                {"big_two": False, "old_maid": True, "werewolf": False},
            )
            self.assertEqual(
                store.module_settings(200, defaults),
                {"big_two": True, "old_maid": False, "werewolf": False},
            )
            self.assertFalse(store.is_module_enabled(100, "big_two"))
            self.assertTrue(store.is_module_enabled(200, "big_two"))

    def test_admin_link_expires_after_it_is_consumed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = SessionStore(Path(directory) / "state.sqlite3")
            token = store.create_admin_link(100, 200)
            access = store.get_admin_access(token)
            self.assertIsNotNone(access)
            assert access is not None
            self.assertEqual((access.guild_id, access.user_id), (100, 200))

            store.consume_admin_link(token)
            self.assertIsNone(store.get_admin_access(token))


if __name__ == "__main__":
    unittest.main()
