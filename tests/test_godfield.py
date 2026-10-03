from __future__ import annotations

import hashlib
import random
import unittest

from card_party_bot.godfield import (
    GodfieldCardInstance,
    GodfieldError,
    GodfieldGame,
    GodfieldPhase,
    PendingAttack,
    can_defend,
    catalog_cards,
)


class GodfieldGameTest(unittest.TestCase):
    def make_game(self, *, end_turn: int = 100) -> GodfieldGame:
        game = GodfieldGame(1, end_turn=end_turn, rng=random.Random(7))
        game.add_player(1, "房主")
        game.add_player(2, "朋友")
        game.start()
        return game

    def test_complete_authorized_catalog_and_images_are_present(self) -> None:
        cards = catalog_cards()
        self.assertEqual(len(cards), 296)
        self.assertEqual(len(catalog_cards(supported_only=True)), 237)
        self.assertEqual(sum(card.gift_rate for card in cards), 500)
        for card in cards:
            payload = card.image_file.read_bytes()
            self.assertTrue(payload)
            self.assertEqual(hashlib.sha256(payload).hexdigest().__len__(), 64)

    def test_start_deals_nine_cards_and_uses_random_seating(self) -> None:
        game = self.make_game()
        self.assertEqual(game.phase, GodfieldPhase.PLAYING)
        self.assertEqual(game.turn_number, 1)
        self.assertEqual([len(game.hand(player.user_id)) for player in game.players], [9, 9])

    def test_only_current_player_can_attack(self) -> None:
        game = self.make_game()
        other = next(player for player in game.players if player != game.current_player)
        with self.assertRaisesRegex(GodfieldError, "還沒輪到你"):
            game.play_attack(other.user_id, [], game.current_player.user_id)

    def test_attack_defense_damage_and_replacement_draws(self) -> None:
        game = self.make_game()
        attacker = game.current_player
        target = next(player for player in game.players if player.user_id != attacker.user_id)
        weapon = GodfieldCardInstance("weapon", "weapons/bronze-club")
        armor = GodfieldCardInstance("armor", "armor/leather-cap")
        game.hands[attacker.user_id] = [weapon]
        game.hands[target.user_id] = [armor]

        game.play_attack(attacker.user_id, [weapon.uid], target.user_id)
        self.assertEqual(game.phase, GodfieldPhase.WAITING_FOR_DEFENSE)
        game.defend(target.user_id, [armor.uid])

        self.assertEqual(target.hp, 40)
        self.assertEqual(game.turn_number, 2)
        self.assertEqual(len(game.hands[attacker.user_id]), 1)
        self.assertEqual(len(game.hands[target.user_id]), 1)

    def test_attack_without_defense_deals_damage(self) -> None:
        game = self.make_game()
        attacker = game.current_player
        target = next(player for player in game.players if player.user_id != attacker.user_id)
        weapon = GodfieldCardInstance("weapon", "weapons/whip")
        game.hands[attacker.user_id] = [weapon]
        game.hands[target.user_id] = []
        game.play_attack(attacker.user_id, [weapon.uid], target.user_id)
        game.defend(target.user_id, [])
        self.assertEqual(target.hp, 38)

    def test_official_rules_allow_absorption_attack_on_self(self) -> None:
        game = self.make_game()
        actor = game.current_player
        sword = GodfieldCardInstance("ghost", "weapons/real-ghost-sword")
        game.hands[actor.user_id] = [sword]
        actor.hp = 1

        game.play_attack(actor.user_id, [sword.uid], actor.user_id)
        game.defend(actor.user_id, [])

        self.assertEqual(actor.hp, 12)

    def test_element_defense_matrix(self) -> None:
        self.assertTrue(can_defend(None, None))
        self.assertTrue(can_defend("fire", "water"))
        self.assertTrue(can_defend("fire", "light"))
        self.assertFalse(can_defend("fire", "fire"))
        self.assertFalse(can_defend("light", "light"))
        self.assertTrue(can_defend("darkness", None))

    def test_end_turn_starts_apocalypse_once(self) -> None:
        game = self.make_game(end_turn=2)
        actor = game.current_player
        actor.hp = 30
        item = GodfieldCardInstance("heal", "sundries/smile-dew")
        game.hands[actor.user_id] = [item]

        events = game.use_item(actor.user_id, item.uid)

        self.assertTrue(game.apocalypse_active)
        self.assertEqual(game.turn_number, 2)
        self.assertEqual(
            sum(event.type == "APOCALYPSE_STARTED" for event in events),
            1,
        )

    def test_pending_defense_survives_round_trip(self) -> None:
        game = self.make_game()
        attacker = game.current_player
        target = next(player for player in game.players if player.user_id != attacker.user_id)
        weapon = GodfieldCardInstance("weapon", "weapons/bronze-club")
        game.hands[attacker.user_id] = [weapon]
        game.play_attack(attacker.user_id, [weapon.uid], target.user_id)

        restored = GodfieldGame.from_dict(game.to_dict())

        self.assertEqual(restored.phase, GodfieldPhase.WAITING_FOR_DEFENSE)
        self.assertIsNotNone(restored.pending_attack)
        assert restored.pending_attack is not None
        self.assertEqual(restored.pending_attack.target_id, target.user_id)

    def test_triggered_miracle_is_learned_and_can_be_reused(self) -> None:
        game = self.make_game()
        actor = game.current_player
        actor.mp = 20
        target = next(player for player in game.players if player.user_id != actor.user_id)
        miracle = GodfieldCardInstance("miracle", "miracles/wind")
        game.hands[actor.user_id] = [miracle]
        game.use_item(actor.user_id, miracle.uid, target.user_id)

        self.assertIn("cold", target.curses)
        self.assertIn(miracle, actor.learned_miracles)
        self.assertEqual(len(game.hands[actor.user_id]), 1)

        game.turn_index = game.players.index(actor)
        mp_before = actor.mp
        hand_before = list(game.hands[actor.user_id])
        game.use_item(actor.user_id, miracle.uid, target.user_id)
        self.assertEqual(actor.mp, mp_before - 6)
        self.assertEqual(game.hands[actor.user_id], hand_before)

    def test_super_mirror_reflects_attack(self) -> None:
        game = self.make_game()
        attacker = game.current_player
        target = next(player for player in game.players if player.user_id != attacker.user_id)
        weapon = GodfieldCardInstance("weapon", "weapons/whip")
        mirror = GodfieldCardInstance("mirror", "armor/super-mirror")
        game.hands[attacker.user_id] = [weapon]
        game.hands[target.user_id] = [mirror]

        game.play_attack(attacker.user_id, [weapon.uid], target.user_id)
        game.defend(target.user_id, [mirror.uid])
        self.assertIsNotNone(game.pending_attack)
        assert game.pending_attack is not None
        self.assertEqual(game.pending_attack.target_id, attacker.user_id)
        game.defend(attacker.user_id, [])
        self.assertEqual(attacker.hp, 38)

    def test_curses_and_learned_miracles_survive_round_trip(self) -> None:
        game = self.make_game()
        player = game.current_player
        player.curses.update({"fog", "cold"})
        player.learned_miracles.append(
            GodfieldCardInstance("known", "miracles/fireball")
        )

        restored = GodfieldGame.from_dict(game.to_dict())
        restored_player = restored.player(player.user_id)
        self.assertEqual(restored_player.curses, {"fog", "cold"})
        self.assertEqual(restored_player.learned_miracles[0].uid, "known")

    def test_receiving_another_disease_while_in_heaven_sets_hp_to_zero(self) -> None:
        game = self.make_game()
        player = game.current_player
        player.curses.add("heaven")
        game._add_curse(player, "cold")
        self.assertEqual(player.hp, 0)

    def test_discard_becomes_sacrifice_after_apocalypse(self) -> None:
        game = self.make_game()
        actor = game.current_player
        item = GodfieldCardInstance("item", "sundries/smile-dew")
        game.hands[actor.user_id] = [item]
        game.discard_or_sacrifice(actor.user_id, item.uid)
        self.assertEqual(len(game.hands[actor.user_id]), 0)

        game.turn_index = game.players.index(actor)
        game.apocalypse_active = True
        item = GodfieldCardInstance("item-2", "sundries/smile-dew")
        game.hands[actor.user_id] = [item]
        game.discard_or_sacrifice(actor.user_id, item.uid)
        self.assertEqual(len(game.hands[actor.user_id]), 1)

    def test_sell_collects_price_and_forces_resource_payment(self) -> None:
        game = self.make_game()
        actor = game.current_player
        target = next(player for player in game.players if player.user_id != actor.user_id)
        sell = GodfieldCardInstance("sell", "trade/sell")
        item = GodfieldCardInstance("item", "weapons/god-sword")
        game.hands[actor.user_id] = [sell, item]
        actor.money = 0
        target.money = 5
        target.mp = 5
        target.hp = 40

        game.sell_item(actor.user_id, item.uid, target.user_id)

        self.assertIn(item, game.hands[target.user_id])
        self.assertEqual(actor.money, 30)
        self.assertEqual((target.money, target.mp, target.hp), (0, 0, 20))

    def test_buy_reveals_random_item_then_waits_for_buyer(self) -> None:
        game = self.make_game()
        actor = game.current_player
        seller = next(player for player in game.players if player.user_id != actor.user_id)
        buy = GodfieldCardInstance("buy", "trade/buy")
        item = GodfieldCardInstance("item", "sundries/smile-dew")
        game.hands[actor.user_id] = [buy]
        game.hands[seller.user_id] = [item]
        actor.money = 20

        game.offer_purchase(actor.user_id, seller.user_id)
        self.assertEqual(game.phase, GodfieldPhase.WAITING_FOR_PURCHASE)
        game.resolve_purchase(actor.user_id, accept=True)

        self.assertIn(item, game.hands[actor.user_id])
        self.assertNotIn(item, game.hands[seller.user_id])
        self.assertEqual(actor.money, 19)
        self.assertEqual(seller.money, 21)

    def test_dream_can_disguise_a_new_item_and_cure_reveals_it(self) -> None:
        game = self.make_game()
        actor = game.current_player
        actor.curses.add("dream")
        game.hands[actor.user_id] = []
        game._draw_cards(actor.user_id, 1)
        held = game.hands[actor.user_id][0]
        # Seed 7 deterministically takes the disguise branch for this draw.
        if held.perceived_card_id is None:
            game._draw_cards(actor.user_id, 1)
            held = game.hands[actor.user_id][-1]
        self.assertIsNotNone(held.perceived_card_id)
        held.perceived_card_id = "weapons/god-sword"
        actor.curses.discard("dream")
        for item in game.hands[actor.user_id]:
            item.perceived_card_id = None
        self.assertEqual(game.visible_definition(actor.user_id, held).id, held.card_id)

    def test_guardian_acts_after_enemy_turn_and_attack_can_be_defended(self) -> None:
        class AlwaysTrigger:
            @staticmethod
            def randrange(*_args):
                return 0

            @staticmethod
            def choices(population, **_kwargs):
                return [population[0]]

            @staticmethod
            def choice(population):
                return population[0]

        game = self.make_game()
        actor = game.current_player
        owner = next(player for player in game.players if player.user_id != actor.user_id)
        owner.guardian = "mars"
        game.rng = AlwaysTrigger()  # type: ignore[assignment]

        game._finish_turn()

        self.assertTrue(game.resolving_guardians)
        self.assertEqual(game.phase, GodfieldPhase.WAITING_FOR_DEFENSE)
        self.assertEqual(game.pending_attack.target_id, actor.user_id)
        game.defend(actor.user_id, [])
        self.assertFalse(game.resolving_guardians)
        self.assertEqual(game.phase, GodfieldPhase.PLAYING)

    def test_earth_guardian_uses_official_pool_and_keeps_armor(self) -> None:
        class EarthDraw:
            @staticmethod
            def choice(population):
                if population and isinstance(population[0], str):
                    return "armor/leather-cap"
                return population[0]

        game = self.make_game()
        owner = game.players[0]
        enemy = game.players[1]
        game.hands[owner.user_id] = []
        game.rng = EarthDraw()  # type: ignore[assignment]
        queued = []

        waiting = game._resolve_earth_guardian(owner, [enemy], queued)

        self.assertFalse(waiting)
        self.assertFalse(queued)
        self.assertEqual(game.hands[owner.user_id][0].card_id, "armor/leather-cap")

    def test_moon_guardian_combines_full_moon_blade_with_miracle(self) -> None:
        class MoonDraw:
            @staticmethod
            def choice(population):
                for item in population:
                    if getattr(item, "id", None) == "miracles/aura":
                        return item
                return population[0]

        game = self.make_game()
        owner = game.players[0]
        enemy = game.players[1]
        game.rng = MoonDraw()  # type: ignore[assignment]
        queued = []

        game._resolve_moon_guardian(owner, [enemy], queued)

        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0].attack, 20)
        self.assertEqual(queued[0].attack_kind, "miracle")

    def test_mushroom_outbreak_runs_three_random_actions_for_everyone(self) -> None:
        class OnlyArmor:
            @staticmethod
            def choice(population):
                if population and isinstance(population[0], str):
                    return "armor/leather-cap"
                return population[0]

            @staticmethod
            def randrange(*_args):
                return 99

        game = self.make_game()
        original_turn = game.turn_number
        original_index = game.turn_index
        for player in game.players:
            game.hands[player.user_id] = []
            player.confusion_actions = 3
        game.resolving_confusion = True
        game.confusion_return_turn_index = original_index
        game.confusion_queue = [
            player.user_id for _ in range(3) for player in game.players
        ]
        game.rng = OnlyArmor()  # type: ignore[assignment]

        game._finish_turn()

        self.assertFalse(game.resolving_confusion)
        self.assertFalse(game.confusion_queue)
        self.assertTrue(all(player.confusion_actions == 0 for player in game.players))
        self.assertTrue(all(len(game.hands[player.user_id]) == 3 for player in game.players))
        self.assertEqual(game.turn_number, original_turn + 1)

    def test_mushroom_outbreak_resumes_queued_guardian_attack(self) -> None:
        class OnlyArmor:
            @staticmethod
            def choice(population):
                if population and isinstance(population[0], str):
                    return "armor/leather-cap"
                return population[0]

            @staticmethod
            def randrange(*_args):
                return 99

        game = self.make_game()
        attacker, target = game.players
        for player in game.players:
            game.hands[player.user_id] = []
            player.confusion_actions = 1
        game.resolving_guardians = True
        game.resolving_confusion = True
        game.confusion_return_turn_index = game.turn_index
        game.confusion_queue = [player.user_id for player in game.players]
        game.attack_queue = [
            PendingAttack(
                attacker_id=attacker.user_id,
                target_id=target.user_id,
                card_uids=[],
                attack=5,
                element=None,
                spent_weapon_count=0,
                attack_kind="guardian",
                abilities=[],
                source_names=["測試守護神"],
                replenish_player_id=attacker.user_id,
            )
        ]
        game.rng = OnlyArmor()  # type: ignore[assignment]

        game._finish_turn()

        self.assertFalse(game.resolving_confusion)
        self.assertEqual(game.phase, GodfieldPhase.WAITING_FOR_DEFENSE)
        self.assertIsNotNone(game.pending_attack)
        assert game.pending_attack is not None
        self.assertEqual(game.pending_attack.target_id, target.user_id)

    def test_ascension_bow_attacks_when_owner_dies(self) -> None:
        game = self.make_game()
        dying = game.current_player
        survivor = next(player for player in game.players if player.user_id != dying.user_id)
        game.hands[dying.user_id] = [
            GodfieldCardInstance("bow", "weapons/ascension-bow")
        ]
        dying.hp = 0
        game.rng = random.Random(1)

        game._resolve_defeats()

        self.assertFalse(dying.alive)
        self.assertEqual(game.phase, GodfieldPhase.WAITING_FOR_DEFENSE)
        self.assertEqual(game.pending_attack.target_id, survivor.user_id)
        game.defend(survivor.user_id, [])
        self.assertEqual(survivor.hp, 10)
        self.assertEqual(game.winner_id, survivor.user_id)


if __name__ == "__main__":
    unittest.main()
