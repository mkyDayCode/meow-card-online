from __future__ import annotations

import asyncio
import secrets
import string
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, Optional, Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from card_catalog import build_deck, get_catalog, CardKind, OFFICIAL_FUNCTION_COPIES
from effect_engine import GameState, GameRuleError

app = FastAPI(title="喵喵牌 · 双人联机", version="0.4.0")
app.mount("/static", StaticFiles(directory="static"), name="static")


@dataclass
class Player:
    player_id: str
    nickname: str
    token: str
    connected: bool = False


@dataclass
class Room:
    code: str
    players: list[Player] = field(default_factory=list)
    sockets: Dict[str, WebSocket] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    game: Optional[GameState] = None
    event_log: list[dict[str, str]] = field(default_factory=list)


rooms: Dict[str, Room] = {}
rooms_lock = asyncio.Lock()


class CreateRoomRequest(BaseModel):
    nickname: str = Field(min_length=1, max_length=16)


class JoinRoomRequest(BaseModel):
    nickname: str = Field(min_length=1, max_length=16)


def clean_nickname(value: str) -> str:
    nickname = " ".join(value.strip().split())
    if not nickname:
        raise HTTPException(status_code=422, detail="请输入昵称")
    return nickname[:16]


def public_room_state(room: Room) -> dict:
    if room.game is not None:
        status = "playing"
    else:
        status = "ready" if len(room.players) == 2 else "waiting"
    return {
        "code": room.code,
        "capacity": 2,
        "player_count": len(room.players),
        "status": status,
        "game_started": room.game is not None,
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


def append_event(room: Room, message: str) -> None:
    room.event_log.append({
        "time": datetime.now(timezone.utc).astimezone().strftime("%H:%M:%S"),
        "message": message,
    })
    room.event_log = room.event_log[-60:]


def room_game_payload(room: Room, player_id: str) -> dict:
    if room.game is None:
        return {
            "type": "game_state",
            "room": public_room_state(room),
            "game": None,
            "events": room.event_log[-40:],
        }
    return {
        "type": "game_state",
        "room": public_room_state(room),
        "game": room.game.private_state(player_id),
        "events": room.event_log[-40:],
    }


async def broadcast_game(room: Room) -> None:
    stale: list[str] = []
    for player_id, websocket in list(room.sockets.items()):
        try:
            await websocket.send_json(room_game_payload(room, player_id))
        except Exception:
            stale.append(player_id)
    for player_id in stale:
        room.sockets.pop(player_id, None)
        for player in room.players:
            if player.player_id == player_id:
                player.connected = False


async def broadcast_room(room: Room) -> None:
    payload = {"type": "room_state", "room": public_room_state(room)}
    stale: list[str] = []
    for player_id, websocket in list(room.sockets.items()):
        try:
            await websocket.send_json(payload)
        except Exception:
            stale.append(player_id)
    for player_id in stale:
        room.sockets.pop(player_id, None)
        for player in room.players:
            if player.player_id == player_id:
                player.connected = False
    if room.game is not None:
        await broadcast_game(room)


def find_player_by_token(room: Room, token: str) -> Optional[Player]:
    return next(
        (player for player in room.players if secrets.compare_digest(player.token, token)),
        None,
    )


def new_room_code() -> str:
    return "".join(secrets.choice(string.digits) for _ in range(6))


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
        if room.game is not None:
            raise GameRuleError("本房间已经开始游戏")
        room.game = GameState.new_game(
            room.players[0].player_id,
            room.players[0].nickname,
            room.players[1].player_id,
            room.players[1].nickname,
        )
        append_event(room, "游戏开始，系统已洗牌并发放初始手牌")
        return {"status": "started"}

    game = room.game
    if game is None:
        raise GameRuleError("游戏尚未开始")

    player_id = player.player_id
    card_id = message.get("card_instance_id")
    result: dict[str, Any]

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
            scores = result.get("score", {})
            if result.get("winner_id"):
                winner = next((p.nickname for p in room.players if p.player_id == result["winner_id"]), "玩家")
                append_event(room, f"游戏结束，{winner} 获胜")
            else:
                append_event(room, f"游戏结束，双方平局：{scores}")
    elif action == "draw_number":
        result = game.draw_number_card(player_id)
        append_event(room, f"{player.nickname} 摸了一张数字牌并结束本回合")
    else:
        raise GameRuleError("未知的游戏操作")

    return result


@app.get("/")
async def index():
    return FileResponse("static/index.html")


@app.get("/api/health")
async def health():
    return {"ok": True, "service": "meow-card-online", "version": "0.4.0"}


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
            if len(room.players) >= 2:
                raise HTTPException(status_code=409, detail="房间已满，无法加入")
            if any(player.nickname.casefold() == nickname.casefold() for player in room.players):
                raise HTTPException(status_code=409, detail="这个昵称已被房间内玩家使用，请换一个昵称")

            player = Player(
                player_id=secrets.token_urlsafe(8),
                nickname=nickname,
                token=secrets.token_urlsafe(32),
            )
            room.players.append(player)
            state = public_room_state(room)

    await broadcast_room(room)
    return {
        "room": state,
        "player_id": player.player_id,
        "player_token": player.token,
        "message": "加入房间成功",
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
        await broadcast_room(room)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
