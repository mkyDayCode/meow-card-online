# 喵喵牌 · 双人联机

## 技术栈

- **后端**：Python 3.10+、FastAPI、Uvicorn（ASGI）
- **实时通信**：WebSocket（房间同步、对局操作、聊天）
- **前端**：原生 HTML / CSS / JavaScript，无框架、无构建步骤
- **语音**：浏览器原生 WebRTC 点对点音频，服务端仅转发 SDP/ICE 信令
- **RAG 规则问答**：Milvus 混合检索、LangChain / LangGraph、本地 BAAI/bge-m3 嵌入、OpenAI 兼容大模型生成（Rerank 可选）
- **部署**：Docker / Uvicorn 单进程运行

## 功能概览

- 双人房间：6 位邀请码创建/加入，邀请码与本地 token 支持刷新后回到原房间
- 完整对局：开局剪刀石头布定先后手、12 种功能牌效果、否决喵响应、10 张手牌上限与爆牌、8 个有效杯位计分
- 实时聊天：断线重连后恢复历史消息
- 双人语音：话筒/听筒独立开关
- 喵喵助手：基于本地知识库的规则问答，不参与对局结算

## 游戏截图

首页大厅：昵称输入，一键创建房间或凭邀请码加入好友对局。

![首页大厅](screenshots/01-home-lobby.png)

房间就绪页：6 位邀请码，双人在线状态 VS 展示，实时聊天 + 话筒/听筒独立开关。

![房间就绪](screenshots/02-room-ready.png)

先手争夺战：开局猜拳定先后手，胜者获得功能牌和数字牌的先手优势。

![猜拳定先后手](screenshots/03-rock-paper-scissors.png)

对局中：3×3 喵喵棋盘（中央发牌区 + 8 个可放杯位），红蓝双方比分，手牌区区分数字牌与功能牌，右下角可随时点开「问 AI」咨询规则。

![对局界面 + 喵喵助手](screenshots/04-gameboard-ai.png)

知识库里规则文档：上传 PDF / Word / Excel 入库，分块后可供对局中 AI 问答检索。

![知识库管理](screenshots/05-knowledge-base.png)

实时聊天与语音：消息气泡 + 话筒/听筒独立开关，断线重连后历史消息自动恢复。

![聊天语音](screenshots/06-chat-voice.png)

## 本地运行

需要 Python 3.10+。

```bash
python -m venv .venv

# macOS / Linux
source .venv/bin/activate

# Windows PowerShell
.venv\Scripts\Activate.ps1

pip install -r requirements.txt
uvicorn main:app --reload
```

浏览器打开 <http://127.0.0.1:8000>。

首次入库文档时会下载本地嵌入模型 `BAAI/bge-m3`（约 2GB，CPU 推理），需要等待一段时间。

局域网联机时使用 `uvicorn main:app --host 0.0.0.0 --port 8000`，并让双方访问同一服务器地址（不能各自使用 `127.0.0.1`）。语音在局域网 IP 的 HTTP 地址下无法申请麦克风，需要 HTTPS。

Docker 部署：

```bash
docker build -t meow-card .
docker run -p 8000:8000 meow-card
```

## API

### GET

- `GET /`：返回游戏页面
- `GET /knowledge`：知识库管理页
- `GET /api/health`：健康检查
- `GET /api/rooms/{code}`：查询公开房间状态
- `GET /api/cards/catalog`：读取完整卡牌定义
- `GET /api/cards/deck-preview`：读取开发测试牌库预览
- `GET /api/ai/status`：检查本地知识库是否可用及文档数量
- `GET /api/knowledge/documents`：列出已入库文档

### POST

- `POST /api/rooms`：创建房间，JSON `{"nickname":"玩家昵称"}`
- `POST /api/rooms/{code}/join`：加入房间，JSON `{"nickname":"玩家昵称"}`
- `POST /api/ai/chat`：本地 RAG 检索并以 SSE 流式返回回答
- `POST /api/knowledge/documents`：上传文档入库，multipart 字段 `file`

### DELETE

- `DELETE /api/knowledge/documents/{filename}`：删除文档的向量数据

### WebSocket

- `WS /ws/{code}?token=...`：玩家实时连接，承载房间状态、猜拳、对局操作与聊天

## 知识库与喵喵助手

1. 复制配置模板并填入大模型信息：

```bash
cp .env.example .env
```

至少填写 `ARK_API_KEY`、`MODEL`、`BASE_URL`；`GRADE_MODEL`、`RERANK_*` 不填时自动降级。

2. 启动 Milvus 向量库（首次拉取镜像较慢）：

```bash
docker compose up -d
```

3. 正常启动游戏后，打开 <http://127.0.0.1:8000/knowledge> 上传喵喵牌规则文档（PDF / Word / Excel），等待入库完成。
4. 回到游戏点击右下角「问 AI」提问。知识库或大模型不可用时，助手会给出提示，不影响正常对局。

运行数据保存在 `data/` 目录：上传的文档、BM25 统计、父级分块和问答历史。

## 测试

```bash
python -m unittest -v test_card_catalog.py test_effect_engine.py test_original_rules.py test_room_integration.py test_websocket_protocol.py test_chat.py
```

## 说明

房间与对局状态保存在单进程内存中，服务重启后房间消失；断线重连仅保留在当前进程内。正式上线前需增加持久化、房间过期清理与访问限流。

更多细节见 [`CARD_CATALOG.md`](CARD_CATALOG.md)、[`GAME_ENGINE.md`](GAME_ENGINE.md) 和 [`WEBSOCKET_PROTOCOL.md`](WEBSOCKET_PROTOCOL.md)。
