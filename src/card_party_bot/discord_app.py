from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import io
import json
import os
import random
import re
from typing import cast

import discord
from nacl.signing import VerifyKey
from discord import app_commands
from discord.ext import commands

from .bluff import BluffGame, claim_text
from .cards import RANK_TEXT, cards_text
from .content_cards import (
    STORY_CATEGORY_NAMES,
    STORY_PRESETS,
    OracleCard,
    draw_oracle_cards,
    draw_story_cards,
)
from .content_store import CardContentStore, OracleRecord
from .games import (
    CHEAT_SEQUENCE,
    BigTwoGame,
    CardGame,
    CheatGame,
    GameError,
    NinetyNineGame,
    OldMaidGame,
    Phase,
)
from .godfield import (
    DEFAULT_END_TURN,
    GodfieldCard,
    GodfieldCardInstance,
    GodfieldError,
    GodfieldGame,
    GodfieldPhase,
    ability_text,
    can_defend,
    catalog_cards,
)
from .guild_modules import MODULE_BY_KEY
from .interaction_server import InteractionServer
from .session_store import (
    SessionStore,
    deserialize_game,
    deserialize_tarot,
    deserialize_werewolf,
)
from .tarot import SpreadPosition, TAROT_SPREADS, TarotSession, TarotSpread
from .werewolf import ROLE_NAMES, Role, WerewolfGame, WerewolfPhase, WerewolfRules
from .uno import COLOR_NAMES, COLORS, MODE_NAMES, SYMBOL_NAMES, UnoCard, UnoGame, uno_cards_text


SOURCE_CHOICES = [
    app_commands.Choice(name="內建牌庫", value="built_in"),
    app_commands.Choice(name="伺服器自訂牌庫", value="guild_custom"),
    app_commands.Choice(name="混合牌庫", value="mixed"),
]
STORY_CATEGORY_CHOICES = [
    app_commands.Choice(name=name, value=value)
    for value, name in STORY_CATEGORY_NAMES.items()
]
LOCATION_CHOICES = [
    app_commands.Choice(name="目前頻道", value="channel"),
    app_commands.Choice(name="自動開討論串", value="thread"),
]
UNO_MODE_CHOICES = [
    app_commands.Choice(name="一般模式", value="normal"),
    app_commands.Choice(name="Jump-In 模式", value="jump_in"),
    app_commands.Choice(name="連出模式", value="combo"),
    app_commands.Choice(name="Party 模式", value="party"),
]
TAROT_LOCATION_CHOICES = [
    app_commands.Choice(name="目前頻道", value="channel"),
    app_commands.Choice(name="私人討論串", value="private_thread"),
]
CUSTOM_EMOJI_RE = re.compile(r"^<(a?):([A-Za-z0-9_]+):(\d+)>$")


@dataclass(slots=True)
class TableSession:
    game: CardGame | BluffGame | UnoGame
    guild_id: int = 0
    message: discord.Message | discord.PartialMessage | None = None
    message_id: int | None = None
    thread_id: int | None = None
    order_message: discord.Message | discord.PartialMessage | None = None
    order_message_id: int | None = None
    confirming: bool = False
    ready_ids: set[int] = field(default_factory=set)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


@dataclass(slots=True)
class TarotTableSession:
    reading: TarotSession
    guild_id: int = 0
    message: discord.Message | discord.PartialMessage | None = None
    message_id: int | None = None
    thread_id: int | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


@dataclass(slots=True)
class WerewolfTableSession:
    game: WerewolfGame
    guild_id: int
    parent_channel_id: int
    main_thread_id: int
    message: discord.Message | discord.PartialMessage | None = None
    message_id: int | None = None
    private_thread_ids: dict[int, int] = field(default_factory=dict)
    wolf_thread_id: int | None = None
    morgue_thread_id: int | None = None
    confirming: bool = False
    ready_ids: set[int] = field(default_factory=set)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


@dataclass(slots=True)
class GodfieldTableSession:
    game: GodfieldGame
    guild_id: int = 0
    message: discord.Message | discord.PartialMessage | None = None
    message_id: int | None = None
    thread_id: int | None = None
    confirming: bool = False
    ready_ids: set[int] = field(default_factory=set)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def display_name(user: discord.abc.User) -> str:
    return getattr(user, "display_name", user.name)


class BigTwoCardSelect(discord.ui.Select):
    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        game = cast(BigTwoGame, cog.tables[channel_id].game)
        options = [
            discord.SelectOption(label=card.label, value=card.code)
            for card in game.hand(user_id)
        ]
        super().__init__(
            placeholder="選 1～5 張要出的牌",
            min_values=1,
            max_values=min(5, len(options)),
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("這不是你的手牌選單。", ephemeral=True)
            return
        await self.cog.submit_big_two_play(interaction, self.channel_id, self.values)


class BigTwoHandView(discord.ui.View):
    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        super().__init__(timeout=90)
        self.add_item(BigTwoCardSelect(cog, channel_id, user_id))


class NinetyNineCardSelect(discord.ui.Select):
    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        game = cast(NinetyNineGame, cog.tables[channel_id].game)
        operation_names = {
            "zero": "歸零", "plus": "加", "minus": "減",
            "pass": "Pass", "set": "設為 99", "reverse": "反轉",
            "choose": "指定玩家", "swap": "指定換牌", "rotate": "逆時針輪轉",
        }
        options = []
        for card, operation, result in game.legal_moves(user_id):
            description = f"{operation_names[operation]} → 中央點數 {result}"
            options.append(
                discord.SelectOption(
                    label=f"{card.label}｜{description}",
                    value=f"{card.code}:{operation}",
                )
            )
        super().__init__(
            placeholder="選擇要出的牌與效果",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("這不是你的出牌選單。", ephemeral=True)
            return
        card_code, operation = self.values[0].split(":", 1)
        if operation in {"choose", "swap"}:
            await interaction.response.edit_message(
                content="請選擇指定的玩家：",
                view=NinetyNineTargetView(
                    self.cog,
                    self.channel_id,
                    self.user_id,
                    card_code,
                    operation,
                ),
            )
            return
        await self.cog.submit_ninety_nine_play(
            interaction, self.channel_id, card_code, operation
        )


class NinetyNineHandView(discord.ui.View):
    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        super().__init__(timeout=90)
        self.add_item(NinetyNineCardSelect(cog, channel_id, user_id))


class NinetyNineTargetSelect(discord.ui.Select):
    def __init__(
        self,
        cog: "CardsCog",
        channel_id: int,
        user_id: int,
        card_code: str,
        operation: str,
    ) -> None:
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        self.card_code = card_code
        self.operation = operation
        game = cast(NinetyNineGame, cog.tables[channel_id].game)
        candidates = game.active_players
        if operation == "swap":
            candidates = [player for player in candidates if player.user_id != user_id]
        options = [
            discord.SelectOption(label=player.name, value=str(player.user_id))
            for player in candidates
        ]
        super().__init__(
            placeholder="選擇玩家",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("這不是你的玩家選單。", ephemeral=True)
            return
        await self.cog.submit_ninety_nine_play(
            interaction,
            self.channel_id,
            self.card_code,
            self.operation,
            int(self.values[0]),
        )


class NinetyNineTargetView(discord.ui.View):
    def __init__(
        self,
        cog: "CardsCog",
        channel_id: int,
        user_id: int,
        card_code: str,
        operation: str,
    ) -> None:
        super().__init__(timeout=90)
        self.add_item(
            NinetyNineTargetSelect(
                cog, channel_id, user_id, card_code, operation
            )
        )


class OldMaidDrawSelect(discord.ui.Select):
    def __init__(
        self,
        cog: "CardsCog",
        channel_id: int,
        user_id: int,
        target_id: int,
        count: int,
        turn_token: int,
    ) -> None:
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        self.target_id = target_id
        self.turn_token = turn_token
        options = [
            discord.SelectOption(label=f"第 {index + 1} 張牌", value=str(index))
            for index in range(count)
        ]
        super().__init__(
            placeholder="選一張牌（牌面是隱藏的）",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("這不是你的抽牌選單。", ephemeral=True)
            return
        await self.cog.submit_old_maid_draw(
            interaction,
            self.channel_id,
            self.target_id,
            int(self.values[0]),
            self.turn_token,
        )


class OldMaidDrawView(discord.ui.View):
    def __init__(
        self,
        cog: "CardsCog",
        channel_id: int,
        user_id: int,
        target_id: int,
        count: int,
        turn_token: int,
    ) -> None:
        super().__init__(timeout=90)
        self.add_item(
            OldMaidDrawSelect(cog, channel_id, user_id, target_id, count, turn_token)
        )


class CheatCardSelect(discord.ui.Select):
    def __init__(
        self, owner: "CheatPlayView", group: int, options: list[discord.SelectOption]
    ) -> None:
        self.owner = owner
        self.group = group
        super().__init__(
            placeholder="選擇要蓋下的牌（最多 4 張）",
            min_values=0,
            max_values=min(4, len(options)),
            options=options,
            row=group,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner.user_id:
            await interaction.response.send_message("這不是你的手牌選單。", ephemeral=True)
            return
        self.owner.selected[self.group] = set(self.values)
        await interaction.response.defer()


class CheatRankSelect(discord.ui.Select):
    def __init__(self, owner: "CheatPlayView") -> None:
        self.owner = owner
        super().__init__(
            placeholder="選擇這回合要宣告的點數",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(label=RANK_TEXT[rank], value=str(rank))
                for rank in CHEAT_SEQUENCE
            ],
            row=2,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner.user_id:
            await interaction.response.send_message("這不是你的宣告選單。", ephemeral=True)
            return
        self.owner.claim_rank = int(self.values[0])
        await interaction.response.defer()


class CheatSubmitButton(discord.ui.Button):
    def __init__(self, owner: "CheatPlayView", row: int) -> None:
        self.owner = owner
        super().__init__(label="確認蓋牌", style=discord.ButtonStyle.success, row=row)

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner.user_id:
            await interaction.response.send_message("這不是你的手牌選單。", ephemeral=True)
            return
        selected = [code for group in sorted(self.owner.selected) for code in self.owner.selected[group]]
        await self.owner.cog.submit_cheat_play(
            interaction, self.owner.channel_id, selected, self.owner.claim_rank
        )


class CheatPlayView(discord.ui.View):
    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        super().__init__(timeout=90)
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        self.selected: dict[int, set[str]] = {}
        self.claim_rank: int | None = None
        game = cast(CheatGame, cog.tables[channel_id].game)
        hand = game.hand(user_id)
        chunks = [hand[index:index + 25] for index in range(0, len(hand), 25)]
        for group, chunk in enumerate(chunks):
            options = [discord.SelectOption(label=card.label, value=card.code) for card in chunk]
            self.add_item(CheatCardSelect(self, group, options))
            self.selected[group] = set()
        needs_rank = game.mode == "same" and game.claim_rank is None
        if needs_rank:
            self.add_item(CheatRankSelect(self))
        self.add_item(CheatSubmitButton(self, 3 if needs_rank else 2))


class BluffDeclarationModal(discord.ui.Modal, title="自由宣告"):
    declaration = discord.ui.TextInput(
        label="宣告內容",
        placeholder="例如：A*2 4*1",
        min_length=3,
        max_length=40,
    )

    def __init__(
        self, cog: "CardsCog", channel_id: int, user_id: int, cards: list[str]
    ) -> None:
        super().__init__()
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        self.cards = cards

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("這不是你的宣告視窗。", ephemeral=True)
            return
        await self.cog.submit_bluff_play(
            interaction,
            self.channel_id,
            self.cards,
            str(self.declaration.value),
        )


class BluffCardSelect(discord.ui.Select):
    def __init__(
        self, owner: "BluffPlayView", group: int, options: list[discord.SelectOption]
    ) -> None:
        self.owner = owner
        self.group = group
        super().__init__(
            placeholder="選擇要蓋下的牌（合計最多 4 張）",
            min_values=0,
            max_values=min(4, len(options)),
            options=options,
            row=group,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner.user_id:
            await interaction.response.send_message("這不是你的手牌選單。", ephemeral=True)
            return
        self.owner.selected[self.group] = list(self.values)
        await interaction.response.defer()


class BluffSubmitButton(discord.ui.Button):
    def __init__(self, owner: "BluffPlayView", row: int) -> None:
        self.owner = owner
        super().__init__(label="確認蓋牌", style=discord.ButtonStyle.success, row=row)

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner.user_id:
            await interaction.response.send_message("這不是你的手牌選單。", ephemeral=True)
            return
        selected = [
            code for group in sorted(self.owner.selected) for code in self.owner.selected[group]
        ]
        if not 1 <= len(selected) <= 4:
            await interaction.response.send_message("請合計選擇 1～4 張牌。", ephemeral=True)
            return
        session = self.owner.cog.tables.get(self.owner.channel_id)
        if session is None or not isinstance(session.game, BluffGame):
            await interaction.response.send_message("牌桌已經不存在。", ephemeral=True)
            return
        if session.game.mode == "free":
            await interaction.response.send_modal(
                BluffDeclarationModal(
                    self.owner.cog,
                    self.owner.channel_id,
                    self.owner.user_id,
                    selected,
                )
            )
            return
        await self.owner.cog.submit_bluff_play(
            interaction, self.owner.channel_id, selected, None
        )


class BluffPlayView(discord.ui.View):
    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        super().__init__(timeout=90)
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        self.selected: dict[int, list[str]] = {}
        game = cast(BluffGame, cog.tables[channel_id].game)
        hand = game.hand(user_id)
        chunks = [hand[index:index + 25] for index in range(0, len(hand), 25)]
        for group, chunk in enumerate(chunks):
            options = [
                discord.SelectOption(label=card.label, value=card.code) for card in chunk
            ]
            self.add_item(BluffCardSelect(self, group, options))
            self.selected[group] = []
        self.add_item(BluffSubmitButton(self, min(4, len(chunks))))


class UnoHandSelect(discord.ui.Select):
    def __init__(
        self,
        owner: "UnoHandView",
        group: int,
        cards: list[UnoCard],
    ) -> None:
        self.owner = owner
        self.group = group
        super().__init__(
            placeholder=f"選牌（第 {group + 1} 區）",
            min_values=0,
            max_values=(len(cards) if owner.combo else 1),
            options=[discord.SelectOption(label=card.label, value=card.uid) for card in cards],
            row=group,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner.user_id:
            await interaction.response.send_message("這不是你的手牌選單。", ephemeral=True)
            return
        self.owner.selected[self.group] = list(self.values)
        amount = sum(len(values) for values in self.owner.selected.values())
        await interaction.response.send_message(f"目前選了 {amount} 張。", ephemeral=True)


class UnoSubmitButton(discord.ui.Button):
    def __init__(self, owner: "UnoHandView", row: int) -> None:
        self.owner = owner
        super().__init__(label="確認出牌", style=discord.ButtonStyle.success, row=row)

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner.user_id:
            await interaction.response.send_message("這不是你的手牌選單。", ephemeral=True)
            return
        values = [
            uid
            for group in sorted(self.owner.selected)
            for uid in self.owner.selected[group]
        ]
        if not values:
            await interaction.response.send_message("請至少選擇一張牌。", ephemeral=True)
            return
        if not self.owner.combo and len(values) != 1:
            await interaction.response.send_message("這個模式一次只能出一張牌。", ephemeral=True)
            return
        await self.owner.cog.prepare_uno_play(
            interaction, self.owner.channel_id, self.owner.user_id, values
        )


class UnoHandView(discord.ui.View):
    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        super().__init__(timeout=120)
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        game = cast(UnoGame, cog.tables[channel_id].game)
        self.combo = game.mode == "combo"
        legal_ids = {card.uid for card in game.legal_cards(user_id)}
        cards = [card for card in game.hand(user_id) if card.uid in legal_ids]
        chunks = [cards[index:index + 25] for index in range(0, len(cards), 25)][:4]
        self.selected: dict[int, list[str]] = {}
        for group, chunk in enumerate(chunks):
            self.selected[group] = []
            self.add_item(UnoHandSelect(self, group, chunk))
        self.add_item(UnoSubmitButton(self, len(chunks)))


class UnoColorView(discord.ui.View):
    def __init__(
        self,
        cog: "CardsCog",
        channel_id: int,
        user_id: int,
        card_uids: list[str] | None,
    ) -> None:
        super().__init__(timeout=90)
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        self.card_uids = card_uids
        for color in COLORS:
            button = discord.ui.Button(
                label=COLOR_NAMES[color],
                style=discord.ButtonStyle.primary,
                custom_id=f"card:uno:{channel_id}:color:{color}",
            )
            button.callback = self._callback(color)
            self.add_item(button)

    def _callback(self, color: str):
        async def callback(interaction: discord.Interaction) -> None:
            if interaction.user.id != self.user_id:
                await interaction.response.send_message("這不是你的選色按鈕。", ephemeral=True)
                return
            if self.card_uids is None:
                await self.cog.choose_uno_initial_color(interaction, self.channel_id, color)
            else:
                await self.cog.submit_uno_play(
                    interaction, self.channel_id, self.card_uids, chosen_color=color
                )

        return callback


class UnoTargetSelect(discord.ui.Select):
    def __init__(
        self,
        cog: "CardsCog",
        channel_id: int,
        user_id: int,
        card_uids: list[str],
    ) -> None:
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        self.card_uids = card_uids
        game = cast(UnoGame, cog.tables[channel_id].game)
        super().__init__(
            placeholder="選擇要交換整副手牌的玩家",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(label=player.name, value=str(player.user_id))
                for player in game.players
                if player.user_id != user_id
            ],
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("這不是你的交換選單。", ephemeral=True)
            return
        await self.cog.submit_uno_play(
            interaction,
            self.channel_id,
            self.card_uids,
            target_id=int(self.values[0]),
        )


class UnoTargetView(discord.ui.View):
    def __init__(
        self,
        cog: "CardsCog",
        channel_id: int,
        user_id: int,
        card_uids: list[str],
    ) -> None:
        super().__init__(timeout=90)
        self.add_item(UnoTargetSelect(cog, channel_id, user_id, card_uids))


class UnoPunishmentModal(discord.ui.Modal, title="設定 Party 文字懲罰"):
    text = discord.ui.TextInput(
        label="安全短句",
        placeholder="例如：今天也要相信牌運",
        min_length=1,
        max_length=80,
    )

    def __init__(self, cog: "CardsCog", channel_id: int, position: str) -> None:
        super().__init__()
        self.cog = cog
        self.channel_id = channel_id
        self.position = position

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.save_uno_punishment(
            interaction, self.channel_id, str(self.text.value), self.position
        )


class TableView(discord.ui.View):
    def __init__(self, cog: "CardsCog", channel_id: int) -> None:
        super().__init__(timeout=None)
        self.cog = cog
        self.channel_id = channel_id
        game = cog.tables[channel_id].game
        session = cog.tables[channel_id]

        if game.phase is Phase.LOBBY:
            self._button("加入", discord.ButtonStyle.success, "join", self._join)
            self._button("離開", discord.ButtonStyle.secondary, "leave", self._leave)
            if session.confirming:
                self._button("確認參加", discord.ButtonStyle.primary, "confirm", self._confirm)
            else:
                self._button("開始確認", discord.ButtonStyle.primary, "start", self._start)
                if isinstance(game, BigTwoGame):
                    self._button(
                        "使用鬼牌（已選）" if game.include_jokers else "使用鬼牌",
                        discord.ButtonStyle.primary if game.include_jokers else discord.ButtonStyle.secondary,
                        "jokers_on",
                        self._jokers_on,
                        row=1,
                    )
                    self._button(
                        "不使用鬼牌（已選）" if not game.include_jokers else "不使用鬼牌",
                        discord.ButtonStyle.primary if not game.include_jokers else discord.ButtonStyle.secondary,
                        "jokers_off",
                        self._jokers_off,
                        row=1,
                    )
                    self._button(
                        "使用三條（已選）" if game.allow_triples else "使用三條",
                        discord.ButtonStyle.primary if game.allow_triples else discord.ButtonStyle.secondary,
                        "triples_on",
                        self._triples_on,
                        row=2,
                    )
                    self._button(
                        "不使用三條（已選）" if not game.allow_triples else "不使用三條",
                        discord.ButtonStyle.primary if not game.allow_triples else discord.ButtonStyle.secondary,
                        "triples_off",
                        self._triples_off,
                        row=2,
                    )
        elif game.phase is Phase.PLAYING:
            self._button("看手牌", discord.ButtonStyle.secondary, "hand", self._hand)
            if isinstance(game, UnoGame):
                if game.needs_initial_color:
                    self._button("選擇起始顏色", discord.ButtonStyle.primary, "initial_color", self._uno_initial_color)
                else:
                    self._button("出牌", discord.ButtonStyle.success, "play", self._play)
                    self._button("抽牌／接受罰抽", discord.ButtonStyle.primary, "uno_draw", self._uno_draw)
                    if game.drawn_card_uid is not None:
                        self._button("保留抽牌並結束回合", discord.ButtonStyle.secondary, "uno_finish_draw", self._uno_finish_draw, row=1)
                    self._button("UNO！", discord.ButtonStyle.primary, "uno_call", self._uno_call, row=1)
                    self._button("抓漏喊", discord.ButtonStyle.danger, "uno_catch", self._uno_catch, row=1)
                    if game.challenge_enabled and game.wdf_target_id is not None:
                        self._button("Challenge +4", discord.ButtonStyle.danger, "uno_challenge", self._uno_challenge, row=1)
            elif isinstance(game, BigTwoGame):
                self._button("出牌", discord.ButtonStyle.success, "play", self._play)
                self._button("Pass", discord.ButtonStyle.danger, "pass", self._pass)
            elif isinstance(game, NinetyNineGame):
                self._button("出牌", discord.ButtonStyle.success, "play", self._play)
            elif isinstance(game, CheatGame):
                if game.awaiting_challenge:
                    self._button("抓吹牛", discord.ButtonStyle.danger, "challenge", self._challenge)
                    self._button("不抓，繼續", discord.ButtonStyle.primary, "continue", self._continue)
                else:
                    self._button("蓋牌", discord.ButtonStyle.success, "play", self._play)
                    if game.mode == "same" and game.claim_rank is not None:
                        self._button("Pass", discord.ButtonStyle.secondary, "pass", self._pass)
            elif isinstance(game, BluffGame):
                if game.roulette_queue:
                    if game.armed:
                        self._button("扣下扳機", discord.ButtonStyle.danger, "trigger", self._trigger)
                    else:
                        self._button("上膛", discord.ButtonStyle.secondary, "arm", self._arm)
                elif game.awaiting_challenge:
                    self._button("質疑", discord.ButtonStyle.danger, "challenge", self._challenge)
                    self._button("接受上一手", discord.ButtonStyle.primary, "continue", self._continue)
                elif game.mode == "free" and not game.organized:
                    self._button("整理牌", discord.ButtonStyle.primary, "organize", self._organize)
                else:
                    self._button("蓋牌", discord.ButtonStyle.success, "play", self._play)
            else:
                self._button("抽一張", discord.ButtonStyle.primary, "draw", self._draw)
        else:
            self._button("再來一局", discord.ButtonStyle.success, "replay", self._start)
            self._button("關桌", discord.ButtonStyle.danger, "close", self._close)
            if (
                isinstance(game, UnoGame)
                and game.mode == "party"
                and game.winner_id is not None
                and game.loser_id is not None
            ):
                self._button("設定前綴懲罰", discord.ButtonStyle.primary, "uno_prefix", self._uno_prefix, row=1)
                self._button("設定後綴懲罰", discord.ButtonStyle.primary, "uno_suffix", self._uno_suffix, row=1)

    def _button(
        self,
        label: str,
        style: discord.ButtonStyle,
        action: str,
        callback,
        *,
        row: int = 0,
    ) -> None:
        button = discord.ui.Button(
            label=label,
            style=style,
            custom_id=f"card:poker:{self.channel_id}:{action}",
            row=row,
        )
        button.callback = callback
        self.add_item(button)

    async def _join(self, interaction: discord.Interaction) -> None:
        await self.cog.join_table(interaction, self.channel_id)

    async def _leave(self, interaction: discord.Interaction) -> None:
        await self.cog.leave_table(interaction, self.channel_id)

    async def _start(self, interaction: discord.Interaction) -> None:
        await self.cog.start_table(interaction, self.channel_id)

    async def _confirm(self, interaction: discord.Interaction) -> None:
        await self.cog.confirm_table(interaction, self.channel_id)

    async def _jokers_on(self, interaction: discord.Interaction) -> None:
        await self.cog.set_jokers(interaction, self.channel_id, enabled=True)

    async def _jokers_off(self, interaction: discord.Interaction) -> None:
        await self.cog.set_jokers(interaction, self.channel_id, enabled=False)

    async def _triples_on(self, interaction: discord.Interaction) -> None:
        await self.cog.set_triples(interaction, self.channel_id, enabled=True)

    async def _triples_off(self, interaction: discord.Interaction) -> None:
        await self.cog.set_triples(interaction, self.channel_id, enabled=False)

    async def _close(self, interaction: discord.Interaction) -> None:
        await self.cog.close_table(interaction, self.channel_id)

    async def _hand(self, interaction: discord.Interaction) -> None:
        await self.cog.show_hand(interaction, self.channel_id)

    async def _play(self, interaction: discord.Interaction) -> None:
        session = self.cog.tables.get(self.channel_id)
        if session is not None and isinstance(session.game, NinetyNineGame):
            await self.cog.show_ninety_nine_picker(interaction, self.channel_id)
        elif session is not None and isinstance(session.game, UnoGame):
            await self.cog.show_uno_picker(interaction, self.channel_id)
        elif session is not None and isinstance(session.game, CheatGame):
            await self.cog.show_cheat_picker(interaction, self.channel_id)
        elif session is not None and isinstance(session.game, BluffGame):
            await self.cog.show_bluff_picker(interaction, self.channel_id)
        else:
            await self.cog.show_big_two_picker(interaction, self.channel_id)

    async def _pass(self, interaction: discord.Interaction) -> None:
        session = self.cog.tables.get(self.channel_id)
        if session is not None and isinstance(session.game, CheatGame):
            await self.cog.pass_cheat(interaction, self.channel_id)
        else:
            await self.cog.pass_big_two(interaction, self.channel_id)

    async def _challenge(self, interaction: discord.Interaction) -> None:
        session = self.cog.tables.get(self.channel_id)
        if session is not None and isinstance(session.game, BluffGame):
            await self.cog.challenge_bluff(interaction, self.channel_id)
        else:
            await self.cog.challenge_cheat(interaction, self.channel_id)

    async def _continue(self, interaction: discord.Interaction) -> None:
        session = self.cog.tables.get(self.channel_id)
        if session is not None and isinstance(session.game, BluffGame):
            await self.cog.accept_bluff(interaction, self.channel_id)
        else:
            await self.cog.continue_cheat(interaction, self.channel_id)

    async def _organize(self, interaction: discord.Interaction) -> None:
        await self.cog.organize_bluff(interaction, self.channel_id)

    async def _arm(self, interaction: discord.Interaction) -> None:
        await self.cog.arm_bluff(interaction, self.channel_id)

    async def _trigger(self, interaction: discord.Interaction) -> None:
        await self.cog.trigger_bluff(interaction, self.channel_id)

    async def _draw(self, interaction: discord.Interaction) -> None:
        await self.cog.show_old_maid_picker(interaction, self.channel_id)

    async def _uno_draw(self, interaction: discord.Interaction) -> None:
        await self.cog.draw_uno(interaction, self.channel_id)

    async def _uno_finish_draw(self, interaction: discord.Interaction) -> None:
        await self.cog.finish_uno_draw(interaction, self.channel_id)

    async def _uno_call(self, interaction: discord.Interaction) -> None:
        await self.cog.call_uno(interaction, self.channel_id)

    async def _uno_catch(self, interaction: discord.Interaction) -> None:
        await self.cog.catch_uno(interaction, self.channel_id)

    async def _uno_challenge(self, interaction: discord.Interaction) -> None:
        await self.cog.challenge_uno_wild4(interaction, self.channel_id)

    async def _uno_initial_color(self, interaction: discord.Interaction) -> None:
        await self.cog.show_uno_initial_color(interaction, self.channel_id)

    async def _uno_prefix(self, interaction: discord.Interaction) -> None:
        await self.cog.open_uno_punishment(interaction, self.channel_id, "prefix")

    async def _uno_suffix(self, interaction: discord.Interaction) -> None:
        await self.cog.open_uno_punishment(interaction, self.channel_id, "suffix")


class TarotView(discord.ui.View):
    def __init__(self, cog: "CardsCog", channel_id: int) -> None:
        super().__init__(timeout=None)
        self.cog = cog
        self.channel_id = channel_id
        reading = cog.tarot_sessions[channel_id].reading
        if reading.completed:
            self._button("重新開始", discord.ButtonStyle.success, "restart", self._restart)
        elif not reading.started:
            self._button("洗牌", discord.ButtonStyle.secondary, "shuffle", self._shuffle)
            self._button("切牌", discord.ButtonStyle.secondary, "cut", self._cut)
            self._button("開始抽牌", discord.ButtonStyle.primary, "begin", self._begin)
            self._button("取消", discord.ButtonStyle.danger, "cancel", self._cancel)
        else:
            self._button("抽一張", discord.ButtonStyle.primary, "draw", self._draw)
            self._button("取消", discord.ButtonStyle.danger, "cancel", self._cancel)

    def _button(self, label: str, style: discord.ButtonStyle, action: str, callback) -> None:
        button = discord.ui.Button(
            label=label,
            style=style,
            custom_id=f"card:tarot:{self.channel_id}:{action}",
        )
        button.callback = callback
        self.add_item(button)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        session = self.cog.tarot_sessions.get(self.channel_id)
        if session is None:
            await interaction.response.send_message("這個牌局已不存在。", ephemeral=True)
            return False
        if interaction.user.id != session.reading.owner_id:
            await interaction.response.send_message("只有開啟牌局的人可以操作。", ephemeral=True)
            return False
        return True

    async def _shuffle(self, interaction: discord.Interaction) -> None:
        await self.cog.tarot_action(interaction, self.channel_id, "shuffle")

    async def _cut(self, interaction: discord.Interaction) -> None:
        await self.cog.tarot_action(interaction, self.channel_id, "cut")

    async def _begin(self, interaction: discord.Interaction) -> None:
        await self.cog.tarot_action(interaction, self.channel_id, "begin")

    async def _draw(self, interaction: discord.Interaction) -> None:
        await self.cog.tarot_action(interaction, self.channel_id, "draw")

    async def _restart(self, interaction: discord.Interaction) -> None:
        await self.cog.tarot_action(interaction, self.channel_id, "restart")

    async def _cancel(self, interaction: discord.Interaction) -> None:
        await self.cog.tarot_action(interaction, self.channel_id, "cancel")


class WerewolfTargetSelect(discord.ui.Select):
    def __init__(
        self,
        cog: "CardsCog",
        main_thread_id: int,
        actor_id: int,
        action: str,
        candidates: list[int],
    ) -> None:
        self.cog = cog
        self.main_thread_id = main_thread_id
        self.actor_id = actor_id
        self.action = action
        game = cog.werewolf_sessions[main_thread_id].game
        options = [
            discord.SelectOption(label=game.player_name(user_id), value=str(user_id))
            for user_id in candidates
        ]
        super().__init__(
            placeholder="選擇玩家",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.actor_id:
            await interaction.response.send_message("這不是你的行動選單。", ephemeral=True)
            return
        await self.cog.werewolf_target_action(
            interaction,
            self.main_thread_id,
            self.action,
            int(self.values[0]),
        )


class WerewolfTargetView(discord.ui.View):
    def __init__(
        self,
        cog: "CardsCog",
        main_thread_id: int,
        actor_id: int,
        action: str,
        candidates: list[int],
    ) -> None:
        super().__init__(timeout=120)
        self.add_item(
            WerewolfTargetSelect(cog, main_thread_id, actor_id, action, candidates)
        )


class LastWordsModal(discord.ui.Modal, title="留下遺言"):
    words = discord.ui.TextInput(
        label="遺言",
        style=discord.TextStyle.paragraph,
        min_length=1,
        max_length=1000,
    )

    def __init__(self, cog: "CardsCog", main_thread_id: int) -> None:
        super().__init__()
        self.cog = cog
        self.main_thread_id = main_thread_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.submit_werewolf_last_words(
            interaction, self.main_thread_id, str(self.words.value)
        )


class WerewolfWitchView(discord.ui.View):
    def __init__(self, cog: "CardsCog", main_thread_id: int, user_id: int) -> None:
        super().__init__(timeout=120)
        self.cog = cog
        self.main_thread_id = main_thread_id
        self.user_id = user_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.user_id:
            return True
        await interaction.response.send_message("這不是你的女巫選單。", ephemeral=True)
        return False

    @discord.ui.button(label="使用解藥", style=discord.ButtonStyle.success)
    async def save(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self.cog.werewolf_witch_action(interaction, self.main_thread_id, "save")

    @discord.ui.button(label="使用毒藥", style=discord.ButtonStyle.danger)
    async def poison(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        session = self.cog.werewolf_sessions.get(self.main_thread_id)
        if session is None:
            await interaction.response.send_message("遊戲已不存在。", ephemeral=True)
            return
        candidates = list(session.game.alive_ids)
        await interaction.response.edit_message(
            content="選擇今晚要毒殺的玩家：",
            view=WerewolfTargetView(
                self.cog,
                self.main_thread_id,
                interaction.user.id,
                "witch_poison",
                candidates,
            ),
        )

    @discord.ui.button(label="今晚不用藥", style=discord.ButtonStyle.secondary)
    async def pass_turn(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self.cog.werewolf_witch_action(interaction, self.main_thread_id, "pass")


class WerewolfRoleView(discord.ui.View):
    def __init__(self, cog: "CardsCog", main_thread_id: int) -> None:
        super().__init__(timeout=None)
        self.cog = cog
        self.main_thread_id = main_thread_id
        action = discord.ui.Button(
            label="進行角色行動",
            style=discord.ButtonStyle.primary,
            custom_id=f"card:werewolf:{main_thread_id}:role_action",
        )
        action.callback = self._action
        self.add_item(action)
        end = discord.ui.Button(
            label="房主結束整局",
            style=discord.ButtonStyle.danger,
            custom_id=f"card:werewolf:{main_thread_id}:end_game",
        )
        end.callback = self._end
        self.add_item(end)

    async def _action(self, interaction: discord.Interaction) -> None:
        await self.cog.open_werewolf_role_action(interaction, self.main_thread_id)

    async def _end(self, interaction: discord.Interaction) -> None:
        await self.cog.end_werewolf(interaction, self.main_thread_id)


class WerewolfMainView(discord.ui.View):
    def __init__(self, cog: "CardsCog", main_thread_id: int) -> None:
        super().__init__(timeout=None)
        self.cog = cog
        self.main_thread_id = main_thread_id
        session = cog.werewolf_sessions[main_thread_id]
        game = session.game
        if game.phase is WerewolfPhase.LOBBY:
            self._button("加入", discord.ButtonStyle.success, "join", self._join)
            self._button("離開", discord.ButtonStyle.secondary, "leave", self._leave)
            if session.confirming:
                self._button("確認參加", discord.ButtonStyle.primary, "confirm", self._confirm)
            else:
                self._button("開始確認", discord.ButtonStyle.primary, "start", self._start)
            self._button("取消遊戲", discord.ButtonStyle.danger, "cancel", self._end)
        elif game.phase is WerewolfPhase.LAST_WORDS:
            self._button("留下遺言", discord.ButtonStyle.secondary, "last_words", self._last_words)
            if game.hunter_queue:
                self._button("獵人開槍", discord.ButtonStyle.danger, "hunter", self._hunter)
        elif game.phase is WerewolfPhase.DAY_DISCUSSION:
            if game.hunter_queue:
                self._button("獵人開槍", discord.ButtonStyle.danger, "hunter", self._hunter)
            if game.day_votes:
                self._button("進入下一夜", discord.ButtonStyle.secondary, "next_night", self._next_night)
            else:
                self._button("開始放逐投票", discord.ButtonStyle.primary, "begin_vote", self._begin_vote)
        elif game.phase is WerewolfPhase.VOTING:
            self._button("投票", discord.ButtonStyle.primary, "vote", self._vote)
            self._button("結束整局", discord.ButtonStyle.danger, "end", self._end)
        if game.phase in {WerewolfPhase.LAST_WORDS, WerewolfPhase.DAY_DISCUSSION}:
            self._button("結束整局", discord.ButtonStyle.danger, "end", self._end)

    def _button(self, label: str, style: discord.ButtonStyle, action: str, callback) -> None:
        button = discord.ui.Button(
            label=label,
            style=style,
            custom_id=f"card:werewolf:{self.main_thread_id}:{action}",
        )
        button.callback = callback
        self.add_item(button)

    async def _join(self, interaction: discord.Interaction) -> None:
        await self.cog.join_werewolf(interaction, self.main_thread_id)

    async def _leave(self, interaction: discord.Interaction) -> None:
        await self.cog.leave_werewolf(interaction, self.main_thread_id)

    async def _start(self, interaction: discord.Interaction) -> None:
        await self.cog.start_werewolf_confirmation(interaction, self.main_thread_id)

    async def _confirm(self, interaction: discord.Interaction) -> None:
        await self.cog.confirm_werewolf(interaction, self.main_thread_id)

    async def _last_words(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(LastWordsModal(self.cog, self.main_thread_id))

    async def _hunter(self, interaction: discord.Interaction) -> None:
        await self.cog.open_werewolf_hunter_action(interaction, self.main_thread_id)

    async def _begin_vote(self, interaction: discord.Interaction) -> None:
        await self.cog.begin_werewolf_vote(interaction, self.main_thread_id)

    async def _vote(self, interaction: discord.Interaction) -> None:
        await self.cog.open_werewolf_vote(interaction, self.main_thread_id)

    async def _next_night(self, interaction: discord.Interaction) -> None:
        await self.cog.begin_werewolf_night(interaction, self.main_thread_id)

    async def _end(self, interaction: discord.Interaction) -> None:
        await self.cog.end_werewolf(interaction, self.main_thread_id)


def godfield_card_summary(card: GodfieldCard) -> str:
    parts = [{
        "weapons": "武器",
        "armor": "防具",
        "sundries": "雜貨",
        "miracles": "奇蹟",
        "trade": "交易",
        "guardians": "守護神",
        "phenomena": "超常現象",
        "devils": "惡魔",
    }.get(card.category, card.category)]
    if card.attack is not None:
        prefix = "+" if card.is_plus_attack else ""
        hit = f"／命中 {card.hit_rate}%" if card.hit_rate else ""
        parts.append(f"{prefix}攻擊 {card.attack}{hit}")
    if card.defense is not None:
        parts.append(f"防禦 {card.defense}")
    if card.mp_cost is not None:
        parts.append(f"MP {card.mp_cost}")
    if card.element:
        parts.append(f"屬性 {card.element}")
    effect = ability_text(card)
    if effect:
        parts.append(effect)
    return "｜".join(parts)


async def require_current_godfield_component(
    cog: "CardsCog",
    interaction: discord.Interaction,
    channel_id: int,
    version: int,
) -> bool:
    session = cog.godfield_sessions.get(channel_id)
    if session is None or session.game.version != version:
        await interaction.response.send_message(
            "這是舊回合的操作介面，請重新開啟最新牌桌。",
            ephemeral=True,
        )
        return False
    return True


class GodfieldImageSelect(discord.ui.Select):
    def __init__(
        self,
        cog: "CardsCog",
        channel_id: int,
        user_id: int,
        instances: list[GodfieldCardInstance],
        page: int,
    ) -> None:
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        game = cog.godfield_sessions[channel_id].game
        self.version = game.version
        options = []
        for instance in instances:
            card = game.visible_definition(user_id, instance)
            options.append(
                discord.SelectOption(
                    label=card.name_zh_hant[:100],
                    value=instance.uid,
                    description=godfield_card_summary(card)[:100],
                )
            )
        super().__init__(
            placeholder=f"選一張查看完整牌圖（第 {page} 頁）",
            options=options,
            row=page - 1,
            custom_id=f"card:godfield:{channel_id}:{self.version}:image:{page}",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await require_current_godfield_component(
            self.cog, interaction, self.channel_id, self.version
        ):
            return
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("這不是你的手牌選單。", ephemeral=True)
            return
        session = self.cog.godfield_sessions.get(self.channel_id)
        if session is None:
            await interaction.response.send_message("牌局已不存在。", ephemeral=True)
            return
        try:
            instance = next(
                item
                for item in session.game.usable_cards(self.user_id)
                if item.uid == self.values[0]
            )
        except StopIteration:
            await interaction.response.send_message("這張牌已不在你的手上。", ephemeral=True)
            return
        card = session.game.visible_definition(self.user_id, instance)
        embed = discord.Embed(
            title=card.name_zh_hant,
            description=f"日文：{card.name_ja}\n{godfield_card_summary(card)}",
            color=discord.Color.gold(),
        )
        filename = f"godfield-{card.image_name}.webp"
        embed.set_image(url=f"attachment://{filename}")
        await interaction.response.send_message(
            embed=embed,
            file=discord.File(str(card.image_file), filename=filename),
            ephemeral=True,
        )


class GodfieldHandView(discord.ui.View):
    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        super().__init__(timeout=180)
        cards = cog.godfield_sessions[channel_id].game.usable_cards(user_id)
        for offset in range(0, min(len(cards), 125), 25):
            self.add_item(
                GodfieldImageSelect(
                    cog,
                    channel_id,
                    user_id,
                    cards[offset : offset + 25],
                    offset // 25 + 1,
                )
            )


class GodfieldTargetSelect(discord.ui.Select):
    def __init__(
        self,
        cog: "CardsCog",
        channel_id: int,
        user_id: int,
        card_uids: list[str],
    ) -> None:
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        self.card_uids = card_uids
        game = cog.godfield_sessions[channel_id].game
        self.version = game.version
        options = [
            discord.SelectOption(
                label=(f"{player.name}（自己）" if player.user_id == user_id else player.name),
                value=str(player.user_id),
            )
            for player in game.players
            if player.alive
        ]
        super().__init__(
            placeholder="選擇攻擊目標",
            options=options,
            custom_id=f"card:godfield:{channel_id}:{self.version}:attack-target",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await require_current_godfield_component(
            self.cog, interaction, self.channel_id, self.version
        ):
            return
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("這不是你的目標選單。", ephemeral=True)
            return
        await self.cog.submit_godfield_attack(
            interaction,
            self.channel_id,
            self.card_uids,
            int(self.values[0]),
        )


class GodfieldTargetView(discord.ui.View):
    def __init__(
        self,
        cog: "CardsCog",
        channel_id: int,
        user_id: int,
        card_uids: list[str],
    ) -> None:
        super().__init__(timeout=120)
        self.add_item(GodfieldTargetSelect(cog, channel_id, user_id, card_uids))


class GodfieldAttackSelect(discord.ui.Select):
    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        game = cog.godfield_sessions[channel_id].game
        self.version = game.version
        options = []
        for instance in game.usable_cards(user_id):
            real_card = game.definition(instance)
            card = game.visible_definition(user_id, instance)
            if (
                real_card.category in {"weapons", "armor", "sundries", "miracles"}
                and (
                    real_card.attack is not None
                    or real_card.ability
                    in {"atkBy2xMP", "setElement", "doubleAtk", "attackEveryEnemy", "cutCost"}
                )
            ):
                options.append(
                    discord.SelectOption(
                        label=card.name_zh_hant[:100],
                        value=instance.uid,
                        description=godfield_card_summary(card)[:100],
                    )
                )
        super().__init__(
            placeholder="選 1 張主武器，可再搭配追加武器",
            min_values=1,
            max_values=min(25, len(options)),
            options=options,
            custom_id=f"card:godfield:{channel_id}:{self.version}:attack",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await require_current_godfield_component(
            self.cog, interaction, self.channel_id, self.version
        ):
            return
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("這不是你的攻擊選單。", ephemeral=True)
            return
        await interaction.response.edit_message(
            content="選擇這次攻擊的目標：",
            view=GodfieldTargetView(
                self.cog, self.channel_id, self.user_id, list(self.values)
            ),
        )


class GodfieldAttackView(discord.ui.View):
    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        super().__init__(timeout=120)
        self.add_item(GodfieldAttackSelect(cog, channel_id, user_id))


class GodfieldItemSelect(discord.ui.Select):
    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        game = cog.godfield_sessions[channel_id].game
        self.version = game.version
        options = []
        active_abilities = {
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
        for instance in game.usable_cards(user_id):
            real_card = game.definition(instance)
            card = game.visible_definition(user_id, instance)
            if (
                real_card.category in {"sundries", "miracles"}
                and real_card.ability in active_abilities
            ):
                options.append(
                    discord.SelectOption(
                        label=card.name_zh_hant[:100],
                        value=instance.uid,
                        description=godfield_card_summary(card)[:100],
                    )
                )
        super().__init__(
            placeholder="選擇要使用的資源牌",
            options=options,
            custom_id=f"card:godfield:{channel_id}:{self.version}:item",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await require_current_godfield_component(
            self.cog, interaction, self.channel_id, self.version
        ):
            return
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("這不是你的選單。", ephemeral=True)
            return
        session = self.cog.godfield_sessions.get(self.channel_id)
        if session is None:
            await interaction.response.send_message("牌局已不存在。", ephemeral=True)
            return
        instance = next(
            item
            for item in session.game.usable_cards(self.user_id)
            if item.uid == self.values[0]
        )
        card = session.game.definition(instance)
        global_abilities = {"callPhenomenon"}
        if card.ability in global_abilities:
            await self.cog.submit_godfield_item(
                interaction, self.channel_id, self.values[0], self.user_id
            )
            return
        await interaction.response.edit_message(
            content="選擇這件神器的目標：",
            view=GodfieldItemTargetView(
                self.cog, self.channel_id, self.user_id, self.values[0]
            ),
        )


class GodfieldItemView(discord.ui.View):
    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        super().__init__(timeout=120)
        self.add_item(GodfieldItemSelect(cog, channel_id, user_id))


class GodfieldItemTargetSelect(discord.ui.Select):
    def __init__(
        self,
        cog: "CardsCog",
        channel_id: int,
        user_id: int,
        card_uid: str,
    ) -> None:
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        self.card_uid = card_uid
        game = cog.godfield_sessions[channel_id].game
        self.version = game.version
        options = [
            discord.SelectOption(
                label=(f"{player.name}（自己）" if player.user_id == user_id else player.name),
                value=str(player.user_id),
            )
            for player in game.players
            if player.alive
        ]
        super().__init__(
            placeholder="選擇目標",
            options=options,
            custom_id=f"card:godfield:{channel_id}:{self.version}:item-target",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await require_current_godfield_component(
            self.cog, interaction, self.channel_id, self.version
        ):
            return
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("這不是你的目標選單。", ephemeral=True)
            return
        await self.cog.submit_godfield_item(
            interaction,
            self.channel_id,
            self.card_uid,
            int(self.values[0]),
        )


class GodfieldItemTargetView(discord.ui.View):
    def __init__(
        self,
        cog: "CardsCog",
        channel_id: int,
        user_id: int,
        card_uid: str,
    ) -> None:
        super().__init__(timeout=120)
        self.add_item(GodfieldItemTargetSelect(cog, channel_id, user_id, card_uid))


class GodfieldDefenseSelect(discord.ui.Select):
    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        game = cog.godfield_sessions[channel_id].game
        self.version = game.version
        pending = game.pending_attack
        options = []
        if pending is not None:
            for instance in game.usable_cards(user_id):
                real_card = game.definition(instance)
                card = game.visible_definition(user_id, instance)
                normal = real_card.defense is not None and can_defend(
                    pending.element, real_card.element
                )
                weapon_reaction = (
                    pending.attack_kind == "weapon"
                    and pending.element is None
                    and real_card.ability
                    in {"bounceWeapon", "reflectWeapon", "blockWeapon"}
                )
                miracle_reaction = (
                    pending.attack_kind == "miracle"
                    and real_card.ability
                    in {"bounceMiracle", "reflectMiracle", "blockMiracle"}
                )
                universal = real_card.ability in {
                    "filterAtkElement",
                    "reflectAnything",
                    "counterAtk",
                    "counter2xAtk",
                    "counterBoost2xMP",
                    "counterTakeCP",
                    "counterCurse",
                    "cutCost",
                }
                if normal or weapon_reaction or miracle_reaction or universal:
                    options.append(
                        discord.SelectOption(
                            label=card.name_zh_hant[:100],
                            value=instance.uid,
                            description=godfield_card_summary(card)[:100],
                        )
                    )
        super().__init__(
            placeholder="選擇任意張合法防具",
            min_values=1,
            max_values=min(25, len(options)),
            options=options,
            custom_id=f"card:godfield:{channel_id}:{self.version}:defense",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await require_current_godfield_component(
            self.cog, interaction, self.channel_id, self.version
        ):
            return
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("這不是你的防禦選單。", ephemeral=True)
            return
        await self.cog.submit_godfield_defense(
            interaction, self.channel_id, list(self.values)
        )


class GodfieldDefenseView(discord.ui.View):
    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        super().__init__(timeout=None)
        self.add_item(GodfieldDefenseSelect(cog, channel_id, user_id))


class GodfieldEndTurnModal(discord.ui.Modal, title="調整終末回合"):
    value = discord.ui.TextInput(
        label="第幾個行動回合進入終末階段？",
        min_length=1,
        max_length=9,
    )

    def __init__(self, cog: "CardsCog", channel_id: int, current: int) -> None:
        version = cog.godfield_sessions[channel_id].game.version
        super().__init__(
            custom_id=f"card:godfield:{channel_id}:{version}:end-turn-modal"
        )
        self.cog = cog
        self.channel_id = channel_id
        self.version = version
        self.value.default = str(current)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await require_current_godfield_component(
            self.cog, interaction, self.channel_id, self.version
        ):
            return
        try:
            value = int(str(self.value.value))
        except ValueError:
            await interaction.response.send_message("終末回合必須是正整數。", ephemeral=True)
            return
        await self.cog.set_godfield_end_turn(interaction, self.channel_id, value)


class GodfieldExchangeModal(discord.ui.Modal, title="找換資源"):
    hp = discord.ui.TextInput(label="HP", min_length=1, max_length=2)
    mp = discord.ui.TextInput(label="MP", min_length=1, max_length=2)
    money = discord.ui.TextInput(label="金錢", min_length=1, max_length=2)

    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        version = cog.godfield_sessions[channel_id].game.version
        super().__init__(
            custom_id=f"card:godfield:{channel_id}:{version}:exchange-modal"
        )
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        self.version = version
        player = cog.godfield_sessions[channel_id].game.player(user_id)
        self.hp.default = str(player.hp)
        self.mp.default = str(player.mp)
        self.money.default = str(player.money)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await require_current_godfield_component(
            self.cog, interaction, self.channel_id, self.version
        ):
            return
        try:
            values = (
                int(str(self.hp.value)),
                int(str(self.mp.value)),
                int(str(self.money.value)),
            )
        except ValueError:
            await interaction.response.send_message(
                "HP、MP 與金錢都要輸入整數。", ephemeral=True
            )
            return
        await self.cog.submit_godfield_exchange(
            interaction, self.channel_id, *values
        )


class GodfieldDiscardSelect(discord.ui.Select):
    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        game = cog.godfield_sessions[channel_id].game
        self.version = game.version
        options = []
        for instance in game.hand(user_id):
            card = game.visible_definition(user_id, instance)
            real = game.definition(instance)
            if real.category == "weapons" or real.ability in {"revive", "attractDanger"}:
                continue
            options.append(
                discord.SelectOption(
                    label=card.name_zh_hant[:100],
                    value=instance.uid,
                    description=godfield_card_summary(card)[:100],
                )
            )
        action = "犧牲" if game.apocalypse_active else "捨棄"
        super().__init__(
            placeholder=f"選擇要{action}的神器",
            options=options,
            custom_id=f"card:godfield:{channel_id}:{self.version}:discard",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await require_current_godfield_component(
            self.cog, interaction, self.channel_id, self.version
        ):
            return
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("這不是你的選單。", ephemeral=True)
            return
        await self.cog.submit_godfield_discard(
            interaction, self.channel_id, self.values[0]
        )


class GodfieldDiscardView(discord.ui.View):
    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        super().__init__(timeout=120)
        self.add_item(GodfieldDiscardSelect(cog, channel_id, user_id))


class GodfieldSellItemSelect(discord.ui.Select):
    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        game = cog.godfield_sessions[channel_id].game
        self.version = game.version
        options = []
        for instance in game.hand(user_id):
            card = game.visible_definition(user_id, instance)
            if game.definition(instance).ability == "sell":
                continue
            options.append(
                discord.SelectOption(
                    label=card.name_zh_hant[:100],
                    value=instance.uid,
                    description=godfield_card_summary(card)[:100],
                )
            )
        super().__init__(
            placeholder="選擇要強制賣出的神器",
            options=options,
            custom_id=f"card:godfield:{channel_id}:{self.version}:sell-item",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await require_current_godfield_component(
            self.cog, interaction, self.channel_id, self.version
        ):
            return
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("這不是你的選單。", ephemeral=True)
            return
        await interaction.response.edit_message(
            content="選擇要把商品賣給哪位敵人：",
            view=GodfieldTradeTargetView(
                self.cog,
                self.channel_id,
                self.user_id,
                action="sell",
                item_uid=self.values[0],
            ),
        )


class GodfieldSellItemView(discord.ui.View):
    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        super().__init__(timeout=120)
        self.add_item(GodfieldSellItemSelect(cog, channel_id, user_id))


class GodfieldTradeTargetSelect(discord.ui.Select):
    def __init__(
        self,
        cog: "CardsCog",
        channel_id: int,
        user_id: int,
        *,
        action: str,
        item_uid: str | None = None,
    ) -> None:
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        self.action = action
        self.item_uid = item_uid
        game = cog.godfield_sessions[channel_id].game
        self.version = game.version
        options = [
            discord.SelectOption(label=player.name, value=str(player.user_id))
            for player in game.players
            if player.alive and player.user_id != user_id
        ]
        super().__init__(
            placeholder="選擇敵人",
            options=options,
            custom_id=f"card:godfield:{channel_id}:{self.version}:trade-target:{action}",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await require_current_godfield_component(
            self.cog, interaction, self.channel_id, self.version
        ):
            return
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("這不是你的選單。", ephemeral=True)
            return
        target_id = int(self.values[0])
        if self.action == "sell" and self.item_uid is not None:
            await self.cog.submit_godfield_sell(
                interaction, self.channel_id, self.item_uid, target_id
            )
        else:
            await self.cog.submit_godfield_buy(
                interaction, self.channel_id, target_id
            )


class GodfieldTradeTargetView(discord.ui.View):
    def __init__(
        self,
        cog: "CardsCog",
        channel_id: int,
        user_id: int,
        *,
        action: str,
        item_uid: str | None = None,
    ) -> None:
        super().__init__(timeout=120)
        self.add_item(
            GodfieldTradeTargetSelect(
                cog,
                channel_id,
                user_id,
                action=action,
                item_uid=item_uid,
            )
        )


class GodfieldTradeView(discord.ui.View):
    def __init__(self, cog: "CardsCog", channel_id: int, user_id: int) -> None:
        super().__init__(timeout=120)
        self.cog = cog
        self.channel_id = channel_id
        self.user_id = user_id
        game = cog.godfield_sessions[channel_id].game
        self.version = game.version
        hand = game.hand(user_id)
        abilities = {
            game.definition(instance).ability for instance in hand
        }
        if "exchange" in abilities:
            button = discord.ui.Button(
                label="找換",
                style=discord.ButtonStyle.primary,
                custom_id=f"card:godfield:{channel_id}:{self.version}:exchange",
            )
            button.callback = self._exchange
            self.add_item(button)
        if "sell" in abilities and any(
            game.definition(instance).ability != "sell" for instance in hand
        ):
            button = discord.ui.Button(
                label="賣",
                style=discord.ButtonStyle.danger,
                custom_id=f"card:godfield:{channel_id}:{self.version}:sell",
            )
            button.callback = self._sell
            self.add_item(button)
        if "buy" in abilities:
            button = discord.ui.Button(
                label="買",
                style=discord.ButtonStyle.success,
                custom_id=f"card:godfield:{channel_id}:{self.version}:buy",
            )
            button.callback = self._buy
            self.add_item(button)

    async def _check(self, interaction: discord.Interaction) -> bool:
        if not await require_current_godfield_component(
            self.cog, interaction, self.channel_id, self.version
        ):
            return False
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("這不是你的交易選單。", ephemeral=True)
            return False
        return True

    async def _exchange(self, interaction: discord.Interaction) -> None:
        if await self._check(interaction):
            await interaction.response.send_modal(
                GodfieldExchangeModal(self.cog, self.channel_id, self.user_id)
            )

    async def _sell(self, interaction: discord.Interaction) -> None:
        if await self._check(interaction):
            await interaction.response.edit_message(
                content="選擇要賣出的神器：",
                view=GodfieldSellItemView(self.cog, self.channel_id, self.user_id),
            )

    async def _buy(self, interaction: discord.Interaction) -> None:
        if await self._check(interaction):
            await interaction.response.edit_message(
                content="選擇要隨機抽取一件神器的敵人：",
                view=GodfieldTradeTargetView(
                    self.cog, self.channel_id, self.user_id, action="buy"
                ),
            )


class GodfieldView(discord.ui.View):
    def __init__(self, cog: "CardsCog", channel_id: int) -> None:
        super().__init__(timeout=None)
        self.cog = cog
        self.channel_id = channel_id
        session = cog.godfield_sessions[channel_id]
        game = session.game
        self.version = game.version
        if game.phase is GodfieldPhase.LOBBY:
            self._button("加入", discord.ButtonStyle.success, "join", self._join)
            self._button("離開", discord.ButtonStyle.secondary, "leave", self._leave)
            if session.confirming:
                self._button("確認參加", discord.ButtonStyle.primary, "confirm", self._confirm)
            else:
                self._button("調整終末回合", discord.ButtonStyle.secondary, "end_turn", self._end_turn)
                self._button("開始確認", discord.ButtonStyle.primary, "start", self._start)
        elif game.phase is GodfieldPhase.PLAYING:
            self._button("看手牌／牌圖", discord.ButtonStyle.secondary, "hand", self._hand)
            self._button("攻擊", discord.ButtonStyle.danger, "attack", self._attack)
            self._button("使用資源牌", discord.ButtonStyle.success, "item", self._item)
            self._button("交易", discord.ButtonStyle.secondary, "trade", self._trade)
            self._button(
                "犧牲" if game.apocalypse_active else "捨棄",
                discord.ButtonStyle.secondary,
                "discard",
                self._discard,
            )
            self._button("祈禱", discord.ButtonStyle.primary, "pray", self._pray)
        elif game.phase is GodfieldPhase.WAITING_FOR_DEFENSE:
            self._button("看手牌／牌圖", discord.ButtonStyle.secondary, "hand", self._hand)
            pending = game.pending_attack
            if pending is not None:
                legal = [
                    instance
                    for instance in game.usable_cards(pending.target_id)
                    if (
                        (
                            game.definition(instance).defense is not None
                            and can_defend(
                                pending.element, game.definition(instance).element
                            )
                        )
                        or game.definition(instance).ability
                        in {
                            "filterAtkElement",
                            "reflectAnything",
                            "counterAtk",
                            "counter2xAtk",
                            "counterBoost2xMP",
                            "counterTakeCP",
                            "counterCurse",
                            "cutCost",
                            "bounceWeapon",
                            "reflectWeapon",
                            "blockWeapon",
                            "bounceMiracle",
                            "reflectMiracle",
                            "blockMiracle",
                        }
                    )
                ]
                if legal:
                    self._button("選擇防具", discord.ButtonStyle.success, "defend", self._defend)
            self._button("不防禦", discord.ButtonStyle.danger, "no_defense", self._no_defense)
        elif game.phase is GodfieldPhase.WAITING_FOR_PURCHASE:
            self._button("看手牌／牌圖", discord.ButtonStyle.secondary, "hand", self._hand)
            self._button("買下", discord.ButtonStyle.success, "buy_yes", self._buy_yes)
            self._button("不買", discord.ButtonStyle.danger, "buy_no", self._buy_no)
        else:
            self._button("關閉牌桌", discord.ButtonStyle.danger, "close", self._close)

    def _button(self, label: str, style: discord.ButtonStyle, action: str, callback) -> None:
        button = discord.ui.Button(
            label=label,
            style=style,
            custom_id=(
                f"card:godfield:{self.channel_id}:{self.version}:{action}"
            ),
        )

        async def guarded(interaction: discord.Interaction) -> None:
            session = self.cog.godfield_sessions.get(self.channel_id)
            if session is None or session.game.version != self.version:
                await interaction.response.send_message(
                    "這是舊回合的按鈕，請使用最新牌桌訊息。",
                    ephemeral=True,
                )
                return
            await callback(interaction)

        button.callback = guarded
        self.add_item(button)

    async def _join(self, interaction: discord.Interaction) -> None:
        await self.cog.join_godfield(interaction, self.channel_id)

    async def _leave(self, interaction: discord.Interaction) -> None:
        await self.cog.leave_godfield(interaction, self.channel_id)

    async def _start(self, interaction: discord.Interaction) -> None:
        await self.cog.start_godfield_confirmation(interaction, self.channel_id)

    async def _confirm(self, interaction: discord.Interaction) -> None:
        await self.cog.confirm_godfield(interaction, self.channel_id)

    async def _end_turn(self, interaction: discord.Interaction) -> None:
        session = self.cog.godfield_sessions[self.channel_id]
        await interaction.response.send_modal(
            GodfieldEndTurnModal(self.cog, self.channel_id, session.game.end_turn)
        )

    async def _hand(self, interaction: discord.Interaction) -> None:
        await self.cog.show_godfield_hand(interaction, self.channel_id)

    async def _attack(self, interaction: discord.Interaction) -> None:
        await self.cog.show_godfield_attack(interaction, self.channel_id)

    async def _item(self, interaction: discord.Interaction) -> None:
        await self.cog.show_godfield_item(interaction, self.channel_id)

    async def _trade(self, interaction: discord.Interaction) -> None:
        await self.cog.show_godfield_trade(interaction, self.channel_id)

    async def _discard(self, interaction: discord.Interaction) -> None:
        await self.cog.show_godfield_discard(interaction, self.channel_id)

    async def _pray(self, interaction: discord.Interaction) -> None:
        await self.cog.pray_godfield(interaction, self.channel_id)

    async def _defend(self, interaction: discord.Interaction) -> None:
        await self.cog.show_godfield_defense(interaction, self.channel_id)

    async def _no_defense(self, interaction: discord.Interaction) -> None:
        await self.cog.submit_godfield_defense(interaction, self.channel_id, [])

    async def _buy_yes(self, interaction: discord.Interaction) -> None:
        await self.cog.submit_godfield_purchase(interaction, self.channel_id, True)

    async def _buy_no(self, interaction: discord.Interaction) -> None:
        await self.cog.submit_godfield_purchase(interaction, self.channel_id, False)

    async def _close(self, interaction: discord.Interaction) -> None:
        await self.cog.end_godfield(interaction, self.channel_id, flipped=False)


class CardsCog(commands.Cog):
    card = app_commands.Group(name="card", description="卡牌活動與遊戲")
    # `poker` is the newcomer-friendly launcher with a game picker. The
    # underscored groups are direct, mode-specific entrances.
    poker = app_commands.Group(name="poker", description="撲克牌遊戲", parent=card)
    poker_big_two = app_commands.Group(
        name="poker_big_two", description="大老二", parent=card
    )
    poker_old_maid = app_commands.Group(
        name="poker_old_maid", description="抽鬼牌", parent=card
    )
    poker_99 = app_commands.Group(name="poker_99", description="99 一般模式", parent=card)
    poker_99_party = app_commands.Group(
        name="poker_99_party", description="99 Party 模式", parent=card
    )
    uno = app_commands.Group(name="uno", description="UNO 快速建立與共同操作", parent=card)
    uno_normal = app_commands.Group(name="uno_normal", description="UNO 一般模式", parent=card)
    uno_jump_in = app_commands.Group(name="uno_jump_in", description="UNO Jump-In 模式", parent=card)
    uno_combo = app_commands.Group(name="uno_combo", description="UNO 連出模式", parent=card)
    uno_party = app_commands.Group(name="uno_party", description="UNO Party 模式", parent=card)
    werewolf = app_commands.Group(name="werewolf", description="狼人殺", parent=card)
    tarot = app_commands.Group(name="tarot", description="塔羅快速建立", parent=card)
    tarot_rws_daily = app_commands.Group(
        name="tarot_rws_daily", description="RWS 每日一張", parent=card
    )
    tarot_rws_single = app_commands.Group(
        name="tarot_rws_single", description="RWS 單張指引", parent=card
    )
    tarot_rws_three = app_commands.Group(
        name="tarot_rws_three", description="RWS 過去現在未來", parent=card
    )
    tarot_rws_relationship = app_commands.Group(
        name="tarot_rws_relationship", description="RWS 六張關係牌陣", parent=card
    )
    tarot_rws_celtic = app_commands.Group(
        name="tarot_rws_celtic", description="RWS 凱爾特十字", parent=card
    )
    tarot_rws_custom = app_commands.Group(
        name="tarot_rws_custom", description="RWS 自訂張數", parent=card
    )
    story = app_commands.Group(name="story", description="故事靈感卡", parent=card)
    oracle = app_commands.Group(name="oracle", description="Emoji 神諭卡", parent=card)
    godfield = app_commands.Group(name="godfield", description="神界多人對戰", parent=card)

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.tables: dict[int, TableSession] = {}
        self.tarot_sessions: dict[int, TarotTableSession] = {}
        self.werewolf_sessions: dict[int, WerewolfTableSession] = {}
        self.godfield_sessions: dict[int, GodfieldTableSession] = {}
        self._content_store: CardContentStore | None = None
        shared_store = getattr(bot, "session_store", None)
        self.session_store = shared_store if shared_store is not None else SessionStore()
        self.closed_thread_hosts = self.session_store.closed_thread_hosts()

    @staticmethod
    def _raw_option(data: dict, name: str) -> str | None:
        for option in data.get("options", []):
            if option.get("name") == name and "value" in option:
                return str(option["value"])
            nested = CardsCog._raw_option(option, name)
            if nested is not None:
                return nested
        return None

    @classmethod
    def _module_for_interaction(cls, interaction: discord.Interaction) -> str | None:
        command = interaction.command
        qualified_name = command.qualified_name if command is not None else ""
        if qualified_name.endswith(" help"):
            return None
        if qualified_name.startswith("card poker_big_two"):
            return "big_two"
        if qualified_name.startswith("card poker_old_maid"):
            return "old_maid"
        if qualified_name.startswith(("card poker_99", "card poker_99_party")):
            return "ninety_nine"
        if qualified_name.startswith(("card uno", "card uno_")):
            return "uno"
        if qualified_name.startswith("card werewolf"):
            return "werewolf"
        if qualified_name.startswith("card tarot"):
            return "tarot"
        if qualified_name.startswith("card story"):
            return "story"
        if qualified_name.startswith("card oracle"):
            return "oracle"
        if qualified_name.startswith("card godfield"):
            return "godfield"
        if qualified_name in {"card poker create", "card poker create-thread"}:
            selected = cls._raw_option(interaction.data or {}, "game")
            return {
                "big_two": "big_two",
                "old_maid": "old_maid",
                "ninety_nine": "ninety_nine",
                "ninety_nine_party": "ninety_nine",
                "bluff_free": "cheat",
                "bluff_fixed": "cheat",
            }.get(selected or "")
        return None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        module_key = self._module_for_interaction(interaction)
        if module_key is None or interaction.guild_id is None:
            return True
        module = MODULE_BY_KEY[module_key]
        if self.session_store.is_module_enabled(
            interaction.guild_id,
            module_key,
            default=module.default_enabled,
        ):
            return True
        message = (
            f"本伺服器已停用「{module.name}」。具備「管理伺服器」權限的人，"
            "可以使用 `/card settings` 重新開啟。"
        )
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
        return False

    def restore_sessions(self) -> int:
        """Restore durable state and reconnect persistent component handlers."""
        restored = 0
        for stored in self.session_store.load_all():
            try:
                if stored.session_type in {"poker", "uno"}:
                    session = TableSession(
                        deserialize_game(stored.game_type, stored.state),
                        guild_id=stored.guild_id,
                        message_id=stored.message_id,
                        thread_id=stored.thread_id,
                        order_message_id=stored.order_message_id,
                        confirming=stored.confirming,
                        ready_ids=set(stored.ready_ids),
                    )
                    self.tables[stored.channel_id] = session
                    self.bot.add_view(TableView(self, stored.channel_id))
                elif stored.session_type == "tarot":
                    session = TarotTableSession(
                        deserialize_tarot(stored.state),
                        guild_id=stored.guild_id,
                        message_id=stored.message_id,
                        thread_id=stored.thread_id,
                    )
                    self.tarot_sessions[stored.channel_id] = session
                    self.bot.add_view(TarotView(self, stored.channel_id))
                elif stored.session_type == "werewolf":
                    metadata = stored.state.get("_discord", {})
                    session = WerewolfTableSession(
                        deserialize_werewolf(stored.state),
                        guild_id=stored.guild_id,
                        parent_channel_id=int(metadata["parent_channel_id"]),
                        main_thread_id=stored.channel_id,
                        message_id=stored.message_id,
                        private_thread_ids={
                            int(user_id): int(thread_id)
                            for user_id, thread_id in metadata.get(
                                "private_thread_ids", {}
                            ).items()
                        },
                        wolf_thread_id=metadata.get("wolf_thread_id"),
                        morgue_thread_id=metadata.get("morgue_thread_id"),
                        confirming=stored.confirming,
                        ready_ids=set(stored.ready_ids),
                    )
                    self.werewolf_sessions[stored.channel_id] = session
                    main_view = WerewolfMainView(self, stored.channel_id)
                    if main_view.children:
                        self.bot.add_view(main_view)
                    self.bot.add_view(WerewolfRoleView(self, stored.channel_id))
                elif stored.session_type == "godfield":
                    session = GodfieldTableSession(
                        GodfieldGame.from_dict(stored.state),
                        guild_id=stored.guild_id,
                        message_id=stored.message_id,
                        thread_id=stored.thread_id,
                        confirming=stored.confirming,
                        ready_ids=set(stored.ready_ids),
                    )
                    self.godfield_sessions[stored.channel_id] = session
                    self.bot.add_view(GodfieldView(self, stored.channel_id))
                else:
                    continue
                restored += 1
            except (KeyError, TypeError, ValueError) as error:
                print(f"Skipping invalid saved session {stored.channel_id}: {error}")
        return restored

    @property
    def content_store(self) -> CardContentStore:
        if self._content_store is None:
            self._content_store = CardContentStore()
        return self._content_store

    def _persist_table(self, channel_id: int) -> None:
        session = self.tables.get(channel_id)
        if session is None or not session.guild_id:
            return
        if session.message is not None:
            session.message_id = session.message.id
        if session.order_message is not None:
            session.order_message_id = session.order_message.id
        self.session_store.save_table(
            channel_id=channel_id,
            guild_id=session.guild_id,
            game=session.game,
            thread_id=session.thread_id,
            message_id=session.message_id,
            order_message_id=session.order_message_id,
            confirming=session.confirming,
            ready_ids=session.ready_ids,
        )

    def _persist_tarot(self, channel_id: int) -> None:
        session = self.tarot_sessions.get(channel_id)
        if session is None or not session.guild_id:
            return
        if session.message is not None:
            session.message_id = session.message.id
        self.session_store.save_tarot(
            channel_id=channel_id,
            guild_id=session.guild_id,
            reading=session.reading,
            thread_id=session.thread_id,
            message_id=session.message_id,
        )

    def _persist_werewolf(self, main_thread_id: int) -> None:
        session = self.werewolf_sessions.get(main_thread_id)
        if session is None:
            return
        if session.message is not None:
            session.message_id = session.message.id
        self.session_store.save_werewolf(
            channel_id=main_thread_id,
            guild_id=session.guild_id,
            game=session.game,
            parent_channel_id=session.parent_channel_id,
            message_id=session.message_id,
            private_thread_ids=session.private_thread_ids,
            wolf_thread_id=session.wolf_thread_id,
            morgue_thread_id=session.morgue_thread_id,
            confirming=session.confirming,
            ready_ids=session.ready_ids,
        )

    def _persist_godfield(self, channel_id: int) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None or not session.guild_id:
            return
        if session.message is not None:
            session.message_id = session.message.id
        self.session_store.save_godfield(
            channel_id=channel_id,
            guild_id=session.guild_id,
            game=session.game,
            thread_id=session.thread_id,
            message_id=session.message_id,
            confirming=session.confirming,
            ready_ids=session.ready_ids,
        )

    async def _partial_message(
        self, channel_id: int, message_id: int | None
    ) -> discord.PartialMessage | None:
        if message_id is None:
            return None
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return None
        getter = getattr(channel, "get_partial_message", None)
        return getter(message_id) if getter is not None else None

    @poker_big_two.command(name="create", description="建立大老二牌桌")
    @app_commands.choices(location=LOCATION_CHOICES)
    @app_commands.guild_only()
    async def direct_big_two_create(
        self,
        interaction: discord.Interaction,
        location: app_commands.Choice[str],
        jokers: bool = False,
        triples: bool = True,
    ) -> None:
        await self._create_direct_table(
            interaction,
            BigTwoGame(
                interaction.user.id,
                include_jokers=jokers,
                allow_triples=triples,
            ),
            location.value,
        )

    @poker_old_maid.command(name="create", description="建立抽鬼牌牌桌")
    @app_commands.choices(location=LOCATION_CHOICES)
    @app_commands.guild_only()
    async def direct_old_maid_create(
        self, interaction: discord.Interaction, location: app_commands.Choice[str]
    ) -> None:
        await self._create_direct_table(
            interaction, OldMaidGame(interaction.user.id), location.value
        )

    @poker_99.command(name="create", description="建立 99 一般模式牌桌")
    @app_commands.choices(location=LOCATION_CHOICES)
    @app_commands.guild_only()
    async def direct_ninety_nine_create(
        self,
        interaction: discord.Interaction,
        location: app_commands.Choice[str],
        hand_size: app_commands.Range[int, 1, 10] = 5,
        starting_total: app_commands.Range[int, 0, 99] = 50,
        jokers: bool = False,
    ) -> None:
        await self._create_direct_table(
            interaction,
            NinetyNineGame(
                interaction.user.id,
                hand_size=hand_size,
                starting_total=starting_total,
                include_jokers=jokers,
            ),
            location.value,
        )

    @poker_99_party.command(name="create", description="建立 99 Party 模式牌桌")
    @app_commands.choices(location=LOCATION_CHOICES)
    @app_commands.guild_only()
    async def direct_ninety_nine_party_create(
        self,
        interaction: discord.Interaction,
        location: app_commands.Choice[str],
        hand_size: app_commands.Range[int, 1, 10] = 5,
        starting_total: app_commands.Range[int, 0, 99] = 50,
        jokers: bool = False,
    ) -> None:
        await self._create_direct_table(
            interaction,
            NinetyNineGame(
                interaction.user.id,
                hand_size=hand_size,
                starting_total=starting_total,
                include_jokers=jokers,
                party_mode=True,
            ),
            location.value,
        )

    @uno.command(name="create", description="用選單在目前頻道建立 UNO")
    @app_commands.choices(mode=UNO_MODE_CHOICES)
    @app_commands.guild_only()
    async def uno_quick_create(
        self,
        interaction: discord.Interaction,
        mode: app_commands.Choice[str],
        draw_stacking: bool = True,
        cross_stacking: bool = False,
        draw_to_play: bool = True,
        challenge: bool = True,
        penalty: app_commands.Range[int, 1, 20] = 2,
    ) -> None:
        await self._create_direct_table(
            interaction,
            self._new_uno_game(
                interaction,
                mode.value,
                draw_stacking,
                cross_stacking,
                draw_to_play,
                challenge,
                penalty,
            ),
            "channel",
        )

    @uno.command(name="create-thread", description="用選單建立 UNO 公開討論串")
    @app_commands.choices(mode=UNO_MODE_CHOICES)
    @app_commands.guild_only()
    async def uno_quick_create_thread(
        self,
        interaction: discord.Interaction,
        mode: app_commands.Choice[str],
        draw_stacking: bool = True,
        cross_stacking: bool = False,
        draw_to_play: bool = True,
        challenge: bool = True,
        penalty: app_commands.Range[int, 1, 20] = 2,
    ) -> None:
        await self._create_direct_table(
            interaction,
            self._new_uno_game(
                interaction,
                mode.value,
                draw_stacking,
                cross_stacking,
                draw_to_play,
                challenge,
                penalty,
            ),
            "thread",
        )

    async def _direct_uno_create(
        self,
        interaction: discord.Interaction,
        mode: str,
        location: app_commands.Choice[str],
        draw_stacking: bool,
        cross_stacking: bool,
        draw_to_play: bool,
        challenge: bool,
        penalty: int,
    ) -> None:
        await self._create_direct_table(
            interaction,
            self._new_uno_game(
                interaction,
                mode,
                draw_stacking,
                cross_stacking,
                draw_to_play,
                challenge,
                penalty,
            ),
            location.value,
        )

    @uno_normal.command(name="create", description="建立 UNO 一般模式")
    @app_commands.choices(location=LOCATION_CHOICES)
    @app_commands.guild_only()
    async def uno_normal_create(
        self, interaction: discord.Interaction, location: app_commands.Choice[str],
        draw_stacking: bool = True, cross_stacking: bool = False,
        draw_to_play: bool = True, challenge: bool = True,
        penalty: app_commands.Range[int, 1, 20] = 2,
    ) -> None:
        await self._direct_uno_create(interaction, "normal", location, draw_stacking, cross_stacking, draw_to_play, challenge, penalty)

    @uno_jump_in.command(name="create", description="建立 UNO Jump-In 模式")
    @app_commands.choices(location=LOCATION_CHOICES)
    @app_commands.guild_only()
    async def uno_jump_in_create(
        self, interaction: discord.Interaction, location: app_commands.Choice[str],
        draw_stacking: bool = True, cross_stacking: bool = False,
        draw_to_play: bool = True, challenge: bool = True,
        penalty: app_commands.Range[int, 1, 20] = 2,
    ) -> None:
        await self._direct_uno_create(interaction, "jump_in", location, draw_stacking, cross_stacking, draw_to_play, challenge, penalty)

    @uno_combo.command(name="create", description="建立 UNO 連出模式")
    @app_commands.choices(location=LOCATION_CHOICES)
    @app_commands.guild_only()
    async def uno_combo_create(
        self, interaction: discord.Interaction, location: app_commands.Choice[str],
        draw_stacking: bool = True, cross_stacking: bool = False,
        draw_to_play: bool = True, challenge: bool = True,
        penalty: app_commands.Range[int, 1, 20] = 2,
    ) -> None:
        await self._direct_uno_create(interaction, "combo", location, draw_stacking, cross_stacking, draw_to_play, challenge, penalty)

    @uno_party.command(name="create", description="建立 UNO Party 模式")
    @app_commands.choices(location=LOCATION_CHOICES)
    @app_commands.guild_only()
    async def uno_party_create(
        self, interaction: discord.Interaction, location: app_commands.Choice[str],
        draw_stacking: bool = True, cross_stacking: bool = False,
        draw_to_play: bool = True, challenge: bool = True,
        penalty: app_commands.Range[int, 1, 20] = 2,
    ) -> None:
        await self._direct_uno_create(interaction, "party", location, draw_stacking, cross_stacking, draw_to_play, challenge, penalty)

    @uno.command(name="join", description="加入目前頻道的 UNO 牌桌")
    @app_commands.guild_only()
    async def uno_join(self, interaction: discord.Interaction) -> None:
        await self.join_table(interaction, interaction.channel_id)

    @uno.command(name="leave", description="在開局前離開 UNO 牌桌")
    @app_commands.guild_only()
    async def uno_leave(self, interaction: discord.Interaction) -> None:
        await self.leave_table(interaction, interaction.channel_id)

    @uno.command(name="start", description="由房主開始或再玩一局")
    @app_commands.guild_only()
    async def uno_start(self, interaction: discord.Interaction) -> None:
        await self.start_table(interaction, interaction.channel_id)

    @uno.command(name="confirm", description="確認參加即將開始的 UNO 牌局")
    @app_commands.guild_only()
    async def uno_confirm(self, interaction: discord.Interaction) -> None:
        await self.confirm_table(interaction, interaction.channel_id)

    @uno.command(name="hand", description="私下查看自己的 UNO 手牌")
    @app_commands.guild_only()
    async def uno_hand(self, interaction: discord.Interaction) -> None:
        await self.show_hand(interaction, interaction.channel_id)

    @uno.command(name="table", description="查看目前 UNO 牌桌狀態")
    @app_commands.guild_only()
    async def uno_table(self, interaction: discord.Interaction) -> None:
        session = self._session(interaction.channel_id)
        if session is None or not isinstance(session.game, UnoGame):
            await self._error(interaction, "這個頻道目前沒有 UNO 牌桌。")
            return
        await interaction.response.send_message(embed=self.make_embed(session.game, session), ephemeral=True)

    @uno.command(name="close", description="由房主關閉目前 UNO 牌桌")
    @app_commands.guild_only()
    async def uno_close(self, interaction: discord.Interaction) -> None:
        await self.close_table(interaction, interaction.channel_id)

    @tarot.command(name="create", description="用選單建立塔羅牌局")
    @app_commands.choices(
        rules=[app_commands.Choice(name="Rider–Waite–Smith（RWS）", value="rws")],
        spread=[
            app_commands.Choice(name="每日一張", value="daily"),
            app_commands.Choice(name="單張指引", value="single"),
            app_commands.Choice(name="過去・現在・未來", value="three"),
            app_commands.Choice(name="六張關係牌陣", value="relationship"),
            app_commands.Choice(name="凱爾特十字", value="celtic"),
            app_commands.Choice(name="自訂張數", value="custom"),
        ],
        location=TAROT_LOCATION_CHOICES,
    )
    @app_commands.guild_only()
    async def tarot_quick_create(
        self,
        interaction: discord.Interaction,
        rules: app_commands.Choice[str],
        spread: app_commands.Choice[str],
        location: app_commands.Choice[str],
        reversals: bool = True,
        major_only: bool = False,
        question: app_commands.Range[str, 1, 300] | None = None,
        count: app_commands.Range[int, 1, 15] = 3,
    ) -> None:
        del rules  # The selected rule is encoded in the current single RWS implementation.
        if spread.value == "custom":
            selected = TarotSpread(
                "custom",
                f"自訂 {count} 張",
                tuple(
                    SpreadPosition(f"第 {index} 張", "依抽牌順序提供象徵性提示")
                    for index in range(1, count + 1)
                ),
                " ─── ".join(f"[{index}]" for index in range(1, count + 1)),
            )
        else:
            selected = TAROT_SPREADS[spread.value]
        await self._create_tarot(
            interaction, selected, location.value, reversals, major_only, question
        )

    @tarot_rws_daily.command(name="create", description="建立 RWS 每日一張牌局")
    @app_commands.choices(location=TAROT_LOCATION_CHOICES)
    @app_commands.guild_only()
    async def tarot_daily_create(
        self,
        interaction: discord.Interaction,
        location: app_commands.Choice[str],
        reversals: bool = True,
        major_only: bool = False,
        question: app_commands.Range[str, 1, 300] | None = None,
    ) -> None:
        await self._create_tarot(
            interaction, TAROT_SPREADS["daily"], location.value,
            reversals, major_only, question,
        )

    @tarot_rws_single.command(name="create", description="建立 RWS 單張指引牌局")
    @app_commands.choices(location=TAROT_LOCATION_CHOICES)
    @app_commands.guild_only()
    async def tarot_single_create(
        self,
        interaction: discord.Interaction,
        location: app_commands.Choice[str],
        reversals: bool = True,
        major_only: bool = False,
        question: app_commands.Range[str, 1, 300] | None = None,
    ) -> None:
        await self._create_tarot(
            interaction, TAROT_SPREADS["single"], location.value,
            reversals, major_only, question,
        )

    @tarot_rws_three.command(name="create", description="建立 RWS 三張牌局")
    @app_commands.choices(location=TAROT_LOCATION_CHOICES)
    @app_commands.guild_only()
    async def tarot_three_create(
        self,
        interaction: discord.Interaction,
        location: app_commands.Choice[str],
        reversals: bool = True,
        major_only: bool = False,
        question: app_commands.Range[str, 1, 300] | None = None,
    ) -> None:
        await self._create_tarot(
            interaction, TAROT_SPREADS["three"], location.value,
            reversals, major_only, question,
        )

    @tarot_rws_relationship.command(name="create", description="建立 RWS 六張關係牌陣")
    @app_commands.choices(location=TAROT_LOCATION_CHOICES)
    @app_commands.guild_only()
    async def tarot_relationship_create(
        self,
        interaction: discord.Interaction,
        location: app_commands.Choice[str],
        reversals: bool = True,
        major_only: bool = False,
        question: app_commands.Range[str, 1, 300] | None = None,
    ) -> None:
        await self._create_tarot(
            interaction, TAROT_SPREADS["relationship"], location.value,
            reversals, major_only, question,
        )

    @tarot_rws_celtic.command(name="create", description="建立 RWS 凱爾特十字牌陣")
    @app_commands.choices(location=TAROT_LOCATION_CHOICES)
    @app_commands.guild_only()
    async def tarot_celtic_create(
        self,
        interaction: discord.Interaction,
        location: app_commands.Choice[str],
        reversals: bool = True,
        major_only: bool = False,
        question: app_commands.Range[str, 1, 300] | None = None,
    ) -> None:
        await self._create_tarot(
            interaction, TAROT_SPREADS["celtic"], location.value,
            reversals, major_only, question,
        )

    @tarot_rws_custom.command(name="create", description="建立 RWS 自訂張數牌局")
    @app_commands.choices(location=TAROT_LOCATION_CHOICES)
    @app_commands.guild_only()
    async def tarot_custom_create(
        self,
        interaction: discord.Interaction,
        count: app_commands.Range[int, 1, 15],
        location: app_commands.Choice[str],
        reversals: bool = True,
        major_only: bool = False,
        question: app_commands.Range[str, 1, 300] | None = None,
    ) -> None:
        spread = TarotSpread(
            "custom",
            f"自訂 {count} 張",
            tuple(
                SpreadPosition(f"第 {index} 張", "依抽牌順序提供象徵性提示")
                for index in range(1, count + 1)
            ),
            " ─── ".join(f"[{index}]" for index in range(1, count + 1)),
        )
        await self._create_tarot(
            interaction, spread, location.value, reversals, major_only, question
        )

    @story.command(name="three", description="抽人、地、事各一張")
    @app_commands.choices(source=SOURCE_CHOICES)
    @app_commands.guild_only()
    async def story_three(
        self, interaction: discord.Interaction, source: app_commands.Choice[str]
    ) -> None:
        await self._draw_story_preset(interaction, "three", source.value)

    @story.command(name="full", description="抽一套六張完整故事靈感")
    @app_commands.choices(source=SOURCE_CHOICES)
    @app_commands.guild_only()
    async def story_full(
        self, interaction: discord.Interaction, source: app_commands.Choice[str]
    ) -> None:
        await self._draw_story_preset(interaction, "full", source.value)

    @story.command(name="character", description="抽人物、特徵、目標、秘密各一張")
    @app_commands.choices(source=SOURCE_CHOICES)
    @app_commands.guild_only()
    async def story_character(
        self, interaction: discord.Interaction, source: app_commands.Choice[str]
    ) -> None:
        await self._draw_story_preset(interaction, "character", source.value)

    @story.command(name="hook", description="抽事件、衝突、秘密各一張")
    @app_commands.choices(source=SOURCE_CHOICES)
    @app_commands.guild_only()
    async def story_hook(
        self, interaction: discord.Interaction, source: app_commands.Choice[str]
    ) -> None:
        await self._draw_story_preset(interaction, "hook", source.value)

    @story.command(name="scene", description="場景模式：自由設定十種故事卡的張數")
    @app_commands.choices(source=SOURCE_CHOICES)
    @app_commands.guild_only()
    async def story_scene(
        self,
        interaction: discord.Interaction,
        source: app_commands.Choice[str],
        person: app_commands.Range[int, 0, 10] = 0,
        person_trait: app_commands.Range[int, 0, 10] = 0,
        event: app_commands.Range[int, 0, 10] = 0,
        time: app_commands.Range[int, 0, 10] = 0,
        location: app_commands.Range[int, 0, 10] = 0,
        object: app_commands.Range[int, 0, 10] = 0,
        conflict: app_commands.Range[int, 0, 10] = 0,
        mood: app_commands.Range[int, 0, 10] = 0,
        goal: app_commands.Range[int, 0, 10] = 0,
        secret: app_commands.Range[int, 0, 10] = 0,
    ) -> None:
        counts = {
            "person": person, "person_trait": person_trait, "event": event,
            "time": time, "location": location, "object": object,
            "conflict": conflict, "mood": mood, "goal": goal, "secret": secret,
        }
        await self._draw_story(interaction, "場景模式", counts, source.value)

    @story.command(name="custom", description="自訂十種故事卡的抽取張數")
    @app_commands.choices(source=SOURCE_CHOICES)
    @app_commands.guild_only()
    async def story_custom(
        self,
        interaction: discord.Interaction,
        source: app_commands.Choice[str],
        person: app_commands.Range[int, 0, 10] = 0,
        person_trait: app_commands.Range[int, 0, 10] = 0,
        event: app_commands.Range[int, 0, 10] = 0,
        time: app_commands.Range[int, 0, 10] = 0,
        location: app_commands.Range[int, 0, 10] = 0,
        object: app_commands.Range[int, 0, 10] = 0,
        conflict: app_commands.Range[int, 0, 10] = 0,
        mood: app_commands.Range[int, 0, 10] = 0,
        goal: app_commands.Range[int, 0, 10] = 0,
        secret: app_commands.Range[int, 0, 10] = 0,
    ) -> None:
        counts = {
            "person": person, "person_trait": person_trait, "event": event,
            "time": time, "location": location, "object": object,
            "conflict": conflict, "mood": mood, "goal": goal, "secret": secret,
        }
        await self._draw_story(interaction, "自訂故事包", counts, source.value)

    @story.command(name="add", description="新增一張伺服器自訂故事卡（管理員）")
    @app_commands.choices(category=STORY_CATEGORY_CHOICES)
    @app_commands.guild_only()
    async def story_add(
        self,
        interaction: discord.Interaction,
        category: app_commands.Choice[str],
        content: app_commands.Range[str, 1, 300],
    ) -> None:
        if not await self._require_content_admin(interaction):
            return
        assert interaction.guild_id is not None
        card_id = self.content_store.add_story(
            interaction.guild_id, category.value, content.strip(), interaction.user.id
        )
        await interaction.response.send_message(
            f"已新增故事卡 #{card_id}（{STORY_CATEGORY_NAMES[category.value]}）：{content.strip()}",
            ephemeral=True,
        )

    @story.command(name="list", description="列出本伺服器的自訂故事卡")
    @app_commands.choices(category=STORY_CATEGORY_CHOICES)
    @app_commands.guild_only()
    async def story_list(
        self,
        interaction: discord.Interaction,
        category: app_commands.Choice[str] | None = None,
    ) -> None:
        assert interaction.guild_id is not None
        records = self.content_store.list_story(
            interaction.guild_id, category.value if category else None
        )
        if not records:
            await interaction.response.send_message("這個伺服器還沒有自訂故事卡。", ephemeral=True)
            return
        text = "\n".join(
            f"#{record.id} [{STORY_CATEGORY_NAMES[record.category]}] {record.content}"
            for record in records
        )
        await self._send_text_or_file(interaction, "自訂故事卡", text, "story_cards.txt")

    @story.command(name="delete", description="刪除一張伺服器自訂故事卡（管理員）")
    @app_commands.guild_only()
    async def story_delete(self, interaction: discord.Interaction, card_id: int) -> None:
        if not await self._require_content_admin(interaction):
            return
        assert interaction.guild_id is not None
        deleted = self.content_store.delete_story(interaction.guild_id, card_id)
        await interaction.response.send_message(
            "已刪除。" if deleted else "找不到這個伺服器的該張卡片。", ephemeral=True
        )

    @story.command(name="export", description="匯出本伺服器的自訂故事牌庫")
    @app_commands.guild_only()
    async def story_export(self, interaction: discord.Interaction) -> None:
        assert interaction.guild_id is not None
        records = self.content_store.list_story(interaction.guild_id)
        payload = [
            {"category": item.category, "content": item.content} for item in records
        ]
        await self._send_json(interaction, payload, "story_cards.json")

    @story.command(name="import", description="以 JSON 檔或多行文字匯入故事牌庫（管理員）")
    @app_commands.choices(category=STORY_CATEGORY_CHOICES)
    @app_commands.guild_only()
    async def story_import(
        self,
        interaction: discord.Interaction,
        file: discord.Attachment | None = None,
        category: app_commands.Choice[str] | None = None,
        text: app_commands.Range[str, 1, 4000] | None = None,
    ) -> None:
        if not await self._require_content_admin(interaction):
            return
        try:
            if (file is None) == (text is None):
                raise ValueError
            cards: list[tuple[str, str]] = []
            aliases = {
                **{name: name for name in STORY_CATEGORY_NAMES},
                "people": "person", "persons": "person", "characters": "person",
                "persontrait": "person_trait", "persontraits": "person_trait",
                "person_traits": "person_trait", "events": "event", "times": "time",
                "locations": "location", "objects": "object", "conflicts": "conflict",
                "moods": "mood", "goals": "goal", "secrets": "secret",
            }
            if file is not None:
                payload = json.loads((await file.read()).decode("utf-8-sig"))
                if isinstance(payload, list):
                    cards = [
                        (aliases[str(item["category"]).lower()], str(item["content"]).strip())
                        for item in payload
                    ]
                elif isinstance(payload, dict):
                    for raw_category, values in payload.items():
                        key = aliases.get(str(raw_category).lower())
                        if key is None or not isinstance(values, list):
                            raise ValueError
                        cards.extend((key, str(value).strip()) for value in values)
                else:
                    raise ValueError
            else:
                assert text is not None
                lines = [line.strip() for line in text.splitlines() if line.strip()]
                selected = category.value if category else None
                if lines and lines[0].lower().startswith("category:"):
                    header = lines.pop(0).split(":", 1)[1].strip().lower()
                    header_aliases = {
                        "person": "person", "persontrait": "person_trait",
                        "person_trait": "person_trait", "event": "event", "time": "time",
                        "location": "location", "object": "object", "conflict": "conflict",
                        "mood": "mood", "goal": "goal", "secret": "secret",
                    }
                    selected = header_aliases.get(header)
                if selected is None:
                    raise ValueError
                cards = [(selected, line) for line in lines]
            if not cards or len(cards) > 500:
                raise ValueError
            if any(category not in STORY_CATEGORY_NAMES or not content for category, content in cards):
                raise ValueError
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError):
            await interaction.response.send_message(
                "格式不正確。請只提供一個 JSON 檔，或選分類後貼上多行文字；一次最多 500 張。",
                ephemeral=True,
            )
            return
        assert interaction.guild_id is not None
        count = self.content_store.add_story_many(
            interaction.guild_id, cards, interaction.user.id
        )
        await interaction.response.send_message(f"已匯入 {count} 張故事卡。", ephemeral=True)

    @oracle.command(name="draw", description="針對問題等機率抽取 1～10 張 Emoji／表符")
    @app_commands.choices(source=SOURCE_CHOICES, location=TAROT_LOCATION_CHOICES)
    @app_commands.guild_only()
    async def oracle_draw(
        self,
        interaction: discord.Interaction,
        source: app_commands.Choice[str],
        location: app_commands.Choice[str],
        question: app_commands.Range[str, 1, 300],
        count: app_commands.Range[int, 1, 10] = 1,
    ) -> None:
        normalized_question = question.strip()
        if not normalized_question:
            await interaction.response.send_message(
                "請輸入問題。", ephemeral=True
            )
            return
        await self._draw_oracle(
            interaction,
            count,
            source.value,
            location.value,
            normalized_question,
        )

    @oracle.command(name="add", description="加入本伺服器自己的自訂 Emoji 神諭卡（管理員）")
    @app_commands.guild_only()
    async def oracle_add(
        self,
        interaction: discord.Interaction,
        emoji: str,
    ) -> None:
        if not await self._require_content_admin(interaction):
            return
        guild_emoji = await self._owned_emoji(interaction, emoji)
        if guild_emoji is None:
            return
        assert interaction.guild_id is not None
        card_id = self.content_store.add_oracle(
            interaction.guild_id,
            guild_emoji.id,
            guild_emoji.name,
            guild_emoji.animated,
            interaction.user.id,
        )
        await interaction.response.send_message(
            f"已儲存神諭卡 #{card_id}：{guild_emoji}", ephemeral=True
        )

    @oracle.command(name="list", description="列出本伺服器的自訂 Emoji 神諭卡")
    @app_commands.guild_only()
    async def oracle_list(self, interaction: discord.Interaction) -> None:
        assert interaction.guild_id is not None
        records = self.content_store.list_oracle(interaction.guild_id)
        if not records:
            await interaction.response.send_message("這個伺服器還沒有自訂 Emoji 神諭卡。", ephemeral=True)
            return
        text = "\n".join(
            f"#{item.id} {item.emoji}（由 <@{item.created_by}> 加入）"
            for item in records
        )
        await self._send_text_or_file(interaction, "自訂 Emoji 神諭卡", text, "oracle_cards.txt")

    @oracle.command(name="delete", description="刪除一張自訂 Emoji 神諭卡（管理員）")
    @app_commands.guild_only()
    async def oracle_delete(self, interaction: discord.Interaction, card_id: int) -> None:
        if not await self._require_content_admin(interaction):
            return
        assert interaction.guild_id is not None
        deleted = self.content_store.delete_oracle(interaction.guild_id, card_id)
        await interaction.response.send_message(
            "已刪除。" if deleted else "找不到這個伺服器的該張卡片。", ephemeral=True
        )

    @oracle.command(name="export", description="匯出本伺服器的自訂 Emoji 神諭牌庫")
    @app_commands.guild_only()
    async def oracle_export(self, interaction: discord.Interaction) -> None:
        assert interaction.guild_id is not None
        records = self.content_store.list_oracle(interaction.guild_id)
        payload = [
            {
                "emoji": item.emoji,
                "emoji_id": item.emoji_id,
                "emoji_name": item.emoji_name,
                "animated": item.animated,
            }
            for item in records
        ]
        await self._send_json(interaction, payload, "oracle_cards.json")

    @oracle.command(name="import", description="匯入 JSON Emoji 神諭牌庫（管理員）")
    @app_commands.guild_only()
    async def oracle_import(
        self, interaction: discord.Interaction, file: discord.Attachment
    ) -> None:
        if not await self._require_content_admin(interaction):
            return
        try:
            payload = json.loads((await file.read()).decode("utf-8-sig"))
            if not isinstance(payload, list) or not 1 <= len(payload) <= 200:
                raise ValueError
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
            await interaction.response.send_message("檔案必須是 1～200 筆卡片的 JSON 陣列。", ephemeral=True)
            return
        imported = 0
        skipped = 0
        for item in payload:
            try:
                if not isinstance(item, dict) or {
                    "display_name", "category", "keywords", "element",
                    "adjectives", "meaning",
                } & item.keys():
                    raise ValueError
                emoji_text = str(item["emoji"])
                guild_emoji = await self._find_owned_emoji(interaction, emoji_text)
                if guild_emoji is None:
                    raise ValueError
                assert interaction.guild_id is not None
                self.content_store.add_oracle(
                    interaction.guild_id, guild_emoji.id, guild_emoji.name,
                    guild_emoji.animated, interaction.user.id,
                )
                imported += 1
            except (KeyError, TypeError, ValueError):
                skipped += 1
        await interaction.response.send_message(
            f"已匯入 {imported} 張；略過 {skipped} 筆無效或非本伺服器 Emoji。", ephemeral=True
        )

    @staticmethod
    def _help_embed(topic: str) -> discord.Embed:
        embed = discord.Embed(color=discord.Color.blurple())
        if topic == "poker":
            embed.title = "Poker 遊戲說明"
            embed.description = (
                "使用 `/card poker create` 在目前頻道建桌，或用 "
                "`/card poker create-thread` 自動建立公開遊戲討論串。"
            )
            embed.add_field(
                name="大老二｜3～4 人",
                value=(
                    "持有 ♣3 者先出，先清空手牌者獲勝。房主可選鬼牌與是否允許三條；"
                    "關閉三條不影響葫蘆、鐵支等五張牌型。"
                ),
                inline=False,
            )
            embed.add_field(
                name="抽鬼牌｜2～8 人",
                value=(
                    "使用 52 張牌加一張鬼牌；系統自動丟棄對子，每次抽牌位置重新隨機。"
                    "最後持有鬼牌者是唯一輸家。"
                ),
                inline=False,
            )
            embed.add_field(
                name="99／99 Party｜2～8 人",
                value=(
                    "輪流出牌並補回手牌；沒有合法牌且任何出法都會超過 99 時淘汰，"
                    "直到剩一位。Party 保留一般規則，再追加 A 輪轉手牌與 7 指定換牌。"
                ),
                inline=False,
            )
            embed.add_field(
                name="吹牛｜2～8 人",
                value=(
                    "自由宣告可自行宣告張數與點數；指定點數只用 A／J／Q／K 與雙鬼。"
                    "上一手可被質疑，說謊者或抓錯者承擔收牌／失敗處罰。"
                ),
                inline=False,
            )
            embed.add_field(
                name="共用的牌桌管理",
                value=(
                    "`/card flip` 可由目前牌桌的任一玩家立即中斷；"
                    "`/card forget` 只會在牌局已結束或已掀桌後刪除機器人建立的討論串。"
                    "Poker 群組內的 `flip`／`forget` 保留為別名。"
                ),
                inline=False,
            )
        elif topic == "uno":
            embed.title = "UNO 模式與選項"
            embed.description = (
                "2～10 人、每人 7 張；依顏色、符號或黑牌出牌，第一位清空手牌者獲勝。"
                "使用 `/card uno create` 或 `/card uno create-thread` 建桌。"
            )
            embed.add_field(
                name="四種模式",
                value=(
                    "**一般**：標準輪流出牌。\n"
                    "**Jump-In**：任何人可搶出與頂牌完全相同的牌。\n"
                    "**連出**：同回合可依規則一次出多張。\n"
                    "**Party**：固定加入 7 換手、0 輪轉與 Wild Shuffle Hands。"
                ),
                inline=False,
            )
            embed.add_field(
                name="Draw Stacking",
                value=(
                    "開啟後可用抽牌牌把罰抽往下疊；Cross Stacking 再決定 +2 與 +4 "
                    "能否跨類型互疊。關閉時，被指定者直接抽牌並失去回合。"
                ),
                inline=False,
            )
            embed.add_field(
                name="Draw to Play",
                value=(
                    "普通抽 1 張且新牌合法時，可立即打出剛抽到的那張，或保留並結束回合。"
                    "不適用於接受 +2／+4 罰抽。"
                ),
                inline=False,
            )
            embed.add_field(
                name="Challenge 與 UNO",
                value=(
                    "Challenge 用來質疑 Wild +4 是否違規；喊 UNO 與抓漏喊的罰抽張數由"
                    "房主設定的 penalty 共用。每次出牌都會公開該玩家的剩餘張數；"
                    "要打出最後一張牌前，必須先按「UNO！」；手牌不是 1 張卻亂喊也能被抓漏喊。"
                ),
                inline=False,
            )
            embed.add_field(
                name="共用的牌桌管理",
                value=(
                    "`/card flip` 可由目前 UNO 牌桌的任一玩家立即中斷；"
                    "`/card forget` 只會在牌局已結束或已掀桌後刪除機器人建立的討論串。"
                    "UNO 群組內的 `flip`／`forget` 保留為別名。"
                ),
                inline=False,
            )
        elif topic == "werewolf":
            embed.title = "狼人殺說明"
            embed.description = (
                "5～12 人。使用 `/card werewolf create` 從一般文字頻道建立村莊；"
                "全員確認後，Bot 會建立公開主討論串與私人角色空間。"
            )
            embed.add_field(
                name="模式與設定",
                value=(
                    "基本／森林模式；房主可選狼人平票處理、預言家查驗顯示與是否使用遺言。"
                    "職業依玩家人數採常見模板分配。"
                ),
                inline=False,
            )
            embed.add_field(
                name="勝負條件",
                value="村民陣營淘汰所有狼人即勝；狼人數量達到或超過其他存活玩家時狼人勝。",
                inline=False,
            )
        elif topic == "tarot":
            embed.title = "塔羅說明"
            embed.description = (
                "使用 `/card tarot create` 選 RWS 規則、牌陣與目前頻道／私人討論串。"
                "可選正逆位、只用大阿爾克那，並輸入問題。"
            )
            embed.add_field(
                name="牌陣",
                value="每日一張、單張指引、過去現在未來、六張關係、凱爾特十字與自訂張數。",
                inline=False,
            )
            embed.add_field(
                name="使用方式",
                value="開始前可洗牌、切牌；開始後逐張抽取。牌義為固定 RWS 參考，不宣稱結果必然發生。",
                inline=False,
            )
        elif topic == "story":
            embed.title = "故事卡說明"
            embed.description = "故事卡用來隨機組合創作素材，不判定勝負，也不替玩家續寫完整故事。"
            embed.add_field(
                name="快速組合",
                value=(
                    "`three`：人、地、事。\n`full`：人、地、物、事、衝突、氣氛。\n"
                    "`character`：人、人物特徵、目標、秘密。\n`hook`：事件、衝突、秘密。"
                ),
                inline=False,
            )
            embed.add_field(
                name="自訂與牌庫",
                value=(
                    "`scene`／`custom` 可指定各素材張數；來源可選內建、本伺服器自訂或混合。"
                    "管理自訂牌庫需要「管理伺服器」權限。"
                ),
                inline=False,
            )
        else:
            embed.title = "Emoji 神諭說明"
            embed.description = (
                "使用 `/card oracle draw` 輸入問題、來源、張數與顯示位置。"
                "可直接顯示在目前頻道，或建立只邀請提問者的私人討論串。"
            )
            embed.add_field(
                name="抽取規則",
                value=(
                    "從內建 Emoji、本伺服器自訂 Emoji 或混合牌池等機率抽 1～10 張；"
                    "同一次不重複。"
                ),
                inline=False,
            )
            embed.add_field(
                name="重要限制",
                value="Bot 只顯示原問題與抽到的 Emoji，不提供牌位、牌義、解讀或建議。",
                inline=False,
            )
        embed.set_footer(text="此說明只有你看得到。")
        return embed

    async def _send_help(self, interaction: discord.Interaction, topic: str) -> None:
        await interaction.response.send_message(
            embed=self._help_embed(topic), ephemeral=True
        )

    @card.command(name="settings", description="取得本伺服器的遊戲模組管理連結")
    @app_commands.guild_only()
    async def settings_command(self, interaction: discord.Interaction) -> None:
        member = interaction.user
        if not isinstance(member, discord.Member) or not member.guild_permissions.manage_guild:
            await interaction.response.send_message(
                "只有具備「管理伺服器」權限的人可以調整遊戲模組。",
                ephemeral=True,
            )
            return
        if interaction.guild_id is None:
            await interaction.response.send_message(
                "請在要設定的伺服器中使用這個指令。", ephemeral=True
            )
            return
        token = self.session_store.create_admin_link(
            interaction.guild_id, interaction.user.id, ttl_minutes=10
        )
        base_url = (
            os.getenv("PUBLIC_BASE_URL", "").strip()
            or os.getenv("RENDER_EXTERNAL_URL", "").strip()
            or f"http://localhost:{os.getenv('PORT', '8080')}"
        ).rstrip("/")
        await interaction.response.send_message(
            "這是本伺服器的私人遊戲模組管理連結：\n"
            f"[開啟管理頁]({base_url}/manage/{token})\n"
            "連結會在 10 分鐘後失效，而且只能儲存一次；請勿轉傳。",
            ephemeral=True,
            suppress_embeds=True,
        )

    @werewolf.command(name="create", description="建立狼人殺公開主討論串與私人角色討論串")
    @app_commands.choices(
        mode=[
            app_commands.Choice(name="基本模式", value="basic"),
            app_commands.Choice(name="森林模式（女巫＋獵人）", value="forest"),
        ],
        wolf_tie=[
            app_commands.Choice(name="同票重投", value="revote"),
            app_commands.Choice(name="同票隨機", value="random"),
            app_commands.Choice(name="同票空刀", value="no_kill"),
        ],
        seer_mode=[
            app_commands.Choice(name="顯示完整身分", value="identity"),
            app_commands.Choice(name="只顯示平民／非平民", value="camp"),
        ],
    )
    @app_commands.guild_only()
    async def create_werewolf(
        self,
        interaction: discord.Interaction,
        mode: app_commands.Choice[str],
        wolf_tie: app_commands.Choice[str],
        seer_mode: app_commands.Choice[str],
        last_words: bool = True,
    ) -> None:
        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "狼人殺只能從一般伺服器文字頻道建立。", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        game = WerewolfGame(
            interaction.user.id,
            WerewolfRules(
                forest_mode=mode.value == "forest",
                wolf_tie=wolf_tie.value,
                seer_mode=seer_mode.value,
                last_words=last_words,
            ),
        )
        game.join(interaction.user.id, display_name(interaction.user))
        try:
            thread = await channel.create_thread(
                name=f"狼人殺｜{display_name(interaction.user)} 的村莊",
                type=discord.ChannelType.public_thread,
                auto_archive_duration=1440,
                reason="建立狼人殺公開主討論串",
            )
        except (discord.Forbidden, discord.HTTPException):
            await interaction.followup.send(
                "無法建立公開討論串；請給我建立與管理討論串的權限。",
                ephemeral=True,
            )
            return
        session = WerewolfTableSession(
            game,
            guild_id=interaction.guild_id or 0,
            parent_channel_id=channel.id,
            main_thread_id=thread.id,
        )
        self.werewolf_sessions[thread.id] = session
        session.message = await thread.send(
            interaction.user.mention,
            embed=self.make_werewolf_embed(session),
            view=WerewolfMainView(self, thread.id),
            allowed_mentions=discord.AllowedMentions(users=True),
        )
        session.message_id = session.message.id
        self._persist_werewolf(thread.id)
        await interaction.followup.send(
            f"狼人殺村莊已建立：{thread.mention}", ephemeral=True
        )

    @godfield.command(name="create", description="建立 God Field 官方規則牌桌")
    @app_commands.choices(location=LOCATION_CHOICES)
    @app_commands.describe(
        location="在目前頻道建桌，或自動建立公開討論串",
        end_turn="第幾個玩家行動回合開始進入終末階段",
    )
    @app_commands.guild_only()
    async def create_godfield(
        self,
        interaction: discord.Interaction,
        location: app_commands.Choice[str],
        end_turn: app_commands.Range[int, 1, 999999999] = DEFAULT_END_TURN,
    ) -> None:
        if location.value == "thread":
            parent = interaction.channel
            if not isinstance(parent, discord.TextChannel):
                await interaction.response.send_message(
                    "自動開討論串只能從一般文字頻道使用。", ephemeral=True
                )
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            try:
                thread = await parent.create_thread(
                    name=f"神界｜{display_name(interaction.user)} 的牌桌",
                    type=discord.ChannelType.public_thread,
                    auto_archive_duration=1440,
                    reason="建立神界遊戲討論串",
                )
            except (discord.Forbidden, discord.HTTPException):
                await interaction.followup.send(
                    "無法建立討論串；請給我建立與管理公開討論串的權限。",
                    ephemeral=True,
                )
                return
            channel = thread
            channel_id = thread.id
        else:
            channel = interaction.channel
            channel_id = interaction.channel_id
            if channel is None or channel_id is None:
                await interaction.response.send_message("只能在伺服器頻道內建桌。", ephemeral=True)
                return

        if channel_id in self.tables or channel_id in self.godfield_sessions:
            message = "這個頻道已經有一桌遊戲了。"
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
            return

        game = GodfieldGame(interaction.user.id, end_turn=int(end_turn))
        game.add_player(interaction.user.id, display_name(interaction.user))
        session = GodfieldTableSession(
            game,
            guild_id=interaction.guild_id or 0,
            thread_id=channel_id if isinstance(channel, discord.Thread) else None,
        )
        self.godfield_sessions[channel_id] = session
        if interaction.response.is_done():
            session.message = await channel.send(
                content=f"{interaction.user.mention} 的神界牌桌已建立！",
                embed=self.make_godfield_embed(session),
                view=GodfieldView(self, channel_id),
                allowed_mentions=discord.AllowedMentions(users=True),
            )
            await interaction.followup.send(
                f"神界牌桌已開在 {channel.mention}", ephemeral=True
            )
        else:
            await interaction.response.send_message(
                embed=self.make_godfield_embed(session),
                view=GodfieldView(self, channel_id),
            )
            session.message = await interaction.original_response()
        session.message_id = session.message.id
        self._persist_godfield(channel_id)

    @godfield.command(name="help", description="查看神界官方規則與開發狀態")
    @app_commands.guild_only()
    async def godfield_help(self, interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            title="神界｜God Field 官方規則相容版",
            description=(
                "Discord 版依目前官方規則結算，不另做簡化玩法：2～9 人、"
                "HP 40／MP 10／金錢 20、起手 9 張，最後存活者獲勝。牌圖目錄已收錄"
                "官網 296 張獲同意使用的圖片，並支援交易、災禍、守護神、超常現象與終末事件。"
            ),
            color=discord.Color.gold(),
        )
        embed.add_field(
            name="回合",
            value=(
                "輪到你時可攻擊、使用恢復／資源牌，或在沒有主武器時祈禱抽 1 張。"
                "攻擊可用 1 張主武器搭配追加武器；目標可使用任意張合法屬性防具。"
            ),
            inline=False,
        )
        embed.add_field(
            name="終末回合",
            value=(
                "預設第 100 次玩家行動起進入終末階段；之後每個補牌槽位有 25% 機率"
                "改為惡魔／特殊事件。房主可在開始確認前修改。"
            ),
            inline=False,
        )
        embed.add_field(
            name="牌圖",
            value=(
                "使用「看手牌／牌圖」可選一張查看圖片；也可用 `/card godfield card` 搜尋"
                "完整 296 張牌圖。"
            ),
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @godfield.command(name="card", description="搜尋並查看一張神界牌圖")
    @app_commands.describe(name="繁中牌名、日文牌名或圖片識別字")
    async def godfield_card(self, interaction: discord.Interaction, name: str) -> None:
        needle = name.strip().casefold()
        card = next(
            (
                item
                for item in catalog_cards()
                if needle in item.id.casefold()
                or needle in item.image_name.casefold()
                or needle in item.name_zh_hant.casefold()
                or needle in item.name_ja.casefold()
            ),
            None,
        )
        if card is None:
            await interaction.response.send_message("找不到這張神界牌。", ephemeral=True)
            return
        embed = discord.Embed(
            title=card.name_zh_hant,
            description=f"日文：{card.name_ja}\n{godfield_card_summary(card)}",
            color=discord.Color.gold(),
        )
        filename = f"godfield-{card.image_name}.webp"
        embed.set_image(url=f"attachment://{filename}")
        await interaction.response.send_message(
            embed=embed,
            file=discord.File(str(card.image_file), filename=filename),
            ephemeral=True,
        )

    @godfield_card.autocomplete("name")
    async def godfield_card_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        needle = current.casefold().strip()
        matches = [
            card
            for card in catalog_cards()
            if not needle
            or needle in card.name_zh_hant.casefold()
            or needle in card.name_ja.casefold()
            or needle in card.image_name.casefold()
        ][:25]
        return [
            app_commands.Choice(
                name=f"{card.name_zh_hant}｜{card.name_ja}"[:100],
                value=card.id,
            )
            for card in matches
        ]

    @godfield.command(name="table", description="查看目前神界牌桌狀態")
    @app_commands.guild_only()
    async def godfield_table(self, interaction: discord.Interaction) -> None:
        session = self.godfield_sessions.get(interaction.channel_id or 0)
        if session is None:
            await interaction.response.send_message("這裡沒有神界牌桌。", ephemeral=True)
            return
        await interaction.response.send_message(
            embed=self.make_godfield_embed(session), ephemeral=True
        )

    @godfield.command(name="hand", description="私下查看手牌與牌圖")
    @app_commands.guild_only()
    async def godfield_hand(self, interaction: discord.Interaction) -> None:
        await self.show_godfield_hand(interaction, interaction.channel_id or 0)

    @godfield.command(name="close", description="房主關閉目前神界牌桌")
    @app_commands.guild_only()
    async def godfield_close(self, interaction: discord.Interaction) -> None:
        await self.end_godfield(interaction, interaction.channel_id or 0, flipped=False)

    def make_godfield_embed(self, session: GodfieldTableSession) -> discord.Embed:
        game = session.game
        phase_name = {
            GodfieldPhase.LOBBY: "等待玩家",
            GodfieldPhase.PLAYING: "行動中",
            GodfieldPhase.WAITING_FOR_DEFENSE: "等待防禦",
            GodfieldPhase.WAITING_FOR_PURCHASE: "等待購買決定",
            GodfieldPhase.FINISHED: "已結束",
        }[game.phase]
        embed = discord.Embed(title="神界", color=discord.Color.gold())
        embed.description = (
            f"狀態：{phase_name}\n"
            f"行動回合：{game.turn_number}／{game.end_turn}\n"
            f"終末階段：{'進行中' if game.apocalypse_active else '尚未開始'}"
        )
        if game.players:
            lines = []
            for index, player in enumerate(game.players, 1):
                marker = "（目前）" if game.phase is not GodfieldPhase.LOBBY and index - 1 == game.turn_index else ""
                state = "昇天" if not player.alive else f"HP {player.hp}／MP {player.mp}／金錢 {player.money}"
                hand_count = len(game.hands.get(player.user_id, []))
                lines.append(f"{index}. <@{player.user_id}> {marker}｜{state}｜手牌 {hand_count}")
            embed.add_field(name="預言者", value="\n".join(lines), inline=False)
        if session.confirming:
            ready = "、".join(f"<@{uid}>" for uid in session.ready_ids) or "尚無"
            embed.add_field(name="已確認", value=ready, inline=False)
        if game.pending_attack is not None:
            pending = game.pending_attack
            embed.add_field(
                name="來襲攻擊",
                value=(
                    f"<@{pending.attacker_id}> → <@{pending.target_id}>｜"
                    f"攻擊 {pending.attack}｜屬性 {pending.element or '無'}"
                ),
                inline=False,
            )
        if game.phase is GodfieldPhase.LOBBY:
            embed.set_footer(text="房主可調整終末回合；全員確認後隨機排序並發 9 張牌。")
        else:
            embed.set_footer(text="手牌內容只會透過僅自己可見的訊息顯示。")
        return embed

    async def _refresh_godfield(self, channel_id: int) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            return
        if session.message is None:
            session.message = await self._partial_message(channel_id, session.message_id)
        if session.message is not None:
            await session.message.edit(
                embed=self.make_godfield_embed(session),
                view=GodfieldView(self, channel_id),
            )
        self._persist_godfield(channel_id)

    async def join_godfield(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "這裡沒有神界牌桌。")
            return
        try:
            session.game.add_player(interaction.user.id, display_name(interaction.user))
        except GodfieldError as error:
            await self._error(interaction, str(error))
            return
        await interaction.response.send_message("已加入神界牌桌。", ephemeral=True)
        await self._refresh_godfield(channel_id)

    async def leave_godfield(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "這裡沒有神界牌桌。")
            return
        if session.confirming:
            await self._error(interaction, "開始確認後不能離開；請先由房主取消並重開。")
            return
        try:
            session.game.remove_player(interaction.user.id)
        except GodfieldError as error:
            await self._error(interaction, str(error))
            return
        await interaction.response.send_message("已離開神界牌桌。", ephemeral=True)
        await self._refresh_godfield(channel_id)

    async def set_godfield_end_turn(
        self, interaction: discord.Interaction, channel_id: int, value: int
    ) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "這裡沒有神界牌桌。")
            return
        if session.confirming:
            await self._error(interaction, "玩家確認已開始，終末回合已鎖定。")
            return
        try:
            session.game.set_end_turn(interaction.user.id, value)
        except GodfieldError as error:
            await self._error(interaction, str(error))
            return
        await interaction.response.send_message(f"終末回合已改為 {value}。", ephemeral=True)
        await self._refresh_godfield(channel_id)

    async def start_godfield_confirmation(
        self, interaction: discord.Interaction, channel_id: int
    ) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "這裡沒有神界牌桌。")
            return
        if interaction.user.id != session.game.host_id:
            await self._error(interaction, "只有房主可以開始確認。")
            return
        if not 2 <= len(session.game.players) <= 9:
            await self._error(interaction, "神界需要 2～9 人。")
            return
        session.confirming = True
        session.ready_ids.clear()
        await interaction.response.send_message("已開始玩家確認。", ephemeral=True)
        await self._refresh_godfield(channel_id)
        channel = interaction.channel
        if channel is not None:
            mentions = " ".join(f"<@{player.user_id}>" for player in session.game.players)
            await channel.send(
                f"{mentions}\n請按牌桌上的「確認參加」。",
                allowed_mentions=discord.AllowedMentions(users=True),
            )

    async def confirm_godfield(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None or not session.confirming:
            await self._error(interaction, "房主還沒開始玩家確認。")
            return
        player_ids = {player.user_id for player in session.game.players}
        if interaction.user.id not in player_ids:
            await self._error(interaction, "你不在這桌遊戲裡。")
            return
        session.ready_ids.add(interaction.user.id)
        await interaction.response.send_message("已確認參加。", ephemeral=True)
        if session.ready_ids == player_ids:
            session.confirming = False
            session.game.start()
            channel = interaction.channel
            if channel is not None:
                order = "\n".join(
                    f"{index}. <@{player.user_id}>"
                    for index, player in enumerate(session.game.players, 1)
                )
                await channel.send(
                    f"**本局隨機玩家順序**\n{order}\n\n輪到 <@{session.game.current_player.user_id}>。",
                    allowed_mentions=discord.AllowedMentions(users=True),
                )
        await self._refresh_godfield(channel_id)

    async def show_godfield_hand(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "這裡沒有神界牌桌。")
            return
        try:
            hand = session.game.hand(interaction.user.id)
            learned = session.game.player(interaction.user.id).learned_miracles
        except GodfieldError as error:
            await self._error(interaction, str(error))
            return
        if session.game.phase is GodfieldPhase.LOBBY:
            await self._error(interaction, "牌局還沒開始。")
            return
        if not hand and not learned:
            await interaction.response.send_message("你目前沒有神器或已觸發奇蹟。", ephemeral=True)
            return
        lines = [
            f"{index}. {session.game.visible_definition(interaction.user.id, item).name_zh_hant}｜"
            f"{godfield_card_summary(session.game.visible_definition(interaction.user.id, item))}"
            for index, item in enumerate(hand, 1)
        ]
        if learned:
            lines.append("\n**已觸發奇蹟（可支付 MP 重複使用）**")
            lines.extend(
                f"{index}. {session.game.definition(item).name_zh_hant}｜{godfield_card_summary(session.game.definition(item))}"
                for index, item in enumerate(learned, 1)
            )
        await interaction.response.send_message(
            "**你的神器**\n" + "\n".join(lines),
            view=GodfieldHandView(self, channel_id, interaction.user.id),
            ephemeral=True,
        )

    async def show_godfield_attack(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "這裡沒有神界牌桌。")
            return
        game = session.game
        if game.phase is not GodfieldPhase.PLAYING or game.current_player.user_id != interaction.user.id:
            await self._error(interaction, "現在不是你的攻擊階段。")
            return
        legal = [
            item
            for item in game.usable_cards(interaction.user.id)
            if game.definition(item).category in {"weapons", "armor", "sundries", "miracles"}
            and (
                game.definition(item).attack is not None
                or game.definition(item).ability
                in {"atkBy2xMP", "setElement", "doubleAtk", "attackEveryEnemy", "cutCost"}
            )
        ]
        if not legal:
            await self._error(interaction, "沒有可使用的攻擊牌；可嘗試祈禱。")
            return
        await interaction.response.send_message(
            "選擇 1 張主武器，可再搭配追加武器：",
            view=GodfieldAttackView(self, channel_id, interaction.user.id),
            ephemeral=True,
        )

    async def submit_godfield_attack(
        self,
        interaction: discord.Interaction,
        channel_id: int,
        card_uids: list[str],
        target_id: int,
    ) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "牌局已不存在。")
            return
        async with session.lock:
            try:
                events = session.game.play_attack(interaction.user.id, card_uids, target_id)
            except GodfieldError as error:
                await self._error(interaction, str(error))
                return
            await interaction.response.edit_message(content="攻擊已送出。", view=None)
            await self._refresh_godfield(channel_id)
            await self._announce_godfield_events(
                interaction.channel, channel_id, session, events
            )

    async def show_godfield_item(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "這裡沒有神界牌桌。")
            return
        game = session.game
        if game.phase is not GodfieldPhase.PLAYING or game.current_player.user_id != interaction.user.id:
            await self._error(interaction, "現在不是你的行動階段。")
            return
        active_abilities = {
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
        legal = [
            item
            for item in game.usable_cards(interaction.user.id)
            if game.definition(item).category in {"sundries", "miracles"}
            and game.definition(item).ability in active_abilities
        ]
        if not legal:
            await self._error(interaction, "你沒有目前可主動使用的雜貨或奇蹟。")
            return
        await interaction.response.send_message(
            "選擇要使用的恢復／資源牌：",
            view=GodfieldItemView(self, channel_id, interaction.user.id),
            ephemeral=True,
        )

    async def submit_godfield_item(
        self,
        interaction: discord.Interaction,
        channel_id: int,
        card_uid: str,
        target_id: int | None = None,
    ) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "牌局已不存在。")
            return
        async with session.lock:
            try:
                events = session.game.use_item(
                    interaction.user.id, card_uid, target_id
                )
            except GodfieldError as error:
                await self._error(interaction, str(error))
                return
            await interaction.response.edit_message(content="已使用。", view=None)
            await self._refresh_godfield(channel_id)
            await self._announce_godfield_events(
                interaction.channel, channel_id, session, events
            )

    async def show_godfield_trade(
        self, interaction: discord.Interaction, channel_id: int
    ) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "這裡沒有神界牌桌。")
            return
        game = session.game
        if game.phase is not GodfieldPhase.PLAYING or game.current_player.user_id != interaction.user.id:
            await self._error(interaction, "現在不是你的行動階段。")
            return
        abilities = {
            game.definition(instance).ability
            for instance in game.hand(interaction.user.id)
        }
        if not abilities.intersection({"exchange", "sell", "buy"}):
            await self._error(interaction, "你目前沒有找換、賣或買。")
            return
        await interaction.response.send_message(
            "選擇交易方式：",
            view=GodfieldTradeView(self, channel_id, interaction.user.id),
            ephemeral=True,
        )

    async def show_godfield_discard(
        self, interaction: discord.Interaction, channel_id: int
    ) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "這裡沒有神界牌桌。")
            return
        game = session.game
        if game.phase is not GodfieldPhase.PLAYING or game.current_player.user_id != interaction.user.id:
            await self._error(interaction, "現在不是你的行動階段。")
            return
        legal = [
            instance
            for instance in game.hand(interaction.user.id)
            if game.definition(instance).category != "weapons"
            and game.definition(instance).ability not in {"revive", "attractDanger"}
        ]
        if not legal:
            await self._error(interaction, "你沒有可捨棄或犧牲的神器。")
            return
        action = "犧牲" if game.apocalypse_active else "捨棄"
        await interaction.response.send_message(
            f"選擇要{action}的神器：",
            view=GodfieldDiscardView(self, channel_id, interaction.user.id),
            ephemeral=True,
        )

    async def submit_godfield_exchange(
        self,
        interaction: discord.Interaction,
        channel_id: int,
        hp: int,
        mp: int,
        money: int,
    ) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "牌局已不存在。")
            return
        async with session.lock:
            try:
                events = session.game.exchange_resources(
                    interaction.user.id, hp=hp, mp=mp, money=money
                )
            except GodfieldError as error:
                await self._error(interaction, str(error))
                return
            await interaction.response.send_message("找換完成。", ephemeral=True)
            await self._refresh_godfield(channel_id)
            await self._announce_godfield_events(
                interaction.channel, channel_id, session, events
            )

    async def submit_godfield_sell(
        self,
        interaction: discord.Interaction,
        channel_id: int,
        item_uid: str,
        target_id: int,
    ) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "牌局已不存在。")
            return
        async with session.lock:
            try:
                events = session.game.sell_item(
                    interaction.user.id, item_uid, target_id
                )
            except GodfieldError as error:
                await self._error(interaction, str(error))
                return
            await interaction.response.edit_message(content="出售完成。", view=None)
            await self._refresh_godfield(channel_id)
            await self._announce_godfield_events(
                interaction.channel, channel_id, session, events
            )

    async def submit_godfield_buy(
        self,
        interaction: discord.Interaction,
        channel_id: int,
        target_id: int,
    ) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "牌局已不存在。")
            return
        async with session.lock:
            try:
                events = session.game.offer_purchase(
                    interaction.user.id, target_id
                )
            except GodfieldError as error:
                await self._error(interaction, str(error))
                return
            await interaction.response.edit_message(content="已抽取商品。", view=None)
            await self._refresh_godfield(channel_id)
            await self._announce_godfield_events(
                interaction.channel, channel_id, session, events
            )

    async def submit_godfield_discard(
        self,
        interaction: discord.Interaction,
        channel_id: int,
        item_uid: str,
    ) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "牌局已不存在。")
            return
        async with session.lock:
            try:
                events = session.game.discard_or_sacrifice(
                    interaction.user.id, item_uid
                )
            except GodfieldError as error:
                await self._error(interaction, str(error))
                return
            await interaction.response.edit_message(content="已完成。", view=None)
            await self._refresh_godfield(channel_id)
            await self._announce_godfield_events(
                interaction.channel, channel_id, session, events
            )

    async def show_godfield_defense(
        self, interaction: discord.Interaction, channel_id: int
    ) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None or session.game.pending_attack is None:
            await self._error(interaction, "目前沒有等待防禦的攻擊。")
            return
        if session.game.pending_attack.target_id != interaction.user.id:
            await self._error(interaction, "只有被攻擊的玩家可以防禦。")
            return
        await interaction.response.send_message(
            "選擇這次要使用的防具：",
            view=GodfieldDefenseView(self, channel_id, interaction.user.id),
            ephemeral=True,
        )

    async def submit_godfield_defense(
        self, interaction: discord.Interaction, channel_id: int, card_uids: list[str]
    ) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "牌局已不存在。")
            return
        async with session.lock:
            try:
                events = session.game.defend(interaction.user.id, card_uids)
            except GodfieldError as error:
                await self._error(interaction, str(error))
                return
            if interaction.message is not None and interaction.message.flags.ephemeral:
                await interaction.response.edit_message(content="防禦已結算。", view=None)
            else:
                await interaction.response.send_message("防禦已結算。", ephemeral=True)
            await self._refresh_godfield(channel_id)
            await self._announce_godfield_events(
                interaction.channel, channel_id, session, events
            )

    async def submit_godfield_purchase(
        self,
        interaction: discord.Interaction,
        channel_id: int,
        accept: bool,
    ) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "牌局已不存在。")
            return
        async with session.lock:
            try:
                events = session.game.resolve_purchase(
                    interaction.user.id, accept=accept
                )
            except GodfieldError as error:
                await self._error(interaction, str(error))
                return
            await interaction.response.send_message(
                "購買已完成。" if accept else "已放棄購買。",
                ephemeral=True,
            )
            await self._refresh_godfield(channel_id)
            await self._announce_godfield_events(
                interaction.channel, channel_id, session, events
            )

    async def pray_godfield(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "牌局已不存在。")
            return
        async with session.lock:
            try:
                events = session.game.pray(interaction.user.id)
            except GodfieldError as error:
                await self._error(interaction, str(error))
                return
            await interaction.response.send_message("祈禱完成。", ephemeral=True)
            await self._refresh_godfield(channel_id)
            await self._announce_godfield_events(
                interaction.channel, channel_id, session, events
            )

    async def _announce_godfield_events(
        self,
        channel: discord.abc.Messageable | None,
        channel_id: int,
        session: GodfieldTableSession,
        events,
    ) -> None:
        if channel is None or not events:
            return
        text = "\n".join(event.text for event in events if event.public)
        if session.game.phase is GodfieldPhase.WAITING_FOR_DEFENSE:
            pending = session.game.pending_attack
            if pending is not None:
                text += f"\n\n等待 <@{pending.target_id}> 選擇防禦。"
        elif session.game.phase is GodfieldPhase.WAITING_FOR_PURCHASE:
            pending_purchase = session.game.pending_purchase
            if pending_purchase is not None:
                text += f"\n\n等待 <@{pending_purchase.buyer_id}> 決定是否購買。"
        elif session.game.phase is GodfieldPhase.PLAYING:
            text += f"\n\n輪到 <@{session.game.current_player.user_id}>。"
        await channel.send(
            text,
            view=GodfieldView(self, channel_id),
            allowed_mentions=discord.AllowedMentions(users=True),
        )

    async def end_godfield(
        self, interaction: discord.Interaction, channel_id: int, *, flipped: bool
    ) -> None:
        session = self.godfield_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "這裡沒有神界牌桌。")
            return
        player_ids = {player.user_id for player in session.game.players}
        if flipped:
            if interaction.user.id not in player_ids:
                await self._error(interaction, "只有這桌的玩家可以掀翻牌桌。")
                return
        elif interaction.user.id != session.game.host_id:
            await self._error(interaction, "只有房主可以關閉牌桌。")
            return
        if session.thread_id == channel_id:
            self.closed_thread_hosts[channel_id] = session.game.host_id
            self.session_store.remember_closed_thread(
                channel_id, session.guild_id, session.game.host_id
            )
        self.godfield_sessions.pop(channel_id, None)
        self.session_store.delete(channel_id)
        text = "神界牌桌已被玩家掀翻，遊戲立刻中斷。" if flipped else "神界牌桌已由房主關閉。"
        await interaction.response.send_message(text, ephemeral=True)
        if session.message is not None:
            await session.message.edit(content=text, embed=None, view=None)

    @poker.command(name="create", description="在目前頻道建立一桌")
    @app_commands.describe(game="選擇遊戲")
    @app_commands.choices(
        game=[
            app_commands.Choice(name="大老二", value="big_two"),
            app_commands.Choice(name="抽鬼牌", value="old_maid"),
            app_commands.Choice(name="99", value="ninety_nine"),
            app_commands.Choice(name="99 Party", value="ninety_nine_party"),
            app_commands.Choice(name="吹牛｜自由宣告", value="bluff_free"),
            app_commands.Choice(name="吹牛｜指定點數", value="bluff_fixed"),
        ]
    )
    @app_commands.guild_only()
    async def create(
        self,
        interaction: discord.Interaction,
        game: app_commands.Choice[str],
        hand_size: app_commands.Range[int, 1, 10] = 5,
        starting_total: app_commands.Range[int, 0, 99] = 50,
        jokers: bool = False,
        triples: bool = True,
        russian_roulette: bool = False,
        text_punishment: bool = False,
        failure_limit: app_commands.Range[int, 1, 10] = 3,
    ) -> None:
        channel_id = interaction.channel_id
        if channel_id is None:
            await interaction.response.send_message("只能在伺服器頻道內建桌。", ephemeral=True)
            return
        if channel_id in self.tables:
            await interaction.response.send_message("這個頻道已經有一桌了。", ephemeral=True)
            return

        new_game = self._new_game(
            interaction,
            game.value,
            hand_size,
            starting_total,
            jokers,
            triples=triples,
            russian_roulette=russian_roulette,
            text_punishment=text_punishment,
            failure_limit=failure_limit,
        )
        new_game.join(interaction.user.id, display_name(interaction.user))
        session = TableSession(new_game, guild_id=interaction.guild_id or 0)
        self.tables[channel_id] = session
        await interaction.response.send_message(
            embed=self.make_embed(new_game, session),
            view=TableView(self, channel_id),
        )
        session.message = await interaction.original_response()
        session.message_id = session.message.id
        self._persist_table(channel_id)

    @poker.command(name="create-thread", description="自動開一個遊戲討論串並建桌")
    @app_commands.describe(game="選擇遊戲")
    @app_commands.choices(
        game=[
            app_commands.Choice(name="大老二", value="big_two"),
            app_commands.Choice(name="抽鬼牌", value="old_maid"),
            app_commands.Choice(name="99", value="ninety_nine"),
            app_commands.Choice(name="99 Party", value="ninety_nine_party"),
            app_commands.Choice(name="吹牛｜自由宣告", value="bluff_free"),
            app_commands.Choice(name="吹牛｜指定點數", value="bluff_fixed"),
        ]
    )
    @app_commands.guild_only()
    async def create_thread_table(
        self,
        interaction: discord.Interaction,
        game: app_commands.Choice[str],
        hand_size: app_commands.Range[int, 1, 10] = 5,
        starting_total: app_commands.Range[int, 0, 99] = 50,
        jokers: bool = False,
        triples: bool = True,
        russian_roulette: bool = False,
        text_punishment: bool = False,
        failure_limit: app_commands.Range[int, 1, 10] = 3,
    ) -> None:
        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "請在一般文字頻道使用這個指令。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        new_game = self._new_game(
            interaction,
            game.value,
            hand_size,
            starting_total,
            jokers,
            triples=triples,
            russian_roulette=russian_roulette,
            text_punishment=text_punishment,
            failure_limit=failure_limit,
        )
        new_game.join(interaction.user.id, display_name(interaction.user))
        try:
            thread = await channel.create_thread(
                name=f"🃏 {new_game.kind}｜{display_name(interaction.user)} 的牌桌",
                type=discord.ChannelType.public_thread,
                auto_archive_duration=1440,
                reason="建立卡牌遊戲討論串",
            )
        except (discord.Forbidden, discord.HTTPException):
            await interaction.followup.send(
                "無法建立討論串。請給我「建立公開討論串」與「在討論串中傳送訊息」權限。",
                ephemeral=True,
            )
            return

        session = TableSession(
            new_game, guild_id=interaction.guild_id or 0, thread_id=thread.id
        )
        self.tables[thread.id] = session
        session.message = await thread.send(
            content=f"{interaction.user.mention} 的牌桌已建立！",
            embed=self.make_embed(new_game, session),
            view=TableView(self, thread.id),
            allowed_mentions=discord.AllowedMentions(users=True),
        )
        session.message_id = session.message.id
        self._persist_table(thread.id)
        await interaction.followup.send(f"牌桌已開在 {thread.mention}", ephemeral=True)

    @poker.command(name="join", description="加入目前頻道的牌桌")
    @app_commands.guild_only()
    async def join_command(self, interaction: discord.Interaction) -> None:
        await self.join_table(interaction, interaction.channel_id)

    @poker.command(name="leave", description="在開局前離開牌桌")
    @app_commands.guild_only()
    async def leave_command(self, interaction: discord.Interaction) -> None:
        await self.leave_table(interaction, interaction.channel_id)

    @poker.command(name="start", description="由房主開始或再玩一局")
    @app_commands.guild_only()
    async def start_command(self, interaction: discord.Interaction) -> None:
        await self.start_table(interaction, interaction.channel_id)

    @poker.command(name="confirm", description="確認參加即將開始的牌局")
    @app_commands.guild_only()
    async def confirm_command(self, interaction: discord.Interaction) -> None:
        await self.confirm_table(interaction, interaction.channel_id)

    async def set_jokers(
        self,
        interaction: discord.Interaction,
        channel_id: int | None,
        *,
        enabled: bool,
    ) -> None:
        session = self._session(channel_id)
        if session is None:
            await self._error(interaction, "這個頻道目前沒有牌桌。")
            return
        game = session.game
        if not isinstance(game, BigTwoGame):
            await self._error(interaction, "只有大老二牌桌能設定鬼牌模式。")
            return
        if interaction.user.id != game.host_id:
            await self._error(interaction, "只有房主可以設定鬼牌模式。")
            return
        if game.phase is not Phase.LOBBY:
            await self._error(interaction, "只能在開局前設定鬼牌模式。")
            return
        if session.confirming:
            await self._error(interaction, "玩家確認已開始，鬼牌設定已鎖定。")
            return
        game.include_jokers = enabled
        await self._ack_and_refresh(
            interaction,
            session,
            "已開啟鬼牌模式。" if enabled else "已關閉鬼牌模式。",
        )

    async def set_triples(
        self,
        interaction: discord.Interaction,
        channel_id: int | None,
        *,
        enabled: bool,
    ) -> None:
        session = self._session(channel_id)
        if session is None:
            await self._error(interaction, "這個頻道目前沒有牌桌。")
            return
        game = session.game
        if not isinstance(game, BigTwoGame):
            await self._error(interaction, "只有大老二牌桌能設定三條規則。")
            return
        if interaction.user.id != game.host_id:
            await self._error(interaction, "只有房主可以設定三條規則。")
            return
        if game.phase is not Phase.LOBBY:
            await self._error(interaction, "只能在開局前設定三條規則。")
            return
        if session.confirming:
            await self._error(interaction, "玩家確認已開始，三條設定已鎖定。")
            return
        game.allow_triples = enabled
        await self._ack_and_refresh(
            interaction,
            session,
            "已開啟三條規則。" if enabled else "已關閉三條規則。",
        )

    @poker.command(name="hand", description="私下查看自己的手牌")
    @app_commands.guild_only()
    async def hand_command(self, interaction: discord.Interaction) -> None:
        await self.show_hand(interaction, interaction.channel_id)

    @poker.command(name="draw", description="抽鬼牌：打開目前回合的抽牌選單")
    @app_commands.guild_only()
    async def draw_command(self, interaction: discord.Interaction) -> None:
        channel_id = interaction.channel_id
        if channel_id is None:
            await self._error(interaction, "只能在遊戲頻道內抽牌。")
            return
        await self.show_old_maid_picker(interaction, channel_id)

    @poker.command(name="table", description="查看目前牌桌狀態")
    @app_commands.guild_only()
    async def table_command(self, interaction: discord.Interaction) -> None:
        session = self._session(interaction.channel_id)
        if session is None:
            await interaction.response.send_message("這個頻道目前沒有牌桌。", ephemeral=True)
            return
        await interaction.response.send_message(
            embed=self.make_embed(session.game, session),
            ephemeral=True,
        )

    @poker.command(name="close", description="由房主關閉目前牌桌")
    @app_commands.guild_only()
    async def close_command(self, interaction: discord.Interaction) -> None:
        await self.close_table(interaction, interaction.channel_id)

    @card.command(name="flip", description="掀翻目前頻道的遊戲牌桌")
    @app_commands.guild_only()
    async def shared_flip_command(self, interaction: discord.Interaction) -> None:
        channel_id = interaction.channel_id
        if channel_id is not None and channel_id in self.godfield_sessions:
            await self.end_godfield(interaction, channel_id, flipped=True)
            return
        if channel_id is not None and channel_id in self.tarot_sessions:
            session = self.tarot_sessions[channel_id]
            if interaction.user.id != session.reading.owner_id:
                await self._error(interaction, "只有這桌的玩家可以掀翻牌桌。")
                return
            self.tarot_sessions.pop(channel_id, None)
            self.session_store.delete(channel_id)
            if session.thread_id == channel_id:
                self.closed_thread_hosts[channel_id] = session.reading.owner_id
                self.session_store.remember_closed_thread(
                    channel_id, session.guild_id, session.reading.owner_id
                )
            await interaction.response.send_message(
                "塔羅牌局已被掀翻並立即中斷。", ephemeral=True
            )
            if session.message is not None:
                await session.message.edit(
                    content="塔羅牌局已被掀翻並立即中斷。",
                    embed=None,
                    view=None,
                )
            return
        if channel_id is not None:
            werewolf = self._werewolf_session_containing(channel_id)
            if werewolf is not None:
                await self.end_werewolf(
                    interaction, werewolf.main_thread_id, flipped=True
                )
                return
        await self.end_table(
            interaction,
            channel_id,
            delete_thread=False,
            flipped=True,
        )

    @card.command(name="forget", description="遊戲結束後刪除目前的遊戲討論串")
    @app_commands.guild_only()
    async def shared_forget_command(self, interaction: discord.Interaction) -> None:
        await self.forget_thread(interaction, interaction.channel_id)

    def _werewolf_session_containing(
        self, channel_id: int
    ) -> WerewolfTableSession | None:
        direct = self.werewolf_sessions.get(channel_id)
        if direct is not None:
            return direct
        for session in self.werewolf_sessions.values():
            related = set(session.private_thread_ids.values())
            related.update(
                thread_id
                for thread_id in (session.wolf_thread_id, session.morgue_thread_id)
                if thread_id is not None
            )
            if channel_id in related:
                return session
        return None

    async def join_table(self, interaction: discord.Interaction, channel_id: int | None) -> None:
        session = self._session(channel_id)
        if session is None:
            await self._error(interaction, "這個頻道目前沒有牌桌。")
            return
        try:
            async with session.lock:
                if session.confirming:
                    raise GameError("正在等待玩家確認，現在不能加入；請等下一局。")
                session.game.join(interaction.user.id, display_name(interaction.user))
                await self._ack_and_refresh(interaction, session, "已加入牌桌。")
        except GameError as error:
            await self._error(interaction, str(error))

    async def leave_table(self, interaction: discord.Interaction, channel_id: int | None) -> None:
        session = self._session(channel_id)
        if session is None:
            await self._error(interaction, "這個頻道目前沒有牌桌。")
            return
        try:
            async with session.lock:
                if session.confirming:
                    raise GameError("正在等待玩家確認，現在不能離開；需要中斷請使用掀翻牌桌。")
                session.game.leave(interaction.user.id)
                if not session.game.players:
                    if channel_id is not None:
                        self.tables.pop(channel_id, None)
                        self.session_store.delete(channel_id)
                    if interaction.message is not None:
                        await interaction.response.edit_message(
                            content="牌桌已關閉（沒有玩家）。", embed=None, view=None
                        )
                    else:
                        await interaction.response.send_message("已離開，牌桌同時關閉。", ephemeral=True)
                        if session.message is not None:
                            await session.message.edit(
                                content="牌桌已關閉（沒有玩家）。", embed=None, view=None
                            )
                    return
                await self._ack_and_refresh(interaction, session, "已離開牌桌。")
        except GameError as error:
            await self._error(interaction, str(error))

    async def start_table(self, interaction: discord.Interaction, channel_id: int | None) -> None:
        session = self._session(channel_id)
        if session is None:
            await self._error(interaction, "這個頻道目前沒有牌桌。")
            return
        try:
            async with session.lock:
                session.game.validate_start(interaction.user.id)
                if session.confirming:
                    raise GameError("已經在等待玩家確認。")
                session.confirming = True
                session.ready_ids.clear()
                await self._ack_and_refresh(
                    interaction,
                    session,
                    "已請所有玩家確認；全員確認後會自動發牌。",
                )
                channel = interaction.channel
                if channel is not None:
                    mentions = " ".join(f"<@{player.user_id}>" for player in session.game.players)
                    confirm_command = (
                        "/card uno confirm"
                        if isinstance(session.game, UnoGame)
                        else "/card poker confirm"
                    )
                    await channel.send(
                        f"{mentions}\n請按牌桌上的「確認參加」，或使用 `{confirm_command}`。",
                        allowed_mentions=discord.AllowedMentions(users=True),
                    )
        except GameError as error:
            await self._error(interaction, str(error))

    async def confirm_table(self, interaction: discord.Interaction, channel_id: int | None) -> None:
        session = self._session(channel_id)
        if session is None:
            await self._error(interaction, "這個頻道目前沒有牌桌。")
            return
        try:
            async with session.lock:
                if not session.confirming:
                    raise GameError("目前沒有進行中的玩家確認，請房主重新按「開始確認」。")
                player_ids = {player.user_id for player in session.game.players}
                if interaction.user.id not in player_ids:
                    raise GameError("你不在這桌。")
                if interaction.user.id in session.ready_ids:
                    raise GameError("你已經確認過了。")

                session.ready_ids.add(interaction.user.id)
                remaining = player_ids - session.ready_ids
                if remaining:
                    await self._ack_and_refresh(
                        interaction,
                        session,
                        f"確認完成，還有 {len(remaining)} 位玩家尚未確認。",
                    )
                    return

                session.game.start(session.game.host_id)
                session.confirming = False
                session.ready_ids.clear()
                activated = []
                if isinstance(session.game, UnoGame) and session.game.mode == "party" and channel_id is not None:
                    activated = self.session_store.activate_uno_punishments(
                        channel_id, player_ids
                    )
                await self._ack_and_refresh(interaction, session, "全員確認，牌局開始！")
                await self._announce_order(session, interaction.channel)
                if activated and interaction.channel is not None:
                    if self.bot.intents.message_content:
                        names = "、".join(f"<@{item.loser_id}>" for item in activated)
                        await interaction.channel.send(
                            f"Party 文字懲罰已對 {names} 生效，直到本局結束或被掀桌。",
                            allowed_mentions=discord.AllowedMentions(users=True),
                        )
                    else:
                        await interaction.channel.send(
                            "本局有 Party 文字懲罰，但機器人未啟用 Message Content Intent；牌局可正常進行，僅停用文字代理。"
                        )
                if channel_id is not None:
                    self._persist_table(channel_id)
        except GameError as error:
            await self._error(interaction, str(error))

    async def close_table(self, interaction: discord.Interaction, channel_id: int | None) -> None:
        await self.end_table(interaction, channel_id, delete_thread=False, flipped=False)

    async def forget_thread(
        self, interaction: discord.Interaction, channel_id: int | None
    ) -> None:
        channel = interaction.channel
        if channel_id is None or not isinstance(channel, discord.Thread):
            await self._error(interaction, "「遺忘它吧」只能在機器人自動建立的遊戲討論串內使用。")
            return
        session = self._session(channel_id)
        godfield_session = self.godfield_sessions.get(channel_id)
        tarot_session = self.tarot_sessions.get(channel_id)
        werewolf_session = self._werewolf_session_containing(channel_id)
        has_active_game = (
            session is not None
            and (session.game.phase is not Phase.FINISHED or session.confirming)
        ) or (
            godfield_session is not None
            and (
                godfield_session.game.phase is not GodfieldPhase.FINISHED
                or godfield_session.confirming
            )
        ) or (
            tarot_session is not None and not tarot_session.reading.completed
        ) or (
            werewolf_session is not None
            and werewolf_session.game.phase is not WerewolfPhase.GAME_OVER
        )
        if has_active_game:
            await self._error(
                interaction,
                "這個討論串還有牌局。請先讓牌局結束，或使用「掀翻牌桌」中斷，再使用「遺忘它吧」。",
            )
            return
        expected_host = (
            session.game.host_id
            if session is not None
            else godfield_session.game.host_id
            if godfield_session is not None
            else tarot_session.reading.owner_id
            if tarot_session is not None
            else werewolf_session.game.host_id
            if werewolf_session is not None
            else self.closed_thread_hosts.get(channel_id)
        )
        member = interaction.user
        can_manage = isinstance(member, discord.Member) and member.guild_permissions.manage_threads
        if expected_host is not None:
            if interaction.user.id != expected_host and not can_manage:
                await self._error(interaction, "只有原房主或能管理討論串的人可以刪除。")
                return
        elif not can_manage:
            await self._error(
                interaction,
                "找不到這個已結束牌局的房主資料；請讓具有「管理討論串」權限的人刪除。",
            )
            return
        bot_user = self.bot.user
        if (
            session is None
            and godfield_session is None
            and tarot_session is None
            and werewolf_session is None
            and bot_user is not None
            and channel.owner_id != bot_user.id
        ):
            await self._error(interaction, "這不是我自動建立的遊戲討論串，不會刪除。")
            return

        await interaction.response.defer(ephemeral=True)
        if session is not None:
            await self._unpin_order(session)
        try:
            await channel.delete(reason="牌局結束後使用「遺忘它吧」")
        except discord.Forbidden:
            await interaction.followup.send(
                "我無法刪除這個討論串。請在機器人的身分組權限開啟「管理討論串」。",
                ephemeral=True,
            )
            return
        except discord.HTTPException as error:
            await interaction.followup.send(
                f"刪除討論串失敗（Discord 錯誤 {error.status}），請稍後再試。",
                ephemeral=True,
            )
            return
        self.tables.pop(channel_id, None)
        self.godfield_sessions.pop(channel_id, None)
        self.tarot_sessions.pop(channel_id, None)
        if (
            werewolf_session is not None
            and werewolf_session.main_thread_id == channel_id
        ):
            self.werewolf_sessions.pop(channel_id, None)
        self.closed_thread_hosts.pop(channel_id, None)
        self.session_store.forget_closed_thread(channel_id)
        self.session_store.delete(channel_id)

    async def end_table(
        self,
        interaction: discord.Interaction,
        channel_id: int | None,
        *,
        delete_thread: bool,
        flipped: bool,
    ) -> None:
        session = self._session(channel_id)
        if session is None:
            await self._error(interaction, "這個頻道目前沒有牌桌。")
            return
        player_ids = {player.user_id for player in session.game.players}
        if flipped and not delete_thread:
            if interaction.user.id not in player_ids:
                await self._error(interaction, "只有這桌的玩家可以掀翻牌桌。")
                return
        elif interaction.user.id != session.game.host_id:
            await self._error(interaction, "只有房主可以關桌或刪除遊戲討論串。")
            return
        assert channel_id is not None
        if session.message is None:
            session.message = await self._partial_message(channel_id, session.message_id)
        if session.order_message is None and session.order_message_id is not None:
            session.order_message = await self._partial_message(
                channel_id, session.order_message_id
            )
        if delete_thread:
            channel = interaction.channel
            if not isinstance(channel, discord.Thread) or session.thread_id != channel.id:
                await self._error(interaction, "「遺忘它吧」只能在自動建立的遊戲討論串內使用。")
                return
            await interaction.response.defer(ephemeral=True)
            await self._unpin_order(session)
            try:
                await channel.delete(reason="房主使用「遺忘它吧」")
            except (discord.Forbidden, discord.HTTPException):
                await interaction.followup.send(
                    "我無法刪除這個討論串，請給我管理討論串權限。",
                    ephemeral=True,
                )
                return
            self.tables.pop(channel_id, None)
            self.session_store.delete(channel_id)
            return

        if session.thread_id == channel_id:
            self.closed_thread_hosts[channel_id] = session.game.host_id
            self.session_store.remember_closed_thread(
                channel_id,
                session.guild_id,
                session.game.host_id,
            )
        self.tables.pop(channel_id, None)
        self.session_store.delete(channel_id)
        self.session_store.clear_active_uno_punishments(channel_id)
        await self._unpin_order(session)
        closed_text = "(╯°□°）╯︵ ┻━┻ 牌桌已被玩家掀翻，遊戲立刻中斷。" if flipped else "牌桌已由房主關閉。"
        if interaction.message is not None:
            await interaction.response.edit_message(content=closed_text, embed=None, view=None)
        else:
            await interaction.response.send_message(closed_text, ephemeral=True)
            if session.message is not None:
                await session.message.edit(content=closed_text, embed=None, view=None)

    async def show_hand(self, interaction: discord.Interaction, channel_id: int | None) -> None:
        session = self._session(channel_id)
        if session is None:
            await self._error(interaction, "這個頻道目前沒有牌桌。")
            return
        try:
            hand = session.game.hand(interaction.user.id)
        except GameError as error:
            await self._error(interaction, str(error))
            return
        if session.game.phase is Phase.LOBBY:
            await self._error(interaction, "牌局還沒開始。")
            return
        hand_text = uno_cards_text(hand) if isinstance(session.game, UnoGame) else cards_text(hand)
        await interaction.response.send_message(f"你的手牌：\n{hand_text}", ephemeral=True)

    async def show_uno_picker(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, UnoGame):
            await self._error(interaction, "這不是 UNO 牌桌。")
            return
        game = session.game
        legal = game.legal_cards(interaction.user.id)
        if not legal:
            await self._error(
                interaction,
                "目前沒有可出的牌；若輪到你，請按「抽牌／接受罰抽」。",
            )
            return
        suffix = "可選多張相同數字或 symbol。" if game.mode == "combo" else "請選一張牌。"
        await interaction.response.send_message(
            f"你的手牌：\n{uno_cards_text(game.hand(interaction.user.id))}\n\n{suffix}",
            view=UnoHandView(self, channel_id, interaction.user.id),
            ephemeral=True,
        )

    async def prepare_uno_play(
        self,
        interaction: discord.Interaction,
        channel_id: int,
        user_id: int,
        card_uids: list[str],
    ) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, UnoGame):
            await self._error(interaction, "UNO 牌桌已經不存在。")
            return
        hand = {card.uid: card for card in session.game.hand(user_id)}
        if any(uid not in hand for uid in card_uids):
            await self._error(interaction, "選取的牌已失效，請重新打開手牌。")
            return
        first = hand[card_uids[0]]
        if first.is_wild:
            await interaction.response.edit_message(
                content="請選擇接下來的顏色：",
                view=UnoColorView(self, channel_id, user_id, card_uids),
            )
            return
        if session.game.mode == "party" and first.symbol == "7":
            await interaction.response.edit_message(
                content="請選擇要交換整副手牌的玩家：",
                view=UnoTargetView(self, channel_id, user_id, card_uids),
            )
            return
        await self.submit_uno_play(interaction, channel_id, card_uids)

    async def submit_uno_play(
        self,
        interaction: discord.Interaction,
        channel_id: int,
        card_uids: list[str],
        *,
        chosen_color: str | None = None,
        target_id: int | None = None,
    ) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, UnoGame):
            await self._error(interaction, "UNO 牌桌已經不存在。")
            return
        try:
            async with session.lock:
                message = session.game.play(
                    interaction.user.id,
                    card_uids,
                    chosen_color=chosen_color,
                    target_id=target_id,
                )
                if interaction.response.is_done():
                    await interaction.followup.send(message, ephemeral=True)
                else:
                    await interaction.response.edit_message(content=message, view=None)
                if interaction.channel is not None:
                    await interaction.channel.send(
                        message,
                        allowed_mentions=discord.AllowedMentions(users=True),
                    )
                await self._after_action(session, channel_id, interaction.channel)
        except GameError as error:
            await self._error(interaction, str(error))

    async def draw_uno(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, UnoGame):
            await self._error(interaction, "這不是 UNO 牌桌。")
            return
        try:
            async with session.lock:
                drawn, message = session.game.draw(interaction.user.id)
                private = f"{message}\n你抽到：{uno_cards_text(drawn)}"
                await interaction.response.send_message(private, ephemeral=True)
                await self._refresh(session, channel_id)
                await self._announce_turn(
                    session,
                    interaction.channel,
                    prefix=message,
                )
        except GameError as error:
            await self._error(interaction, str(error))

    async def finish_uno_draw(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, UnoGame):
            await self._error(interaction, "這不是 UNO 牌桌。")
            return
        try:
            async with session.lock:
                message = session.game.finish_draw(interaction.user.id)
                await self._ack_and_refresh(interaction, session, message)
                await self._announce_turn(session, interaction.channel)
        except GameError as error:
            await self._error(interaction, str(error))

    async def call_uno(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, UnoGame):
            await self._error(interaction, "這不是 UNO 牌桌。")
            return
        try:
            async with session.lock:
                message = session.game.call_uno(interaction.user.id)
                await interaction.response.send_message(message)
                await self._refresh(session, channel_id)
        except GameError as error:
            await self._error(interaction, str(error))

    async def catch_uno(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, UnoGame):
            await self._error(interaction, "這不是 UNO 牌桌。")
            return
        try:
            async with session.lock:
                _, message = session.game.catch_uno(interaction.user.id)
                await interaction.response.send_message(message)
                await self._refresh(session, channel_id)
        except GameError as error:
            await self._error(interaction, str(error))

    async def challenge_uno_wild4(
        self, interaction: discord.Interaction, channel_id: int
    ) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, UnoGame):
            await self._error(interaction, "這不是 UNO 牌桌。")
            return
        try:
            async with session.lock:
                _, _, message = session.game.challenge_wild4(interaction.user.id)
                await interaction.response.send_message(message)
                await self._refresh(session, channel_id)
                await self._announce_turn(session, interaction.channel)
        except GameError as error:
            await self._error(interaction, str(error))

    async def show_uno_initial_color(
        self, interaction: discord.Interaction, channel_id: int
    ) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, UnoGame):
            await self._error(interaction, "這不是 UNO 牌桌。")
            return
        if interaction.user.id != session.game.current_player_id:
            await self._error(interaction, "只有本局第一位玩家可以選擇起始顏色。")
            return
        await interaction.response.send_message(
            "起始牌是黑牌，請選擇起始顏色：",
            view=UnoColorView(self, channel_id, interaction.user.id, None),
            ephemeral=True,
        )

    async def choose_uno_initial_color(
        self, interaction: discord.Interaction, channel_id: int, color: str
    ) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, UnoGame):
            await self._error(interaction, "UNO 牌桌已經不存在。")
            return
        try:
            async with session.lock:
                message = session.game.choose_initial_color(interaction.user.id, color)
                await interaction.response.edit_message(content=message, view=None)
                await self._refresh(session, channel_id)
                await self._announce_turn(session, interaction.channel)
        except GameError as error:
            await self._error(interaction, str(error))

    async def open_uno_punishment(
        self, interaction: discord.Interaction, channel_id: int, position: str
    ) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, UnoGame):
            await self._error(interaction, "UNO 牌桌已經不存在。")
            return
        game = session.game
        if game.mode != "party" or game.phase is not Phase.FINISHED:
            await self._error(interaction, "只有已結束的 UNO Party 可以設定勝者懲罰。")
            return
        if interaction.user.id != game.winner_id:
            await self._error(interaction, "只有本局勝者可以設定文字懲罰。")
            return
        await interaction.response.send_modal(UnoPunishmentModal(self, channel_id, position))

    async def save_uno_punishment(
        self,
        interaction: discord.Interaction,
        channel_id: int,
        text: str,
        position: str,
    ) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, UnoGame):
            await self._error(interaction, "UNO 牌桌已經不存在。")
            return
        game = session.game
        if game.mode != "party" or game.winner_id != interaction.user.id or game.loser_id is None:
            await self._error(interaction, "你不是這局 Party 的勝者，不能設定懲罰。")
            return
        cleaned = " ".join(text.replace("@everyone", "everyone").replace("@here", "here").split())
        if not cleaned:
            await self._error(interaction, "懲罰文字不能是空白。")
            return
        self.session_store.set_uno_punishment(
            guild_id=session.guild_id,
            channel_id=channel_id,
            loser_id=game.loser_id,
            text=cleaned[:80],
            position=position,
        )
        placement = "前綴" if position == "prefix" else "後綴"
        note = ""
        if not self.bot.intents.message_content:
            note = "\n目前未啟用 Message Content Intent，已保存設定，但文字代理會停用並在開局時提示。"
        await interaction.response.send_message(
            f"已替 <@{game.loser_id}> 保存{placement}懲罰；他下次在這裡參加 Party 時生效。{note}",
            allowed_mentions=discord.AllowedMentions(users=True),
        )

    async def proxy_uno_punishment(self, message: discord.Message) -> bool:
        if message.author.bot or message.webhook_id is not None or not message.content:
            return False
        punishment = self.session_store.active_uno_punishment(
            message.channel.id, message.author.id
        )
        if punishment is None or not self.bot.intents.message_content:
            return False
        channel = message.channel
        parent = channel.parent if isinstance(channel, discord.Thread) else channel
        if not isinstance(parent, discord.TextChannel):
            return False
        me = parent.guild.me
        permissions = parent.permissions_for(me) if me is not None else None
        if permissions is None or not permissions.manage_messages or not permissions.manage_webhooks:
            return False
        try:
            webhooks = await parent.webhooks()
            webhook = next(
                (item for item in webhooks if item.name == "Oreno Tong 文字懲罰"),
                None,
            )
            if webhook is None:
                webhook = await parent.create_webhook(
                    name="Oreno Tong 文字懲罰", reason="UNO Party 文字懲罰"
                )
            content = (
                f"{punishment.text} {message.content}"
                if punishment.position == "prefix"
                else f"{message.content} {punishment.text}"
            )
            kwargs = {
                "content": content,
                "username": display_name(message.author)[:80],
                "avatar_url": message.author.display_avatar.url,
                "allowed_mentions": discord.AllowedMentions.none(),
            }
            if isinstance(channel, discord.Thread):
                kwargs["thread"] = channel
            await webhook.send(**kwargs)
            await message.delete()
            return True
        except (discord.Forbidden, discord.HTTPException, discord.NotFound):
            return False

    async def show_big_two_picker(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, BigTwoGame):
            await self._error(interaction, "這不是大老二牌桌。")
            return
        game = session.game
        try:
            game._require_turn(interaction.user.id)
            hand = game.hand(interaction.user.id)
        except GameError as error:
            await self._error(interaction, str(error))
            return
        await interaction.response.send_message(
            f"你的手牌：\n{cards_text(hand)}\n\n選好後送出：",
            view=BigTwoHandView(self, channel_id, interaction.user.id),
            ephemeral=True,
        )

    async def submit_big_two_play(
        self, interaction: discord.Interaction, channel_id: int, values: list[str]
    ) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, BigTwoGame):
            await self._error(interaction, "牌桌已經不存在。")
            return
        try:
            async with session.lock:
                message = session.game.play(interaction.user.id, values)
                await interaction.response.edit_message(content=message, view=None)
                await self._after_action(session, channel_id, interaction.channel)
        except GameError as error:
            await self._error(interaction, str(error))

    async def show_ninety_nine_picker(
        self, interaction: discord.Interaction, channel_id: int
    ) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, NinetyNineGame):
            await self._error(interaction, "這不是 99 牌桌。")
            return
        game = session.game
        try:
            game._require_turn(interaction.user.id)
            moves = game.legal_moves(interaction.user.id)
        except GameError as error:
            await self._error(interaction, str(error))
            return
        if not moves:
            await self._error(interaction, "你沒有合法牌可出；系統將在回合更新時淘汰你。")
            return
        await interaction.response.send_message(
            f"中央點數：**{game.total}**\n你的手牌：\n{cards_text(game.hand(interaction.user.id))}",
            view=NinetyNineHandView(self, channel_id, interaction.user.id),
            ephemeral=True,
        )

    async def submit_ninety_nine_play(
        self,
        interaction: discord.Interaction,
        channel_id: int,
        card_code: str,
        operation: str,
        target_id: int | None = None,
    ) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, NinetyNineGame):
            await self._error(interaction, "牌桌已經不存在。")
            return
        try:
            async with session.lock:
                message = session.game.play(
                    interaction.user.id, card_code, operation, target_id
                )
                await interaction.response.edit_message(content=message, view=None)
                await self._after_action(session, channel_id, interaction.channel)
        except GameError as error:
            await self._error(interaction, str(error))

    async def pass_big_two(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, BigTwoGame):
            await self._error(interaction, "這不是大老二牌桌。")
            return
        try:
            async with session.lock:
                session.game.pass_turn(interaction.user.id)
                await self._ack_and_refresh(interaction, session, "已 Pass。")
                await self._announce_turn(session, interaction.channel)
        except GameError as error:
            await self._error(interaction, str(error))

    async def show_cheat_picker(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, CheatGame):
            await self._error(interaction, "這不是吹牛牌桌。")
            return
        game = session.game
        try:
            game._require_turn(interaction.user.id)
            hand = game.hand(interaction.user.id)
        except GameError as error:
            await self._error(interaction, str(error))
            return
        claim = (
            "請同時選擇要宣告的點數。"
            if game.mode == "same" and game.claim_rank is None
            else f"這次必須宣告 **{game.claim_text}**。"
        )
        await interaction.response.send_message(
            f"你的手牌：\n{cards_text(hand)}\n\n{claim}\n可以選真牌，也可以吹牛。",
            view=CheatPlayView(self, channel_id, interaction.user.id),
            ephemeral=True,
        )

    async def submit_cheat_play(
        self,
        interaction: discord.Interaction,
        channel_id: int,
        values: list[str],
        claim_rank: int | None,
    ) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, CheatGame):
            await self._error(interaction, "牌桌已經不存在。")
            return
        try:
            async with session.lock:
                message = session.game.play(interaction.user.id, values, claim_rank)
                await interaction.response.edit_message(content=message, view=None)
                await self._refresh(session, channel_id)
                if interaction.channel is not None:
                    await interaction.channel.send(
                        message,
                        view=TableView(self, channel_id),
                    )
        except GameError as error:
            await self._error(interaction, str(error))

    async def pass_cheat(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, CheatGame):
            await self._error(interaction, "這不是吹牛牌桌。")
            return
        try:
            async with session.lock:
                message = session.game.pass_turn(interaction.user.id)
                await self._ack_and_refresh(interaction, session, message)
                await self._announce_turn(session, interaction.channel)
        except GameError as error:
            await self._error(interaction, str(error))

    async def challenge_cheat(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, CheatGame):
            await self._error(interaction, "這不是吹牛牌桌。")
            return
        try:
            async with session.lock:
                message, _, _ = session.game.challenge(interaction.user.id)
                await interaction.response.send_message(message)
                await self._after_action(session, channel_id, interaction.channel)
        except GameError as error:
            await self._error(interaction, str(error))

    async def continue_cheat(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, CheatGame):
            await self._error(interaction, "這不是吹牛牌桌。")
            return
        try:
            async with session.lock:
                message = session.game.continue_without_challenge(interaction.user.id)
                await self._ack_and_refresh(interaction, session, message)
                if session.game.phase is Phase.FINISHED:
                    await self._finish_game(session, interaction.channel)
                else:
                    await self._announce_turn(session, interaction.channel)
        except GameError as error:
            await self._error(interaction, str(error))

    async def show_bluff_picker(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, BluffGame):
            await self._error(interaction, "這不是新版吹牛牌桌。")
            return
        game = session.game
        try:
            game._require_turn(interaction.user.id)
            if game.awaiting_challenge:
                raise GameError("請先接受或質疑上一手。")
            if game.roulette_queue:
                raise GameError("請先完成俄羅斯輪盤。")
            if game.mode == "free" and not game.organized:
                raise GameError("請先按公開牌桌上的「整理牌」。")
            hand = game.hand(interaction.user.id)
        except GameError as error:
            await self._error(interaction, str(error))
            return
        rule = (
            "送出後再用 `A*2 4*1` 格式輸入自由宣告。"
            if game.mode == "free"
            else f"本局固定宣告 **{RANK_TEXT[game.fixed_rank or 14]}**，張數會自動帶入。"
        )
        await interaction.response.send_message(
            f"你的手牌：\n{cards_text(hand)}\n\n{rule}",
            view=BluffPlayView(self, channel_id, interaction.user.id),
            ephemeral=True,
        )

    async def submit_bluff_play(
        self,
        interaction: discord.Interaction,
        channel_id: int,
        values: list[str],
        declaration: str | None,
    ) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, BluffGame):
            await self._error(interaction, "牌桌已經不存在。")
            return
        try:
            async with session.lock:
                message = session.game.play(interaction.user.id, values, declaration)
                if interaction.response.is_done():
                    await interaction.followup.send(message, ephemeral=True)
                else:
                    await interaction.response.edit_message(content=message, view=None)
                await self._refresh(session, channel_id)
                if interaction.channel is not None:
                    await interaction.channel.send(
                        message,
                        view=TableView(self, channel_id),
                    )
        except GameError as error:
            await self._error(interaction, str(error))

    async def organize_bluff(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, BluffGame):
            await self._error(interaction, "這不是新版吹牛牌桌。")
            return
        try:
            async with session.lock:
                groups = session.game.organize(interaction.user.id)
                if groups:
                    detail = "；".join(cards_text(group) for group in groups)
                    text = f"開局整理完成，公開棄掉：{detail}"
                else:
                    text = "開局整理完成，沒有可公開棄掉的四張同點數。"
                await self._ack_and_refresh(interaction, session, text)
                await self._announce_turn(session, interaction.channel)
        except GameError as error:
            await self._error(interaction, str(error))

    async def challenge_bluff(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, BluffGame):
            await self._error(interaction, "這不是新版吹牛牌桌。")
            return
        try:
            async with session.lock:
                truthful, revealed, responsible, double_joker = session.game.challenge(
                    interaction.user.id
                )
                outcome = "宣告成立" if truthful else "抓到吹牛"
                text = f"**質疑結果：{outcome}**\n實際蓋牌：{cards_text(revealed)}"
                if responsible is not None:
                    text += f"\n本次負責：<@{responsible}>"
                    if (
                        not session.game.russian_roulette
                        and responsible in session.game.failure_chances
                    ):
                        text += (
                            f"（剩 {session.game.failure_chances[responsible]} 次失敗額度）"
                        )
                if double_joker:
                    text += "\n雙鬼同時出現且宣告成立，觸發雙鬼事件。"
                await interaction.response.send_message(
                    text,
                    allowed_mentions=discord.AllowedMentions(users=True),
                )
                await self._after_action(session, channel_id, interaction.channel)
        except GameError as error:
            await self._error(interaction, str(error))

    async def accept_bluff(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, BluffGame):
            await self._error(interaction, "這不是新版吹牛牌桌。")
            return
        try:
            async with session.lock:
                message = session.game.accept(interaction.user.id)
                await interaction.response.send_message(message)
                await self._refresh(session, channel_id)
                if session.game.phase is Phase.FINISHED:
                    await self._finish_game(session, interaction.channel)
                else:
                    await self._announce_turn(session, interaction.channel)
        except GameError as error:
            await self._error(interaction, str(error))

    async def arm_bluff(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, BluffGame):
            await self._error(interaction, "這不是新版吹牛牌桌。")
            return
        try:
            async with session.lock:
                message = session.game.arm(interaction.user.id)
                await interaction.response.send_message(message)
                await self._refresh(session, channel_id)
        except GameError as error:
            await self._error(interaction, str(error))

    async def trigger_bluff(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, BluffGame):
            await self._error(interaction, "這不是新版吹牛牌桌。")
            return
        try:
            async with session.lock:
                died = session.game.pull_trigger(interaction.user.id)
                message = "槍響了，你被淘汰。" if died else "沒有擊發，你平安存活。"
                await interaction.response.send_message(message)
                await self._after_action(session, channel_id, interaction.channel)
        except GameError as error:
            await self._error(interaction, str(error))

    async def show_old_maid_picker(self, interaction: discord.Interaction, channel_id: int) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, OldMaidGame):
            await self._error(interaction, "這不是抽鬼牌牌桌。")
            return
        game = session.game
        try:
            async with session.lock:
                if game.finish_if_complete():
                    self._persist_table(channel_id)
                    completed = True
                else:
                    completed = False
                    target_id, count, turn_token = game.prepare_draw(interaction.user.id)
                    self._persist_table(channel_id)
        except GameError as error:
            await self._error(interaction, str(error))
            return
        if completed:
            await interaction.response.send_message("牌局已經結束。", ephemeral=True)
            await self._refresh(session, channel_id)
            await self._finish_game(session, interaction.channel)
            return
        await interaction.response.send_message(
            f"從 {game.player_name(target_id)} 的 {count} 張牌中選一張：",
            view=OldMaidDrawView(
                self,
                channel_id,
                interaction.user.id,
                target_id,
                count,
                turn_token,
            ),
            ephemeral=True,
        )

    async def submit_old_maid_draw(
        self,
        interaction: discord.Interaction,
        channel_id: int,
        target_id: int,
        card_index: int,
        turn_token: int,
    ) -> None:
        session = self._session(channel_id)
        if session is None or not isinstance(session.game, OldMaidGame):
            await self._error(interaction, "牌桌已經不存在。")
            return
        try:
            async with session.lock:
                card, made_pair = session.game.draw(
                    interaction.user.id, target_id, card_index, turn_token
                )
                detail = f"你抽到 {card.label}。"
                if made_pair:
                    detail += " 已自動丟棄這一對！"
                await interaction.response.edit_message(content=detail, view=None)
                if made_pair and interaction.channel is not None:
                    await interaction.channel.send(
                        f"{interaction.user.mention} 已丟棄一對牌。",
                        allowed_mentions=discord.AllowedMentions(users=True),
                    )
                await self._after_action(session, channel_id, interaction.channel)
        except GameError as error:
            await self._error(interaction, str(error))

    async def _create_direct_table(
        self,
        interaction: discord.Interaction,
        game: CardGame | UnoGame,
        location: str,
    ) -> None:
        game.join(interaction.user.id, display_name(interaction.user))
        if location == "channel":
            channel_id = interaction.channel_id
            if channel_id is None:
                await interaction.response.send_message(
                    "只能在伺服器頻道內建桌。", ephemeral=True
                )
                return
            if channel_id in self.tables:
                await interaction.response.send_message(
                    "這個頻道已經有一桌了。", ephemeral=True
                )
                return
            session = TableSession(game, guild_id=interaction.guild_id or 0)
            self.tables[channel_id] = session
            await interaction.response.send_message(
                embed=self.make_embed(game, session), view=TableView(self, channel_id)
            )
            session.message = await interaction.original_response()
            session.message_id = session.message.id
            self._persist_table(channel_id)
            return

        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "請在一般文字頻道使用自動開討論串。", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            thread = await channel.create_thread(
                name=f"{game.kind}｜{display_name(interaction.user)} 的牌桌",
                type=discord.ChannelType.public_thread,
                auto_archive_duration=1440,
                reason="建立卡牌遊戲討論串",
            )
        except (discord.Forbidden, discord.HTTPException):
            await interaction.followup.send(
                "無法建立討論串。請給我建立公開討論串與在討論串傳訊息的權限。",
                ephemeral=True,
            )
            return
        session = TableSession(
            game, guild_id=interaction.guild_id or 0, thread_id=thread.id
        )
        self.tables[thread.id] = session
        session.message = await thread.send(
            content=f"{interaction.user.mention} 的牌桌已建立！",
            embed=self.make_embed(game, session),
            view=TableView(self, thread.id),
            allowed_mentions=discord.AllowedMentions(users=True),
        )
        session.message_id = session.message.id
        self._persist_table(thread.id)
        await interaction.followup.send(f"牌桌已開在 {thread.mention}", ephemeral=True)

    async def _create_tarot(
        self,
        interaction: discord.Interaction,
        spread: TarotSpread,
        location: str,
        reversals: bool,
        major_only: bool,
        question: str | None,
    ) -> None:
        reading = TarotSession(
            interaction.user.id,
            spread,
            question.strip() if question else None,
            reversals,
            major_only,
        )
        if location == "channel":
            channel_id = interaction.channel_id
            if channel_id is None:
                await interaction.response.send_message(
                    "只能在伺服器頻道內建立塔羅牌局。", ephemeral=True
                )
                return
            if channel_id in self.tarot_sessions or channel_id in self.tables:
                await interaction.response.send_message(
                    "這個頻道已經有進行中的卡牌活動。", ephemeral=True
                )
                return
            session = TarotTableSession(reading, guild_id=interaction.guild_id or 0)
            self.tarot_sessions[channel_id] = session
            await interaction.response.send_message(
                embed=self._tarot_embed(reading), view=TarotView(self, channel_id)
            )
            session.message = await interaction.original_response()
            session.message_id = session.message.id
            self._persist_tarot(channel_id)
            return

        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "請在一般文字頻道使用自動開討論串。", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        thread: discord.Thread | None = None
        try:
            thread = await channel.create_thread(
                name=f"塔羅｜{spread.name}｜{display_name(interaction.user)}",
                type=discord.ChannelType.private_thread,
                auto_archive_duration=1440,
                reason="建立私人塔羅牌局討論串",
            )
            await thread.add_user(interaction.user)
        except (discord.Forbidden, discord.HTTPException):
            if thread is not None:
                try:
                    await thread.delete(reason="無法邀請塔羅牌局發起者，清理空討論串")
                except (discord.Forbidden, discord.HTTPException):
                    pass
            await interaction.followup.send(
                "無法建立或邀請你進入私人討論串。請給我「建立私人討論串」與「在討論串中傳送訊息」權限。",
                ephemeral=True,
            )
            return
        session = TarotTableSession(
            reading,
            guild_id=interaction.guild_id or 0,
            thread_id=thread.id,
        )
        self.tarot_sessions[thread.id] = session
        session.message = await thread.send(
            content=f"{interaction.user.mention} 的塔羅牌局已建立。",
            embed=self._tarot_embed(reading),
            view=TarotView(self, thread.id),
            allowed_mentions=discord.AllowedMentions(users=True),
        )
        session.message_id = session.message.id
        self._persist_tarot(thread.id)
        await interaction.followup.send(f"塔羅牌局已開在 {thread.mention}", ephemeral=True)

    async def tarot_action(
        self, interaction: discord.Interaction, channel_id: int, action: str
    ) -> None:
        session = self.tarot_sessions.get(channel_id)
        if session is None:
            await self._error(interaction, "這個牌局已不存在。")
            return
        try:
            async with session.lock:
                reading = session.reading
                notice = ""
                if action == "shuffle":
                    reading.shuffle()
                    notice = "已重新洗牌。"
                elif action == "cut":
                    reading.cut()
                    notice = "已完成切牌。"
                elif action == "begin":
                    reading.begin()
                    notice = "牌組順序已鎖定，現在可以抽第一張。"
                elif action == "draw":
                    drawn = reading.draw()
                    notice = f"抽到 {drawn.card.name_zh}{'・逆位' if drawn.reversed else '・正位'}。"
                elif action == "restart":
                    reading.reset()
                    notice = "已重新開始一副全新的牌局。"
                elif action == "cancel":
                    self.tarot_sessions.pop(channel_id, None)
                    self.session_store.delete(channel_id)
                    await interaction.response.edit_message(
                        content="塔羅牌局已取消。", embed=None, view=None
                    )
                    return
                await interaction.response.edit_message(
                    embed=self._tarot_embed(reading, notice),
                    view=TarotView(self, channel_id),
                )
                self._persist_tarot(channel_id)
        except ValueError as error:
            await self._error(interaction, str(error))

    @staticmethod
    def _tarot_embed(reading: TarotSession, notice: str = "") -> discord.Embed:
        embed = discord.Embed(title=f"塔羅｜{reading.spread.name}", color=0x6C3483)
        details = []
        if reading.question:
            details.append(f"**問題／主題：** {reading.question}")
        details.append(f"牌組：{'僅大阿爾克那 22 張' if reading.major_only else '完整 78 張'}")
        details.append(f"方向：{'使用正逆位' if reading.use_reversals else '全部正位'}")
        if notice:
            details.append(f"**{notice}**")
        embed.description = "\n".join(details)

        # The rule disclosure appears while opening/configuring the reading. Once
        # drawing starts, it is removed instead of being repeated on every draw.
        if not reading.started:
            embed.add_field(
                name="本局規則體系",
                value=(
                    "Rider–Waite–Smith（RWS）主流關鍵字。牌義綜合歷史 RWS "
                    "與現代常見教學共識；逆位視為受阻、減弱、內化或失衡，"
                    "不作單一網站式的唯一斷言。"
                ),
                inline=False,
            )
            embed.add_field(
                name="牌陣",
                value=f"```\n{reading.spread.layout}\n```",
                inline=False,
            )

        for index, drawn in enumerate(reading.drawn):
            position = reading.spread.positions[index]
            orientation = "逆位" if drawn.reversed else "正位"
            meanings = drawn.card.reversed if drawn.reversed else drawn.card.upright
            embed.add_field(
                name=f"{index + 1}. {position.name}｜{drawn.card.name_zh}・{orientation}",
                value=f"{position.description}\n牌義：{'、'.join(meanings)}",
                inline=False,
            )

        if reading.completed:
            embed.set_footer(text="牌陣完成。牌義是象徵性參考，不是確定預言。")
        elif reading.started:
            position = reading.spread.positions[len(reading.drawn)]
            embed.add_field(
                name=f"下一張：{position.name}",
                value=position.description,
                inline=False,
            )
            embed.set_footer(
                text=f"進度 {len(reading.drawn)} / {len(reading.spread.positions)}"
            )
        else:
            embed.set_footer(text="可先洗牌或切牌，再按開始抽牌。")
        return embed

    async def _draw_story_preset(
        self, interaction: discord.Interaction, preset: str, source: str
    ) -> None:
        title, counts = STORY_PRESETS[preset]
        await self._draw_story(interaction, title, counts, source)

    async def _draw_story(
        self,
        interaction: discord.Interaction,
        title: str,
        counts: dict[str, int],
        source: str,
    ) -> None:
        assert interaction.guild_id is not None
        records = self.content_store.list_story(interaction.guild_id)
        custom: dict[str, list[str]] = {category: [] for category in STORY_CATEGORY_NAMES}
        for record in records:
            custom.setdefault(record.category, []).append(record.content)
        try:
            drawn = draw_story_cards(counts, source, custom)
        except ValueError as error:
            await interaction.response.send_message(str(error), ephemeral=True)
            return

        embed = discord.Embed(title=f"故事卡｜{title}", color=0x9B59B6)
        for category, cards in drawn.items():
            embed.add_field(
                name=STORY_CATEGORY_NAMES[category],
                value="\n".join(f"• {card}" for card in cards),
                inline=False,
            )
        embed.set_footer(text="故事由玩家自由發展；機器人不會代寫內容")
        channel = interaction.channel
        if isinstance(channel, discord.Thread):
            await interaction.response.send_message(embed=embed)
            return
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(embed=embed)
            return

        await interaction.response.defer(thinking=True)
        try:
            thread = await channel.create_thread(
                name=f"故事卡｜{display_name(interaction.user)}",
                type=discord.ChannelType.public_thread,
                auto_archive_duration=1440,
                reason="建立故事卡討論串",
            )
            await thread.send(
                content=f"{interaction.user.mention} 抽出的故事靈感：",
                embed=embed,
                allowed_mentions=discord.AllowedMentions(users=True),
            )
            await interaction.edit_original_response(content=f"故事卡已開在 {thread.mention}。")
        except (discord.Forbidden, discord.HTTPException):
            embed.description = "我沒有建立討論串的權限，因此改在目前頻道顯示。"
            await interaction.edit_original_response(content=None, embed=embed)

    async def _draw_oracle(
        self,
        interaction: discord.Interaction,
        count: int,
        source: str,
        location: str,
        question: str,
    ) -> None:
        assert interaction.guild_id is not None
        assert interaction.guild is not None
        records = self.content_store.list_oracle(interaction.guild_id)
        valid_emojis = {emoji.id: emoji for emoji in interaction.guild.emojis}
        custom = [record for record in records if record.emoji_id in valid_emojis]
        if records and any(record.emoji_id not in valid_emojis for record in records):
            try:
                fetched = await interaction.guild.fetch_emojis()
                valid_emojis = {emoji.id: emoji for emoji in fetched}
                custom = [record for record in records if record.emoji_id in valid_emojis]
            except (discord.Forbidden, discord.HTTPException):
                pass
        try:
            drawn = draw_oracle_cards(count, source, custom)
        except ValueError as error:
            await interaction.response.send_message(str(error), ephemeral=True)
            return
        output: list[str] = []
        for card in drawn:
            if isinstance(card, OracleCard):
                output.append(card.emoji)
            else:
                assert isinstance(card, OracleRecord)
                output.append(str(valid_emojis[card.emoji_id]))
        content = f"**問題**\n{question}\n\n{' '.join(output)}"
        allowed_mentions = discord.AllowedMentions.none()
        if location == "channel":
            await interaction.response.send_message(
                content,
                allowed_mentions=allowed_mentions,
            )
            return

        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "請在一般文字頻道選擇私人討論串。", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        thread: discord.Thread | None = None
        try:
            thread = await channel.create_thread(
                name=f"Emoji 神諭｜{display_name(interaction.user)}",
                type=discord.ChannelType.private_thread,
                invitable=False,
                auto_archive_duration=1440,
                reason="建立私人 Emoji 神諭討論串",
            )
            await thread.add_user(interaction.user)
            await thread.send(content, allowed_mentions=allowed_mentions)
        except (discord.Forbidden, discord.HTTPException):
            if thread is not None:
                try:
                    await thread.delete(reason="無法完成 Emoji 神諭私人討論串，清理空討論串")
                except (discord.Forbidden, discord.HTTPException):
                    pass
            await interaction.followup.send(
                "無法建立或邀請你進入私人討論串。請給我「建立私人討論串」與「在討論串中傳送訊息」權限。",
                ephemeral=True,
            )
            return
        await interaction.followup.send(
            f"Emoji 神諭已開在 {thread.mention}", ephemeral=True
        )

    @staticmethod
    async def _require_content_admin(interaction: discord.Interaction) -> bool:
        member = interaction.user
        if not isinstance(member, discord.Member) or not member.guild_permissions.manage_guild:
            await interaction.response.send_message(
                "只有具備「管理伺服器」權限的成員能修改自訂牌庫。", ephemeral=True
            )
            return False
        return True

    async def _find_owned_emoji(
        self, interaction: discord.Interaction, emoji_text: str
    ) -> discord.Emoji | None:
        match = CUSTOM_EMOJI_RE.fullmatch(emoji_text.strip())
        if match is None or interaction.guild is None:
            return None
        emoji_id = int(match.group(3))
        found = discord.utils.get(interaction.guild.emojis, id=emoji_id)
        if found is not None:
            return found
        try:
            emojis = await interaction.guild.fetch_emojis()
        except (discord.Forbidden, discord.HTTPException):
            return None
        return discord.utils.get(emojis, id=emoji_id)

    async def _owned_emoji(
        self, interaction: discord.Interaction, emoji_text: str
    ) -> discord.Emoji | None:
        emoji = await self._find_owned_emoji(interaction, emoji_text)
        if emoji is None:
            await interaction.response.send_message(
                "請貼上這個伺服器自己的自訂 Emoji；外部伺服器或 Unicode Emoji 不能加入自訂牌庫。",
                ephemeral=True,
            )
        return emoji

    @staticmethod
    async def _send_text_or_file(
        interaction: discord.Interaction, title: str, text: str, filename: str
    ) -> None:
        if len(text) <= 1800:
            await interaction.response.send_message(f"**{title}**\n{text}", ephemeral=True)
            return
        data = io.BytesIO(text.encode("utf-8"))
        await interaction.response.send_message(
            title, file=discord.File(data, filename=filename), ephemeral=True
        )

    @staticmethod
    async def _send_json(
        interaction: discord.Interaction, payload: object, filename: str
    ) -> None:
        encoded = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        await interaction.response.send_message(
            file=discord.File(io.BytesIO(encoded), filename=filename), ephemeral=True
        )

    def make_werewolf_embed(self, session: WerewolfTableSession) -> discord.Embed:
        game = session.game
        phase_names = {
            WerewolfPhase.LOBBY: "等待玩家",
            WerewolfPhase.NIGHT_ACTIONS: f"第 {game.day_number} 夜",
            WerewolfPhase.RESOLUTION: "結算夜晚",
            WerewolfPhase.DAY_REVEAL: "公布夜晚結果",
            WerewolfPhase.LAST_WORDS: "遺言",
            WerewolfPhase.DAY_DISCUSSION: f"第 {game.day_number} 天討論",
            WerewolfPhase.VOTING: "放逐投票",
            WerewolfPhase.GAME_OVER: "遊戲結束",
        }
        embed = discord.Embed(title="狼人殺", color=0x8B1E3F)
        embed.description = f"目前階段：**{phase_names[game.phase]}**"
        player_lines = []
        for player in game.players:
            host = "房主｜" if player.user_id == game.host_id else ""
            if game.phase is WerewolfPhase.LOBBY:
                ready = ""
                if session.confirming:
                    ready = "已確認｜" if player.user_id in session.ready_ids else "待確認｜"
                player_lines.append(f"{ready}{host}{player.name}")
            else:
                state = "存活" if player.user_id in game.alive_ids else "死亡"
                player_lines.append(f"{host}{player.name}｜{state}")
        embed.add_field(name="玩家", value="\n".join(player_lines), inline=False)
        mode = "森林模式（女巫＋獵人）" if game.rules.forest_mode else "基本模式"
        tie_names = {"revote": "同票重投", "random": "同票隨機", "no_kill": "同票空刀"}
        seer_names = {"identity": "完整身分", "camp": "平民／非平民"}
        embed.add_field(
            name="本局規則",
            value=(
                f"{mode}｜狼人{tie_names[game.rules.wolf_tie]}｜"
                f"預言家查驗：{seer_names[game.rules.seer_mode]}｜"
                f"{'有遺言' if game.rules.last_words else '無遺言'}"
            ),
            inline=False,
        )
        if game.winner is not None:
            embed.add_field(
                name="勝利陣營",
                value="村民陣營" if game.winner == "villagers" else "狼人陣營",
                inline=False,
            )
        if game.log:
            embed.add_field(name="最近進度", value="\n".join(game.log[-4:]), inline=False)
        embed.set_footer(text="私人身分與夜間結果只會出現在對應的私人討論串")
        return embed

    async def _werewolf_main_thread(
        self, session: WerewolfTableSession
    ) -> discord.Thread | None:
        channel = self.bot.get_channel(session.main_thread_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(session.main_thread_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return None
        return channel if isinstance(channel, discord.Thread) else None

    async def _werewolf_thread(self, thread_id: int | None) -> discord.Thread | None:
        if thread_id is None:
            return None
        channel = self.bot.get_channel(thread_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(thread_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return None
        return channel if isinstance(channel, discord.Thread) else None

    async def _refresh_werewolf(self, session: WerewolfTableSession) -> None:
        self._persist_werewolf(session.main_thread_id)
        if session.message is None:
            session.message = await self._partial_message(
                session.main_thread_id, session.message_id
            )
        if session.message is not None:
            try:
                await session.message.edit(
                    embed=self.make_werewolf_embed(session),
                    view=WerewolfMainView(self, session.main_thread_id),
                )
            except discord.NotFound:
                session.message = None

    async def join_werewolf(
        self, interaction: discord.Interaction, main_thread_id: int
    ) -> None:
        session = self.werewolf_sessions.get(main_thread_id)
        if session is None:
            await self._error(interaction, "這局狼人殺已不存在。")
            return
        try:
            async with session.lock:
                if session.confirming:
                    raise GameError("正在確認玩家，現在不能加入。")
                session.game.join(interaction.user.id, display_name(interaction.user))
                await interaction.response.send_message("已加入村莊。", ephemeral=True)
                await self._refresh_werewolf(session)
        except GameError as error:
            await self._error(interaction, str(error))

    async def leave_werewolf(
        self, interaction: discord.Interaction, main_thread_id: int
    ) -> None:
        session = self.werewolf_sessions.get(main_thread_id)
        if session is None:
            await self._error(interaction, "這局狼人殺已不存在。")
            return
        try:
            async with session.lock:
                if session.confirming:
                    raise GameError("正在確認玩家，現在不能離開。")
                session.game.leave(interaction.user.id)
                await interaction.response.send_message("已離開村莊。", ephemeral=True)
                await self._refresh_werewolf(session)
        except GameError as error:
            await self._error(interaction, str(error))

    async def start_werewolf_confirmation(
        self, interaction: discord.Interaction, main_thread_id: int
    ) -> None:
        session = self.werewolf_sessions.get(main_thread_id)
        if session is None:
            await self._error(interaction, "這局狼人殺已不存在。")
            return
        try:
            async with session.lock:
                session.game.validate_start(interaction.user.id)
                if session.confirming:
                    raise GameError("已經在等待玩家確認。")
                session.confirming = True
                session.ready_ids.clear()
                await interaction.response.send_message(
                    "已開始確認；全員確認後才會分配身分。", ephemeral=True
                )
                await self._refresh_werewolf(session)
                mentions = " ".join(f"<@{p.user_id}>" for p in session.game.players)
                if interaction.channel is not None:
                    await interaction.channel.send(
                        f"{mentions}\n請按「確認參加」。",
                        allowed_mentions=discord.AllowedMentions(users=True),
                    )
        except GameError as error:
            await self._error(interaction, str(error))

    async def confirm_werewolf(
        self, interaction: discord.Interaction, main_thread_id: int
    ) -> None:
        session = self.werewolf_sessions.get(main_thread_id)
        if session is None:
            await self._error(interaction, "這局狼人殺已不存在。")
            return
        try:
            async with session.lock:
                if not session.confirming:
                    raise GameError("房主還沒有開始確認。")
                player_ids = {player.user_id for player in session.game.players}
                if interaction.user.id not in player_ids:
                    raise GameError("你不在這局。")
                if interaction.user.id in session.ready_ids:
                    raise GameError("你已確認過了。")
                session.ready_ids.add(interaction.user.id)
                remaining = player_ids - session.ready_ids
                if remaining:
                    await interaction.response.send_message(
                        f"確認完成，還有 {len(remaining)} 人未確認。", ephemeral=True
                    )
                    await self._refresh_werewolf(session)
                    return
                session.game.start(session.game.host_id)
                session.confirming = False
                session.ready_ids.clear()
                await interaction.response.defer(ephemeral=True, thinking=True)
                await self._create_werewolf_private_threads(session)
                await self._refresh_werewolf(session)
                await self._set_werewolf_main_locked(session, True)
                await self._send_werewolf_night_prompts(session)
                await interaction.followup.send(
                    "全員確認，身分已私下發送，第一夜開始。", ephemeral=True
                )
        except GameError as error:
            await self._error(interaction, str(error))
        except (discord.Forbidden, discord.HTTPException) as error:
            await self._error(
                interaction,
                f"私人討論串建立失敗；請確認我有建立與管理私人討論串的權限（{error}）。",
            )

    async def _create_werewolf_private_threads(
        self, session: WerewolfTableSession
    ) -> None:
        parent = self.bot.get_channel(session.parent_channel_id)
        if parent is None:
            parent = await self.bot.fetch_channel(session.parent_channel_id)
        if not isinstance(parent, discord.TextChannel):
            raise GameError("找不到建立村莊的原文字頻道。")
        guild = parent.guild
        for player in session.game.players:
            thread = await parent.create_thread(
                name=f"狼人殺｜{player.name} 的私人房",
                type=discord.ChannelType.private_thread,
                invitable=False,
                auto_archive_duration=1440,
                reason="狼人殺玩家私人討論串",
            )
            member = guild.get_member(player.user_id) or await guild.fetch_member(player.user_id)
            await thread.add_user(member)
            session.private_thread_ids[player.user_id] = thread.id
            role = session.game.roles[player.user_id]
            await thread.send(
                f"你的身分是 **{ROLE_NAMES[role]}**。",
                view=WerewolfRoleView(self, session.main_thread_id),
            )
        wolf_thread = await parent.create_thread(
            name="狼人殺｜狼人密談",
            type=discord.ChannelType.private_thread,
            invitable=False,
            auto_archive_duration=1440,
            reason="狼人殺狼人共用討論串",
        )
        session.wolf_thread_id = wolf_thread.id
        wolves = [uid for uid, role in session.game.roles.items() if role is Role.WEREWOLF]
        for user_id in wolves:
            member = guild.get_member(user_id) or await guild.fetch_member(user_id)
            await wolf_thread.add_user(member)
        await wolf_thread.send(
            "狼人名單：" + "、".join(f"<@{uid}>" for uid in wolves),
            view=WerewolfRoleView(self, session.main_thread_id),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        morgue = await parent.create_thread(
            name="狼人殺｜墓園",
            type=discord.ChannelType.private_thread,
            invitable=False,
            auto_archive_duration=1440,
            reason="狼人殺死者墓園",
        )
        session.morgue_thread_id = morgue.id
        self._persist_werewolf(session.main_thread_id)

    async def _set_werewolf_main_locked(
        self, session: WerewolfTableSession, locked: bool
    ) -> None:
        thread = await self._werewolf_main_thread(session)
        if thread is not None:
            if locked:
                await thread.edit(archived=True, locked=True)
            else:
                await thread.edit(locked=False, archived=False)

    async def _send_werewolf_night_prompts(
        self, session: WerewolfTableSession
    ) -> None:
        game = session.game
        wolf_thread = await self._werewolf_thread(session.wolf_thread_id)
        if wolf_thread is not None:
            await wolf_thread.send(
                f"第 {game.day_number} 夜：請所有存活狼人分別選擇目標。",
                view=WerewolfRoleView(self, session.main_thread_id),
            )
        for user_id in game.alive_ids:
            if game.roles[user_id] not in {Role.SEER, Role.WITCH}:
                continue
            thread = await self._werewolf_thread(session.private_thread_ids.get(user_id))
            if thread is not None:
                await thread.send(
                    f"第 {game.day_number} 夜：請進行角色行動。",
                    view=WerewolfRoleView(self, session.main_thread_id),
                )

    async def open_werewolf_role_action(
        self, interaction: discord.Interaction, main_thread_id: int
    ) -> None:
        session = self.werewolf_sessions.get(main_thread_id)
        if session is None:
            await self._error(interaction, "這局狼人殺已不存在。")
            return
        game = session.game
        try:
            if game.phase is not WerewolfPhase.NIGHT_ACTIONS:
                raise GameError("目前不是夜間行動階段。")
            role = game.role_of(interaction.user.id)
            if interaction.user.id not in game.alive_ids:
                raise GameError("你已死亡，不能再進行夜間行動。")
            if role is Role.WEREWOLF:
                candidates = game.legal_wolf_targets()
                action = "wolf"
            elif role is Role.SEER:
                candidates = [uid for uid in game.alive_ids if uid != interaction.user.id]
                action = "seer"
            elif role is Role.WITCH:
                if game.wolf_vote_complete and game.wolf_target_id is not None:
                    victim = game.player_name(game.wolf_target_id)
                    prompt = f"狼人今晚選擇了 **{victim}**。選擇女巫行動："
                elif game.wolf_vote_complete:
                    prompt = "狼人今晚空刀。你仍可用毒藥或不用藥："
                else:
                    prompt = "狼人尚未完成投票；你可以先用毒藥或不用藥，解藥需等目標確定："
                await interaction.response.send_message(
                    prompt,
                    view=WerewolfWitchView(self, main_thread_id, interaction.user.id),
                    ephemeral=True,
                )
                return
            else:
                raise GameError("你的身分今晚沒有主動行動。")
            await interaction.response.send_message(
                "請選擇目標：",
                view=WerewolfTargetView(
                    self, main_thread_id, interaction.user.id, action, candidates
                ),
                ephemeral=True,
            )
        except GameError as error:
            await self._error(interaction, str(error))

    async def werewolf_target_action(
        self,
        interaction: discord.Interaction,
        main_thread_id: int,
        action: str,
        target_id: int,
    ) -> None:
        session = self.werewolf_sessions.get(main_thread_id)
        if session is None:
            await self._error(interaction, "這局狼人殺已不存在。")
            return
        try:
            async with session.lock:
                game = session.game
                if action == "wolf":
                    result = game.wolf_vote(interaction.user.id, target_id)
                    if result is not None:
                        text = f"狼人今晚決定襲擊 {game.player_name(result)}。"
                    elif game.wolf_revote_targets:
                        text = "狼人票數同票，請在同票目標中重新投票。"
                    elif game.wolf_vote_complete:
                        text = "狼人同票，本夜空刀。"
                    else:
                        text = "你的狼人票已記錄，等待其他狼人。"
                elif action == "seer":
                    result_text = game.seer_check(interaction.user.id, target_id)
                    text = f"查驗結果：{game.player_name(target_id)} 是 **{result_text}**。"
                elif action == "witch_poison":
                    game.witch_choose(interaction.user.id, "poison", target_id)
                    text = f"你決定毒殺 {game.player_name(target_id)}。"
                elif action == "day_vote":
                    exiled = game.day_vote(interaction.user.id, target_id)
                    text = "投票已記錄。"
                    await interaction.response.edit_message(content=text, view=None)
                    if game.phase is not WerewolfPhase.VOTING:
                        await self._after_werewolf_day_vote(session, exiled)
                    else:
                        await self._refresh_werewolf(session)
                    return
                elif action == "hunter":
                    game.hunter_shoot(interaction.user.id, target_id)
                    text = f"獵人帶走了 {game.player_name(target_id)}。"
                    await interaction.response.edit_message(content=text, view=None)
                    main = await self._werewolf_main_thread(session)
                    if main is not None:
                        await main.send(text)
                    await self._move_dead_to_morgue(session, [target_id])
                    await self._announce_werewolf_win(session)
                    await self._refresh_werewolf(session)
                    return
                else:
                    raise GameError("未知的狼人殺行動。")
                await interaction.response.edit_message(content=text, view=None)
                self._persist_werewolf(main_thread_id)
                await self._maybe_resolve_werewolf_night(session)
        except GameError as error:
            await self._error(interaction, str(error))

    async def werewolf_witch_action(
        self, interaction: discord.Interaction, main_thread_id: int, action: str
    ) -> None:
        session = self.werewolf_sessions.get(main_thread_id)
        if session is None:
            await self._error(interaction, "這局狼人殺已不存在。")
            return
        try:
            async with session.lock:
                session.game.witch_choose(interaction.user.id, action)
                messages = {"save": "已使用解藥。", "pass": "今晚不使用藥。"}
                await interaction.response.edit_message(
                    content=messages[action], view=None
                )
                self._persist_werewolf(main_thread_id)
                await self._maybe_resolve_werewolf_night(session)
        except GameError as error:
            await self._error(interaction, str(error))

    async def _maybe_resolve_werewolf_night(
        self, session: WerewolfTableSession
    ) -> None:
        game = session.game
        if not game.night_ready():
            return
        game.resolve_night()
        deaths = game.reveal_deaths()
        await self._set_werewolf_main_locked(session, False)
        main = await self._werewolf_main_thread(session)
        if main is not None:
            if deaths:
                await main.send(
                    "天亮了。昨夜死亡：" + "、".join(f"<@{uid}>" for uid in deaths),
                    allowed_mentions=discord.AllowedMentions(users=True),
                )
            else:
                await main.send("天亮了。昨夜是平安夜，沒有人死亡。")
        await self._move_dead_to_morgue(session, deaths)
        await self._announce_werewolf_win(session)
        await self._refresh_werewolf(session)

    async def _move_dead_to_morgue(
        self, session: WerewolfTableSession, deaths: list[int]
    ) -> None:
        morgue = await self._werewolf_thread(session.morgue_thread_id)
        if morgue is None or not deaths:
            return
        guild = getattr(morgue, "guild", None)
        for user_id in deaths:
            member = guild.get_member(user_id) if guild is not None else None
            if member is None and guild is not None:
                member = await guild.fetch_member(user_id)
            if member is not None:
                await morgue.add_user(member)
        await morgue.send(
            "新加入墓園：" + "、".join(f"<@{uid}>" for uid in deaths),
            allowed_mentions=discord.AllowedMentions(users=True),
        )

    async def submit_werewolf_last_words(
        self, interaction: discord.Interaction, main_thread_id: int, words: str
    ) -> None:
        session = self.werewolf_sessions.get(main_thread_id)
        if session is None:
            await self._error(interaction, "這局狼人殺已不存在。")
            return
        try:
            async with session.lock:
                session.game.submit_last_words(interaction.user.id)
                await interaction.response.send_message(
                    f"<@{interaction.user.id}> 的遺言：\n{words}",
                    allowed_mentions=discord.AllowedMentions(users=True),
                )
                await self._refresh_werewolf(session)
        except GameError as error:
            await self._error(interaction, str(error))

    async def open_werewolf_hunter_action(
        self, interaction: discord.Interaction, main_thread_id: int
    ) -> None:
        session = self.werewolf_sessions.get(main_thread_id)
        if session is None or not session.game.hunter_queue:
            await self._error(interaction, "目前沒有獵人可以開槍。")
            return
        if session.game.hunter_queue[0] != interaction.user.id:
            await self._error(interaction, "現在不是你開槍。")
            return
        await interaction.response.send_message(
            "選擇要帶走的存活玩家：",
            view=WerewolfTargetView(
                self,
                main_thread_id,
                interaction.user.id,
                "hunter",
                list(session.game.alive_ids),
            ),
            ephemeral=True,
        )

    async def begin_werewolf_vote(
        self, interaction: discord.Interaction, main_thread_id: int
    ) -> None:
        session = self.werewolf_sessions.get(main_thread_id)
        if session is None:
            await self._error(interaction, "這局狼人殺已不存在。")
            return
        try:
            async with session.lock:
                if session.game.hunter_queue:
                    raise GameError("請先完成獵人開槍。")
                session.game.begin_vote(interaction.user.id)
                await interaction.response.send_message("放逐投票開始。")
                await self._refresh_werewolf(session)
        except GameError as error:
            await self._error(interaction, str(error))

    async def open_werewolf_vote(
        self, interaction: discord.Interaction, main_thread_id: int
    ) -> None:
        session = self.werewolf_sessions.get(main_thread_id)
        if session is None:
            await self._error(interaction, "這局狼人殺已不存在。")
            return
        if interaction.user.id not in session.game.alive_ids:
            await self._error(interaction, "只有存活玩家可以投票。")
            return
        await interaction.response.send_message(
            "選擇放逐對象（可以投自己）：",
            view=WerewolfTargetView(
                self,
                main_thread_id,
                interaction.user.id,
                "day_vote",
                list(session.game.alive_ids),
            ),
            ephemeral=True,
        )

    async def _after_werewolf_day_vote(
        self, session: WerewolfTableSession, exiled: int | None
    ) -> None:
        main = await self._werewolf_main_thread(session)
        if main is not None:
            if exiled is None:
                await main.send("放逐投票同票，本日沒有人被放逐。")
            else:
                await main.send(
                    f"<@{exiled}> 被放逐。",
                    allowed_mentions=discord.AllowedMentions(users=True),
                )
        await self._move_dead_to_morgue(session, [exiled] if exiled is not None else [])
        await self._announce_werewolf_win(session)
        await self._refresh_werewolf(session)

    async def begin_werewolf_night(
        self, interaction: discord.Interaction, main_thread_id: int
    ) -> None:
        session = self.werewolf_sessions.get(main_thread_id)
        if session is None:
            await self._error(interaction, "這局狼人殺已不存在。")
            return
        try:
            async with session.lock:
                if interaction.user.id != session.game.host_id:
                    raise GameError("只有房主可以進入下一夜。")
                if session.game.hunter_queue:
                    raise GameError("請先完成獵人開槍。")
                if session.game.phase is not WerewolfPhase.DAY_DISCUSSION:
                    raise GameError("目前不能進入下一夜。")
                if not session.game.day_votes:
                    raise GameError("請先完成本日放逐投票。")
                session.game.begin_night()
                await interaction.response.send_message("夜晚開始，主討論串即將鎖定。")
                await self._refresh_werewolf(session)
                await self._set_werewolf_main_locked(session, True)
                await self._send_werewolf_night_prompts(session)
        except GameError as error:
            await self._error(interaction, str(error))

    async def _announce_werewolf_win(self, session: WerewolfTableSession) -> None:
        if session.game.winner is None:
            return
        main = await self._werewolf_main_thread(session)
        if main is not None:
            side = "村民陣營" if session.game.winner == "villagers" else "狼人陣營"
            roles = "\n".join(
                f"<@{uid}>：{ROLE_NAMES[role]}"
                for uid, role in session.game.roles.items()
            )
            await main.send(
                f"**遊戲結束，{side}獲勝！**\n{roles}",
                allowed_mentions=discord.AllowedMentions(users=True),
            )
        await self._set_werewolf_main_locked(session, False)

    async def end_werewolf(
        self,
        interaction: discord.Interaction,
        main_thread_id: int,
        *,
        flipped: bool = False,
    ) -> None:
        session = self.werewolf_sessions.get(main_thread_id)
        if session is None:
            await self._error(interaction, "這局狼人殺已不存在。")
            return
        player_ids = {player.user_id for player in session.game.players}
        if flipped:
            if interaction.user.id not in player_ids:
                await self._error(interaction, "只有這局的玩家可以掀翻牌桌。")
                return
        elif interaction.user.id != session.game.host_id:
            await self._error(interaction, "只有房主可以取消或結束整局。")
            return
        ending_text = (
            "(╯°□°）╯︵ ┻━┻ 狼人殺已被玩家掀翻，遊戲立刻中斷。"
            if flipped
            else "狼人殺已由房主結束。"
        )
        await interaction.response.send_message(ending_text, ephemeral=True)
        async with session.lock:
            session.game.phase = WerewolfPhase.GAME_OVER
            main = await self._werewolf_main_thread(session)
            if main is not None:
                try:
                    await main.edit(locked=False, archived=False)
                    await main.send(f"**{ending_text}**")
                    if session.message is not None:
                        await session.message.edit(
                            embed=self.make_werewolf_embed(session), view=None
                        )
                    await main.edit(archived=True, locked=True)
                except (discord.Forbidden, discord.HTTPException):
                    pass
            thread_ids = set(session.private_thread_ids.values())
            thread_ids.update(
                thread_id
                for thread_id in (session.wolf_thread_id, session.morgue_thread_id)
                if thread_id is not None
            )
            for thread_id in thread_ids:
                thread = await self._werewolf_thread(thread_id)
                if thread is not None:
                    try:
                        await thread.edit(archived=True, locked=True)
                    except (discord.Forbidden, discord.HTTPException):
                        pass
            self.closed_thread_hosts[main_thread_id] = session.game.host_id
            self.session_store.remember_closed_thread(
                main_thread_id,
                session.guild_id,
                session.game.host_id,
            )
            self.werewolf_sessions.pop(main_thread_id, None)
            self.session_store.delete(main_thread_id)

    def make_embed(
        self, game: CardGame | BluffGame | UnoGame, session: TableSession | None = None
    ) -> discord.Embed:
        colors = {Phase.LOBBY: 0x5865F2, Phase.PLAYING: 0x2ECC71, Phase.FINISHED: 0xF1C40F}
        embed = discord.Embed(title=f"🃏 {game.kind}", color=colors[game.phase])
        player_lines = []
        for player in game.players:
            marker = "👑 " if player.user_id == game.host_id else ""
            if game.phase is Phase.LOBBY:
                ready = ""
                if session is not None and session.confirming:
                    ready = "✅ " if player.user_id in session.ready_ids else "⏳ "
                player_lines.append(f"{ready}{marker}{player.name}")
            else:
                amount = len(game.hands.get(player.user_id, []))
                player_lines.append(f"{marker}{player.name} — {amount} 張")
        embed.add_field(name="玩家", value="\n".join(player_lines) or "尚無玩家", inline=False)

        if game.phase is Phase.LOBBY:
            needed = f"{game.min_players}～{game.max_players} 人"
            if session is not None and session.confirming:
                embed.description = f"正在確認玩家（{needed}）；全員確認後自動發牌。"
            else:
                embed.description = f"等待加入中（{needed}）。房主按「開始確認」。"
            if isinstance(game, BigTwoGame):
                embed.add_field(
                    name="鬼牌模式",
                    value="小王、大王已加入" if game.include_jokers else "不使用鬼牌",
                    inline=False,
                )
                embed.add_field(
                    name="三條規則",
                    value="可單獨打出三條" if game.allow_triples else "不可單獨打出三條",
                    inline=False,
                )
            elif isinstance(game, CheatGame):
                embed.add_field(name="模式", value=game.mode_name, inline=False)
            elif isinstance(game, BluffGame):
                settings = [game.mode_name]
                settings.append("俄羅斯輪盤" if game.russian_roulette else f"{game.failure_limit} 次失敗額度")
                if game.text_punishment:
                    settings.append("文字懲罰")
                embed.add_field(name="模式", value="｜".join(settings), inline=False)
            elif isinstance(game, NinetyNineGame):
                embed.add_field(
                    name="本局設定",
                    value=(
                        f"起手 {game.hand_size} 張｜中央從 {game.starting_total} 開始｜"
                        f"{'加入兩張鬼牌' if game.include_jokers else '不使用鬼牌'}｜"
                        f"{'追加 Party 規則' if game.party_mode else '一般規則'}"
                    ),
                    inline=False,
                )
            elif isinstance(game, UnoGame):
                settings = [game.mode_name, f"UNO／Challenge 罰抽 {game.penalty} 張"]
                settings.append("可疊 Draw" if game.draw_stacking else "不可疊 Draw")
                if game.draw_stacking and game.cross_stacking:
                    settings.append("+2／+4 可跨類型疊加")
                settings.append("抽到可立即出" if game.draw_to_play else "抽牌後直接結束回合")
                settings.append("可 Challenge +4" if game.challenge_enabled else "不提供 Challenge")
                if game.mode == "party":
                    settings.append("固定：7-0／Shuffle Hands／勝者懲罰")
                embed.add_field(name="本局設定", value="｜".join(settings), inline=False)
        elif isinstance(game, UnoGame):
            embed.add_field(name="模式", value=game.mode_name, inline=False)
            if game.phase is Phase.PLAYING:
                color = COLOR_NAMES.get(game.current_color or "", "等待第一位玩家選色")
                top = game.top_card.label if game.top_card is not None else "尚無"
                embed.description = (
                    f"目前顏色：**{color}**\n"
                    f"輪到 **{game.player_name(game.current_player_id)}**"
                )
                embed.add_field(name="頂牌", value=top, inline=False)
                if game.pending_draw_count:
                    embed.add_field(
                        name="待處理罰抽",
                        value=f"{game.pending_draw_count} 張（{SYMBOL_NAMES.get(game.pending_draw_type or '', game.pending_draw_type)}）",
                        inline=False,
                    )
                if game.uno_candidate_id is not None:
                    status = "已喊 UNO" if game.uno_declared else "尚未喊 UNO，可抓漏喊"
                    embed.add_field(
                        name="UNO 狀態",
                        value=f"{game.player_name(game.uno_candidate_id)}：{status}",
                        inline=False,
                    )
            elif game.winner_id is not None:
                embed.description = f"**{game.player_name(game.winner_id)}** 出完手牌，獲勝！"
                if game.loser_id is not None:
                    embed.description += f"\n剩餘手牌最多：**{game.player_name(game.loser_id)}**"
        elif isinstance(game, BigTwoGame):
            if game.phase is Phase.PLAYING:
                embed.description = f"輪到 **{game.player_name(game.current_player_id)}**"
                table = (
                    f"{game.current_combo.category_name}：{cards_text(game.current_cards)}"
                    if game.current_combo
                    else "新一輪，可出任意有效牌型"
                )
                embed.add_field(name="桌面", value=table, inline=False)
            else:
                assert game.winner_id is not None
                embed.description = f"🎉 **{game.player_name(game.winner_id)}** 獲勝！"
        elif isinstance(game, NinetyNineGame):
            if game.phase is Phase.PLAYING:
                embed.description = (
                    f"中央點數：**{game.total}**\n"
                    f"輪到 **{game.player_name(game.current_player_id)}**"
                )
                if game.top_card is not None:
                    embed.add_field(name="上一張", value=game.top_card.label, inline=False)
                if game.eliminated_ids:
                    embed.add_field(
                        name="已淘汰",
                        value="、".join(game.player_name(user_id) for user_id in game.eliminated_ids),
                        inline=False,
                    )
            elif game.winner_id is not None:
                embed.description = f"**{game.player_name(game.winner_id)}** 是 99 最終贏家！"
        elif isinstance(game, CheatGame):
            if game.phase is Phase.PLAYING:
                if game.awaiting_challenge and game.last_claimant_id is not None:
                    embed.description = (
                        f"**{game.player_name(game.last_claimant_id)}** 宣告了 "
                        f"{len(game.last_play_cards)} 張 {game.claim_text}\n"
                        f"由 **{game.player_name(game.current_player_id)}** 決定抓不抓；"
                        "其他玩家也可以抓吹牛。"
                    )
                else:
                    embed.description = (
                        f"輪到 **{game.player_name(game.current_player_id)}** 蓋牌\n"
                        f"本回合宣告：**{game.claim_text}**"
                    )
                embed.add_field(name="桌面", value=f"{len(game.pile)} 張蓋牌", inline=False)
                embed.add_field(name="模式", value=game.mode_name, inline=False)
            elif game.winner_id is not None:
                embed.description = f"**{game.player_name(game.winner_id)}** 出完手牌，獲勝！"
        elif isinstance(game, BluffGame):
            embed.add_field(name="桌面", value=f"{len(game.pile)} 張蓋牌", inline=False)
            mode_text = game.mode_name
            if game.mode == "fixed" and game.fixed_rank is not None:
                mode_text += f"｜本局固定宣告 {RANK_TEXT[game.fixed_rank]}"
            embed.add_field(name="模式", value=mode_text, inline=False)
            if game.phase is Phase.PLAYING:
                if game.roulette_queue:
                    action = "扣下扳機" if game.armed else "上膛"
                    embed.description = (
                        f"輪到 **{game.player_name(game.roulette_queue[0])}** {action}。"
                    )
                elif game.awaiting_challenge and game.last_claimant_id is not None:
                    embed.description = (
                        f"**{game.player_name(game.last_claimant_id)}** 宣告 "
                        f"{claim_text(game.last_claim)}\n"
                        f"由 **{game.player_name(game.current_player_id)}** 決定接受或質疑。"
                    )
                elif game.mode == "free" and not game.organized:
                    embed.description = "請任一玩家先按「整理牌」，公開移除真正的四條。"
                else:
                    embed.description = f"輪到 **{game.player_name(game.current_player_id)}** 蓋牌。"
                if game.eliminated_ids:
                    embed.add_field(
                        name="已淘汰",
                        value="、".join(game.player_name(uid) for uid in game.eliminated_ids),
                        inline=False,
                    )
                if not game.russian_roulette and game.failure_chances:
                    embed.add_field(
                        name="剩餘失敗額度",
                        value="\n".join(
                            f"{game.player_name(uid)}：{amount}"
                            for uid, amount in game.failure_chances.items()
                            if uid not in game.eliminated_ids
                        ),
                        inline=False,
                    )
            elif game.winner_id is not None:
                embed.description = f"**{game.player_name(game.winner_id)}** 獲勝！"
                if game.loser_id is not None:
                    embed.description += f"\n首位落敗者：**{game.player_name(game.loser_id)}**"
        else:
            if game.phase is Phase.PLAYING:
                embed.description = (
                    f"輪到 **{game.player_name(game.current_player_id)}** 從 "
                    f"**{game.player_name(game.target_player_id)}** 手中抽牌"
                )
                embed.add_field(name="已丟棄", value=f"{game.discarded_pairs} 對", inline=False)
            elif game.loser_id is not None:
                embed.description = f"👻 **{game.player_name(game.loser_id)}** 拿到鬼牌，輸了這局。"
            else:
                embed.description = "這局平手。"

        if game.log:
            embed.add_field(name="最近動作", value="\n".join(game.log[-4:]), inline=False)
        table_command = "/card uno table" if isinstance(game, UnoGame) else "/card poker table"
        embed.set_footer(text=f"手牌只會透過私人訊息顯示 • {table_command} 查看狀態")
        return embed

    async def _ack_and_refresh(
        self, interaction: discord.Interaction, session: TableSession, message: str
    ) -> None:
        await interaction.response.send_message(message, ephemeral=True)
        assert interaction.channel_id is not None
        await self._refresh(session, interaction.channel_id)

    async def _refresh(self, session: TableSession, channel_id: int) -> None:
        self._persist_table(channel_id)
        if session.message is None:
            session.message = await self._partial_message(channel_id, session.message_id)
        if session.message is not None:
            try:
                await session.message.edit(
                    embed=self.make_embed(session.game, session),
                    view=TableView(self, channel_id),
                )
            except discord.NotFound:
                session.message = None

    @staticmethod
    async def _error(interaction: discord.Interaction, message: str) -> None:
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)

    def _session(self, channel_id: int | None) -> TableSession | None:
        return self.tables.get(channel_id) if channel_id is not None else None

    def _new_game(
        self,
        interaction: discord.Interaction,
        game_value: str,
        hand_size: int = 5,
        starting_total: int = 50,
        jokers: bool = False,
        mode: str = "normal",
        *,
        triples: bool = True,
        russian_roulette: bool = False,
        text_punishment: bool = False,
        failure_limit: int = 3,
    ) -> CardGame | BluffGame:
        if game_value == "big_two":
            return BigTwoGame(
                interaction.user.id,
                include_jokers=jokers,
                allow_triples=triples,
            )
        if game_value in {"ninety_nine", "ninety_nine_party"}:
            return NinetyNineGame(
                interaction.user.id,
                hand_size=hand_size,
                starting_total=starting_total,
                include_jokers=jokers,
                party_mode=game_value == "ninety_nine_party" or mode in {"party", "party_mod"},
            )
        if game_value in {"bluff_free", "bluff_fixed"}:
            return BluffGame(
                interaction.user.id,
                mode="free" if game_value == "bluff_free" else "fixed",
                russian_roulette=russian_roulette,
                text_punishment=text_punishment,
                failure_limit=failure_limit,
            )
        return OldMaidGame(interaction.user.id)

    @staticmethod
    def _new_uno_game(
        interaction: discord.Interaction,
        mode: str,
        draw_stacking: bool,
        cross_stacking: bool,
        draw_to_play: bool,
        challenge: bool,
        penalty: int,
    ) -> UnoGame:
        return UnoGame(
            interaction.user.id,
            mode=mode,
            draw_stacking=draw_stacking,
            cross_stacking=cross_stacking,
            draw_to_play=draw_to_play,
            challenge_enabled=challenge,
            penalty=penalty,
        )

    async def _announce_order(
        self,
        session: TableSession,
        channel: discord.abc.Messageable | None,
    ) -> None:
        if channel is None:
            return
        await self._unpin_order(session)
        order = "\n".join(
            f"{index}. <@{player.user_id}>" for index, player in enumerate(session.game.players, 1)
        )
        current_id = session.game.current_player_id
        if isinstance(session.game, BigTwoGame):
            extra = "持有 ♣3，請先出牌。"
        elif isinstance(session.game, UnoGame):
            top = session.game.top_card.label if session.game.top_card is not None else "尚無"
            if session.game.needs_initial_color:
                extra = f"起始牌：**{top}**。這是黑牌，請先選色。"
            else:
                color = COLOR_NAMES.get(session.game.current_color or "", "未定")
                extra = f"起始牌：**{top}**（目前顏色：{color}），請先出牌。"
        elif isinstance(session.game, NinetyNineGame):
            extra = "請先出牌。"
        elif isinstance(session.game, (CheatGame, BluffGame)):
            extra = "請先蓋牌。"
        else:
            extra = "請先抽牌。"
        session.order_message = await channel.send(
            f"**本局隨機玩家順序**\n{order}\n\n輪到 <@{current_id}>：{extra}",
            view=TableView(self, session.message.channel.id) if session.message is not None else None,
            allowed_mentions=discord.AllowedMentions(users=True),
        )
        session.order_message_id = session.order_message.id
        try:
            await session.order_message.pin(reason="釘選本局玩家順序")
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            await channel.send("⚠️ 我沒有釘選訊息權限，因此無法釘選玩家順序。")

    async def _announce_turn(
        self,
        session: TableSession,
        channel: discord.abc.Messageable | None,
        *,
        prefix: str | None = None,
    ) -> None:
        if channel is None or session.game.phase is not Phase.PLAYING:
            return
        action = (
            "請出牌。"
            if isinstance(session.game, (BigTwoGame, NinetyNineGame, UnoGame))
            else "請蓋牌。"
            if isinstance(session.game, (CheatGame, BluffGame))
            else "請抽牌。"
        )
        if isinstance(session.game, UnoGame) and session.game.drawn_card_uid is not None:
            action = "可打出剛抽到的牌，或保留該牌並結束回合。"
        if isinstance(session.game, BluffGame) and session.game.roulette_queue:
            action = "扣下扳機" if session.game.armed else "上膛"
            await channel.send(
                f"輪到 <@{session.game.roulette_queue[0]}> {action}。",
                view=TableView(self, session.message.channel.id) if session.message is not None else None,
                allowed_mentions=discord.AllowedMentions(users=True),
            )
            return
        turn_message = f"輪到 <@{session.game.current_player_id}>，{action}"
        if prefix:
            turn_message = f"{prefix}\n\n{turn_message}"
        await channel.send(
            turn_message,
            view=TableView(self, session.message.channel.id) if session.message is not None else None,
            allowed_mentions=discord.AllowedMentions(users=True),
        )

    async def _after_action(
        self,
        session: TableSession,
        channel_id: int,
        channel: discord.abc.Messageable | None,
    ) -> None:
        await self._refresh(session, channel_id)
        if session.game.phase is Phase.FINISHED:
            await self._finish_game(session, channel)
        else:
            await self._announce_turn(session, channel)

    async def _finish_game(
        self, session: TableSession, channel: discord.abc.Messageable | None
    ) -> None:
        await self._unpin_order(session)
        channel_id = session.message.channel.id if session.message is not None else session.thread_id
        if isinstance(session.game, UnoGame) and session.game.mode == "party" and channel_id is not None:
            self.session_store.clear_active_uno_punishments(channel_id)
        if channel_id is not None:
            self._persist_table(channel_id)
        if channel is None:
            return
        game = session.game
        if isinstance(game, OldMaidGame):
            if game.loser_id is None:
                text = "**抽鬼牌結束**\n這局平手。"
            else:
                winners = [
                    f"<@{player.user_id}>"
                    for player in game.players
                    if player.user_id != game.loser_id
                ]
                text = (
                    "**抽鬼牌結束**\n"
                    f"勝利：{'、'.join(winners)}\n"
                    f"落敗：<@{game.loser_id}>（持有鬼牌）"
                )
        elif isinstance(game, UnoGame):
            winner = f"<@{game.winner_id}>" if game.winner_id is not None else "未產生"
            text = f"**UNO {game.mode_name}結束**\n勝利：{winner}"
            if game.loser_id is not None:
                text += f"\n剩餘手牌最多：<@{game.loser_id}>"
                if game.mode == "party":
                    text += "\nParty 勝者懲罰的唯一對象已確定。"
        elif isinstance(game, BluffGame):
            winner = f"<@{game.winner_id}>" if game.winner_id is not None else "未產生"
            loser = f"<@{game.loser_id}>" if game.loser_id is not None else "未產生"
            text = f"**{game.kind} 結束**\n勝利：{winner}\n首位落敗：{loser}"
        else:
            winner_id = getattr(game, "winner_id", None)
            if winner_id is not None:
                losers = [
                    f"<@{player.user_id}>"
                    for player in game.players
                    if player.user_id != winner_id
                ]
                text = f"**{game.kind} 結束**\n勝利：<@{winner_id}>"
                if losers:
                    text += f"\n落敗：{'、'.join(losers)}"
            else:
                text = f"**{game.kind} 結束**"
        await channel.send(
            text,
            allowed_mentions=discord.AllowedMentions(users=True),
        )

    async def _unpin_order(self, session: TableSession) -> None:
        if session.order_message is None and session.order_message_id is not None:
            channel_id = session.thread_id
            if channel_id is None and session.message is not None:
                channel_id = session.message.channel.id
            if channel_id is not None:
                session.order_message = await self._partial_message(
                    channel_id, session.order_message_id
                )
        if session.order_message is None:
            return
        try:
            await session.order_message.unpin(reason="牌局已結束")
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass
        session.order_message = None
        session.order_message_id = None

    @poker.command(name="help", description="查看 Poker 各遊戲模式與勝負條件")
    @app_commands.guild_only()
    async def poker_help(self, interaction: discord.Interaction) -> None:
        await self._send_help(interaction, "poker")

    @uno.command(name="help", description="查看 UNO 模式、選項與勝負條件")
    @app_commands.guild_only()
    async def uno_help(self, interaction: discord.Interaction) -> None:
        await self._send_help(interaction, "uno")

    @werewolf.command(name="help", description="查看狼人殺模式與勝負條件")
    @app_commands.guild_only()
    async def werewolf_help(self, interaction: discord.Interaction) -> None:
        await self._send_help(interaction, "werewolf")

    @tarot.command(name="help", description="查看塔羅規則、牌陣與使用方式")
    @app_commands.guild_only()
    async def tarot_help(self, interaction: discord.Interaction) -> None:
        await self._send_help(interaction, "tarot")

    @story.command(name="help", description="查看故事卡模式與牌庫來源")
    @app_commands.guild_only()
    async def story_help(self, interaction: discord.Interaction) -> None:
        await self._send_help(interaction, "story")

    @oracle.command(name="help", description="查看 Emoji 神諭抽取規則")
    @app_commands.guild_only()
    async def oracle_help(self, interaction: discord.Interaction) -> None:
        await self._send_help(interaction, "oracle")


class CardPartyBot(commands.Bot):
    INTRODUCTION = (
        "嗨！我是 Oreno Tong，我目前在線上。\n"
        "可使用的功能：\n"
        "- `/card poker`：建立撲克牌局\n"
        "- `/card uno`：建立 UNO 牌局\n"
        "- `/card werewolf`：建立狼人殺\n"
        "- `/card tarot`：建立塔羅牌局\n"
        "- `/card story`：抽取故事靈感\n"
        "- `/card oracle`：抽取 Emoji／表符\n"
        "- `/card godfield`：建立神界多人對戰"
    )

    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.message_content = os.getenv("ENABLE_MESSAGE_CONTENT", "0").lower() in {
            "1", "true", "yes", "on",
        }
        super().__init__(command_prefix=commands.when_mentioned, intents=intents)
        self.session_store = SessionStore()
        self._cleaned_guild_ids: set[int] = set()
        self.interaction_server: InteractionServer | None = None

    async def setup_hook(self) -> None:
        existing = self.get_cog("CardsCog")
        if isinstance(existing, CardsCog):
            cog = existing
        else:
            cog = CardsCog(self)
            await self.add_cog(cog)
            restored = cog.restore_sessions()
            if restored:
                print(f"Restored {restored} saved card session(s).")
        await self.ensure_interaction_server()
        # Global registration makes commands available when other people invite the bot.
        await self.tree.sync()

    async def ensure_interaction_server(
        self, *, lookup_public_key: bool = True
    ) -> bool:
        """Start the HTTP wake/interaction server once, even before Gateway login."""

        if self.interaction_server is not None:
            if self.interaction_server.verify_key is None and lookup_public_key:
                public_key = str((await self.application_info()).verify_key)
                self.interaction_server.verify_key = VerifyKey(
                    bytes.fromhex(public_key.strip())
                )
            return True
        http_enabled = os.getenv("ENABLE_HTTP_INTERACTIONS", "1").lower() not in {
            "0", "false", "no", "off",
        }
        if not http_enabled:
            return False
        public_key = os.getenv("DISCORD_PUBLIC_KEY", "").strip()
        if not public_key and lookup_public_key:
            public_key = str((await self.application_info()).verify_key)
        server = InteractionServer(self, public_key)
        host = os.getenv("INTERACTIONS_HOST", "0.0.0.0")
        port = int(os.getenv("PORT", os.getenv("INTERACTIONS_PORT", "8080")))
        await server.start(host, port)
        self.interaction_server = server
        if public_key:
            print(f"HTTP interactions listening on {host}:{port}/interactions")
        else:
            print(
                f"HTTP wake page listening on {host}:{port}; "
                "Gateway 登入後再啟用 /interactions 驗證。"
            )
        return True

    async def on_ready(self) -> None:
        assert self.user is not None
        print(f"Logged in as {self.user} ({self.user.id})")
        # Older versions copied every global command into each guild for immediate
        # updates. Once the global copy propagated, Discord displayed both entries.
        # Remove those stale guild-scoped copies and keep one global command set.
        for guild in self.guilds:
            await self._clear_guild_commands(guild)

    async def on_guild_join(self, guild: discord.Guild) -> None:
        await self._clear_guild_commands(guild)

    async def on_message(self, message: discord.Message) -> None:
        cog = self.get_cog("CardsCog")
        if isinstance(cog, CardsCog) and await cog.proxy_uno_punishment(message):
            return
        if isinstance(cog, CardsCog) and isinstance(message.channel, discord.Thread):
            session = cog.werewolf_sessions.get(message.channel.id)
            if (
                session is not None
                and not message.author.bot
                and session.game.phase not in {WerewolfPhase.LOBBY, WerewolfPhase.GAME_OVER}
                and message.author.id not in session.game.alive_ids
            ):
                try:
                    await message.delete()
                    await message.author.send(
                        "你在這局狼人殺中已死亡，請改到墓園討論串聊天。"
                    )
                except (discord.Forbidden, discord.HTTPException):
                    pass
                return
        # Discord still provides message content for messages that directly mention
        # the bot, so this works without enabling the privileged Message Content Intent.
        if (
            self.user is not None
            and not message.author.bot
            and self.user in message.mentions
        ):
            await message.reply(self.INTRODUCTION, mention_author=False)

        # Preserve discord.py's normal prefix-command handling for future additions.
        await self.process_commands(message)

    async def close(self) -> None:
        if self.interaction_server is not None:
            await self.interaction_server.close()
        await super().close()

    async def _clear_guild_commands(self, guild: discord.abc.Snowflake) -> None:
        if guild.id in self._cleaned_guild_ids:
            return
        guild_object = discord.Object(id=guild.id)
        self.tree.clear_commands(guild=guild_object)
        await self.tree.sync(guild=guild_object)
        self._cleaned_guild_ids.add(guild.id)
        print(f"Removed duplicate guild /card commands from guild {guild.id}")
