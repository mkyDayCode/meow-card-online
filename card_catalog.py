"""喵喵牌（功能版）卡牌目录与牌库构建。

功能牌数量和效果依据用户提供的《喵喵牌规则.pdf》整理。
数字牌牌面按 4 色 × 1～6 定义；PDF 未提供数字牌实体张数，
因此数字牌默认仍使用每种牌面 1 张的开发配比，不代表官方数量。
"""
from __future__ import annotations

import random
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Iterable, Optional


class CardKind(str, Enum):
    NUMBER = "number"
    FUNCTION = "function"


class CardColor(str, Enum):
    RED = "red"
    BLUE = "blue"
    GREEN = "green"
    YELLOW = "yellow"


COLOR_LABELS = {
    CardColor.RED: "红色",
    CardColor.BLUE: "蓝色",
    CardColor.GREEN: "绿色",
    CardColor.YELLOW: "黄色",
}


@dataclass(frozen=True)
class CardDefinition:
    code: str
    name: str
    kind: CardKind
    description: str
    value: Optional[int] = None
    color: Optional[CardColor] = None
    effect_key: Optional[str] = None
    target: str = "none"
    timing: str = "main_action"
    counterable: Optional[bool] = None
    official_copies: Optional[int] = None
    rules_status: str = "verified_from_user_manual"
    aliases: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        data = asdict(self)
        data["kind"] = self.kind.value
        data["color"] = self.color.value if self.color else None
        data["color_label"] = COLOR_LABELS.get(self.color) if self.color else None
        data["aliases"] = list(self.aliases)
        return data


@dataclass(frozen=True)
class PhysicalCard:
    instance_id: str
    definition_code: str
    name: str
    kind: CardKind
    value: Optional[int] = None
    color: Optional[CardColor] = None
    effect_key: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "instance_id": self.instance_id,
            "definition_code": self.definition_code,
            "name": self.name,
            "kind": self.kind.value,
            "value": self.value,
            "color": self.color.value if self.color else None,
            "effect_key": self.effect_key,
        }


# 24 种数字牌面：红、蓝、绿、黄 × 数字 1～6。
NUMBER_CARDS: tuple[CardDefinition, ...] = tuple(
    CardDefinition(
        code=f"NUM_{color.value.upper()}_{value}",
        name=f"{COLOR_LABELS[color]}{value}",
        kind=CardKind.NUMBER,
        description=f"数字牌，牌面数值 {value}。",
        value=value,
        color=color,
        effect_key="place_number_card",
        target="cup",
        timing="number_phase",
        counterable=False,
        official_copies=None,
        rules_status="face_confirmed_copy_count_unknown",
    )
    for color in CardColor
    for value in range(1, 7)
)


# 功能牌官方数量与说明：逐项依据用户提供的规则 PDF 第 3～4 页录入。
FUNCTION_CARDS: tuple[CardDefinition, ...] = (
    CardDefinition(
        code="FUN_SKIP", name="跳过喵", kind=CardKind.FUNCTION,
        description="使对方下回合跳过数字牌阶段。",
        effect_key="skip_opponent_number_phase", target="opponent",
        timing="functional_phase", counterable=True, official_copies=2,
    ),
    CardDefinition(
        code="FUN_FREEZE", name="冰冻喵", kind=CardKind.FUNCTION,
        description="使对方下回合跳过功能牌阶段。",
        effect_key="skip_opponent_function_phase", target="opponent",
        timing="functional_phase", counterable=True, official_copies=2,
    ),
    CardDefinition(
        code="FUN_VETO", name="否决喵", kind=CardKind.FUNCTION,
        description="对方打出功能牌时，可使用否决喵使该功能牌失效。否决喵不受回合限制，可在任意时刻用于否决对手的功能牌；基础数字牌和摸牌行为不能被否决。",
        effect_key="cancel_opponent_function", target="opponent_function",
        timing="reaction_anytime", counterable=None, official_copies=5,
        rules_status="verified_from_user_manual_special_timing",
    ),
    CardDefinition(
        code="FUN_WEALTH", name="发财喵", kind=CardKind.FUNCTION,
        description="获得两张数字牌。",
        effect_key="gain_two_number_cards", target="self",
        timing="functional_phase", counterable=True, official_copies=2,
    ),
    CardDefinition(
        code="FUN_GREED", name="贪心喵", kind=CardKind.FUNCTION,
        description="获得两张功能牌，之后从自己手牌（数字牌或功能牌）中选择一张丢弃。",
        effect_key="gain_two_function_cards_then_discard_one", target="self_hand",
        timing="functional_phase", counterable=True, official_copies=2,
    ),
    CardDefinition(
        code="FUN_RIVER", name="过河拆喵", kind=CardKind.FUNCTION,
        description="查看对方随机三张手牌（功能牌与数字牌），并选择其中一张丢弃。",
        effect_key="inspect_random_three_opponent_cards_discard_one", target="opponent_hand",
        timing="functional_phase", counterable=True, official_copies=2,
    ),
    CardDefinition(
        code="FUN_STEAL", name="顺手牵喵", kind=CardKind.FUNCTION,
        description="从双方打出的最近五张功能牌中随机抽走一张，加入己方手牌。",
        effect_key="steal_random_from_recent_five_functions", target="recent_function_history",
        timing="functional_phase", counterable=True, official_copies=2,
    ),
    CardDefinition(
        code="FUN_COLOR_SHIFT", name="变色喵", kind=CardKind.FUNCTION,
        description="指定一个格子，由系统随机改为其他颜色，也可能改为普通格（白色/无颜色格）。",
        effect_key="change_grid_to_another_color_or_normal", target="grid",
        timing="functional_phase", counterable=True, official_copies=2,
    ),
    CardDefinition(
        code="FUN_BANKRUPT", name="破产喵", kind=CardKind.FUNCTION,
        description="双方丢弃所有数字牌。",
        effect_key="discard_all_number_cards_both_players", target="both_players",
        timing="functional_phase", counterable=True, official_copies=2,
    ),
    CardDefinition(
        code="FUN_SHRINK", name="变小喵", kind=CardKind.FUNCTION,
        description="使对方一个已放置的喵变为 1 分（当前杯子效果维持不变）。",
        effect_key="reduce_opponent_placed_cat_to_one_point", target="opponent_placed_cat",
        timing="functional_phase", counterable=True, official_copies=2,
    ),
    CardDefinition(
        code="FUN_DEMOLISH", name="拆迁喵", kind=CardKind.FUNCTION,
        description="对任何一个已经放了牌的杯子使用，将原牌废弃。",
        effect_key="discard_card_from_any_occupied_cup", target="any_occupied_cup",
        timing="functional_phase", counterable=True, official_copies=2,
    ),
    CardDefinition(
        code="FUN_EXCITE", name="兴奋喵", kind=CardKind.FUNCTION,
        description="本回合可以打出两张数字牌。",
        effect_key="play_two_number_cards_this_turn", target="self",
        timing="functional_phase", counterable=True, official_copies=2,
    ),
)

ALL_CARD_DEFINITIONS: tuple[CardDefinition, ...] = NUMBER_CARDS + FUNCTION_CARDS
CARD_BY_CODE = {card.code: card for card in ALL_CARD_DEFINITIONS}

# 数字牌张数在用户提供的 PDF 中没有说明，暂按每种牌面 1 张用于开发联调。
DEV_NUMBER_COPIES: dict[str, int] = {card.code: 1 for card in NUMBER_CARDS}
OFFICIAL_FUNCTION_COPIES: dict[str, int] = {
    card.code: int(card.official_copies or 0) for card in FUNCTION_CARDS
}
# 默认牌库：功能牌使用规则 PDF 中明确给出的官方数量；
# 数字牌使用开发占位数量，不能将总张数视为官方完整牌库张数。
DEFAULT_DECK_COPIES: dict[str, int] = {
    **DEV_NUMBER_COPIES,
    **OFFICIAL_FUNCTION_COPIES,
}

GAME_RULES = {
    "mode": "functional",
    "initial_hand": {
        "first_player": {"number_cards": 2, "function_cards": 1},
        "second_player": {"number_cards": 3, "function_cards": 1},
    },
    # 已确认：每回合开始补 1 张功能牌；双方各自的第一个回合不补。
    "turn_start_function_grant": 1,
    "turn_start_function_grant_skips_first_turn": True,
    "board": {
        "grid_size": 3,
        "center_slot": 4,
        "center_role": "deal_area",
        "cup_slots": [0, 1, 2, 3, 5, 6, 7, 8],
        "cup_slots_configurable": True,
        "colored_cups": {"red": 1, "blue": 1, "green": 1, "yellow": 1},
        "normal_cups": 4,
    },
    "hand_limit": 10,
    "round_flow": ["functional_card_phase", "number_card_phase"],
    "functional_phase": {
        "plays_per_turn": "unlimited",
        "can_end_early": True,
        "auto_end_when_no_function_card_or_no_playable_function": True,
    },
    "number_phase": {
        "action_choices": ["play_number_card", "draw_number_card"],
        "actions_per_phase": 1,
        "auto_end_after_action": True,
    },
    "win_condition": {
        "filled_cups": 8,
        "winner": "the_player_with_more_points",
    },
    "deck_burn": {
        "when_hand_is_full_on_draw": True,
        "when_turn_start_function_grant_arrives_at_hand_limit": True,
        "burned_cards_enter_discard_pile": False,
    },
}


def validate_catalog() -> None:
    codes = [card.code for card in ALL_CARD_DEFINITIONS]
    if len(codes) != len(set(codes)):
        raise ValueError("卡牌 definition code 重复")
    if len(NUMBER_CARDS) != 24:
        raise ValueError("数字牌目录应包含 4 色 × 6 个数值 = 24 种牌面")
    if len(FUNCTION_CARDS) != 12:
        raise ValueError("功能牌目录应包含规则 PDF 中的 12 种功能牌")
    for card in ALL_CARD_DEFINITIONS:
        if card.kind == CardKind.NUMBER:
            if card.value not in range(1, 7) or card.color is None:
                raise ValueError(f"数字牌定义不完整：{card.code}")
        elif not card.effect_key or card.official_copies is None:
            raise ValueError(f"功能牌定义不完整：{card.code}")
    if sum(OFFICIAL_FUNCTION_COPIES.values()) != 27:
        raise ValueError("功能牌官方数量合计应为 27 张")


def get_catalog() -> dict:
    validate_catalog()
    return {
        "catalog_version": "0.3.0",
        "game_mode": "functional",
        "official_function_card_counts_verified": True,
        "official_function_card_total": sum(OFFICIAL_FUNCTION_COPIES.values()),
        "official_number_card_counts_verified": False,
        "number_card_face_count": len(NUMBER_CARDS),
        "function_card_type_count": len(FUNCTION_CARDS),
        "game_rules": GAME_RULES,
        "cards": [card.to_dict() for card in ALL_CARD_DEFINITIONS],
        "function_card_counts": {
            card.code: {
                "name": card.name,
                "official_copies": card.official_copies,
            }
            for card in FUNCTION_CARDS
        },
        "notes": [
            "12 种功能牌的名称、效果和张数依据用户提供的《喵喵牌规则.pdf》录入。",
            "功能牌合计 27 张。",
            "数字牌的颜色和数值牌面已定义为 4 色 × 1～6；PDF 未说明数字牌实体张数。",
            "默认牌库中的数字牌每种牌面暂放 1 张，仅作开发占位；因此默认牌库总张数不是官方总张数。",
            "已确认棋盘为 3×3：中央为发牌区，周围 8 个有效杯位（4 彩色 + 4 白色）。",
            "杯位在九宫格中的具体位置原版未确认，按可配置项处理，不作为固定规则。",
            "已确认：每回合开始补 1 张功能牌，但双方各自的第一个回合不补；手牌已满时该牌直接爆牌。",
        ],
    }


def build_deck(
    copies_by_code: Optional[dict[str, int]] = None,
    *,
    shuffle: bool = True,
    seed: Optional[int] = None,
) -> list[PhysicalCard]:
    """按数量配置生成实体牌；默认功能牌采用 PDF 数量，数字牌采用开发占位数量。"""
    copies = dict(DEFAULT_DECK_COPIES if copies_by_code is None else copies_by_code)
    unknown = set(copies) - set(CARD_BY_CODE)
    if unknown:
        raise ValueError(f"牌库配置包含未知卡牌：{', '.join(sorted(unknown))}")

    deck: list[PhysicalCard] = []
    for definition in ALL_CARD_DEFINITIONS:
        count = copies.get(definition.code, 0)
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise ValueError(f"卡牌数量必须是非负整数：{definition.code}")
        for index in range(1, count + 1):
            deck.append(PhysicalCard(
                instance_id=f"{definition.code}-{index:03d}",
                definition_code=definition.code,
                name=definition.name,
                kind=definition.kind,
                value=definition.value,
                color=definition.color,
                effect_key=definition.effect_key,
            ))

    if shuffle:
        random.Random(seed).shuffle(deck)
    return deck


class CardDeck:
    """运行时牌堆；提供洗牌、抽牌和剩余张数。"""
    def __init__(self, cards: Optional[Iterable[PhysicalCard]] = None, *, seed: Optional[int] = None):
        self._cards = list(cards if cards is not None else build_deck(shuffle=False))
        random.Random(seed).shuffle(self._cards)

    def draw(self, count: int = 1) -> list[PhysicalCard]:
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise ValueError("抽牌数量必须是非负整数")
        actual = min(count, len(self._cards))
        drawn = self._cards[:actual]
        del self._cards[:actual]
        return drawn

    def draw_to_hand(self, current_hand_count: int, count: int = 1, hand_limit: int = 10) -> dict:
        """按手牌上限发牌；超出上限的牌直接爆牌，不进入弃牌堆。"""
        if current_hand_count < 0 or count < 0 or hand_limit < 0:
            raise ValueError("手牌数量、抽牌数量和上限不能为负数")
        cards = self.draw(count)
        capacity = max(0, hand_limit - current_hand_count)
        return {
            "received": cards[:capacity],
            "burned": cards[capacity:],
            "hand_count_after": current_hand_count + min(len(cards), capacity),
        }

    @property
    def remaining(self) -> int:
        return len(self._cards)

    def to_public_summary(self) -> dict:
        return {"remaining": self.remaining}


validate_catalog()
