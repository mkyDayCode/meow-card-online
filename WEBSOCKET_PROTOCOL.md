# WebSocket 对战消息协议（v0.5）

连接地址：`/ws/{room_code}?token={player_token}`

玩家身份从 token 对应的 WebSocket 连接确定。客户端不得传入或覆盖 `player_id`。

## 客户端 -> 服务端

| type | 额外字段 | 用途 |
|---|---|---|
| `ping` | 无 | 心跳 |
| `chat_message` | `text` | 发送房间聊天消息（最多 200 字符，可与对局并行使用） |
| `voice_mic_on` | 无 | 开启自己的话筒；房间必须已有两名玩家 |
| `voice_mic_off` | 无 | 关闭自己的话筒，不影响自己的听筒或对方设备 |
| `voice_speaker_on` | 无 | 开启自己的听筒，接收对方话筒音频 |
| `voice_speaker_off` | 无 | 关闭自己的听筒，不影响自己的话筒或对方设备 |
| `voice_signal` | `stream_sender_id`, `signal` | 向对手定向转发指定话筒方向的 WebRTC SDP offer/answer 或 ICE candidate |
| `start_game` | 无 | 房主发起开局剪刀石头布（此时不会创建对局或发牌） |
| `rps_choice` | `choice`（`rock` / `scissors` / `paper`） | 提交本轮剪刀石头布选择 |
| `play_function` | `card_instance_id`, 可选 `params` | 打出功能牌 |
| `veto` | `card_instance_id` | 使用否决喵 |
| `pass_reaction` | 无 | 放弃否决 |
| `choose_discard` | `card_instance_id` | 完成贪心喵/过河拆喵弃牌选择 |
| `end_function_phase` | 无 | 主动结束功能牌阶段 |
| `play_number` | `card_instance_id`, `cup_index` | 将数字牌放入 8 个有效杯位之一（`cup_index` 0～7） |
| `draw_number` | 无 | 摸一张数字牌并结束数字牌阶段
 |
| `request_end_game` | 无 | 立即结束对局，发起方判负、对手获胜 |
| `restart_game` | 无 | 结算后来一局：清空上一局并重新进入第一轮猜拳，任一方均可发起 |

变色喵参数示例：

```json
{
  "type": "play_function",
  "card_instance_id": "FUN_COLOR_SHIFT-001",
  "params": {"cup_index": 0, "new_color": "blue"}
}
```

变小喵、拆迁喵参数示例：

```json
{
  "type": "play_function",
  "card_instance_id": "FUN_SHRINK-001",
  "params": {"cup_index": 0}
}
```

## 棋盘与杯位索引

`game_state.game.board` 提供渲染棋盘所需的元数据：

```json
{"grid_size": 3, "center_slot": 4, "center_role": "deal_area", "cup_slots": [0, 1, 2, 3, 5, 6, 7, 8]}
```

- `slot`：3×3 九宫格位置，取值 0～8；`4` 为中央发牌区，不是杯子。
- `cup_index`：有效杯位索引，取值 0～7，只对应 `cup_slots` 中的 8 个格子。
- 中央发牌区不参与计分，也不接受任何功能牌或数字牌指向；`cup_index=8` 等服务端会返回 `action_error`。

## 服务端 -> 客户端

- `room_state`：公开房间信息和在线状态，附带 `chat` 聊天历史、`rps` 剪刀石头布视图，以及按座位排序的 `room.microphone_player_ids` 话筒成员和 `room.speaker_player_ids` 听筒成员。
- `game_state`：公共棋盘、回合、分数、牌堆数量，以及当前连接玩家自己的手牌；同样附带 `chat` 和 `rps`。
- `chat_message`：房间内某位玩家或系统发送的聊天消息。
- `chat_error`：聊天消息校验失败（空消息、超长或格式错误）。
- `voice_signal`：仅发送给对手的语音信令，包含服务端确定的 `sender_id`、音频来源 `stream_sender_id` 和 `signal`；不回显给发送者，也不写入聊天或对局记录。
- `action_result`：当前操作结算结果。
- `action_error`：规则或参数校验错误。
- `pong`：心跳响应。

`rps` 视图按玩家分别生成，双方在提交前只能看到自己的选择：

```json
{
  "active": true,
  "phase": "choosing",
  "round": 1,
  "you_ready": false,
  "opponent_ready": true,
  "your_choice": null,
  "result": null
}
```

- `phase`：`idle`（未进入）、`choosing`（选择中）、`revealed`（已判定，对局已创建）。
- `you_ready` / `opponent_ready`：本轮是否已提交，仅表示状态，不暴露具体选择。
- `result`：仅在本轮双方都提交后出现；包含 `round`、`choices`（双方选择）、`names`、`tie`、`winner_id`、`first_player_id`、`second_player_id`。
- 平局时 `tie=true`，服务端清空本轮选择并将 `round` 加一；非平局时 `first_player_id` 为胜者，服务端随后创建对局并发牌。

`chat` 与 `chat_message.message` 的结构：

```json
{
  "id": "消息唯一 ID",
  "sender_id": "发送者 player_id（系统消息为空）",
  "nickname": "发送者昵称",
  "text": "消息内容",
  "time": "HH:MM:SS",
  "is_system": false
}
```

聊天消息不受对局状态限制：房间创建、两名玩家加入后即可使用，对局进行中同样可用。

## 双人语音信令

话筒与听筒独立工作。A 发送 `voice_mic_on`、B 发送 `voice_speaker_on` 后，即可建立 A → B 的单向音频；B 不需要开启话筒。若 B 也开话筒且 A 也开听筒，则另建 B → A 的反方向连接。

`stream_sender_id` 标识音频来源（话筒拥有者），在整条 offer/answer/ICE 交换中保持不变。来源本人创建并发送唯一 offer，听筒方返回 answer。转发消息中的 `sender_id` 是当前信令发送者，由服务端根据已认证连接填写，因此 answer 的 `sender_id` 与 `stream_sender_id` 不同。

话筒拥有者发送的 SDP 描述：

```json
{
  "type": "voice_signal",
  "stream_sender_id": "话筒拥有者 player_id",
  "signal": {"type": "offer", "sdp": "v=0..."}
}
```

听筒方返回 answer 时使用相同的 `stream_sender_id`，`signal.type` 改为 `answer`。双方都可以为该方向发送 ICE candidate：

```json
{
  "type": "voice_signal",
  "stream_sender_id": "话筒拥有者 player_id",
  "signal": {
    "candidate": "candidate:...",
    "sdpMid": "0",
    "sdpMLineIndex": 0,
    "usernameFragment": "..."
  }
}
```

服务端只有在来源已开话筒、接收方已开听筒时转发该方向信令，并校验 offer/answer 方向。候选地址可以在远程描述设置前到达，客户端需要暂存并在设置后补入。

`voice_mic_off` 只移除自己的话筒状态，`voice_speaker_off` 只移除自己的听筒状态。对方关话筒时，本方听筒保持开启并等待；对方关听筒时，本方话筒也保持开启。实际断开或连接被替换时，只移除当前玩家自己的话筒和听筒状态，旧连接的延迟清理不得影响新会话。重连后不得自动重新申请麦克风权限。

语音只使用 WebRTC 点对点音频，SDP/ICE 不进入游戏结算、聊天或事件日志。麦克风要求安全上下文：本机 `localhost` / `127.0.0.1` 可直接使用；通过局域网 IP 的 HTTP 地址通常被浏览器视为不安全，需要 HTTPS。

`game_state.game.your_hand` 只包含接收该消息的玩家自己的手牌；对手只收到 `opponent_hand_count`。过河拆喵的随机展示牌只会放在选择玩家的 `your_pending_choice` 中。
