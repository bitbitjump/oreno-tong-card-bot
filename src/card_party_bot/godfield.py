from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from functools import lru_cache
from importlib.resources import files
import json
import random
from typing import Any, Iterable


INITIAL_HP = 40
INITIAL_MP = 10
INITIAL_MONEY = 20
INITIAL_HAND_SIZE = 9
MIN_PLAYERS = 2
MAX_PLAYERS = 9
DEFAULT_END_TURN = 100


class GodfieldError(ValueError):
    pass


class GodfieldPhase(str, Enum):
    LOBBY = "lobby"
    PLAYING = "playing"
    WAITING_FOR_DEFENSE = "waiting_for_defense"
    WAITING_FOR_PURCHASE = "waiting_for_purchase"
    FINISHED = "finished"


@dataclass(frozen=True, slots=True)
class GodfieldCard:
    id: str
    name_zh_hant: str
    name_ja: str
    category: str
    image_name: str
    image_path: str
    image_source_url: str
    attack: int | None = None
    hit_rate: int = 0
    defense: int | None = None
    element: str | None = None
    price: int | None = None
    mp_cost: int | None = None
    gift_rate: int = 0
    ability: str | None = None
    ability_value: int | None = None
    curse: str | None = None
    guardian: str | None = None
    appearance_rate: int = 0
    guardian_attack_rate: int = 0
    is_plus_attack: bool = False

    @property
    def is_core_supported(self) -> bool:
        """Compatibility alias retained for the Discord adapter.

        The official rules build uses every normally gifted artifact.  Devil,
        guardian and phenomenon entries are event tables rather than hand
        cards, while discard/sacrifice are built-in actions with no gift rate.
        """

        return self.category in {
            "trade",
            "weapons",
            "armor",
            "sundries",
            "miracles",
        } and self.gift_rate > 0

    @property
    def image_file(self):
        return files("card_party_bot").joinpath("assets/godfield", self.image_path)


@dataclass(slots=True)
class GodfieldCardInstance:
    uid: str
    card_id: str
    perceived_card_id: str | None = None


@dataclass(slots=True)
class GodfieldPlayer:
    user_id: int
    name: str
    hp: int = INITIAL_HP
    mp: int = INITIAL_MP
    money: int = INITIAL_MONEY
    alive: bool = True
    curses: set[str] = field(default_factory=set)
    guardian: str | None = None
    learned_miracles: list[GodfieldCardInstance] = field(default_factory=list)
    confusion_actions: int = 0


@dataclass(slots=True)
class PendingAttack:
    attacker_id: int
    target_id: int
    card_uids: list[str]
    attack: int
    element: str | None
    spent_weapon_count: int
    attack_kind: str = "weapon"
    abilities: list[str] = field(default_factory=list)
    source_names: list[str] = field(default_factory=list)
    replenish_player_id: int | None = None
    curse: str | None = None


@dataclass(slots=True)
class PendingPurchase:
    buyer_id: int
    seller_id: int
    item_uid: str
    item_price: int


@dataclass(frozen=True, slots=True)
class GodfieldEvent:
    type: str
    text: str
    public: bool = True


@lru_cache(maxsize=1)
def load_catalog() -> dict[str, GodfieldCard]:
    raw = _catalog_payload()
    result: dict[str, GodfieldCard] = {}
    for item in raw["items"]:
        result[item["id"]] = GodfieldCard(
            id=item["id"],
            name_zh_hant=item["name_zh_hant"],
            name_ja=item["name_ja"],
            category=item["category"],
            image_name=item["imageName"],
            image_path=item["image_path"],
            image_source_url=item["image_source_url"],
            attack=_integer(item.get("atk")),
            hit_rate=int(item.get("hitRate", 0)),
            defense=_integer(item.get("def")),
            element=item.get("element"),
            price=_integer(item.get("price")),
            mp_cost=_integer(item.get("cost")),
            gift_rate=int(item.get("giftRate", 0)),
            ability=item.get("ability"),
            ability_value=_integer(item.get("abilityValue")),
            curse=item.get("curse"),
            guardian=item.get("guardian"),
            appearance_rate=int(item.get("appearanceRate", 0)),
            guardian_attack_rate=int(item.get("guardianAttackRate", 0)),
            is_plus_attack=bool(item.get("isPlusAtk", False)),
        )
    return result


@lru_cache(maxsize=1)
def _catalog_payload() -> dict[str, Any]:
    return json.loads(
        files("card_party_bot")
        .joinpath("assets/godfield/cards.json")
        .read_text(encoding="utf-8")
    )


def catalog_texts(language: str = "zh_hant") -> dict[str, Any]:
    key = "texts_zh_hant" if language == "zh_hant" else "texts_ja"
    return dict(_catalog_payload().get(key, {}))


def ability_text(card: GodfieldCard) -> str | None:
    if not card.ability:
        return None
    template = catalog_texts().get("abilities", {}).get(card.ability, card.ability)
    replacements = {
        "{{hp}}": str(card.ability_value or 0),
        "{{mp}}": str(card.ability_value or 0),
        "{{cp}}": str(card.ability_value or 0),
        "{{damage}}": str(card.ability_value or 0),
        "{{value}}": str(card.ability_value or 0),
        "{{element}}": catalog_texts().get("elementNames", {}).get(
            card.element, card.element or "無屬性"
        ),
        "{{curse}}": catalog_texts().get("curseNames", {}).get(
            card.curse, card.curse or ""
        ),
    }
    for needle, value in replacements.items():
        template = template.replace(needle, value)
    return template.replace("<br>", " ")


def _integer(value: Any) -> int | None:
    return int(value) if isinstance(value, (int, float)) else None


def catalog_cards(*, supported_only: bool = False) -> list[GodfieldCard]:
    cards = list(load_catalog().values())
    if supported_only:
        cards = [card for card in cards if card.is_core_supported]
    return cards


@lru_cache(maxsize=1)
def _core_draw_pool() -> tuple[str, ...]:
    pool: list[str] = []
    for card in catalog_cards(supported_only=True):
        pool.extend([card.id] * card.gift_rate)
    if not pool:
        raise RuntimeError("神界核心牌池為空。")
    return tuple(pool)


def can_defend(attack_element: str | None, armor_element: str | None) -> bool:
    if attack_element in {None, "darkness"}:
        return True
    if attack_element == "light":
        return False
    required = {
        "fire": "water",
        "water": "fire",
        "wood": "stone",
        "stone": "wood",
    }.get(attack_element)
    return armor_element in {required, "light"}


def combined_element(elements: Iterable[str | None]) -> str | None:
    values = {element for element in elements if element is not None}
    if not values:
        return None
    if len(values) == 1:
        return next(iter(values))
    non_light = values - {"light"}
    if "light" in values and len(non_light) == 1:
        return next(iter(non_light))
    return None


@dataclass(slots=True)
class GodfieldGame:
    host_id: int
    end_turn: int = DEFAULT_END_TURN
    players: list[GodfieldPlayer] = field(default_factory=list)
    hands: dict[int, list[GodfieldCardInstance]] = field(default_factory=dict)
    phase: GodfieldPhase = GodfieldPhase.LOBBY
    turn_index: int = 0
    turn_number: int = 1
    apocalypse_active: bool = False
    pending_attack: PendingAttack | None = None
    pending_purchase: PendingPurchase | None = None
    attack_queue: list[PendingAttack] = field(default_factory=list)
    resolving_guardians: bool = False
    resolving_confusion: bool = False
    confusion_queue: list[int] = field(default_factory=list)
    confusion_return_turn_index: int | None = None
    discard_pile: list[GodfieldCardInstance] = field(default_factory=list)
    winner_id: int | None = None
    version: int = 0
    next_instance: int = 1
    log: list[str] = field(default_factory=list)
    events: list[GodfieldEvent] = field(default_factory=list)
    rng: random.Random = field(default_factory=random.Random, repr=False)

    def __post_init__(self) -> None:
        if self.end_turn <= 0:
            raise GodfieldError("終末回合必須是正整數。")

    @property
    def current_player(self) -> GodfieldPlayer:
        if not self.players:
            raise GodfieldError("牌桌尚無玩家。")
        return self.players[self.turn_index]

    def player(self, user_id: int) -> GodfieldPlayer:
        for player in self.players:
            if player.user_id == user_id:
                return player
        raise GodfieldError("你不在這桌遊戲裡。")

    def add_player(self, user_id: int, name: str) -> None:
        if self.phase is not GodfieldPhase.LOBBY:
            raise GodfieldError("牌局已經開始。")
        if any(player.user_id == user_id for player in self.players):
            raise GodfieldError("你已經加入了。")
        if len(self.players) >= MAX_PLAYERS:
            raise GodfieldError(f"神界最多 {MAX_PLAYERS} 人。")
        self.players.append(GodfieldPlayer(user_id, name))

    def remove_player(self, user_id: int) -> None:
        if self.phase is not GodfieldPhase.LOBBY:
            raise GodfieldError("牌局已經開始。")
        if user_id == self.host_id:
            raise GodfieldError("房主不能離開；請關閉牌桌。")
        before = len(self.players)
        self.players = [player for player in self.players if player.user_id != user_id]
        if len(self.players) == before:
            raise GodfieldError("你不在這桌遊戲裡。")

    def set_end_turn(self, user_id: int, value: int) -> None:
        if user_id != self.host_id:
            raise GodfieldError("只有房主可以調整終末回合。")
        if self.phase is not GodfieldPhase.LOBBY:
            raise GodfieldError("開始確認後就不能修改終末回合。")
        if value <= 0:
            raise GodfieldError("終末回合必須是正整數。")
        self.end_turn = value
        self._changed()

    def start(self) -> list[GodfieldEvent]:
        if self.phase is not GodfieldPhase.LOBBY:
            raise GodfieldError("牌局已經開始。")
        if not MIN_PLAYERS <= len(self.players) <= MAX_PLAYERS:
            raise GodfieldError(f"神界需要 {MIN_PLAYERS}～{MAX_PLAYERS} 人。")
        self.rng.shuffle(self.players)
        self.hands = {player.user_id: [] for player in self.players}
        self.phase = GodfieldPhase.PLAYING
        self.turn_index = 0
        self.turn_number = 1
        self.apocalypse_active = False
        self.pending_attack = None
        self.attack_queue.clear()
        self.winner_id = None
        self.events.clear()
        for player in self.players:
            self._draw_cards(player.user_id, INITIAL_HAND_SIZE)
        self._start_turn()
        self._changed()
        return list(self.events)

    def hand(self, user_id: int) -> list[GodfieldCardInstance]:
        self.player(user_id)
        return list(self.hands.get(user_id, []))

    def usable_cards(self, user_id: int) -> list[GodfieldCardInstance]:
        player = self.player(user_id)
        return list(self.hands.get(user_id, [])) + list(player.learned_miracles)

    def definition(self, instance: GodfieldCardInstance) -> GodfieldCard:
        return load_catalog()[instance.card_id]

    def visible_definition(
        self, user_id: int, instance: GodfieldCardInstance
    ) -> GodfieldCard:
        """Return what the owner sees; dream may disguise newly received items."""

        self.player(user_id)
        return load_catalog()[instance.perceived_card_id or instance.card_id]

    def play_attack(
        self, user_id: int, card_uids: list[str], target_id: int
    ) -> list[GodfieldEvent]:
        self._require_turn(user_id)
        if self.phase is not GodfieldPhase.PLAYING:
            raise GodfieldError("目前不能發動攻擊。")
        target = self.player(target_id)
        if not target.alive:
            raise GodfieldError("不能攻擊已昇天的玩家。")
        instances = self._instances(user_id, card_uids, include_learned=True)
        if not instances:
            raise GodfieldError("至少要選擇一件攻擊神器。")
        cards = [self.definition(instance) for instance in instances]
        attack_support = {"setElement", "doubleAtk", "attackEveryEnemy", "cutCost"}
        if any(
            card.category not in {"weapons", "armor", "sundries", "miracles"}
            or (
                card.attack is None
                and card.ability not in attack_support | {"atkBy2xMP"}
            )
            for card in cards
        ):
            raise GodfieldError("攻擊組合中包含不能用於攻擊的神器。")
        primary = [
            card
            for card in cards
            if not card.is_plus_attack
            and (card.attack is not None or card.ability == "atkBy2xMP")
        ]
        if len(primary) != 1:
            raise GodfieldError("每次攻擊需要恰好一件主攻擊神器。")
        cut_cost = any(card.ability == "cutCost" for card in cards)
        miracle_cost = sum(card.mp_cost or 0 for card in cards if card.category == "miracles")
        if cut_cost:
            miracle_cost = 0
        actor = self.player(user_id)
        if actor.mp < miracle_cost:
            raise GodfieldError(f"MP 不足；這次需要 {miracle_cost} MP。")
        actor.mp -= miracle_cost
        spent_instances = [
            instance
            for instance, card in zip(instances, cards, strict=True)
            if card.category != "miracles"
        ]
        newly_learned = []
        for instance, card in zip(instances, cards, strict=True):
            if card.category != "miracles":
                continue
            if instance in self.hands[user_id]:
                self.hands[user_id].remove(instance)
                actor.learned_miracles.append(instance)
                newly_learned.append(instance)
        self._consume(user_id, spent_instances)
        attack = sum(card.attack or 0 for card in cards)
        if primary[0].ability == "atkBy2xMP":
            attack += actor.mp * 2
            actor.mp = 0
        if any(card.ability == "doubleAtk" for card in cards):
            attack *= 2
        forced_element = next(
            (card.element for card in reversed(cards) if card.ability == "setElement"),
            None,
        )
        element = forced_element or combined_element(card.element for card in cards)
        attack_kind = "miracle" if primary[0].category == "miracles" else "weapon"
        abilities = [card.ability for card in cards if card.ability]
        primary_card = primary[0]
        targets: list[GodfieldPlayer]
        is_area = primary_card.hit_rate > 0 or "attackEveryEnemy" in abilities
        danger_holder = next(
            (
                player
                for player in self.players
                if player.alive
                and any(
                    self.definition(instance).ability == "attractDanger"
                    for instance in self.hands.get(player.user_id, [])
                )
            ),
            None,
        )
        if "danger" in abilities and danger_holder is not None:
            targets = [danger_holder]
            attack = 99
            is_area = False
        elif "danger" in abilities:
            targets = [self.rng.choice([player for player in self.players if player.alive])]
            is_area = False
        elif is_area:
            targets = [player for player in self.players if player.alive and player.user_id != user_id]
        else:
            targets = [target]
            if "fog" in actor.curses and target_id != user_id:
                targets = [
                    self.rng.choice(
                        [player for player in self.players if player.alive and player.user_id != user_id]
                    )
                ]
        repetitions = 2 if "attackTwice" in abilities else 1
        queue: list[PendingAttack] = []
        names = [card.name_zh_hant for card in cards]
        for _ in range(repetitions):
            for candidate in targets:
                forced_hit = "darkcloud" in candidate.curses
                hit_rate = primary_card.hit_rate
                if hit_rate and not forced_hit and self.rng.randrange(100) >= hit_rate:
                    self._event("ATTACK_MISSED", f"{actor.name} 對 {candidate.name} 的攻擊未命中。")
                    continue
                queue.append(
                    PendingAttack(
                        attacker_id=user_id,
                        target_id=candidate.user_id,
                        card_uids=list(card_uids),
                        attack=attack,
                        element=element,
                        spent_weapon_count=len(spent_instances) + len(newly_learned),
                        attack_kind=attack_kind,
                        abilities=list(abilities),
                        source_names=names,
                        replenish_player_id=user_id,
                        curse=next((card.curse for card in cards if card.curse), None),
                    )
                )
        self.attack_queue = queue[1:]
        self.pending_attack = queue[0] if queue else None
        if self.pending_attack is None:
            self._draw_cards(user_id, len(spent_instances) + len(newly_learned))
            self._finish_turn()
            self._changed()
            return list(self.events)
        self.phase = GodfieldPhase.WAITING_FOR_DEFENSE
        joined_names = "＋".join(names)
        target_text = "所有敵人" if is_area else self.player(self.pending_attack.target_id).name
        self._event("CARD_PLAYED", f"{actor.name} 使用 {joined_names} 攻擊 {target_text}（攻擊 {attack}）。")
        self._changed()
        return list(self.events)

    def defend(self, user_id: int, card_uids: list[str]) -> list[GodfieldEvent]:
        if self.phase is not GodfieldPhase.WAITING_FOR_DEFENSE or self.pending_attack is None:
            raise GodfieldError("目前沒有等待你防禦的攻擊。")
        pending = self.pending_attack
        if user_id != pending.target_id:
            raise GodfieldError("只有被攻擊的玩家可以選擇防禦。")
        self.events.clear()
        instances = self._instances(user_id, card_uids, include_learned=True)
        cards = [self.definition(instance) for instance in instances]
        target = self.player(user_id)
        if "flash" in target.curses and len(cards) > 1:
            raise GodfieldError("中閃光時一次只能使用一件防禦神器。")
        filter_element = any(card.ability == "filterAtkElement" for card in cards)
        defense_element = None if filter_element else pending.element
        special = {
            "filterAtkElement",
            "bounceWeapon",
            "reflectWeapon",
            "blockWeapon",
            "bounceMiracle",
            "reflectMiracle",
            "blockMiracle",
            "reflectAnything",
            "counterAtk",
            "counter2xAtk",
            "counterBoost2xMP",
            "counterTakeCP",
            "counterCurse",
            "cutCost",
        }
        if any(card.defense is None and card.ability not in special for card in cards):
            raise GodfieldError("選到不能用於這次防禦的神器。")
        if any(
            card.defense is not None and not can_defend(defense_element, card.element)
            for card in cards
        ):
            raise GodfieldError("選擇的防具屬性無法防禦這次攻擊。")
        if any(
            card.ability in {"bounceWeapon", "reflectWeapon", "blockWeapon"}
            and (pending.attack_kind != "weapon" or defense_element is not None)
            for card in cards
        ):
            raise GodfieldError("這個效果只能回應無屬性武器攻擊。")
        if any(
            card.ability in {"bounceMiracle", "reflectMiracle", "blockMiracle"}
            and pending.attack_kind != "miracle"
            for card in cards
        ):
            raise GodfieldError("這個效果只能回應奇蹟攻擊。")
        cut_cost = any(card.ability == "cutCost" for card in cards)
        miracle_cost = sum(card.mp_cost or 0 for card in cards if card.category == "miracles")
        if cut_cost:
            miracle_cost = 0
        if target.mp < miracle_cost:
            raise GodfieldError(f"MP 不足；這次防禦需要 {miracle_cost} MP。")
        target.mp -= miracle_cost
        newly_learned = []
        spent = []
        for instance, card in zip(instances, cards, strict=True):
            if card.category == "miracles":
                if instance in self.hands[user_id]:
                    self.hands[user_id].remove(instance)
                    target.learned_miracles.append(instance)
                    newly_learned.append(instance)
            else:
                spent.append(instance)
        self._consume(user_id, spent)
        defense = sum(card.defense or 0 for card in cards)
        abilities = {card.ability for card in cards if card.ability}
        replacement_count = len(spent) + len(newly_learned)
        if "blockWeapon" in abilities or "blockMiracle" in abilities:
            self._event("ATTACK_BLOCKED", f"{target.name} 阻止了這次攻擊。")
            self._complete_defense(pending, user_id, replacement_count)
            self._changed()
            return list(self.events)
        if "reflectAnything" in abilities or "reflectWeapon" in abilities or "reflectMiracle" in abilities:
            pending.target_id = pending.attacker_id
            pending.attacker_id = user_id
            self._draw_cards(user_id, replacement_count)
            self._event("ATTACK_REFLECTED", f"{target.name} 反射了這次攻擊。")
            self.phase = GodfieldPhase.WAITING_FOR_DEFENSE
            self._changed()
            return list(self.events)
        if "bounceWeapon" in abilities or "bounceMiracle" in abilities:
            candidates = [player for player in self.players if player.alive and player.user_id != user_id]
            bounced = self.rng.choice(candidates)
            pending.target_id = bounced.user_id
            pending.attacker_id = user_id
            self._draw_cards(user_id, replacement_count)
            self._event("ATTACK_BOUNCED", f"{target.name} 亂彈攻擊，改為飛向 {bounced.name}。")
            self.phase = GodfieldPhase.WAITING_FOR_DEFENSE
            self._changed()
            return list(self.events)
        damage = max(0, pending.attack - defense)
        if pending.element == "darkness" and damage > 0:
            target.hp = 0
        else:
            target.hp = max(0, target.hp - damage)
        if cards:
            self._event("DEFENSE_PLAYED", f"{target.name} 使用 {len(cards)} 張防具，共防禦 {defense}。")
        else:
            self._event("DEFENSE_PLAYED", f"{target.name} 不使用防具。")
        self._event("DAMAGE_DEALT", f"{target.name} 受到 {damage} 點傷害，剩餘 HP {target.hp}。")
        if damage > 0:
            if "absorbHP" in pending.abilities:
                attacker = self.player(pending.attacker_id)
                attacker.hp = min(99, attacker.hp + damage)
                self._event("RESOURCE_CHANGED", f"{attacker.name} 吸收 {damage} HP。")
            if "dealSameDamage" in pending.abilities:
                attacker = self.player(pending.attacker_id)
                attacker.hp = max(0, attacker.hp - damage)
                self._event("DAMAGE_DEALT", f"{attacker.name} 同時受到 {damage} 點傷害。")
            curse = pending.curse or next(
                (
                    self.definition(instance).curse
                    for instance in self._instances_from_ids(pending.card_uids)
                    if self.definition(instance).ability == "addCurseOnDamage"
                ),
                None,
            )
            if curse:
                self._add_curse(target, curse)
            if target.guardian and self.rng.randrange(100) < 10:
                guardian = target.guardian
                target.guardian = None
                label = catalog_texts().get("guardianNames", {}).get(guardian, guardian)
                self._event("GUARDIAN_LEFT", f"{target.name} 的{label}離開了。")
        attacker = self.player(pending.attacker_id)
        if damage > 0:
            for card in cards:
                if card.ability == "counterAtk" and self.rng.randrange(100) < (card.hit_rate or 100):
                    attacker.hp = max(0, attacker.hp - damage)
                    self._event("COUNTER", f"{target.name} 反擊 {damage} 點傷害。")
                elif card.ability == "counter2xAtk":
                    attacker.hp = max(0, attacker.hp - damage * 2)
                    self._event("COUNTER", f"{target.name} 反擊 {damage * 2} 點傷害。")
                elif card.ability == "counterBoost2xMP":
                    target.mp = min(99, target.mp + damage * 2)
                elif card.ability == "counterTakeCP":
                    stolen = min(damage, attacker.money)
                    attacker.money -= stolen
                    target.money = min(99, target.money + stolen)
                elif card.ability == "counterCurse" and card.curse:
                    self._add_curse(attacker, card.curse)
        for card in cards:
            if card.ability in {"selfCurse", "selfCurseAndRedraw"} and card.curse:
                self._add_curse(target, card.curse)
                if card.ability == "selfCurseAndRedraw":
                    removed = list(self.hands[target.user_id])
                    self._consume(target.user_id, removed)
                    self._draw_cards(target.user_id, len(removed))
        self._complete_defense(pending, user_id, replacement_count)
        self._changed()
        return list(self.events)

    def _complete_defense(
        self, pending: PendingAttack, defender_id: int, replacement_count: int
    ) -> None:
        self._draw_cards(defender_id, replacement_count)
        if self.attack_queue:
            self.pending_attack = self.attack_queue.pop(0)
        else:
            replenish_player = pending.replenish_player_id or pending.attacker_id
            self._draw_cards(replenish_player, pending.spent_weapon_count)
            self.pending_attack = None
        self._resolve_defeats()
        if self.phase is not GodfieldPhase.FINISHED and self.pending_attack is None:
            self._finish_turn()
        elif self.phase is not GodfieldPhase.FINISHED:
            self.phase = GodfieldPhase.WAITING_FOR_DEFENSE

    def use_item(
        self, user_id: int, card_uid: str, target_id: int | None = None
    ) -> list[GodfieldEvent]:
        self._require_turn(user_id)
        instance = self._instances(user_id, [card_uid], include_learned=True)[0]
        card = self.definition(instance)
        if card.category not in {"trade", "sundries", "miracles"}:
            raise GodfieldError("這件神器不是可主動使用的雜貨、交易或奇蹟。")
        actor = self.player(user_id)
        target = self.player(target_id) if target_id is not None else actor
        if "fog" in actor.curses and target.user_id != actor.user_id:
            target = self.rng.choice(
                [
                    player
                    for player in self.players
                    if player.alive and player.user_id != actor.user_id
                ]
            )
        if not target.alive:
            raise GodfieldError("不能對已昇天的預言者使用神器。")
        newly_learned = False
        if card.category == "miracles":
            cost = card.mp_cost or 0
            if actor.mp < cost:
                raise GodfieldError(f"MP 不足；需要 {cost} MP。")
            actor.mp -= cost
            if instance in self.hands[user_id]:
                self.hands[user_id].remove(instance)
                actor.learned_miracles.append(instance)
                newly_learned = True
        ability = card.ability
        value = card.ability_value or 0
        result: str
        if ability == "boostHP":
            target.hp = min(99, target.hp + value)
            result = f"{target.name} 的 HP 變成 {target.hp}"
        elif ability in {"boostMP", "boostMPAndAddCurse"}:
            target.mp = min(99, target.mp + value)
            if ability == "boostMPAndAddCurse" and card.curse:
                self._add_curse(target, card.curse)
            result = f"{target.name} 的 MP 變成 {target.mp}"
        elif ability == "boostCP":
            target.money = min(99, target.money + value)
            result = f"{target.name} 的金錢變成 {target.money}"
        elif ability == "boostHPOrDealDamage":
            if self.rng.randrange(2) == 0:
                target.hp = min(99, target.hp + value)
                result = f"{target.name} 的 HP +{value}"
            else:
                target.hp = max(0, target.hp - value)
                result = f"{target.name} 受到 {value} 點傷害"
        elif ability == "addCurse" and card.curse:
            self._add_curse(target, card.curse)
            result = f"{target.name} 得到災禍"
        elif ability in {"removeMildCurses", "removeAllCurses"}:
            removable = (
                {"cold", "fever", "fog", "flash"}
                if ability == "removeMildCurses"
                else set(target.curses)
            )
            removed = target.curses & removable
            target.curses.difference_update(removable)
            if "dream" in removed:
                for held in self.hands[target.user_id]:
                    held.perceived_card_id = None
            result = f"{target.name} 驅散了 {len(removed)} 種災禍"
        elif ability == "setGuardian":
            self._assign_guardian(target, card.guardian)
            result = f"{target.name} 召喚了守護神"
        elif ability == "removeItems":
            removed = self._remove_random_hand_cards(target.user_id, 3)
            result = f"{target.name} 失去 {len(removed)} 件神器"
        elif ability == "removeUsedMiracles":
            count = min(2, len(target.learned_miracles))
            removed = self.rng.sample(target.learned_miracles, count)
            for miracle in removed:
                target.learned_miracles.remove(miracle)
                self.discard_pile.append(miracle)
            result = f"{target.name} 失去 {len(removed)} 個已觸發的奇蹟"
        elif ability == "callPhenomenon":
            result = self._resolve_phenomenon(actor)
        elif ability in {"exchange", "sell", "buy"}:
            raise GodfieldError("這張交易牌需要先完成專用選擇流程。")
        else:
            raise GodfieldError("這件神器不能單獨主動使用。")
        spent = card.category != "miracles"
        if spent:
            self._consume(user_id, [instance])
            self._draw_cards(user_id, 1)
        elif newly_learned:
            self._draw_cards(user_id, 1)
        self._event("RESOURCE_CHANGED", f"{actor.name} 使用 {card.name_zh_hant}，{result}。")
        self._resolve_defeats()
        if self.phase is GodfieldPhase.FINISHED:
            self._changed()
            return list(self.events)
        self._finish_turn()
        self._changed()
        return list(self.events)

    def exchange_resources(self, user_id: int, *, hp: int, mp: int, money: int) -> list[GodfieldEvent]:
        self._require_turn(user_id)
        actor = self.player(user_id)
        if any(value < 0 or value > 99 for value in (hp, mp, money)):
            raise GodfieldError("HP、MP 與金錢都必須介於 0～99。")
        if hp + mp + money != actor.hp + actor.mp + actor.money:
            raise GodfieldError("找換前後的資源總數必須相同。")
        trade = next(
            (
                instance
                for instance in self.hands[user_id]
                if self.definition(instance).ability == "exchange"
            ),
            None,
        )
        if trade is None:
            raise GodfieldError("你沒有「找換」。")
        actor.hp, actor.mp, actor.money = hp, mp, money
        self._consume(user_id, [trade])
        self._draw_cards(user_id, 1)
        self._event("RESOURCE_CHANGED", f"{actor.name} 完成找換：HP {hp}／MP {mp}／金錢 {money}。")
        self._resolve_defeats()
        if self.phase is not GodfieldPhase.FINISHED:
            self._finish_turn()
        self._changed()
        return list(self.events)

    def discard_or_sacrifice(
        self, user_id: int, card_uid: str
    ) -> list[GodfieldEvent]:
        """Use the built-in discard action, which becomes sacrifice at apocalypse."""

        self._require_turn(user_id)
        instance = self._instances(user_id, [card_uid])[0]
        card = self.definition(instance)
        if card.category == "weapons" or card.ability in {"revive", "attractDanger"}:
            raise GodfieldError("武器、太陽護身與危險的缽不能捨棄或犧牲。")
        self._consume(user_id, [instance])
        if self.apocalypse_active:
            self._draw_cards(user_id, 1)
            action = "犧牲"
        else:
            action = "捨棄"
        self._event("DISCARD", f"{self.player(user_id).name} {action}了 {card.name_zh_hant}。")
        self._finish_turn()
        self._changed()
        return list(self.events)

    def sell_item(
        self, user_id: int, item_uid: str, target_id: int
    ) -> list[GodfieldEvent]:
        """Force-sell one held artifact, paying money, then MP, then HP."""

        self._require_turn(user_id)
        actor = self.player(user_id)
        target = self.player(target_id)
        if target_id == user_id or not target.alive:
            raise GodfieldError("請選擇一名仍在場的敵人。")
        item = self._instances(user_id, [item_uid])[0]
        card = self.definition(item)
        if card.ability == "sell":
            raise GodfieldError("不能把本次使用的「賣」當成商品。")
        sell = next(
            (
                instance
                for instance in self.hands[user_id]
                if self.definition(instance).ability == "sell" and instance.uid != item_uid
            ),
            None,
        )
        if sell is None:
            raise GodfieldError("你沒有可用的「賣」。")
        price = card.price or 0
        remaining = price
        paid_money = min(target.money, remaining)
        target.money -= paid_money
        remaining -= paid_money
        paid_mp = min(target.mp, remaining)
        target.mp -= paid_mp
        remaining -= paid_mp
        target.hp = max(0, target.hp - remaining)
        actor.money = min(99, actor.money + price)
        self.hands[user_id].remove(item)
        self._apply_dream_perception(target, item)
        self.hands[target_id].append(item)
        self._consume(user_id, [sell])
        self._draw_cards(user_id, 1)
        self._event(
            "ITEM_SOLD",
            f"{actor.name} 以 ${price} 強制把 {card.name_zh_hant} 賣給 {target.name}。",
        )
        self._resolve_defeats()
        if self.phase is not GodfieldPhase.FINISHED:
            self._finish_turn()
        self._changed()
        return list(self.events)

    def offer_purchase(self, user_id: int, target_id: int) -> list[GodfieldEvent]:
        """Reveal a random artifact from an opponent and wait for buy/decline."""

        self._require_turn(user_id)
        actor = self.player(user_id)
        seller = self.player(target_id)
        if target_id == user_id or not seller.alive:
            raise GodfieldError("請選擇一名仍在場的敵人。")
        buy = next(
            (
                instance
                for instance in self.hands[user_id]
                if self.definition(instance).ability == "buy"
            ),
            None,
        )
        if buy is None:
            raise GodfieldError("你沒有可用的「買」。")
        candidates = list(self.hands[target_id])
        self._consume(user_id, [buy])
        self._draw_cards(user_id, 1)
        if not candidates:
            self._event("PURCHASE_EMPTY", f"{seller.name} 沒有可供購買的神器。")
            self._finish_turn()
            self._changed()
            return list(self.events)
        item = self.rng.choice(candidates)
        card = self.definition(item)
        price = card.price or 0
        if actor.money < price:
            self._event(
                "PURCHASE_POOR",
                f"抽中 {seller.name} 的 {card.name_zh_hant}（${price}），但 {actor.name} 的金錢不足。",
            )
            self._finish_turn()
            self._changed()
            return list(self.events)
        self.pending_purchase = PendingPurchase(user_id, target_id, item.uid, price)
        self.phase = GodfieldPhase.WAITING_FOR_PURCHASE
        self._event(
            "PURCHASE_OFFERED",
            f"{actor.name} 抽中 {seller.name} 的 {card.name_zh_hant}（${price}），等待決定是否購買。",
        )
        self._changed()
        return list(self.events)

    def resolve_purchase(self, user_id: int, *, accept: bool) -> list[GodfieldEvent]:
        if self.phase is not GodfieldPhase.WAITING_FOR_PURCHASE or self.pending_purchase is None:
            raise GodfieldError("目前沒有等待決定的購買。")
        pending = self.pending_purchase
        if user_id != pending.buyer_id:
            raise GodfieldError("只有發動「買」的玩家能決定。")
        self.events.clear()
        buyer = self.player(pending.buyer_id)
        seller = self.player(pending.seller_id)
        item = next(
            (
                instance
                for instance in self.hands[pending.seller_id]
                if instance.uid == pending.item_uid
            ),
            None,
        )
        if item is None:
            raise GodfieldError("這件神器已不在賣家手上。")
        card = self.definition(item)
        if accept:
            if buyer.money < pending.item_price:
                raise GodfieldError("你的金錢已不足，無法購買。")
            buyer.money -= pending.item_price
            seller.money = min(99, seller.money + pending.item_price)
            self.hands[pending.seller_id].remove(item)
            self._apply_dream_perception(buyer, item)
            self.hands[pending.buyer_id].append(item)
            text = f"{buyer.name} 以 ${pending.item_price} 買下 {card.name_zh_hant}。"
        else:
            text = f"{buyer.name} 放棄購買 {card.name_zh_hant}。"
        self.pending_purchase = None
        self._event("PURCHASE_RESOLVED", text)
        if self.resolving_guardians and self.attack_queue:
            self.pending_attack = self.attack_queue.pop(0)
            self.phase = GodfieldPhase.WAITING_FOR_DEFENSE
        else:
            self.phase = GodfieldPhase.PLAYING
            self._finish_turn()
        self._changed()
        return list(self.events)

    def pray(self, user_id: int) -> list[GodfieldEvent]:
        self._require_turn(user_id)
        usable_attack = False
        player = self.player(user_id)
        for instance in self.hands[user_id]:
            card = self.definition(instance)
            if (
                card.is_core_supported
                and card.category in {"weapons", "miracles"}
                and card.attack is not None
                and not card.is_plus_attack
                and player.mp >= (card.mp_cost or 0)
            ):
                usable_attack = True
                break
        if usable_attack:
            raise GodfieldError("手上仍有可用的主武器或攻擊奇蹟，現在不能祈禱。")
        self._draw_cards(user_id, 1)
        self._event("CARD_DRAWN", f"{player.name} 祈禱並取得 1 件神器。")
        self._finish_turn()
        self._changed()
        return list(self.events)

    def _require_turn(self, user_id: int) -> None:
        if self.phase is not GodfieldPhase.PLAYING:
            raise GodfieldError("現在不是一般行動階段。")
        if self.current_player.user_id != user_id:
            raise GodfieldError("還沒輪到你。")
        if not self.current_player.alive:
            raise GodfieldError("你已經昇天。")
        self.events.clear()

    def _instances(
        self, user_id: int, uids: list[str], *, include_learned: bool = False
    ) -> list[GodfieldCardInstance]:
        if len(set(uids)) != len(uids):
            raise GodfieldError("同一張牌不能重複選擇。")
        candidates = list(self.hands.get(user_id, []))
        if include_learned:
            candidates += list(self.player(user_id).learned_miracles)
        by_uid = {instance.uid: instance for instance in candidates}
        try:
            return [by_uid[uid] for uid in uids]
        except KeyError as error:
            raise GodfieldError("選到的牌已不在你的手上。") from error

    def _instances_from_ids(self, uids: list[str]) -> list[GodfieldCardInstance]:
        wanted = set(uids)
        result: list[GodfieldCardInstance] = []
        for hand in self.hands.values():
            result.extend(instance for instance in hand if instance.uid in wanted)
        for player in self.players:
            result.extend(
                instance for instance in player.learned_miracles if instance.uid in wanted
            )
        result.extend(instance for instance in self.discard_pile if instance.uid in wanted)
        return result

    def _consume(self, user_id: int, instances: list[GodfieldCardInstance]) -> None:
        spent = {instance.uid for instance in instances}
        self.hands[user_id] = [
            instance for instance in self.hands[user_id] if instance.uid not in spent
        ]
        self.discard_pile.extend(instances)

    def _remove_random_hand_cards(
        self, user_id: int, count: int
    ) -> list[GodfieldCardInstance]:
        hand = self.hands[user_id]
        removable = [
            instance
            for instance in hand
            if self.definition(instance).ability not in {"revive", "attractDanger"}
        ]
        removed = self.rng.sample(removable, min(count, len(removable)))
        self._consume(user_id, removed)
        return removed

    def _assign_guardian(
        self, player: GodfieldPlayer, preferred: str | None = None
    ) -> None:
        guardians = [
            "mars",
            "mercury",
            "jupiter",
            "saturn",
            "uranus",
            "pluto",
            "neptune",
            "venus",
            "earth",
            "moon",
        ]
        occupied = {
            candidate.guardian
            for candidate in self.players
            if candidate.user_id != player.user_id and candidate.guardian
        }
        available = [guardian for guardian in guardians if guardian not in occupied]
        if preferred in available:
            player.guardian = preferred
        elif available:
            player.guardian = self.rng.choice(available)
        else:
            player.guardian = self.rng.choice(guardians)

    def _resolve_phenomenon(self, actor: GodfieldPlayer) -> str:
        phenomenon = self.rng.choice(
            [card for card in catalog_cards() if card.category == "phenomena"]
        )
        ability = phenomenon.ability
        if ability == "setCurseOfEverybody" and phenomenon.curse:
            for player in self.players:
                if player.alive:
                    self._add_curse(player, phenomenon.curse)
        elif ability == "confuseEverybody":
            living = [player for player in self.players if player.alive]
            for player in living:
                player.confusion_actions += 3
            if not self.resolving_confusion:
                self.confusion_return_turn_index = self.turn_index
            self.resolving_confusion = True
            for _ in range(3):
                self.confusion_queue.extend(player.user_id for player in living)
        elif ability == "setHPOfEverybody":
            for player in self.players:
                if player.alive:
                    player.hp = phenomenon.ability_value or 0
        elif ability == "attackSomebody":
            target = self.rng.choice([player for player in self.players if player.alive])
            target.hp = max(0, target.hp - (phenomenon.attack or 0))
        elif phenomenon.attack is not None:
            for player in self.players:
                if not player.alive:
                    continue
                if phenomenon.hit_rate and self.rng.randrange(100) >= phenomenon.hit_rate:
                    continue
                damage = phenomenon.attack
                if phenomenon.element == "darkness" and damage > 0:
                    player.hp = 0
                else:
                    player.hp = max(0, player.hp - damage)
        elif ability == "boostHP":
            for player in self.players:
                if player.alive:
                    player.hp = min(99, player.hp + (phenomenon.ability_value or 0))
        elif ability == "collectCPOfEverybody":
            total = sum(player.money for player in self.players if player.alive)
            for player in self.players:
                player.money = 0
            recipient = self.rng.choice([player for player in self.players if player.alive])
            recipient.money = min(99, total)
        elif ability == "shuffleItemsOfEverybody":
            living = [player for player in self.players if player.alive]
            cards = [instance for player in living for instance in self.hands[player.user_id]]
            counts = [len(self.hands[player.user_id]) for player in living]
            self.rng.shuffle(cards)
            offset = 0
            for player, count in zip(living, counts, strict=True):
                self.hands[player.user_id] = cards[offset : offset + count]
                offset += count
        elif ability == "setGuardianOfEverybody":
            for player in self.players:
                if player.alive:
                    self._assign_guardian(player)
        self._event("PHENOMENON", f"引發超常現象：{phenomenon.name_zh_hant}。")
        return f"引發 {phenomenon.name_zh_hant}"

    def _draw_cards(self, user_id: int, count: int) -> None:
        for _ in range(count):
            if self.phase is GodfieldPhase.FINISHED:
                return
            apocalypse_roll = self.rng.randrange(100) if self.apocalypse_active else 100
            if apocalypse_roll < 25:
                self._resolve_apocalypse_event(user_id, apocalypse_roll)
                self._resolve_defeats()
                continue
            card_id = self.rng.choice(_core_draw_pool())
            instance = GodfieldCardInstance(f"gf-{self.next_instance}", card_id)
            self._apply_dream_perception(self.player(user_id), instance)
            self.next_instance += 1
            hand = self.hands[user_id]
            hand.append(instance)

    def _resolve_apocalypse_event(self, user_id: int, roll: int) -> None:
        player = self.player(user_id)
        if roll < 7:
            player.hp = max(0, player.hp - 10)
            text = f"小惡魔出現，{player.name} 受到 10 點傷害。"
        elif roll < 12:
            player.hp = max(0, player.hp - 20)
            text = f"中惡魔出現，{player.name} 受到 20 點傷害。"
        elif roll < 15:
            player.hp = max(0, player.hp - 30)
            text = f"大惡魔出現，{player.name} 受到 30 點傷害。"
        elif roll < 20:
            removable: list[tuple[str, GodfieldCardInstance]] = [
                ("hand", instance) for instance in self.hands[user_id]
            ] + [
                ("miracle", instance)
                for instance in player.learned_miracles
            ]
            removed = self.rng.sample(removable, min(2, len(removable)))
            for source, instance in removed:
                if source == "hand":
                    self._consume(user_id, [instance])
                else:
                    player.learned_miracles.remove(instance)
                    self.discard_pile.append(instance)
            text = f"惡作劇人出現，{player.name} 隨機失去 {len(removed)} 件神器。"
        else:
            resource = self.rng.choice(("hp", "mp", "money"))
            setattr(player, resource, min(99, getattr(player, resource) + 10))
            label = {"hp": "HP", "mp": "MP", "money": "金錢"}[resource]
            text = f"恩惠妖精出現，{player.name} 的{label}增加 10。"
        self._event("APOCALYPSE_EVENT_ROLLED", text)

    def _apply_dream_perception(
        self,
        player: GodfieldPlayer,
        instance: GodfieldCardInstance,
        *,
        publicly_revealed: bool = False,
    ) -> None:
        instance.perceived_card_id = None
        if (
            publicly_revealed
            or "dream" not in player.curses
            or self.rng.randrange(2) != 0
        ):
            return
        alternatives = [
            candidate for candidate in _core_draw_pool() if candidate != instance.card_id
        ]
        instance.perceived_card_id = self.rng.choice(alternatives)

    def _resolve_defeats(self) -> None:
        death_attacks: list[PendingAttack] = []
        for player in self.players:
            if player.alive and player.hp <= 0:
                amulet = next(
                    (
                        instance
                        for instance in self.hands.get(player.user_id, [])
                        if self.definition(instance).ability == "revive"
                    ),
                    None,
                )
                if amulet is not None:
                    value = self.definition(amulet).ability_value or 10
                    self._consume(player.user_id, [amulet])
                    player.hp = value
                    self._event("PLAYER_REVIVED", f"{player.name} 因太陽護身恢復 {value} HP。")
                    self._draw_cards(player.user_id, 1)
                    continue
                player.alive = False
                self._event("PLAYER_DEFEATED", f"{player.name} 昇天了。")
                bow = next(
                    (
                        instance
                        for instance in self.hands.get(player.user_id, [])
                        if self.definition(instance).ability == "attackDyingly"
                    ),
                    None,
                )
                if bow is not None:
                    bow_card = self.definition(bow)
                    self._consume(player.user_id, [bow])
                    for target in self.players:
                        if not target.alive or target.user_id == player.user_id:
                            continue
                        if (
                            "darkcloud" not in target.curses
                            and self.rng.randrange(100) >= 75
                        ):
                            continue
                        death_attacks.append(
                            PendingAttack(
                                attacker_id=player.user_id,
                                target_id=target.user_id,
                                card_uids=[bow.uid],
                                attack=bow_card.ability_value or 30,
                                element=bow_card.element,
                                spent_weapon_count=0,
                                attack_kind="weapon",
                                abilities=[],
                                source_names=[bow_card.name_zh_hant],
                                replenish_player_id=player.user_id,
                            )
                        )
                    self._event(
                        "DYING_ATTACK",
                        f"{player.name} 昇天時發動 {bow_card.name_zh_hant}。",
                    )
        if death_attacks:
            self.attack_queue.extend(death_attacks)
            if self.pending_attack is None:
                self.pending_attack = self.attack_queue.pop(0)
            self.phase = GodfieldPhase.WAITING_FOR_DEFENSE
            return
        alive = [player for player in self.players if player.alive]
        if not alive:
            self.winner_id = None
            self.phase = GodfieldPhase.FINISHED
            self._event("GAME_FINISHED", "所有預言者同時昇天，本局平局。")
            return
        if len(alive) == 1:
            self.winner_id = alive[0].user_id
            self.phase = GodfieldPhase.FINISHED
            self._event("GAME_FINISHED", f"{alive[0].name} 成為最後存活的預言者，獲得勝利！")

    def _finish_turn(self) -> None:
        if self.resolving_confusion:
            self._continue_confusion()
            return
        actor = self.current_player
        if not self.resolving_guardians:
            disease = next(
                (
                    curse
                    for curse in ("heaven", "hell", "fever", "cold")
                    if curse in actor.curses
                ),
                None,
            )
            if disease == "heaven":
                actor.hp = min(99, actor.hp + 5)
                self._event("CURSE_TICK", f"{actor.name} 的天國病發作，HP +5。")
            elif disease is not None:
                damage = {"cold": 1, "fever": 2, "hell": 5}[disease]
                actor.hp = max(0, actor.hp - damage)
                self._event("CURSE_TICK", f"{actor.name} 因災禍受到 {damage} 點傷害。")
            if disease is not None and self.rng.randrange(100) < 5:
                upgraded = {
                    "cold": "fever",
                    "fever": "hell",
                    "hell": "heaven",
                    "heaven": None,
                }[disease]
                if upgraded is None:
                    actor.hp = 0
                    self._event("CURSE_UPGRADED", f"{actor.name} 的天國病發作，HP 歸零。")
                else:
                    actor.curses.discard(disease)
                    actor.curses.add(upgraded)
                    self._event("CURSE_UPGRADED", f"{actor.name} 的病情惡化了。")
            self._resolve_defeats()
            if self.phase is GodfieldPhase.FINISHED:
                return
            if self._start_guardian_phase(actor.user_id):
                self.resolving_guardians = True
                # 地球神可能隨機抽到「蘑菇大噴發」。守護神階段已經開始，
                # 但三輪隨機行動必須先完整跑完，才可以繼續排隊中的守護神攻擊。
                if (
                    self.resolving_confusion
                    and self.phase is GodfieldPhase.PLAYING
                ):
                    self._continue_confusion()
                return
        elif self.attack_queue:
            self.pending_attack = self.attack_queue.pop(0)
            self.phase = GodfieldPhase.WAITING_FOR_DEFENSE
            return
        self.resolving_guardians = False
        alive_count = sum(player.alive for player in self.players)
        if alive_count <= 1:
            self._resolve_defeats()
            return
        index = self.turn_index
        while True:
            index = (index + 1) % len(self.players)
            if self.players[index].alive:
                break
        self.turn_index = index
        self.turn_number += 1
        self.phase = GodfieldPhase.PLAYING
        self._start_turn()

    def _continue_confusion(self) -> None:
        """Resolve Mushroom Outbreak while preserving player defense/buy choices."""

        while self.confusion_queue and self.phase is not GodfieldPhase.FINISHED:
            user_id = self.confusion_queue.pop(0)
            actor = self.player(user_id)
            if not actor.alive:
                actor.confusion_actions = 0
                continue
            actor.confusion_actions = max(0, actor.confusion_actions - 1)
            self.turn_index = self.players.index(actor)
            actionables = [
                instance
                for instance in self.usable_cards(user_id)
                if self._is_confusion_actionable(instance)
            ]
            if not actionables:
                self._draw_cards(user_id, 1)
                self._event("CONFUSION", f"{actor.name} 發狂祈禱並取得 1 件神器。")
                continue
            chosen = self.rng.choice(actionables)
            card = self.definition(chosen)
            self._event("CONFUSION", f"{actor.name} 發狂並隨機使用 {card.name_zh_hant}。")
            if self._is_attack_component(card):
                primary = chosen
                if card.is_plus_attack or (
                    card.attack is None and card.ability != "atkBy2xMP"
                ):
                    primaries = [
                        instance
                        for instance in self.usable_cards(user_id)
                        if self._is_primary_attack(self.definition(instance))
                    ]
                    if not primaries:
                        continue
                    primary = self.rng.choice(primaries)
                selected = [primary]
                for extra in self.usable_cards(user_id):
                    if extra.uid == primary.uid:
                        continue
                    extra_card = self.definition(extra)
                    if (
                        self._is_attack_support(extra_card)
                        and self.rng.randrange(2) == 0
                    ):
                        selected.append(extra)
                target = self.rng.choice(
                    [player for player in self.players if player.alive]
                )
                self.play_attack(
                    user_id, [instance.uid for instance in selected], target.user_id
                )
                return
            if card.ability == "exchange":
                hp, mp, money = self._random_resource_split(
                    actor.hp + actor.mp + actor.money
                )
                self.exchange_resources(user_id, hp=hp, mp=mp, money=money)
                return
            if card.ability == "sell":
                goods = [
                    item
                    for item in self.hands[user_id]
                    if item.uid != chosen.uid
                ]
                enemies = [
                    player
                    for player in self.players
                    if player.alive and player.user_id != user_id
                ]
                if goods and enemies:
                    self.sell_item(
                        user_id,
                        self.rng.choice(goods).uid,
                        self.rng.choice(enemies).user_id,
                    )
                    return
                continue
            if card.ability == "buy":
                enemies = [
                    player
                    for player in self.players
                    if player.alive and player.user_id != user_id
                ]
                if enemies:
                    self.offer_purchase(user_id, self.rng.choice(enemies).user_id)
                    return
                continue
            target = self.rng.choice(
                [player for player in self.players if player.alive]
            )
            self.use_item(user_id, chosen.uid, target.user_id)
            return
        if self.phase is GodfieldPhase.FINISHED:
            return
        return_index = self.confusion_return_turn_index
        self.resolving_confusion = False
        self.confusion_return_turn_index = None
        if return_index is not None and self.players:
            self.turn_index = return_index % len(self.players)
        self._finish_turn()

    def _is_primary_attack(self, card: GodfieldCard) -> bool:
        return (
            card.category in {"weapons", "armor", "sundries", "miracles"}
            and not card.is_plus_attack
            and (card.attack is not None or card.ability == "atkBy2xMP")
        )

    def _is_attack_support(self, card: GodfieldCard) -> bool:
        return card.is_plus_attack or card.ability in {
            "setElement",
            "doubleAtk",
            "attackEveryEnemy",
            "cutCost",
        }

    def _is_attack_component(self, card: GodfieldCard) -> bool:
        return self._is_primary_attack(card) or self._is_attack_support(card)

    def _is_confusion_actionable(self, instance: GodfieldCardInstance) -> bool:
        card = self.definition(instance)
        if self._is_attack_component(card):
            return True
        return card.ability in {
            "exchange",
            "sell",
            "buy",
            "boostHP",
            "boostMP",
            "boostMPAndAddCurse",
            "boostCP",
            "boostHPOrDealDamage",
            "addCurse",
            "removeMildCurses",
            "removeAllCurses",
            "setGuardian",
            "removeItems",
            "removeUsedMiracles",
            "callPhenomenon",
        }

    def _random_resource_split(self, total: int) -> tuple[int, int, int]:
        for _ in range(1000):
            hp = self.rng.randrange(min(99, total) + 1)
            mp = self.rng.randrange(min(99, total - hp) + 1)
            money = total - hp - mp
            if money <= 99:
                return hp, mp, money
        raise GodfieldError("無法產生合法的隨機找換結果。")

    def _start_guardian_phase(self, ended_player_id: int) -> bool:
        """Roll official enemy-turn guardian actions and queue defendable attacks."""

        queued: list[PendingAttack] = []
        guardian_cards = [
            card for card in catalog_cards() if card.category == "guardians"
        ]
        waiting_purchase = False
        for owner in self.players:
            if (
                not owner.alive
                or owner.user_id == ended_player_id
                or owner.guardian is None
                or self.rng.randrange(100) >= 25
            ):
                continue
            choices = [
                card
                for card in guardian_cards
                if card.guardian == owner.guardian and card.guardian_attack_rate > 0
            ]
            if not choices:
                enemies = [
                    player
                    for player in self.players
                    if player.alive and player.user_id != owner.user_id
                ]
                if owner.guardian == "earth" and enemies:
                    waiting_purchase = (
                        self._resolve_earth_guardian(owner, enemies, queued)
                        or waiting_purchase
                    )
                elif owner.guardian == "moon" and enemies:
                    self._resolve_moon_guardian(owner, enemies, queued)
                continue
            weights = [card.guardian_attack_rate for card in choices]
            action = self.rng.choices(choices, weights=weights, k=1)[0]
            label = catalog_texts().get("guardianNames", {}).get(
                owner.guardian, owner.guardian
            )
            enemies = [
                player
                for player in self.players
                if player.alive and player.user_id != owner.user_id
            ]
            if not enemies:
                continue
            if action.attack is not None:
                targets = enemies if action.hit_rate else [self.rng.choice(enemies)]
                for target in targets:
                    if (
                        action.hit_rate
                        and "darkcloud" not in target.curses
                        and self.rng.randrange(100) >= action.hit_rate
                    ):
                        self._event(
                            "GUARDIAN_MISSED",
                            f"{owner.name} 的{label}使用 {action.name_zh_hant}，但沒有命中 {target.name}。",
                        )
                        continue
                    queued.append(
                        PendingAttack(
                            attacker_id=owner.user_id,
                            target_id=target.user_id,
                            card_uids=[],
                            attack=action.attack,
                            element=action.element,
                            spent_weapon_count=0,
                            attack_kind="guardian",
                            abilities=[action.ability] if action.ability else [],
                            source_names=[action.name_zh_hant],
                            replenish_player_id=owner.user_id,
                            curse=action.curse,
                        )
                    )
                self._event(
                    "GUARDIAN_ACTED",
                    f"{owner.name} 的{label}發動 {action.name_zh_hant}。",
                )
            elif action.ability == "addCurse" and action.curse:
                target = self.rng.choice(enemies)
                self._add_curse(target, action.curse)
                self._event(
                    "GUARDIAN_ACTED",
                    f"{owner.name} 的{label}對 {target.name} 發動 {action.name_zh_hant}。",
                )
            elif action.ability == "removeAllCurses":
                owner.curses.clear()
                for held in self.hands[owner.user_id]:
                    held.perceived_card_id = None
                self._event("GUARDIAN_ACTED", f"{owner.name} 的{label}驅散了所有災禍。")
            elif action.ability == "boostHP":
                owner.hp = min(99, owner.hp + (action.ability_value or 0))
                self._event("GUARDIAN_ACTED", f"{owner.name} 的{label}恢復了 HP。")
            elif action.ability == "boostMP":
                owner.mp = min(99, owner.mp + (action.ability_value or 0))
                self._event("GUARDIAN_ACTED", f"{owner.name} 的{label}恢復了 MP。")
            elif action.ability == "boostCP":
                owner.money = min(99, owner.money + (action.ability_value or 0))
                self._event("GUARDIAN_ACTED", f"{owner.name} 的{label}帶來了金錢。")
            elif action.ability == "boostCPOfEverybody":
                for player in self.players:
                    if player.alive:
                        player.money = min(99, player.money + (action.ability_value or 0))
                self._event("GUARDIAN_ACTED", f"{owner.name} 的{label}給所有人金錢。")
            elif action.ability == "boostCPToEnemy":
                target = self.rng.choice(enemies)
                target.money = min(99, target.money + (action.ability_value or 0))
                self._event("GUARDIAN_ACTED", f"{owner.name} 的{label}給了 {target.name} 金錢。")
            elif action.ability == "takeCP":
                target = self.rng.choice(enemies)
                amount = min(target.money, action.ability_value or 0)
                target.money -= amount
                owner.money = min(99, owner.money + amount)
                self._event("GUARDIAN_ACTED", f"{owner.name} 的{label}沒收了 {target.name} 的金錢。")
        self._resolve_defeats()
        if self.phase is GodfieldPhase.FINISHED:
            return False
        if waiting_purchase:
            self.attack_queue.extend(queued)
            self.phase = GodfieldPhase.WAITING_FOR_PURCHASE
            return True
        if self.resolving_confusion:
            # 蘑菇大噴發需要玩家在防禦與購買時作選擇；其他守護神攻擊
            # 先排隊，等三輪隨機行動結束後再逐一處理。
            self.attack_queue.extend(queued)
            return True
        if not queued:
            return False
        self.pending_attack = queued[0]
        self.attack_queue = queued[1:]
        self.phase = GodfieldPhase.WAITING_FOR_DEFENSE
        return True

    def _resolve_earth_guardian(
        self,
        owner: GodfieldPlayer,
        enemies: list[GodfieldPlayer],
        queued: list[PendingAttack],
    ) -> bool:
        card = load_catalog()[self.rng.choice(_core_draw_pool())]
        label = catalog_texts().get("guardianNames", {}).get("earth", "地球神")
        self._event(
            "GUARDIAN_ACTED",
            f"{owner.name} 的{label}遺漏了 {card.name_zh_hant}。",
        )
        passive_sundry = card.category == "sundries" and card.ability in {
            None,
            "cutCost",
            "revive",
            "attractDanger",
        }
        if card.category in {"armor", "miracles"} or passive_sundry or card.is_plus_attack:
            instance = GodfieldCardInstance(f"gf-{self.next_instance}", card.id)
            self.next_instance += 1
            self.hands[owner.user_id].append(instance)
            self._event("CARD_DRAWN", f"{card.name_zh_hant} 加入 {owner.name} 的手牌。")
            return False
        if card.category == "weapons":
            attack = card.attack or 0
            if card.ability == "atkBy2xMP":
                attack = owner.mp * 2
                owner.mp = 0
            targets = enemies if card.hit_rate else [self.rng.choice(enemies)]
            if card.ability == "danger":
                holder = next(
                    (
                        player
                        for player in self.players
                        if player.alive
                        and any(
                            self.definition(item).ability == "attractDanger"
                            for item in self.hands[player.user_id]
                        )
                    ),
                    self.rng.choice([player for player in self.players if player.alive]),
                )
                targets = [holder]
                attack = 99
            self._queue_guardian_card_attack(owner, card, targets, attack, queued)
            return False
        if card.ability == "exchange":
            owner.hp, owner.mp, owner.money = self._random_resource_split(
                owner.hp + owner.mp + owner.money
            )
            self._event(
                "RESOURCE_CHANGED",
                f"地球神替 {owner.name} 隨機找換成 HP {owner.hp}／MP {owner.mp}／金錢 {owner.money}。",
            )
            return False
        if card.ability == "sell":
            goods = list(self.hands[owner.user_id])
            if goods:
                item = self.rng.choice(goods)
                target = self.rng.choice(enemies)
                self._force_sale(owner, target, item)
            return False
        if card.ability == "buy":
            seller = self.rng.choice(enemies)
            if not self.hands[seller.user_id]:
                self._event("PURCHASE_EMPTY", f"{seller.name} 沒有可供地球神購買的神器。")
                return False
            item = self.rng.choice(self.hands[seller.user_id])
            price = self.definition(item).price or 0
            if owner.money < price:
                self._event("PURCHASE_POOR", f"地球神抽中商品，但 {owner.name} 的金錢不足。")
                return False
            self.pending_purchase = PendingPurchase(
                owner.user_id, seller.user_id, item.uid, price
            )
            self._event(
                "PURCHASE_OFFERED",
                f"地球神替 {owner.name} 抽中 {self.definition(item).name_zh_hant}（${price}），等待是否購買。",
            )
            return True
        target = (
            self.rng.choice(enemies)
            if card.ability in {"removeItems", "removeUsedMiracles"}
            else owner
        )
        self._apply_free_item_effect(owner, target, card)
        return False

    def _resolve_moon_guardian(
        self,
        owner: GodfieldPlayer,
        enemies: list[GodfieldPlayer],
        queued: list[PendingAttack],
    ) -> None:
        choices = [
            card
            for card in catalog_cards(supported_only=True)
            if card.category == "miracles"
            and card.ability not in {"blockWeapon", "bounceMiracle"}
        ]
        miracle = self.rng.choice(choices)
        label = catalog_texts().get("guardianNames", {}).get("moon", "月神")
        self._event(
            "GUARDIAN_ACTED",
            f"{owner.name} 的{label}發動 {miracle.name_zh_hant}。",
        )
        if miracle.attack is not None or miracle.is_plus_attack or miracle.ability in {
            "doubleAtk",
            "attackEveryEnemy",
        }:
            attack = (
                10 + (miracle.attack or 0)
                if miracle.is_plus_attack
                or miracle.ability in {"doubleAtk", "attackEveryEnemy"}
                else (miracle.attack or 0)
            )
            if miracle.ability == "doubleAtk":
                attack *= 2
            targets = (
                enemies
                if miracle.hit_rate or miracle.ability == "attackEveryEnemy"
                else [self.rng.choice(enemies)]
            )
            self._queue_guardian_card_attack(
                owner, miracle, targets, attack, queued, attack_kind="miracle"
            )
            return
        target = self.rng.choice(enemies) if miracle.ability == "addCurse" else owner
        self._apply_free_item_effect(owner, target, miracle)

    def _queue_guardian_card_attack(
        self,
        owner: GodfieldPlayer,
        card: GodfieldCard,
        targets: list[GodfieldPlayer],
        attack: int,
        queued: list[PendingAttack],
        *,
        attack_kind: str = "guardian",
    ) -> None:
        for target in targets:
            if (
                card.hit_rate
                and "darkcloud" not in target.curses
                and self.rng.randrange(100) >= card.hit_rate
            ):
                self._event(
                    "GUARDIAN_MISSED",
                    f"{card.name_zh_hant} 沒有命中 {target.name}。",
                )
                continue
            queued.append(
                PendingAttack(
                    attacker_id=owner.user_id,
                    target_id=target.user_id,
                    card_uids=[],
                    attack=attack,
                    element=card.element,
                    spent_weapon_count=0,
                    attack_kind=attack_kind,
                    abilities=[card.ability] if card.ability else [],
                    source_names=[card.name_zh_hant],
                    replenish_player_id=owner.user_id,
                    curse=card.curse,
                )
            )

    def _force_sale(
        self,
        seller: GodfieldPlayer,
        buyer: GodfieldPlayer,
        item: GodfieldCardInstance,
    ) -> None:
        card = self.definition(item)
        price = card.price or 0
        remaining = price
        paid_money = min(buyer.money, remaining)
        buyer.money -= paid_money
        remaining -= paid_money
        paid_mp = min(buyer.mp, remaining)
        buyer.mp -= paid_mp
        remaining -= paid_mp
        buyer.hp = max(0, buyer.hp - remaining)
        seller.money = min(99, seller.money + price)
        self.hands[seller.user_id].remove(item)
        self._apply_dream_perception(buyer, item)
        self.hands[buyer.user_id].append(item)
        self._event(
            "ITEM_SOLD",
            f"{seller.name} 以 ${price} 強制把 {card.name_zh_hant} 賣給 {buyer.name}。",
        )

    def _apply_free_item_effect(
        self,
        owner: GodfieldPlayer,
        target: GodfieldPlayer,
        card: GodfieldCard,
    ) -> None:
        ability = card.ability
        value = card.ability_value or 0
        if ability == "boostHP":
            target.hp = min(99, target.hp + value)
        elif ability == "boostMP":
            target.mp = min(99, target.mp + value)
        elif ability == "boostMPAndAddCurse":
            target.mp = min(99, target.mp + value)
            if card.curse:
                self._add_curse(target, card.curse)
        elif ability == "boostCP":
            target.money = min(99, target.money + value)
        elif ability == "boostHPOrDealDamage":
            if self.rng.randrange(2) == 0:
                target.hp = min(99, target.hp + value)
            else:
                target.hp = max(0, target.hp - value)
        elif ability == "addCurse" and card.curse:
            self._add_curse(target, card.curse)
        elif ability == "removeMildCurses":
            target.curses.difference_update({"cold", "fever", "fog", "flash"})
        elif ability == "removeAllCurses":
            target.curses.clear()
            for held in self.hands[target.user_id]:
                held.perceived_card_id = None
        elif ability == "setGuardian":
            self._assign_guardian(target, card.guardian)
        elif ability == "removeItems":
            self._remove_random_hand_cards(target.user_id, 3)
        elif ability == "removeUsedMiracles":
            removed = self.rng.sample(
                target.learned_miracles,
                min(2, len(target.learned_miracles)),
            )
            for miracle in removed:
                target.learned_miracles.remove(miracle)
                self.discard_pile.append(miracle)
        elif ability == "callPhenomenon":
            self._resolve_phenomenon(owner)

    def _add_curse(self, player: GodfieldPlayer, curse: str) -> None:
        diseases = ["cold", "fever", "hell", "heaven"]
        if curse in diseases:
            current = next((item for item in reversed(diseases) if item in player.curses), None)
            if current is not None:
                if current == "heaven":
                    player.hp = 0
                    self._event(
                        "CURSE_UPGRADED",
                        f"{player.name} 的天國病再次惡化，HP 歸零。",
                    )
                    return
                player.curses.discard(current)
                index = diseases.index(current) + 1
                curse = diseases[index]
            player.curses.difference_update(diseases)
        player.curses.add(curse)
        label = catalog_texts().get("curseNames", {}).get(curse, curse)
        self._event("CURSE_ADDED", f"{player.name} 得到災禍：{label}。")

    def _start_turn(self) -> None:
        if not self.apocalypse_active and self.turn_number >= self.end_turn:
            self.apocalypse_active = True
            self._event("APOCALYPSE_STARTED", "終末階段開始；補牌時可能出現惡魔或特殊事件。")

    def _event(self, event_type: str, text: str) -> None:
        event = GodfieldEvent(event_type, text)
        self.events.append(event)
        self.log.append(text)

    def _changed(self) -> None:
        self.version += 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "host_id": self.host_id,
            "end_turn": self.end_turn,
            "players": [
                {
                    "user_id": player.user_id,
                    "name": player.name,
                    "hp": player.hp,
                    "mp": player.mp,
                    "money": player.money,
                    "alive": player.alive,
                    "curses": sorted(player.curses),
                    "guardian": player.guardian,
                    "learned_miracles": [
                        asdict(instance) for instance in player.learned_miracles
                    ],
                    "confusion_actions": player.confusion_actions,
                }
                for player in self.players
            ],
            "hands": {
                str(user_id): [asdict(instance) for instance in hand]
                for user_id, hand in self.hands.items()
            },
            "phase": self.phase.value,
            "turn_index": self.turn_index,
            "turn_number": self.turn_number,
            "apocalypse_active": self.apocalypse_active,
            "pending_attack": asdict(self.pending_attack) if self.pending_attack else None,
            "pending_purchase": (
                asdict(self.pending_purchase) if self.pending_purchase else None
            ),
            "attack_queue": [asdict(attack) for attack in self.attack_queue],
            "resolving_guardians": self.resolving_guardians,
            "resolving_confusion": self.resolving_confusion,
            "confusion_queue": list(self.confusion_queue),
            "confusion_return_turn_index": self.confusion_return_turn_index,
            "discard_pile": [asdict(instance) for instance in self.discard_pile],
            "winner_id": self.winner_id,
            "version": self.version,
            "next_instance": self.next_instance,
            "log": list(self.log),
        }

    @classmethod
    def from_dict(cls, state: dict[str, Any]) -> "GodfieldGame":
        game = cls(int(state["host_id"]), end_turn=int(state.get("end_turn", 100)))
        game.players = []
        for item in state.get("players", []):
            player_state = dict(item)
            player_state["curses"] = set(player_state.get("curses", []))
            player_state["learned_miracles"] = [
                GodfieldCardInstance(**instance)
                for instance in player_state.get("learned_miracles", [])
            ]
            game.players.append(GodfieldPlayer(**player_state))
        game.hands = {
            int(user_id): [GodfieldCardInstance(**item) for item in hand]
            for user_id, hand in state.get("hands", {}).items()
        }
        game.phase = GodfieldPhase(state.get("phase", "lobby"))
        game.turn_index = int(state.get("turn_index", 0))
        game.turn_number = int(state.get("turn_number", 1))
        game.apocalypse_active = bool(state.get("apocalypse_active", False))
        pending = state.get("pending_attack")
        game.pending_attack = PendingAttack(**pending) if pending else None
        pending_purchase = state.get("pending_purchase")
        game.pending_purchase = (
            PendingPurchase(**pending_purchase) if pending_purchase else None
        )
        game.attack_queue = [
            PendingAttack(**attack) for attack in state.get("attack_queue", [])
        ]
        game.resolving_guardians = bool(state.get("resolving_guardians", False))
        game.resolving_confusion = bool(state.get("resolving_confusion", False))
        game.confusion_queue = [int(item) for item in state.get("confusion_queue", [])]
        game.confusion_return_turn_index = state.get("confusion_return_turn_index")
        game.discard_pile = [
            GodfieldCardInstance(**item) for item in state.get("discard_pile", [])
        ]
        game.winner_id = state.get("winner_id")
        game.version = int(state.get("version", 0))
        game.next_instance = int(state.get("next_instance", 1))
        game.log = [str(item) for item in state.get("log", [])]
        return game
