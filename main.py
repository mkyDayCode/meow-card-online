from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import string
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, Optional, Any

import httpx
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from card_catalog import build_deck, get_catalog, CardKind, OFFICIAL_FUNCTION_COPIES
from effect_engine import GameState, GameRuleError

app = FastAPI(title="喵喵牌 · 双人联机", version="0.6.0")
app.mount("/static", StaticFiles(directory="static"), name="static")

CHAT_MAX_LENGTH = 200
CHAT_HISTORY_LIMIT = 100

# SuperMew RAG 服务地址：默认 8001，避免与本游戏的 8000 端口冲突。
RAG_BASE_URL = os.environ.get("RAG_BASE_URL", "http://127.0.0.1:8001").rstrip("/")
RAG_CONNECT_TIMEOUT = 5.0
RAG_READ_TIMEOUT = float(os.environ.get("RAG_TIMEOUT_SECONDS", "120"))
AI_QUESTION_MAX_LENGTH = 300
AI_ID_SANITIZER = re.compile(r"[^0-9A-Za-z_-]")

RPS_CHOICES = ("rock", "paper", "scissors")
RPS_BEATS = {"rock": "scissors", "scissors": "paper", "paper": "rock"}


@dataclass
class Player:
    player_id: str
    nickname: str
    token: str
    connected: bool = False


@dataclass
class RpsState:
    """开局剪刀石头布状态：只保存双方本轮选择，判定前不对外暴露。"""

    round_number: int = 1
    choices: Dict[str, str] = field(default_factory=dict)
    done: bool = False
    result: Optional[dict[str, Any]] = None


@dataclass
class Room:
    code: str
    players: list[Player] = field(default_factory=list)
    sockets: Dict[str, WebSocket] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    game: Optional[GameState] = None
    rps: Optional[RpsState] = None
    event_log: list[dict[str, str]] = field(default_factory=list)
    chat_messages: list[dict[str, Any]] = field(default_factory=list)
    microphone_player_ids: set[str] = field(default_factory=set)
    speaker_player_ids: set[str] = field(default_factory=set)


rooms: Dict[str, Room] = {}
rooms_lock = asyncio.Lock()


class CreateRoomRequest(BaseModel):
    nickname: str = Field(min_length=1, max_length=16)


class JoinRoomRequest(BaseModel):
    nickname: str = Field(min_length=1, max_length=16)
    player_token: Optional[str] = None


class AiChatRequest(BaseModel):
    message: str
    client_id: Optional[str] = None
    session_id: Optional[str] = None


def clean_nickname(value: str) -> str:
    nickname = " ".join(value.strip().split())
    if not nickname:
        raise HTTPException(status_code=422, detail="请输入昵称")
    return nickname[:16]


def public_room_state(room: Room) -> dict:
    if room.game is not None:
        status = "playing"
    elif room.rps is not None and not room.rps.done:
        status = "rps"
    else:
        status = "ready" if len(room.players) == 2 else "waiting"
    return {
        "code": room.code,
        "capacity": 2,
        "player_count": len(room.players),
        "status": status,
        "game_started": room.game is not None,
        "microphone_player_ids": [
            player.player_id
            for player in room.players
            if player.player_id in room.microphone_player_ids
        ],
        "speaker_player_ids": [
            player.player_id
            for player in room.players
            if player.player_id in room.speaker_player_ids
        ],
        "players": [
            {
                "player_id": player.player_id,
                "seat": index + 1,
                "nickname": player.nickname,
                "connected": player.connected,
                "is_host": index == 0,
            }
            for index, player in enumerate(room.players)
        ],
    }


def rps_payload(room: Room, player_id: str) -> dict:
    """每位玩家只看到自己的本轮选择，对手选择仅在双方都提交后随结果公开。"""
    rps = room.rps
    if rps is None:
        return {
            "active": False,
            "phase": "idle",
            "round": 0,
            "you_ready": False,
            "opponent_ready": False,
            "your_choice": None,
            "result": None,
        }
    opponent_id = next(
        (player.player_id for player in room.players if player.player_id != player_id),
        None,
    )
    return {
        "active": not rps.done,
        "phase": "revealed" if rps.done else "choosing",
        "round": rps.round_number,
        "you_ready": player_id in rps.choices,
        "opponent_ready": bool(opponent_id and opponent_id in rps.choices),
        "your_choice": rps.choices.get(player_id),
        "result": rps.result,
    }


def resolve_rps_round(room: Room) -> dict[str, Any]:
    """双方选择齐备后由服务端统一判定；平局清空选择进入下一轮。"""
    rps = room.rps
    if rps is None:
        raise GameRuleError("当前不在剪刀石头布阶段")

    players = room.players
    if len(players) != 2 or len(rps.choices) != 2:
        raise GameRuleError("需要双方都完成选择后才能判定")

    first_id, second_id = players[0].player_id, players[1].player_id
    choices = {player_id: rps.choices[player_id] for player_id in (first_id, second_id)}
    round_number = rps.round_number

    if choices[first_id] == choices[second_id]:
        rps.result = {
            "round": round_number,
            "choices": choices,
            "names": {player.player_id: player.nickname for player in players},
            "tie": True,
            "winner_id": None,
            "first_player_id": None,
            "second_player_id": None,
        }
        rps.choices.clear()
        rps.round_number += 1
        append_event(room, f"剪刀石头布第 {round_number} 轮平局，双方重新选择")
        return {"status": "tie", "result": rps.result}

    winner_id = (
        first_id if RPS_BEATS[choices[first_id]] == choices[second_id] else second_id
    )
    loser_id = second_id if winner_id == first_id else first_id
    rps.done = True
    rps.result = {
        "round": round_number,
        "choices": choices,
        "names": {player.player_id: player.nickname for player in players},
        "tie": False,
        "winner_id": winner_id,
        "first_player_id": winner_id,
        "second_player_id": loser_id,
    }

    winner = next(player for player in players if player.player_id == winner_id)
    loser = next(player for player in players if player.player_id == loser_id)
    append_event(
        room,
        f"剪刀石头布结果：{winner.nickname} 获胜，获得先手；{loser.nickname} 后手",
    )
    # 结果确认后才创建对局并发牌：先手 1 功能 + 2 数字，后手 1 功能 + 3 数字。
    room.game = GameState.new_game(
        winner.player_id,
        winner.nickname,
        loser.player_id,
        loser.nickname,
    )
    append_event(room, "游戏开始，系统已洗牌并发放初始手牌")
    drain_turn_notices(room, room.game)
    return {"status": "resolved", "result": rps.result}


def append_event(room: Room, message: str) -> None:
    room.event_log.append({
        "time": datetime.now(timezone.utc).astimezone().strftime("%H:%M:%S"),
        "message": message,
    })
    room.event_log = room.event_log[-60:]


def drain_turn_notices(room: Room, game: GameState) -> None:
    for notice in game.turn_notices:
        append_event(room, notice)
    game.turn_notices.clear()


def append_game_over_event(room: Room, result: dict[str, Any]) -> None:
    scores = result.get("score", {})
    winner_id = result.get("winner_id")
    if winner_id:
        winner = next(
            (p.nickname for p in room.players if p.player_id == winner_id),
            "玩家",
        )
        append_event(room, f"游戏结束，{winner} 获胜")
    else:
        append_event(room, f"游戏结束，双方平局：{scores}")


def chat_history(room: Room) -> list[dict[str, Any]]:
    return list(room.chat_messages[-50:])


def normalize_chat_text(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("消息内容格式不正确")
    text = " ".join(value.split())
    if not text:
        raise ValueError("消息不能为空")
    if len(text) > CHAT_MAX_LENGTH:
        raise ValueError(f"消息过长，最多 {CHAT_MAX_LENGTH} 个字符")
    return text


def store_chat_message(room: Room, entry: dict[str, Any]) -> dict[str, Any]:
    room.chat_messages.append(entry)
    room.chat_messages = room.chat_messages[-CHAT_HISTORY_LIMIT:]
    return entry


def append_chat(room: Room, player: Player, text: Any) -> dict[str, Any]:
    return store_chat_message(room, {
        "id": secrets.token_urlsafe(8),
        "sender_id": player.player_id,
        "nickname": player.nickname,
        "text": normalize_chat_text(text),
        "time": datetime.now(timezone.utc).astimezone().strftime("%H:%M:%S"),
        "is_system": False,
    })


def append_system_chat(room: Room, text: str) -> dict[str, Any]:
    return store_chat_message(room, {
        "id": secrets.token_urlsafe(8),
        "sender_id": "",
        "nickname": "系统",
        "text": text,
        "time": datetime.now(timezone.utc).astimezone().strftime("%H:%M:%S"),
        "is_system": True,
    })


def room_game_payload(room: Room, player_id: str) -> dict:
    if room.game is None:
        return {
            "type": "game_state",
            "room": public_room_state(room),
            "rps": rps_payload(room, player_id),
            "game": None,
            "events": room.event_log[-40:],
            "chat": chat_history(room),
        }
    return {
        "type": "game_state",
        "room": public_room_state(room),
        "rps": rps_payload(room, player_id),
        "game": room.game.private_state(player_id),
        "events": room.event_log[-40:],
        "chat": chat_history(room),
    }


def drop_stale_sockets(room: Room, stale: list[str]) -> None:
    for player_id in stale:
        room.sockets.pop(player_id, None)
        room.microphone_player_ids.discard(player_id)
        room.speaker_player_ids.discard(player_id)
        for player in room.players:
            if player.player_id == player_id:
                player.connected = False


async def broadcast_game(room: Room) -> None:
    stale: list[str] = []
    for player_id, websocket in list(room.sockets.items()):
        try:
            await websocket.send_json(room_game_payload(room, player_id))
        except Exception:
            stale.append(player_id)
    drop_stale_sockets(room, stale)


async def broadcast_room(room: Room) -> None:
    stale: list[str] = []
    for player_id, websocket in list(room.sockets.items()):
        payload = {
            "type": "room_state",
            "room": public_room_state(room),
            "rps": rps_payload(room, player_id),
            "chat": chat_history(room),
        }
        try:
            await websocket.send_json(payload)
        except Exception:
            stale.append(player_id)
    drop_stale_sockets(room, stale)
    if room.game is not None:
        await broadcast_game(room)


async def broadcast_chat(room: Room, entry: dict[str, Any]) -> None:
    payload = {"type": "chat_message", "message": entry}
    stale: list[str] = []
    for player_id, websocket in list(room.sockets.items()):
        try:
            await websocket.send_json(payload)
        except Exception:
            stale.append(player_id)
    drop_stale_sockets(room, stale)


def find_player_by_token(room: Room, token: str) -> Optional[Player]:
    return next(
        (player for player in room.players if secrets.compare_digest(player.token, token)),
        None,
    )


def new_room_code() -> str:
    return "".join(secrets.choice(string.digits) for _ in range(6))


def prepare_voice_signal(
    room: Room,
    player: Player,
    message: dict[str, Any],
) -> tuple[WebSocket, dict[str, Any]]:
    if len(room.players) != 2:
        raise GameRuleError("需要两名玩家加入后才能使用语音")
    opponent = next(member for member in room.players if member.player_id != player.player_id)
    opponent_socket = room.sockets.get(opponent.player_id)
    if opponent_socket is None:
        raise GameRuleError("对方连接不可用，请稍后重试")

    stream_sender_id = message.get("stream_sender_id")
    if stream_sender_id not in (player.player_id, opponent.player_id):
        raise GameRuleError("语音发送者不正确")
    listener_id = opponent.player_id if stream_sender_id == player.player_id else player.player_id
    if stream_sender_id not in room.microphone_player_ids or listener_id not in room.speaker_player_ids:
        raise GameRuleError("需要发送方开启话筒、接收方开启听筒")

    signal = message.get("signal")
    if not isinstance(signal, dict):
        raise GameRuleError("语音信令格式不正确")

    signal_type = signal.get("type")
    if signal_type in ("offer", "answer"):
        expected_type = "offer" if stream_sender_id == player.player_id else "answer"
        if signal_type != expected_type:
            raise GameRuleError("语音描述方向不正确")
        sdp = signal.get("sdp")
        if not isinstance(sdp, str) or not sdp or len(sdp) > 131072:
            raise GameRuleError("语音描述格式不正确")
        clean_signal: dict[str, Any] = {"type": signal_type, "sdp": sdp}
    elif signal_type is None and isinstance(signal.get("candidate"), str):
        candidate = signal.get("candidate")
        sdp_mid = signal.get("sdpMid")
        sdp_mline_index = signal.get("sdpMLineIndex")
        username_fragment = signal.get("usernameFragment")
        if len(candidate) > 8192:
            raise GameRuleError("语音候选地址过长")
        if sdp_mid is not None and (not isinstance(sdp_mid, str) or len(sdp_mid) > 256):
            raise GameRuleError("语音候选地址格式不正确")
        if sdp_mline_index is not None and (
            isinstance(sdp_mline_index, bool)
            or not isinstance(sdp_mline_index, int)
            or not 0 <= sdp_mline_index <= 65535
        ):
            raise GameRuleError("语音候选地址格式不正确")
        if username_fragment is not None and (
            not isinstance(username_fragment, str) or len(username_fragment) > 256
        ):
            raise GameRuleError("语音候选地址格式不正确")
        clean_signal = {
            "candidate": candidate,
            "sdpMid": sdp_mid,
            "sdpMLineIndex": sdp_mline_index,
            "usernameFragment": username_fragment,
        }
    else:
        raise GameRuleError("仅支持语音 offer、answer 和 ICE candidate")

    return opponent_socket, {
        "type": "voice_signal",
        "sender_id": player.player_id,
        "stream_sender_id": stream_sender_id,
        "signal": clean_signal,
    }


def process_game_action(room: Room, player: Player, message: dict[str, Any]) -> dict[str, Any]:
    """执行一条已通过身份认证的玩家操作；玩家身份只取自服务端连接。"""
    action = message.get("type")

    if action == "start_game":
        if room.players[0].player_id != player.player_id:
            raise GameRuleError("只有房主可以开始游戏")
        if len(room.players) != 2:
            raise GameRuleError("需要两名玩家加入后才能开始")
        if not all(member.connected for member in room.players):
            raise GameRuleError("请等待两名玩家都连接后再开始")
        if room.game is not None or room.rps is not None:
            raise GameRuleError("本房间已经开始游戏")
        # 正式开始前先进入剪刀石头布，此时不创建对局、不发牌。
        room.rps = RpsState()
        append_event(room, "剪刀石头布开始：胜者先手，败者后手")
        return {"status": "rps_started"}

    if action == "rps_choice":
        rps = room.rps
        if rps is None or rps.done:
            raise GameRuleError("当前不在剪刀石头布阶段")
        if room.game is not None:
            raise GameRuleError("对局已经开始")
        if player.player_id in rps.choices:
            raise GameRuleError("本轮已经选择过了，请等待对手")
        choice = message.get("choice")
        if choice not in RPS_CHOICES:
            raise GameRuleError("请选择石头、剪刀或布")
        rps.choices[player.player_id] = choice
        if len(rps.choices) < 2:
            return {"status": "waiting_opponent"}
        return resolve_rps_round(room)

    game = room.game
    if game is None:
        raise GameRuleError("游戏尚未开始")

    player_id = player.player_id
    card_id = message.get("card_instance_id")
    result: dict[str, Any]

    if action == "restart_game":
        if not game.game_over:
            raise GameRuleError("对局尚未结束，无法再来一局")
        if len(room.players) != 2:
            raise GameRuleError("需要两名玩家才能再来一局")
        if not all(member.connected for member in room.players):
            raise GameRuleError("请等待两名玩家都连接后再开始")
        # 清空对局并重新进入猜拳；先手由猜拳重新决定，不沿用上一局。
        room.game = None
        room.rps = RpsState()
        append_event(room, f"{player.nickname} 发起再来一局，重新猜拳决定先手")
        return {"status": "rps_started"}

    if action == "request_end_game":
        if game.game_over:
            raise GameRuleError("对局已经结束")
        if game.pending_action is not None or game.pending_choice is not None:
            raise GameRuleError("请先完成当前功能牌结算，再结束游戏")
        result = game.end_game_by_forfeit(player_id)
        append_event(room, f"{player.nickname} 发起结束游戏，判定为输家")
        append_game_over_event(room, result)
        return result

    if action == "play_function":
        if not isinstance(card_id, str):
            raise GameRuleError("缺少功能牌 ID")
        card = game._find_hand_card(player_id, card_id)
        result = game.play_function(
            player_id,
            card_id,
            params=message.get("params") if isinstance(message.get("params"), dict) else {},
        )
        if result.get("status") == "awaiting_veto":
            append_event(room, f"{player.nickname} 打出「{card.name}」，等待对方响应")
        elif result.get("status") == "resolved":
            append_event(room, f"{player.nickname} 使用「{card.name}」，效果已结算")
        else:
            append_event(room, f"{player.nickname} 使用「{card.name}」，等待完成选择")
    elif action == "veto":
        if not isinstance(card_id, str):
            raise GameRuleError("请选择一张否决喵")
        result = game.respond_veto(player_id, card_id)
        append_event(room, f"{player.nickname} 使用否决喵，原功能牌被取消")
    elif action == "pass_reaction":
        result = game.pass_reaction(player_id)
        append_event(room, f"{player.nickname} 放弃否决，功能牌正常结算")
    elif action == "choose_discard":
        if not isinstance(card_id, str):
            raise GameRuleError("请选择要弃置的卡牌")
        result = game.choose_discard(player_id, card_id)
        append_event(room, f"{player.nickname} 完成弃牌选择")
    elif action == "end_function_phase":
        result = game.end_function_phase(player_id)
        append_event(room, f"{player.nickname} 结束功能牌阶段")
    elif action == "play_number":
        if not isinstance(card_id, str):
            raise GameRuleError("请选择一张数字牌")
        cup_index = message.get("cup_index")
        result = game.play_number_card(player_id, card_id, cup_index)
        append_event(room, f"{player.nickname} 打出数字牌到第 {cup_index + 1} 格")
        if result.get("status") == "game_over":
            append_game_over_event(room, result)
    elif action == "draw_number":
        result = game.draw_number_card(player_id)
        append_event(room, f"{player.nickname} 摸了一张数字牌并结束本回合")
    else:
        raise GameRuleError("未知的游戏操作")

    drain_turn_notices(room, game)
    return result


@app.get("/")
async def index():
    return FileResponse("static/index.html")


@app.get("/api/health")
async def health():
    return {"ok": True, "service": "meow-card-online", "version": "0.6.0"}


def sanitize_ai_id(value: Optional[str], prefix: str) -> str:
    """只保留安全字符，避免把任意客户端输入直接透传给 RAG 服务。"""
    cleaned = AI_ID_SANITIZER.sub("", (value or "").strip())[:48]
    return f"{prefix}_{cleaned}" if cleaned else f"{prefix}_guest"


def rag_error_event(message: str) -> str:
    return f"data: {json.dumps({'type': 'error', 'content': message}, ensure_ascii=False)}\n\n"


@app.get("/api/ai/status")
async def ai_status():
    """检查 SuperMew 是否在线，并返回知识库文档数量供前端提示。"""
    try:
        # 本机 RAG 服务不走系统代理，避免 HTTP_PROXY 把 127.0.0.1 请求转给代理。
        async with httpx.AsyncClient(timeout=3.0, trust_env=False) as client:
            response = await client.get(f"{RAG_BASE_URL}/documents")
        if response.status_code != 200:
            return {"available": False, "detail": f"RAG 服务返回 {response.status_code}"}
        documents = response.json().get("documents", [])
        return {"available": True, "document_count": len(documents)}
    except Exception as exc:
        return {"available": False, "detail": f"RAG 服务不可用：{exc}"}


@app.post("/api/ai/chat")
async def ai_chat(request: AiChatRequest):
    """把问题转发到 SuperMew 的流式问答接口，并原样透传 SSE 数据。"""
    message = " ".join(request.message.split())
    if not message:
        raise HTTPException(status_code=422, detail="问题不能为空")
    if len(message) > AI_QUESTION_MAX_LENGTH:
        raise HTTPException(
            status_code=422,
            detail=f"问题过长，最多 {AI_QUESTION_MAX_LENGTH} 个字符",
        )

    payload = {
        "message": message,
        "user_id": sanitize_ai_id(request.client_id, "meow"),
        "session_id": sanitize_ai_id(request.session_id, "meow-session"),
    }

    async def relay():
        try:
            timeout = httpx.Timeout(RAG_READ_TIMEOUT, connect=RAG_CONNECT_TIMEOUT)
            async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
                async with client.stream(
                    "POST", f"{RAG_BASE_URL}/chat/stream", json=payload
                ) as response:
                    if response.status_code != 200:
                        detail = (await response.aread()).decode("utf-8", "ignore")
                        yield rag_error_event(
                            f"AI 服务返回错误（{response.status_code}）：{detail[:200]}"
                        )
                        return
                    async for chunk in response.aiter_raw():
                        yield chunk
        except httpx.HTTPError as exc:
            yield rag_error_event(
                f"AI 服务暂时不可用，请确认 SuperMew 已在 8001 端口启动：{exc}"
            )
        except Exception as exc:
            yield rag_error_event(f"AI 问答失败：{exc}")

    return StreamingResponse(
        relay(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/cards/catalog")
async def cards_catalog():
    return get_catalog()


@app.get("/api/cards/deck-preview")
async def cards_deck_preview():
    deck = build_deck(shuffle=False)
    number_count = sum(card.kind == CardKind.NUMBER for card in deck)
    function_count = sum(card.kind == CardKind.FUNCTION for card in deck)
    return {
        "mode": "functional_deck_with_number_placeholders",
        "official_function_card_counts_verified": True,
        "official_function_card_total": sum(OFFICIAL_FUNCTION_COPIES.values()),
        "official_number_card_counts_verified": False,
        "total_cards": len(deck),
        "number_cards": number_count,
        "function_cards": function_count,
        "function_card_counts": get_catalog()["function_card_counts"],
        "cards": [card.to_dict() for card in deck],
        "warning": "功能牌数量采用规则 PDF 明确数量；数字牌每种牌面暂按 1 张开发占位，因此默认总张数不是官方完整牌库总数。",
    }


@app.post("/api/rooms")
async def create_room(request: CreateRoomRequest):
    nickname = clean_nickname(request.nickname)
    async with rooms_lock:
        for _ in range(20):
            code = new_room_code()
            if code not in rooms:
                break
        else:
            raise HTTPException(status_code=503, detail="暂时无法分配房间号，请重试")

        player = Player(
            player_id=secrets.token_urlsafe(8),
            nickname=nickname,
            token=secrets.token_urlsafe(32),
        )
        room = Room(code=code, players=[player])
        rooms[code] = room

    return {
        "room": public_room_state(room),
        "player_id": player.player_id,
        "player_token": player.token,
        "message": "房间创建成功",
    }


@app.post("/api/rooms/{code}/join")
async def join_room(code: str, request: JoinRoomRequest):
    code = code.strip()
    nickname = clean_nickname(request.nickname)

    async with rooms_lock:
        room = rooms.get(code)
        if room is None:
            raise HTTPException(status_code=404, detail="房间不存在或已关闭")
        async with room.lock:
            player = (
                find_player_by_token(room, request.player_token)
                if request.player_token
                else None
            )
            if player is not None:
                message = "已返回房间"
            else:
                if len(room.players) >= 2:
                    raise HTTPException(status_code=409, detail="房间已满，无法加入")
                if any(member.nickname.casefold() == nickname.casefold() for member in room.players):
                    raise HTTPException(status_code=409, detail="这个昵称已被房间内玩家使用，请换一个昵称")

                player = Player(
                    player_id=secrets.token_urlsafe(8),
                    nickname=nickname,
                    token=secrets.token_urlsafe(32),
                )
                room.players.append(player)
                append_system_chat(room, f"{player.nickname} 加入了房间，聊天已开启")
                message = "加入房间成功"
            state = public_room_state(room)

    await broadcast_room(room)
    return {
        "room": state,
        "player_id": player.player_id,
        "player_token": player.token,
        "message": message,
    }


@app.get("/api/rooms/{code}")
async def get_room(code: str):
    room = rooms.get(code.strip())
    if room is None:
        raise HTTPException(status_code=404, detail="房间不存在或已关闭")
    return {"room": public_room_state(room)}


@app.websocket("/ws/{code}")
async def room_websocket(websocket: WebSocket, code: str):
    token = websocket.query_params.get("token", "")
    room = rooms.get(code.strip())
    if room is None:
        await websocket.close(code=4404, reason="房间不存在")
        return

    async with room.lock:
        player = find_player_by_token(room, token)
        if player is None:
            await websocket.close(code=4401, reason="玩家身份验证失败")
            return
        await websocket.accept()
        old_socket = room.sockets.get(player.player_id)
        if old_socket and old_socket is not websocket:
            # 只重置当前玩家的旧设备状态，不影响对方的话筒或听筒。
            room.microphone_player_ids.discard(player.player_id)
            room.speaker_player_ids.discard(player.player_id)
        room.sockets[player.player_id] = websocket
        player.connected = True

    if old_socket and old_socket is not websocket:
        try:
            await old_socket.close(code=4001, reason="此玩家已在其他连接中")
        except Exception:
            pass

    await broadcast_room(room)

    try:
        while True:
            message = await websocket.receive_json()
            if not isinstance(message, dict):
                await websocket.send_json({"type": "action_error", "message": "无效的操作消息"})
                continue
            if message.get("type") == "ping":
                await websocket.send_json({"type": "pong"})
                continue
            if message.get("type") == "chat_message":
                try:
                    async with room.lock:
                        entry = append_chat(room, player, message.get("text"))
                except ValueError as exc:
                    await websocket.send_json({"type": "chat_error", "message": str(exc)})
                    continue
                await broadcast_chat(room, entry)
                continue

            action = message.get("type")
            voice_actions = (
                "voice_mic_on", "voice_mic_off",
                "voice_speaker_on", "voice_speaker_off",
                "voice_signal",
            )
            if action in voice_actions:
                voice_state_changed = False
                try:
                    async with room.lock:
                        if room.sockets.get(player.player_id) is not websocket:
                            raise GameRuleError("连接已更新，请在新连接中重试")
                        if action in ("voice_mic_on", "voice_speaker_on"):
                            if len(room.players) != 2:
                                raise GameRuleError("需要两名玩家加入后才能使用语音")
                            members = (
                                room.microphone_player_ids
                                if action == "voice_mic_on"
                                else room.speaker_player_ids
                            )
                            if player.player_id not in members:
                                members.add(player.player_id)
                                voice_state_changed = True
                        elif action in ("voice_mic_off", "voice_speaker_off"):
                            members = (
                                room.microphone_player_ids
                                if action == "voice_mic_off"
                                else room.speaker_player_ids
                            )
                            voice_state_changed = player.player_id in members
                            members.discard(player.player_id)
                        else:
                            opponent_socket, payload = prepare_voice_signal(room, player, message)
                            try:
                                await opponent_socket.send_json(payload)
                            except Exception:
                                raise GameRuleError("语音信令发送失败，请检查设备连接") from None
                except GameRuleError as exc:
                    await websocket.send_json({
                        "type": "action_error",
                        "action": action,
                        "stream_sender_id": message.get("stream_sender_id"),
                        "message": str(exc),
                    })
                    continue
                if voice_state_changed:
                    await broadcast_room(room)
                continue

            try:
                async with room.lock:
                    result = process_game_action(room, player, message)
                await websocket.send_json({"type": "action_result", "action": message.get("type"), "result": result})
                await broadcast_room(room)
            except GameRuleError as exc:
                await websocket.send_json({"type": "action_error", "message": str(exc)})
            except (TypeError, ValueError, KeyError) as exc:
                await websocket.send_json({"type": "action_error", "message": f"操作参数不正确：{exc}"})
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        async with room.lock:
            if room.sockets.get(player.player_id) is websocket:
                room.sockets.pop(player.player_id, None)
                player.connected = False
                room.microphone_player_ids.discard(player.player_id)
                room.speaker_player_ids.discard(player.player_id)
        await broadcast_room(room)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
