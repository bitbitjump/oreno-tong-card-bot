import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from card_party_bot.discord_app import CardPartyBot, CardsCog, TableSession, TableView
from card_party_bot.games import BigTwoGame
from card_party_bot.games import Phase, Player
from card_party_bot.uno import UnoCard, UnoGame


class DiscordCommandStructureTest(unittest.TestCase):
    def test_game_module_is_derived_from_direct_and_picker_commands(self) -> None:
        direct = SimpleNamespace(
            command=SimpleNamespace(qualified_name="card poker_99_party create"),
            data={},
        )
        picker = SimpleNamespace(
            command=SimpleNamespace(qualified_name="card poker create-thread"),
            data={
                "options": [
                    {
                        "name": "poker",
                        "options": [
                            {
                                "name": "create-thread",
                                "options": [
                                    {"name": "game", "value": "old_maid"}
                                ],
                            }
                        ],
                    }
                ]
            },
        )
        action = SimpleNamespace(
            command=SimpleNamespace(qualified_name="card poker join"), data={}
        )
        help_command = SimpleNamespace(
            command=SimpleNamespace(qualified_name="card uno help"), data={}
        )

        self.assertEqual(CardsCog._module_for_interaction(direct), "ninety_nine")
        self.assertEqual(CardsCog._module_for_interaction(picker), "old_maid")
        self.assertIsNone(CardsCog._module_for_interaction(action))
        uno = SimpleNamespace(
            command=SimpleNamespace(qualified_name="card uno_party create"), data={}
        )
        self.assertEqual(CardsCog._module_for_interaction(uno), "uno")
        godfield = SimpleNamespace(
            command=SimpleNamespace(qualified_name="card godfield create"), data={}
        )
        self.assertEqual(CardsCog._module_for_interaction(godfield), "godfield")
        self.assertIsNone(CardsCog._module_for_interaction(help_command))

    def test_disabled_module_rejects_new_game_ephemerally(self) -> None:
        store = SimpleNamespace(
            is_module_enabled=lambda *args, **kwargs: False,
            closed_thread_hosts=lambda: {},
        )
        cog = CardsCog(SimpleNamespace(session_store=store))
        response = SimpleNamespace(is_done=lambda: False, send_message=AsyncMock())
        interaction = SimpleNamespace(
            command=SimpleNamespace(qualified_name="card tarot create"),
            data={},
            guild_id=123,
            response=response,
            followup=SimpleNamespace(send=AsyncMock()),
        )

        allowed = asyncio.run(cog.interaction_check(interaction))

        self.assertFalse(allowed)
        response.send_message.assert_awaited_once()
        self.assertTrue(response.send_message.await_args.kwargs["ephemeral"])

    def test_card_root_contains_poker_game_commands(self) -> None:
        bot = CardPartyBot()
        try:
            cog = CardsCog(bot)
            self.assertEqual(cog.card.name, "card")
            self.assertEqual(
                [group.name for group in cog.card.commands],
                [
                    "poker", "poker_big_two", "poker_old_maid", "poker_99",
                    "poker_99_party", "uno", "uno_normal", "uno_jump_in",
                    "uno_combo", "uno_party", "werewolf",
                    "tarot", "tarot_rws_daily", "tarot_rws_single",
                    "tarot_rws_three", "tarot_rws_relationship",
                    "tarot_rws_celtic", "tarot_rws_custom", "story", "oracle",
                    "godfield", "settings", "flip", "forget",
                ],
            )
            self.assertEqual(
                [command.name for command in cog.poker.commands],
                [
                    "create",
                    "create-thread",
                    "join",
                    "leave",
                    "start",
                    "confirm",
                    "hand",
                    "draw",
                    "table",
                    "close",
                    "help",
                ],
            )
            self.assertEqual(
                [command.name for command in cog.story.commands],
                ["three", "full", "character", "hook", "scene", "custom", "add", "list", "delete", "export", "import", "help"],
            )
            self.assertEqual(
                [command.name for command in cog.oracle.commands],
                ["draw", "add", "list", "delete", "export", "import", "help"],
            )
            self.assertEqual(
                [command.name for command in cog.godfield.commands],
                ["create", "help", "card", "table", "hand", "close"],
            )
            self.assertNotIn("flip", [command.name for command in cog.uno.commands])
            self.assertNotIn("forget", [command.name for command in cog.uno.commands])
            self.assertEqual(
                [parameter.name for parameter in cog.story_scene.parameters],
                [
                    "source", "person", "person_trait", "event", "time",
                    "location", "object", "conflict", "mood", "goal", "secret",
                ],
            )
            self.assertEqual(
                [parameter.name for parameter in cog.oracle_draw.parameters],
                ["source", "location", "question", "count"],
            )
            self.assertEqual(
                [parameter.name for parameter in cog.oracle_add.parameters], ["emoji"]
            )
            self.assertEqual([command.name for command in cog.tarot.commands], ["create", "help"])
            self.assertEqual([command.name for command in cog.poker_99.commands], ["create"])
            self.assertEqual(
                [command.name for command in cog.poker_99_party.commands], ["create"]
            )
            self.assertEqual(
                [command.name for command in cog.uno.commands],
                [
                    "create", "create-thread", "join", "leave", "start",
                    "confirm", "hand", "table", "close", "help",
                ],
            )
            for group in (cog.uno_normal, cog.uno_jump_in, cog.uno_combo, cog.uno_party):
                self.assertEqual([command.name for command in group.commands], ["create"])
            self.assertEqual([command.name for command in cog.werewolf.commands], ["create", "help"])
            self.assertFalse(hasattr(cog, "poker_cheat_same"))
            self.assertFalse(hasattr(cog, "poker_cheat_sequence"))
            self.assertEqual(
                [command.name for command in cog.tarot_rws_celtic.commands], ["create"]
            )
        finally:
            asyncio.run(bot.close())

    def test_game_help_explains_rule_options(self) -> None:
        uno = CardsCog._help_embed("uno")
        poker = CardsCog._help_embed("poker")
        oracle = CardsCog._help_embed("oracle")

        uno_text = "\n".join(field.value for field in uno.fields)
        poker_text = "\n".join(field.value for field in poker.fields)
        oracle_text = "\n".join(field.value for field in oracle.fields)
        self.assertIn("Draw Stacking", " ".join(field.name for field in uno.fields))
        self.assertIn("剛抽到的那張", uno_text)
        self.assertIn("三條", poker_text)
        self.assertIn("不提供牌位、牌義、解讀", oracle_text)

    def test_big_two_lobby_uses_buttons_for_optional_rules(self) -> None:
        bot = CardPartyBot()
        try:
            cog = CardsCog(bot)
            game = BigTwoGame(1)
            game.join(1, "房主")
            cog.tables[99] = TableSession(game)

            items = TableView(cog, 99).children
            labels = [item.label for item in items]

            self.assertIn("使用鬼牌", labels)
            self.assertIn("不使用鬼牌（已選）", labels)
            self.assertIn("使用三條（已選）", labels)
            self.assertIn("不使用三條", labels)
            self.assertEqual(len(labels), 7)
            joker_rows = {item.row for item in items if "鬼牌" in item.label}
            self.assertEqual(joker_rows, {1})
            triple_rows = {item.row for item in items if "三條" in item.label}
            self.assertEqual(triple_rows, {2})
        finally:
            asyncio.run(bot.close())

    def test_tarot_thread_choice_is_private_but_poker_thread_is_public(self) -> None:
        bot = CardPartyBot()
        try:
            cog = CardsCog(bot)
            tarot_location = next(
                parameter
                for parameter in cog.tarot_quick_create.parameters
                if parameter.name == "location"
            )
            oracle_location = next(
                parameter
                for parameter in cog.oracle_draw.parameters
                if parameter.name == "location"
            )
            poker_location = next(
                parameter
                for parameter in cog.direct_big_two_create.parameters
                if parameter.name == "location"
            )
            self.assertEqual(
                [choice.value for choice in tarot_location.choices],
                ["channel", "private_thread"],
            )
            self.assertEqual(
                [choice.value for choice in oracle_location.choices],
                ["channel", "private_thread"],
            )
            self.assertEqual(
                [choice.value for choice in poker_location.choices],
                ["channel", "thread"],
            )
        finally:
            asyncio.run(bot.close())

    def test_uno_playing_table_has_public_gameplay_buttons(self) -> None:
        bot = CardPartyBot()
        try:
            cog = CardsCog(bot)
            game = UnoGame(1, mode="party")
            game.players = [Player(1, "房主"), Player(2, "玩家")]
            game.hands = {
                1: [UnoCard("red", "5", 1)],
                2: [UnoCard("blue", "5", 2)],
            }
            game.discard_pile = [UnoCard("red", "1", 3)]
            game.current_color = "red"
            game.phase = Phase.PLAYING
            cog.tables[99] = TableSession(game)
            labels = [item.label for item in TableView(cog, 99).children]
            self.assertIn("出牌", labels)
            self.assertIn("抽牌／接受罰抽", labels)
            self.assertIn("UNO！", labels)
            self.assertIn("抓漏喊", labels)
        finally:
            asyncio.run(bot.close())

    def test_uno_order_announcement_shows_starting_card(self) -> None:
        bot = CardPartyBot()
        try:
            cog = CardsCog(bot)
            game = UnoGame(1)
            game.players = [Player(1, "房主"), Player(2, "玩家")]
            game.hands = {1: [], 2: []}
            game.discard_pile = [UnoCard("red", "5", 1)]
            game.current_color = "red"
            game.phase = Phase.PLAYING
            session = TableSession(game)
            sent_message = SimpleNamespace(id=123, pin=AsyncMock())
            channel = SimpleNamespace(send=AsyncMock(return_value=sent_message))

            asyncio.run(cog._announce_order(session, channel))

            announcement = channel.send.await_args.args[0]
            self.assertIn("起始牌：**紅 5**", announcement)
            self.assertIn("目前顏色：紅", announcement)
            sent_message.pin.assert_awaited_once()
        finally:
            asyncio.run(bot.close())

    def test_uno_draw_result_and_next_turn_share_buttons(self) -> None:
        bot = CardPartyBot()
        try:
            cog = CardsCog(bot)
            game = UnoGame(1)
            game.players = [Player(1, "房主"), Player(2, "玩家")]
            game.hands = {
                1: [UnoCard("red", "5", 1)],
                2: [UnoCard("blue", "5", 2)],
            }
            game.discard_pile = [UnoCard("red", "1", 3)]
            game.current_color = "red"
            game.turn_index = 1
            game.phase = Phase.PLAYING
            session = TableSession(game)
            session.message = SimpleNamespace(channel=SimpleNamespace(id=99))
            cog.tables[99] = session
            channel = SimpleNamespace(send=AsyncMock())

            asyncio.run(
                cog._announce_turn(session, channel, prefix="房主抽了一張牌並結束回合。")
            )

            announcement = channel.send.await_args.args[0]
            self.assertIn("抽了一張牌並結束回合", announcement)
            self.assertIn("輪到 <@2>", announcement)
            self.assertIsInstance(channel.send.await_args.kwargs["view"], TableView)
        finally:
            asyncio.run(bot.close())

    def test_bot_introduces_itself_when_mentioned(self) -> None:
        bot = CardPartyBot()
        try:
            self.assertNotIn("🃏", bot.INTRODUCTION)
            self.assertIn("\n- `/card poker`", bot.INTRODUCTION)
            self.assertIn("\n- `/card oracle`", bot.INTRODUCTION)
            bot_user = SimpleNamespace(id=123)
            bot._connection.user = bot_user
            bot.process_commands = AsyncMock()
            message = SimpleNamespace(
                author=SimpleNamespace(bot=False),
                mentions=[bot_user],
                reply=AsyncMock(),
            )

            asyncio.run(bot.on_message(message))

            message.reply.assert_awaited_once_with(
                bot.INTRODUCTION,
                mention_author=False,
            )
            bot.process_commands.assert_awaited_once_with(message)
        finally:
            asyncio.run(bot.close())

    def test_bot_does_not_reply_to_another_bot(self) -> None:
        bot = CardPartyBot()
        try:
            bot_user = SimpleNamespace(id=123)
            bot._connection.user = bot_user
            bot.process_commands = AsyncMock()
            message = SimpleNamespace(
                author=SimpleNamespace(bot=True),
                mentions=[bot_user],
                reply=AsyncMock(),
            )

            asyncio.run(bot.on_message(message))

            message.reply.assert_not_awaited()
            bot.process_commands.assert_awaited_once_with(message)
        finally:
            asyncio.run(bot.close())


if __name__ == "__main__":
    unittest.main()
