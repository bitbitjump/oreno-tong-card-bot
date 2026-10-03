from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class GameModule:
    key: str
    name: str
    description: str
    default_enabled: bool = True
    available: bool = True


GAME_MODULES: tuple[GameModule, ...] = (
    GameModule("big_two", "大老二", "大老二牌桌與鬼牌選項"),
    GameModule("old_maid", "抽鬼牌", "抽牌、配對與自動棄牌"),
    GameModule("ninety_nine", "99", "一般與 Party 模式共用此開關"),
    GameModule("cheat", "吹牛", "自由宣告與指定點數兩種模式共用此開關"),
    GameModule("uno", "UNO", "一般、Jump-In、連出與 Party 模式共用此開關"),
    GameModule("tarot", "塔羅", "RWS 牌義與各種牌陣"),
    GameModule("story", "故事靈感卡", "內建與伺服器自訂故事牌庫"),
    GameModule("oracle", "Emoji 神諭卡", "內建與伺服器自訂神諭牌庫"),
    GameModule(
        "godfield",
        "神界",
        "依 God Field 官方規則重現的完整多人對戰",
    ),
    GameModule(
        "werewolf",
        "狼人殺",
        "公開主討論串、玩家私人討論串與夜間角色行動",
        default_enabled=True,
        available=True,
    ),
)

MODULE_BY_KEY = {module.key: module for module in GAME_MODULES}


def default_module_settings() -> dict[str, bool]:
    return {module.key: module.default_enabled for module in GAME_MODULES}
