import random
import tempfile
import unittest
from pathlib import Path

from card_party_bot.bluff import BluffGame
from card_party_bot.games import BigTwoGame, CheatGame, NinetyNineGame, OldMaidGame, Phase
from card_party_bot.godfield import GodfieldGame
from card_party_bot.session_store import (
    SessionStore,
    deserialize_game,
    deserialize_tarot,
    deserialize_werewolf,
    serialize_game,
    serialize_tarot,
    serialize_werewolf,
)
from card_party_bot.tarot import TAROT_SPREADS, TarotSession
from card_party_bot.werewolf import WerewolfGame, WerewolfPhase, WerewolfRules
from card_party_bot.uno import UnoGame


class SessionSerializationTest(unittest.TestCase):
    def test_all_poker_games_round_trip(self) -> None:
        games = [
            BigTwoGame(
                1,
                include_jokers=True,
                allow_triples=False,
                rng=random.Random(1),
            ),
            OldMaidGame(1, rng=random.Random(2)),
            NinetyNineGame(1, party_mode=True, rng=random.Random(3)),
            CheatGame(1, mode="same", rng=random.Random(4)),
            CheatGame(1, mode="sequence", rng=random.Random(5)),
            BluffGame(1, mode="free", rng=random.Random(6)),
            BluffGame(1, mode="fixed", russian_roulette=True, rng=random.Random(7)),
        ]
        counts = (3, 3, 2, 3, 3, 3, 3)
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
            if isinstance(game, BigTwoGame):
                self.assertEqual(restored.allow_triples, game.allow_triples)

    def test_werewolf_round_trip(self) -> None:
        game = WerewolfGame(
            1,
            WerewolfRules(forest_mode=True, wolf_tie="random", seer_mode="camp"),
            random.Random(8),
        )
        for user_id in range(1, 7):
            game.join(user_id, f"P{user_id}")
        game.start(1)
        restored = deserialize_werewolf(serialize_werewolf(game))
        self.assertEqual(restored.phase, WerewolfPhase.NIGHT_ACTIONS)
        self.assertEqual(restored.roles, game.roles)
        self.assertEqual(restored.alive_ids, game.alive_ids)
        self.assertTrue(restored.rules.forest_mode)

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

    def test_closed_thread_host_survives_restart_until_forgotten(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.sqlite3"
            store = SessionStore(path)
            store.remember_closed_thread(100, 200, 300)

            restarted = SessionStore(path)
            self.assertEqual(restarted.closed_thread_hosts(), {100: 300})

            restarted.forget_closed_thread(100)
            self.assertEqual(SessionStore(path).closed_thread_hosts(), {})

    def test_godfield_session_survives_restart(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.sqlite3"
            game = GodfieldGame(10, end_turn=77, rng=random.Random(9))
            game.add_player(10, "房主")
            game.add_player(20, "玩家")
            game.start()
            store = SessionStore(path)
            store.save_godfield(
                channel_id=100,
                guild_id=200,
                game=game,
                thread_id=100,
                message_id=300,
                confirming=False,
                ready_ids=set(),
            )

            record = SessionStore(path).load_all()[0]
            restored = GodfieldGame.from_dict(record.state)
            self.assertEqual(record.session_type, "godfield")
            self.assertEqual(restored.end_turn, 77)
            self.assertEqual(restored.turn_number, 1)
            self.assertEqual(
                [len(restored.hand(player.user_id)) for player in restored.players],
                [9, 9],
            )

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

    def test_werewolf_session_preserves_discord_thread_mapping(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = SessionStore(Path(directory) / "state.sqlite3")
            game = WerewolfGame(1)
            for user_id in range(1, 6):
                game.join(user_id, f"P{user_id}")
            store.save_werewolf(
                channel_id=900,
                guild_id=800,
                game=game,
                parent_channel_id=700,
                message_id=600,
                private_thread_ids={1: 501, 2: 502},
                wolf_thread_id=503,
                morgue_thread_id=504,
                confirming=True,
                ready_ids={1, 2},
            )
            record = store.load_all()[0]
            self.assertEqual(record.session_type, "werewolf")
            self.assertEqual(record.ready_ids, (1, 2))
            self.assertEqual(record.state["_discord"]["parent_channel_id"], 700)
            self.assertEqual(record.state["_discord"]["private_thread_ids"]["1"], 501)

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

    def test_uno_party_punishment_waits_then_activates_and_clears(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = SessionStore(Path(directory) / "state.sqlite3")
            store.set_uno_punishment(
                guild_id=10,
                channel_id=20,
                loser_id=30,
                text="句尾",
                position="suffix",
            )
            self.assertIsNone(store.active_uno_punishment(20, 30))
            self.assertEqual(store.activate_uno_punishments(20, {99}), [])
            activated = store.activate_uno_punishments(20, {30, 99})
            self.assertEqual(len(activated), 1)
            self.assertEqual(activated[0].text, "句尾")
            self.assertIsNotNone(store.active_uno_punishment(20, 30))
            store.clear_active_uno_punishments(20)
            self.assertIsNone(store.active_uno_punishment(20, 30))

    def test_uno_table_is_stored_as_uno_session(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = SessionStore(Path(directory) / "state.sqlite3")
            game = UnoGame(1, mode="party")
            game.join(1, "房主")
            game.join(2, "玩家")
            store.save_table(
                channel_id=10,
                guild_id=20,
                game=game,
                thread_id=None,
                message_id=30,
                order_message_id=None,
                confirming=False,
                ready_ids=set(),
            )
            record = store.load_all()[0]
            self.assertEqual(record.session_type, "uno")
            self.assertEqual(record.game_type, "uno_party")


if __name__ == "__main__":
    unittest.main()
