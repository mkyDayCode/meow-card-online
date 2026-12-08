"""喵喵牌功能版效果引擎。

规则来源：用户提供的《喵喵牌规则.pdf》。
本模块只负责规则状态与效果，不依赖 FastAPI/WebSocket/UI。

实现约定：
- 数字牌实体数量尚未由规则 PDF 给出；默认使用 card_catalog 的开发占位数量。
- 开局发牌按已确认的原版规则：先手 1 功能牌 + 2 数字牌；后手 1 功能牌 + 3 数字牌。
- 棋盘为 3×3 九宫格：中央是发牌区（不参与计分、不可放牌），周围 8 个位置为有效杯位。
  默认颜色构成为 4 个彩色杯（红/蓝/绿/黄各 1）+ 4 个白色普通杯；
  具体位置原版未确认，因此默认按 seed 随机排列，并允许调用方通过 cup_colors 覆盖。
- 否决喵响应当前实现为单层响应窗口。PDF 未说明否决喵能否再被否决，
  因此暂不开放“反否决链”，避免擅自增加规则。
- 顺手牵喵从打出本张顺手牵喵之前的最近 5 张功能牌中随机抽取，
  避免把当前正在结算的顺手牵喵本身抽回手牌。
- 已确认：每回合开始时补 1 张功能牌，但双方各自的第一个回合不补
  （turn_start_function_grant = 1，turn_start_function_grant_skips_first_turn = True）。
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any, Optional

from app.card_catalog import (
    CardColor,
    CardKind,
    PhysicalCard,
    build_deck,
    GAME_RULES,
)

HAND_LIMIT = int(GAME_RULES["hand_limit"])
CUP_COUNT = int(GAME_RULES["win_condition"]["filled_cups"])
TURN_START_FUNCTION_GRANT = int(GAME_RULES["turn_start_function_grant"])
TURN_START_GRANT_SKIPS_FIRST_TURN = bool(
    GAME_RULES["turn_start_function_grant_skips_first_turn"]
)

# 已确认的棋盘规格：3×3 九宫格，中央为发牌区，其余 8 个位置是有效杯位。
GRID_SIZE = 3
GRID_CENTER_SLOT = GRID_SIZE * GRID_SIZE // 2  # 4
# 杯位在九宫格中的格子序号，按 cups 索引顺序一一对应。
# 原版未给出固定的杯位排列，因此保留为可配置项，仅影响前端摆放。
CUP_GRID_SLOTS: tuple[int, ...] = (0, 1, 2, 3, 5, 6, 7, 8)

# 已确认的杯子构成：红、蓝、绿、黄各 1 个彩色杯 + 4 个白色普通杯。
DEFAULT_CUP_COLORS: tuple[str, ...] = (
    "red", "blue", "green", "yellow", "normal", "normal", "normal", "normal",
)

FUNCTION_CODES = {
    "FUN_SKIP": "跳过喵",
    "FUN_FREEZE": "冰冻喵",
    "FUN_VETO": "否决喵",
    "FUN_WEALTH": "发财喵",
    "FUN_GREED": "贪心喵",
    "FUN_RIVER": "过河拆喵",
    "FUN_STEAL": "顺手牵喵",
    "FUN_COLOR_SHIFT": "变色喵",
    "FUN_BANKRUPT": "破产喵",
    "FUN_SHRINK": "变小喵",
    "FUN_DEMOLISH": "拆迁喵",
    "FUN_EXCITE": "兴奋喵",
}
VALID_GRID_COLORS = {color.value for color in CardColor} | {"normal", "white"}
COLOR_SHIFT_CHOICES = tuple(color.value for color in CardColor) + ("normal",)


class GameRuleError(ValueError):
    """不符合当前游戏状态或规则的操作。"""


@dataclass
class PlayerState:
    player_id: str
    nickname: str
    hand: list[PhysicalCard] = field(default_factory=list)
    # 该玩家已经开始的回合数，用于“各自的第一个回合不补功能牌”的判定。
    turns_started: int = 0
    skip_function_phase_next: bool = False
    skip_number_phase_next: bool = False


@dataclass
class CupState:
    index: int
    color: str = "normal"
    placed_by: Optional[str] = None
    placed_card: Optional[PhysicalCard] = None
    score_override: Optional[int] = None

    @property
    def occupied(self) -> bool:
        return self.placed_card is not None


@dataclass
class PlayedFunction:
    player_id: str
    card: PhysicalCard


@dataclass
class PendingFunctionAction:
    actor_id: str
    target_id: str
    card: PhysicalCard
    params: dict[str, Any] = field(default_factory=dict)


@dataclass
class PendingChoice:
    player_id: str
    choice_type: str
    eligible_card_ids: list[str]
    # private_payload is only returned to the player who must make the choice.
    private_payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class GameState:
    players: dict[str, PlayerState]
    player_order: list[str]
    number_deck: list[PhysicalCard]
    function_deck: list[PhysicalCard]
    cups: list[CupState]
    current_player_id: str
    phase: str = "function"
    number_plays_remaining: int = 1
    skip_number_this_turn: bool = False
    skip_function_this_turn: bool = False
    pending_action: Optional[PendingFunctionAction] = None
    pending_choice: Optional[PendingChoice] = None
    function_history: list[PlayedFunction] = field(default_factory=list)
    discard_pile: list[PhysicalCard] = field(default_factory=list)
    burned_cards: list[PhysicalCard] = field(default_factory=list)
    turn_number: int = 1
    game_over: bool = False
    winner_id: Optional[str] = None
    # 引擎产生的回合流程提示，由房间层取出写入事件日志，避免引擎依赖房间对象。
    turn_notices: list[str] = field(default_factory=list)
    rng: random.Random = field(default_factory=random.Random, repr=False)

    @classmethod
    def new_game(
        cls,
        player_one_id: str,
        player_one_name: str,
        player_two_id: str,
        player_two_name: str,
        *,
        seed: Optional[int] = None,
        cup_colors: Optional[list[str]] = None,
        copies_by_code: Optional[dict[str, int]] = None,
    ) -> "GameState":
        if not player_one_id or not player_two_id or player_one_id == player_two_id:
            raise GameRuleError("需要两名不同的玩家")
        if cup_colors is not None and len(cup_colors) != CUP_COUNT:
            raise GameRuleError(f"棋盘必须提供 {CUP_COUNT} 个格子的颜色")

        cards = build_deck(copies_by_code, shuffle=False)
        number_deck = [card for card in cards if card.kind == CardKind.NUMBER]
        function_deck = [card for card in cards if card.kind == CardKind.FUNCTION]
        rng = random.Random(seed)
        rng.shuffle(number_deck)
        rng.shuffle(function_deck)

        if cup_colors is None:
            # 原版未确认杯位的固定排列：只保证 4 彩色 + 4 白色，位置随机且同 seed 可复现。
            cup_colors = list(DEFAULT_CUP_COLORS)
            rng.shuffle(cup_colors)

        cups = [
            CupState(index=i, color=(cup_colors[i] if cup_colors else "normal"))
            for i in range(CUP_COUNT)
        ]
        for cup in cups:
            if cup.color not in VALID_GRID_COLORS:
                raise GameRuleError(f"未知格子颜色：{cup.color}")

        state = cls(
            players={
                player_one_id: PlayerState(player_one_id, player_one_name),
                player_two_id: PlayerState(player_two_id, player_two_name),
            },
            player_order=[player_one_id, player_two_id],
            number_deck=number_deck,
            function_deck=function_deck,
            cups=cups,
            current_player_id=player_one_id,
            phase="function",
            rng=rng,
        )

        # 开局发牌（已确认）：先手 1 功能 + 2 数字；后手 1 功能 + 3 数字。
        first_spec = GAME_RULES["initial_hand"]["first_player"]
        second_spec = GAME_RULES["initial_hand"]["second_player"]
        state._deal_initial(
            player_one_id,
            number_count=int(first_spec["number_cards"]),
            function_count=int(first_spec["function_cards"]),
        )
        state._deal_initial(
            player_two_id,
            number_count=int(second_spec["number_cards"]),
            function_count=int(second_spec["function_cards"]),
        )

        # 先手首回合固定从功能牌阶段开始：即使只有否决喵，也由玩家主动结束该阶段。
        state._begin_turn(player_one_id, auto_end_function=False)
        return state

    def _opponent_id(self, player_id: str) -> str:
        if player_id not in self.players:
            raise GameRuleError("未知玩家")
        return next(pid for pid in self.player_order if pid != player_id)

    def _deal_initial(self, player_id: str, *, number_count: int, function_count: int) -> None:
        self._deal_initial_from_deck(player_id, self.number_deck, number_count, "数字牌堆")
        self._deal_initial_from_deck(player_id, self.function_deck, function_count, "功能牌堆")

    def _deal_initial_from_deck(
        self,
        player_id: str,
        deck: list[PhysicalCard],
        count: int,
        deck_label: str,
    ) -> None:
        """开局发牌必须足量；牌堆不足时抛出规则错误而不是静默少发。"""
        if len(deck) < count:
            raise GameRuleError(
                f"{deck_label}不足：需要 {count} 张，实际只剩 {len(deck)} 张"
            )
        self._receive_from_deck(player_id, deck, count)

    def _receive_from_deck(
        self,
        player_id: str,
        deck: list[PhysicalCard],
        count: int,
    ) -> dict[str, Any]:
        drawn = deck[:count]
        del deck[:len(drawn)]
        player = self.players[player_id]
        capacity = max(0, HAND_LIMIT - len(player.hand))
        received = drawn[:capacity]
        burned = drawn[capacity:]
        player.hand.extend(received)
        # 规则 PDF：爆牌直接移除，不进入弃牌堆。
        self.burned_cards.extend(burned)
        return {
            "requested": count,
            "drawn": len(drawn),
            "received": len(received),
            "burned": len(burned),
            "received_cards": received,
            "burned_cards": burned,
        }

    def _begin_turn(self, player_id: str, *, auto_end_function: bool = True) -> None:
        self.current_player_id = player_id
        self.number_plays_remaining = 1
        self.pending_action = None
        self.pending_choice = None

        player = self.players[player_id]
        player.turns_started += 1
        # 每回合开始补 1 张功能牌；双方各自的第一个回合不补。
        if TURN_START_FUNCTION_GRANT and not (
            TURN_START_GRANT_SKIPS_FIRST_TURN and player.turns_started == 1
        ):
            self._receive_from_deck(player_id, self.function_deck, TURN_START_FUNCTION_GRANT)

        self.skip_function_this_turn = player.skip_function_phase_next
        self.skip_number_this_turn = player.skip_number_phase_next
        player.skip_function_phase_next = False
        player.skip_number_phase_next = False

        if self.skip_function_this_turn and self.skip_number_this_turn:
            self.turn_notices.append(
                f"轮到 {player.nickname}（第 {self.turn_number} 回合），"
                "但功能牌阶段和数字牌阶段均被跳过"
            )
            self._advance_turn()
            return

        notice = f"轮到 {player.nickname}（第 {self.turn_number} 回合）"
        if self.skip_function_this_turn:
            notice += "，跳过功能牌阶段"
        elif self.skip_number_this_turn:
            notice += "，跳过数字牌阶段"
        self.turn_notices.append(notice)

        if self.skip_function_this_turn:
            self.phase = "number"
        else:
            self.phase = "function"
            if auto_end_function:
                self._maybe_auto_end_function_phase(player_id)

    def _advance_turn(self) -> None:
        if self.game_over:
            return
        next_index = (self.player_order.index(self.current_player_id) + 1) % 2
        next_player = self.player_order[next_index]
        self.turn_number += 1
        self._begin_turn(next_player)

    def _ensure_active(self, player_id: str, *, phase: Optional[str] = None) -> None:
        if self.game_over:
            raise GameRuleError("本局已经结束")
        if player_id not in self.players:
            raise GameRuleError("未知玩家")
        if player_id != self.current_player_id:
            raise GameRuleError("还没有轮到你")
        if phase is not None and self.phase != phase:
            raise GameRuleError(f"当前不是{phase}阶段")
        if self.pending_action is not None:
            raise GameRuleError("请先完成功能牌响应")
        if self.pending_choice is not None:
            raise GameRuleError("请先完成当前卡牌的选择")

    def _remove_from_hand(self, player_id: str, instance_id: str) -> PhysicalCard:
        hand = self.players[player_id].hand
        for index, card in enumerate(hand):
            if card.instance_id == instance_id:
                return hand.pop(index)
        raise GameRuleError("手牌中不存在这张牌")

    def _find_hand_card(self, player_id: str, instance_id: str) -> PhysicalCard:
        for card in self.players[player_id].hand:
            if card.instance_id == instance_id:
                return card
        raise GameRuleError("手牌中不存在这张牌")

    def _add_to_hand(self, player_id: str, card: PhysicalCard) -> bool:
        """添加一张牌；返回是否进入手牌，超上限则爆牌。"""
        player = self.players[player_id]
        if len(player.hand) >= HAND_LIMIT:
            self.burned_cards.append(card)
            return False
        player.hand.append(card)
        return True

    def _record_function(self, player_id: str, card: PhysicalCard) -> None:
        self.function_history.append(PlayedFunction(player_id, card))
        self.function_history = self.function_history[-5:]

    def _require_cup_index(self, value: Any, message: str) -> int:
        """只接受 8 个有效杯位的索引；中央发牌区不在 cups 中。"""
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value < CUP_COUNT:
            raise GameRuleError(message)
        return value

    def _validate_function_params(
        self,
        player_id: str,
        effect_key: str,
        params: dict[str, Any],
    ) -> None:
        opponent_id = self._opponent_id(player_id)
        if effect_key == "change_grid_to_another_color_or_normal":
            self._require_cup_index(
                params.get("cup_index"), "变色喵需要选择 1～8 号杯位"
            )
            if "new_color" in params:
                raise GameRuleError("变色喵的颜色由系统随机选择，不能指定")
        elif effect_key in {
            "reduce_opponent_placed_cat_to_one_point",
            "discard_card_from_any_occupied_cup",
        }:
            index = self._require_cup_index(
                params.get("cup_index"), "需要选择 1～8 号杯位"
            )
            cup = self.cups[index]
            if not cup.occupied:
                raise GameRuleError("必须选择一个已经放置喵的格子")
            if effect_key == "reduce_opponent_placed_cat_to_one_point" and cup.placed_by != opponent_id:
                raise GameRuleError("变小喵必须选择对方已经放置的喵")

    def _has_playable_function_card(self, player_id: str) -> bool:
        """检查玩家是否还有可主动打出的功能牌（否决喵只用于响应）。"""
        opponent_id = self._opponent_id(player_id)
        for card in self.players[player_id].hand:
            effect = card.effect_key
            if card.kind != CardKind.FUNCTION or effect == "cancel_opponent_function":
                continue
            if effect == "inspect_random_three_opponent_cards_discard_one" and not self.players[opponent_id].hand:
                continue
            if effect == "steal_random_from_recent_five_functions" and not self.function_history:
                continue
            if effect == "reduce_opponent_placed_cat_to_one_point" and not any(
                cup.occupied and cup.placed_by == opponent_id for cup in self.cups
            ):
                continue
            if effect == "discard_card_from_any_occupied_cup" and not any(
                cup.occupied for cup in self.cups
            ):
                continue
            if effect == "change_grid_to_another_color_or_normal" and not any(
                len(VALID_GRID_COLORS - {cup.color}) > 0 for cup in self.cups
            ):
                continue
            return True
        return False

    def _maybe_auto_end_function_phase(self, player_id: str) -> bool:
        """功能牌用完或已无可主动打出的功能牌时，自动进入数字牌阶段。"""
        if (
            self.game_over
            or self.phase != "function"
            or self.current_player_id != player_id
            or self.pending_action is not None
            or self.pending_choice is not None
        ):
            return False
        if self._has_playable_function_card(player_id):
            return False
        nickname = self.players[player_id].nickname
        if self.skip_number_this_turn:
            self.turn_notices.append(
                f"{nickname} 没有可主动打出的功能牌，且数字牌阶段被跳过，回合结束"
            )
            self._advance_turn()
        else:
            self.turn_notices.append(
                f"{nickname} 没有可主动打出的功能牌，自动进入数字牌阶段"
            )
            self.phase = "number"
        return True

    def play_function(
        self,
        player_id: str,
        instance_id: str,
        *,
        params: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """打出普通功能牌；若对方持有否决喵，则打开响应窗口。"""
        params = dict(params or {})
        self._ensure_active(player_id, phase="function")
        card = self._find_hand_card(player_id, instance_id)
        if card.kind != CardKind.FUNCTION:
            raise GameRuleError("功能牌阶段只能打出功能牌")
        if card.effect_key == "cancel_opponent_function":
            raise GameRuleError("否决喵必须在对方功能牌响应窗口中使用")

        effect_key = card.effect_key or ""
        opponent_id = self._opponent_id(player_id)
        if effect_key == "inspect_random_three_opponent_cards_discard_one" and not self.players[opponent_id].hand:
            raise GameRuleError("对方没有手牌，暂时无法使用过河拆喵")
        if effect_key == "steal_random_from_recent_five_functions" and not self.function_history:
            raise GameRuleError("最近没有已打出的功能牌，暂时无法使用顺手牵喵")
        self._validate_function_params(player_id, effect_key, params)
        card = self._remove_from_hand(player_id, instance_id)
        opponent_id = self._opponent_id(player_id)
        self.pending_action = PendingFunctionAction(
            actor_id=player_id,
            target_id=opponent_id,
            card=card,
            params=params,
        )

        can_veto = any(c.effect_key == "cancel_opponent_function" for c in self.players[opponent_id].hand)
        if can_veto:
            return {
                "status": "awaiting_veto",
                "actor_id": player_id,
                "target_id": opponent_id,
                "card": card.to_dict(),
                "can_veto": True,
                "message": f"{self.players[opponent_id].nickname} 可以使用否决喵",
            }

        return self.pass_reaction(opponent_id)

    def pass_reaction(self, player_id: str) -> dict[str, Any]:
        """响应方放弃使用否决喵，结算待处理功能牌。"""
        pending = self.pending_action
        if pending is None:
            raise GameRuleError("当前没有待响应的功能牌")
        if player_id != pending.target_id:
            raise GameRuleError("只有被功能牌指定的对手可以响应")
        self.pending_action = None
        result = self._apply_effect(pending.actor_id, pending.card, pending.params)
        self.discard_pile.append(pending.card)
        self._record_function(pending.actor_id, pending.card)
        result.update({
            "status": "resolved",
            "card": pending.card.to_dict(),
            "actor_id": pending.actor_id,
        })
        if self.pending_choice is None:
            result["phase_auto_ended"] = self._maybe_auto_end_function_phase(pending.actor_id)
        return result

    def respond_veto(self, player_id: str, veto_instance_id: str) -> dict[str, Any]:
        """响应方使用否决喵；否决目标功能牌失效。"""
        pending = self.pending_action
        if pending is None:
            raise GameRuleError("当前没有可以否决的功能牌")
        if player_id != pending.target_id:
            raise GameRuleError("只有对方可以使用否决喵")
        veto = self._find_hand_card(player_id, veto_instance_id)
        if veto.effect_key != "cancel_opponent_function":
            raise GameRuleError("这不是否决喵")

        veto = self._remove_from_hand(player_id, veto_instance_id)
        self.discard_pile.extend([pending.card, veto])
        self._record_function(pending.actor_id, pending.card)
        self._record_function(player_id, veto)
        self.pending_action = None
        phase_auto_ended = self._maybe_auto_end_function_phase(pending.actor_id)
        return {
            "status": "cancelled",
            "phase_auto_ended": phase_auto_ended,
            "cancelled_card": pending.card.to_dict(),
            "veto_card": veto.to_dict(),
            "actor_id": pending.actor_id,
            "veto_player_id": player_id,
            "message": "否决喵生效，原功能牌失效",
        }

    def _apply_effect(
        self,
        actor_id: str,
        card: PhysicalCard,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        effect = card.effect_key
        opponent_id = self._opponent_id(actor_id)
        actor = self.players[actor_id]
        opponent = self.players[opponent_id]

        if effect == "skip_opponent_number_phase":
            opponent.skip_number_phase_next = True
            return {"effect": effect, "target_id": opponent_id, "message": "对方下回合跳过数字牌阶段"}

        if effect == "skip_opponent_function_phase":
            opponent.skip_function_phase_next = True
            return {"effect": effect, "target_id": opponent_id, "message": "对方下回合跳过功能牌阶段"}

        if effect == "gain_two_number_cards":
            draw = self._receive_from_deck(actor_id, self.number_deck, 2)
            return {
                "effect": effect,
                "received": draw["received"],
                "burned": draw["burned"],
                "cards": [c.to_dict() for c in draw["received_cards"]],
            }

        if effect == "gain_two_function_cards_then_discard_one":
            draw = self._receive_from_deck(actor_id, self.function_deck, 2)
            if actor.hand:
                self.pending_choice = PendingChoice(
                    player_id=actor_id,
                    choice_type="discard_own_one",
                    eligible_card_ids=[c.instance_id for c in actor.hand],
                )
                return {
                    "effect": effect,
                    "received": draw["received"],
                    "burned": draw["burned"],
                    "pending_choice": "discard_own_one",
                    "eligible_cards": [c.to_dict() for c in actor.hand],
                }
            return {"effect": effect, "received": draw["received"], "burned": draw["burned"], "message": "没有可供弃置的手牌"}

        if effect == "inspect_random_three_opponent_cards_discard_one":
            count = min(3, len(opponent.hand))
            revealed = self.rng.sample(opponent.hand, count)
            if not revealed:
                return {"effect": effect, "message": "对方没有手牌可供选择"}
            self.pending_choice = PendingChoice(
                player_id=actor_id,
                choice_type="discard_opponent_one",
                eligible_card_ids=[c.instance_id for c in revealed],
                private_payload={
                    "opponent_id": opponent_id,
                    "revealed_cards": [c.to_dict() for c in revealed],
                },
            )
            return {
                "effect": effect,
                "pending_choice": "discard_opponent_one",
                "revealed_cards": [c.to_dict() for c in revealed],
                "message": "选择对方随机展示的三张手牌中的一张丢弃",
            }

        if effect == "steal_random_from_recent_five_functions":
            if not self.function_history:
                return {"effect": effect, "message": "最近没有可抽取的功能牌"}
            chosen_index = self.rng.randrange(len(self.function_history))
            entry = self.function_history.pop(chosen_index)
            self.discard_pile = [
                discarded for discarded in self.discard_pile
                if discarded.instance_id != entry.card.instance_id
            ]
            received = self._add_to_hand(actor_id, entry.card)
            return {
                "effect": effect,
                "received": received,
                "stolen_card": entry.card.to_dict() if received else None,
                "burned": not received,
            }

        if effect == "change_grid_to_another_color_or_normal":
            cup = self.cups[params["cup_index"]]
            old_color = cup.color
            current_color = "normal" if old_color == "white" else old_color
            candidates = [color for color in COLOR_SHIFT_CHOICES if color != current_color]
            cup.color = self.rng.choice(candidates)
            return {
                "effect": effect,
                "cup_index": cup.index,
                "old_color": old_color,
                "new_color": cup.color,
            }

        if effect == "discard_all_number_cards_both_players":
            discarded_by_player: dict[str, list[PhysicalCard]] = {}
            for pid, player in self.players.items():
                kept = []
                removed = []
                for hand_card in player.hand:
                    if hand_card.kind == CardKind.NUMBER:
                        removed.append(hand_card)
                    else:
                        kept.append(hand_card)
                player.hand = kept
                discarded_by_player[pid] = removed
            discarded = [card for group in discarded_by_player.values() for card in group]
            self.discard_pile.extend(discarded)
            return {
                "effect": effect,
                "discarded_total": len(discarded),
                "discarded_by_player": {
                    pid: len(cards) for pid, cards in discarded_by_player.items()
                },
            }

        if effect == "reduce_opponent_placed_cat_to_one_point":
            cup = self.cups[params["cup_index"]]
            cup.score_override = 1
            return {
                "effect": effect,
                "cup_index": cup.index,
                "score": 1,
                "cup_color_unchanged": cup.color,
            }

        if effect == "discard_card_from_any_occupied_cup":
            cup = self.cups[params["cup_index"]]
            removed = cup.placed_card
            assert removed is not None
            self.discard_pile.append(removed)
            cup.placed_card = None
            cup.placed_by = None
            cup.score_override = None
            return {
                "effect": effect,
                "cup_index": cup.index,
                "discarded_card": removed.to_dict(),
            }

        if effect == "play_two_number_cards_this_turn":
            self.number_plays_remaining = max(self.number_plays_remaining, 2)
            return {
                "effect": effect,
                "number_plays_remaining": self.number_plays_remaining,
                "message": "本回合可以打出两张数字牌",
            }

        raise GameRuleError(f"尚未实现的功能牌效果：{effect}")

    def choose_discard(self, player_id: str, instance_id: str) -> dict[str, Any]:
        pending = self.pending_choice
        if pending is None:
            raise GameRuleError("当前没有待完成的选择")
        if pending.player_id != player_id:
            raise GameRuleError("这不是你的选择")
        if instance_id not in pending.eligible_card_ids:
            raise GameRuleError("不能选择这张牌")

        if pending.choice_type == "discard_own_one":
            discarded = self._remove_from_hand(player_id, instance_id)
        elif pending.choice_type == "discard_opponent_one":
            opponent_id = pending.private_payload["opponent_id"]
            discarded = self._remove_from_hand(opponent_id, instance_id)
        else:
            raise GameRuleError("未知的选择类型")

        self.discard_pile.append(discarded)
        self.pending_choice = None
        phase_auto_ended = self._maybe_auto_end_function_phase(player_id)
        return {
            "status": "choice_completed",
            "phase_auto_ended": phase_auto_ended,
            "choice_type": pending.choice_type,
            "discarded_card": discarded.to_dict(),
        }

    def end_function_phase(self, player_id: str) -> dict[str, Any]:
        self._ensure_active(player_id, phase="function")
        if self.skip_number_this_turn:
            self._advance_turn()
            return {"status": "turn_ended", "reason": "number_phase_skipped"}
        self.phase = "number"
        self.number_plays_remaining = max(1, self.number_plays_remaining)
        return {"status": "phase_changed", "phase": "number"}

    def play_number_card(self, player_id: str, instance_id: str, cup_index: int) -> dict[str, Any]:
        self._ensure_active(player_id, phase="number")
        cup_index = self._require_cup_index(cup_index, "请选择 1～8 号杯位")
        cup = self.cups[cup_index]
        if cup.occupied:
            raise GameRuleError("这个格子已经放置了喵")
        card = self._find_hand_card(player_id, instance_id)
        if card.kind != CardKind.NUMBER:
            raise GameRuleError("数字牌阶段只能打出数字牌")

        card = self._remove_from_hand(player_id, instance_id)
        cup.placed_by = player_id
        cup.placed_card = card
        cup.score_override = None
        self.number_plays_remaining -= 1

        if all(item.occupied for item in self.cups):
            self._finish_game()
            return {
                "status": "game_over",
                "cup_index": cup_index,
                "score": self.calculate_scores(),
                "winner_id": self.winner_id,
            }

        if self.number_plays_remaining <= 0:
            self._advance_turn()
            return {
                "status": "turn_ended",
                "cup_index": cup_index,
                "next_player_id": self.current_player_id,
            }
        return {
            "status": "number_played",
            "cup_index": cup_index,
            "number_plays_remaining": self.number_plays_remaining,
        }

    def draw_number_card(self, player_id: str) -> dict[str, Any]:
        self._ensure_active(player_id, phase="number")
        result = self._receive_from_deck(player_id, self.number_deck, 1)
        self._advance_turn()
        return {
            "status": "turn_ended",
            "received": result["received"],
            "burned": result["burned"],
            "cards": [c.to_dict() for c in result["received_cards"]],
            "next_player_id": self.current_player_id,
        }

    def end_game_by_forfeit(self, loser_id: str) -> dict[str, Any]:
        """发起结束游戏的一方立刻判负，对手获胜。"""
        if self.game_over:
            raise GameRuleError("对局已经结束")
        if loser_id not in self.player_order:
            raise GameRuleError("玩家不在此对局中")
        self.game_over = True
        self.phase = "finished"
        self.winner_id = next(
            player_id for player_id in self.player_order if player_id != loser_id
        )
        return {
            "status": "game_over",
            "score": self.calculate_scores(),
            "winner_id": self.winner_id,
        }

    def _finish_game(self) -> None:
        scores = self.calculate_scores()
        self.game_over = True
        if scores[self.player_order[0]] > scores[self.player_order[1]]:
            self.winner_id = self.player_order[0]
        elif scores[self.player_order[1]] > scores[self.player_order[0]]:
            self.winner_id = self.player_order[1]
        else:
            self.winner_id = None
        self.phase = "finished"

    def calculate_scores(self) -> dict[str, int]:
        scores = {player_id: 0 for player_id in self.player_order}
        for cup in self.cups:
            if cup.placed_card is None or cup.placed_by is None:
                continue
            if cup.score_override is not None:
                points = cup.score_override
            else:
                value = cup.placed_card.value or 0
                card_color = cup.placed_card.color.value if cup.placed_card.color else None
                grid_color = "normal" if cup.color == "white" else cup.color
                if grid_color == "normal":
                    points = value
                elif grid_color == card_color:
                    points = value * 2
                else:
                    points = 0
            scores[cup.placed_by] += points
        return scores

    def _finish_or_skip_turn(self) -> None:
        self._advance_turn()

    def public_state(self) -> dict[str, Any]:
        """适合广播给双方的公共状态，不包含任何人的手牌明细。"""
        return {
            "current_player_id": self.current_player_id,
            "phase": self.phase,
            "turn_number": self.turn_number,
            "number_plays_remaining": self.number_plays_remaining,
            "game_over": self.game_over,
            "winner_id": self.winner_id,
            "scores": self.calculate_scores(),
            "players": [
                {
                    "player_id": p.player_id,
                    "nickname": p.nickname,
                    "hand_count": len(p.hand),
                    "skip_function_phase_next": p.skip_function_phase_next,
                    "skip_number_phase_next": p.skip_number_phase_next,
                }
                for p in (self.players[pid] for pid in self.player_order)
            ],
            "board": {
                "grid_size": GRID_SIZE,
                "center_slot": GRID_CENTER_SLOT,
                "center_role": "deal_area",
                "cup_slots": list(CUP_GRID_SLOTS),
            },
            "cups": [
                {
                    "index": cup.index,
                    "slot": CUP_GRID_SLOTS[cup.index],
                    "color": cup.color,
                    "occupied": cup.occupied,
                    "placed_by": cup.placed_by,
                    "placed_card": cup.placed_card.to_dict() if cup.placed_card else None,
                    "score_override": cup.score_override,
                }
                for cup in self.cups
            ],
            "number_deck_count": len(self.number_deck),
            "function_deck_count": len(self.function_deck),
            "discard_count": len(self.discard_pile),
            "burned_count": len(self.burned_cards),
            "recent_function_history": [
                {"player_id": entry.player_id, "card": entry.card.to_dict()}
                for entry in self.function_history
            ],
            "pending_action": (
                {
                    "actor_id": self.pending_action.actor_id,
                    "target_id": self.pending_action.target_id,
                    "card": self.pending_action.card.to_dict(),
                } if self.pending_action else None
            ),
            "pending_choice": (
                {
                    "player_id": self.pending_choice.player_id,
                    "choice_type": self.pending_choice.choice_type,
                } if self.pending_choice else None
            ),
        }

    def private_state(self, player_id: str) -> dict[str, Any]:
        if player_id not in self.players:
            raise GameRuleError("未知玩家")
        state = self.public_state()
        state["your_player_id"] = player_id
        state["your_hand"] = [card.to_dict() for card in self.players[player_id].hand]
        state["opponent_hand_count"] = len(self.players[self._opponent_id(player_id)].hand)
        if self.pending_choice and self.pending_choice.player_id == player_id:
            state["your_pending_choice"] = {
                "choice_type": self.pending_choice.choice_type,
                "eligible_card_ids": list(self.pending_choice.eligible_card_ids),
                **self.pending_choice.private_payload,
            }
        else:
            state["your_pending_choice"] = None
        return state
