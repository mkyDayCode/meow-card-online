const $ = (id) => document.getElementById(id);
let activeRoom = null;
let socket = null;
let reconnectTimer = null;
let roomState = null;
let gameState = null;
let events = [];
let selectedNumberCardId = null;
let pendingTargetCard = null;

const COLOR_LABELS = {
  red: "红色", blue: "蓝色", green: "绿色", yellow: "黄色",
  normal: "普通格", white: "普通格"
};
const COLOR_HEX = {
  red: "#e87991", blue: "#579ad7", green: "#65ae85", yellow: "#e5b94d"
};
const EFFECT_LABELS = {
  skip_opponent_number_phase: "跳过喵",
  skip_opponent_function_phase: "冰冻喵",
  cancel_opponent_function: "否决喵",
  gain_two_number_cards: "发财喵",
  gain_two_function_cards_then_discard_one: "贪心喵",
  inspect_random_three_opponent_cards_discard_one: "过河拆喵",
  steal_random_from_recent_five_functions: "顺手牵喵",
  change_grid_to_another_color_or_normal: "变色喵",
  discard_all_number_cards_both_players: "破产喵",
  reduce_opponent_placed_cat_to_one_point: "变小喵",
  discard_card_from_any_occupied_cup: "拆迁喵",
  play_two_number_cards_this_turn: "兴奋喵"
};

function showMessage(message, isError = false) {
  $("lobbyMessage").textContent = message;
  $("lobbyMessage").style.color = isError ? "#c45d75" : "#8d9b83";
}
function showActionMessage(message, isError = false) {
  $("actionMessage").textContent = message || "";
  $("actionMessage").style.color = isError ? "#c45d75" : "#8d9b83";
}
function nickname() { return $("nickname").value.trim(); }

async function api(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || "请求失败，请稍后重试");
  return data;
}

function enterRoom(data) {
  activeRoom = {
    code: data.room.code,
    playerId: data.player_id,
    token: data.player_token,
  };
  roomState = data.room;
  gameState = null;
  sessionStorage.setItem(`meow-room-${activeRoom.code}`, JSON.stringify(activeRoom));
  $("lobby").classList.add("hidden");
  $("room").classList.remove("hidden");
  $("roomCodeDisplay").textContent = activeRoom.code;
  renderRoom(data.room);
  connectSocket();
}

function renderRoom(room) {
  roomState = room;
  const players = room.players || [];
  const first = players[0];
  const second = players[1];
  $("playerOne").textContent = first ? first.nickname : "等待中";
  $("statusOne").textContent = first ? (first.connected ? "在线" : "连接中 / 暂离") : "未连接";
  $("statusOne").classList.toggle("online", Boolean(first && first.connected));
  $("playerTwo").textContent = second ? second.nickname : "等待好友加入";
  $("statusTwo").textContent = second ? (second.connected ? "在线" : "连接中 / 暂离") : "空位";
  $("statusTwo").classList.toggle("online", Boolean(second && second.connected));

  const ready = players.length === 2;
  const isHost = Boolean(first && first.player_id === activeRoom?.playerId);
  $("roomTitle").textContent = room.game_started ? "正在进行喵喵对决" : (ready ? "房间已准备就绪" : "等待好友加入");
  $("readyMessage").textContent = ready
    ? (room.game_started ? "对局已经开始。" : "两位玩家已加入，房主可以开始游戏！")
    : "把邀请码发给朋友，等 TA 加入吧！";
  $("startGameBtn").classList.toggle("hidden", !isHost || !ready || room.game_started);
  $("startGameBtn").disabled = !players.every(p => p.connected);
  $("roomLobby").classList.toggle("hidden", Boolean(room.game_started));
  $("gameView").classList.toggle("hidden", !room.game_started);

  if (room.game_started) {
    $("connectionBadge").textContent = "对局中";
    $("connectionBadge").classList.add("online");
  }
}

function connectSocket() {
  if (!activeRoom) return;
  if (reconnectTimer) clearTimeout(reconnectTimer);
  const protocol = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${protocol}//${location.host}/ws/${activeRoom.code}?token=${encodeURIComponent(activeRoom.token)}`);
  socket = ws;

  ws.addEventListener("open", () => {
    if (socket !== ws) return;
    $("connectionBadge").textContent = "已连接";
    $("connectionBadge").classList.add("online");
    ws.send(JSON.stringify({ type: "ping" }));
  });
  ws.addEventListener("message", (event) => {
    if (socket !== ws) return;
    let data;
    try { data = JSON.parse(event.data); } catch { return; }
    if (data.type === "room_state") renderRoom(data.room);
    if (data.type === "game_state") {
      if (data.room) renderRoom(data.room);
      gameState = data.game;
      events = data.events || events;
      if (gameState) renderGame();
    }
    if (data.type === "action_error") showActionMessage(data.message, true);
    if (data.type === "action_result") showActionMessage("");
  });
  ws.addEventListener("close", () => {
    if (socket !== ws || !activeRoom) return;
    $("connectionBadge").textContent = "连接中断，正在重连…";
    $("connectionBadge").classList.remove("online");
    reconnectTimer = setTimeout(() => {
      if (activeRoom) connectSocket();
    }, 2200);
  });
  ws.addEventListener("error", () => {
    $("connectionBadge").textContent = "连接异常";
  });
}

function sendAction(type, extra = {}) {
  if (!socket || socket.readyState !== WebSocket.OPEN) {
    showActionMessage("连接尚未建立，请稍后重试", true);
    return;
  }
  socket.send(JSON.stringify({ type, ...extra }));
}

function currentPlayer() {
  return gameState?.players?.find(p => p.player_id === gameState.current_player_id);
}
function opponentPlayer() {
  return gameState?.players?.find(p => p.player_id !== gameState.your_player_id);
}
function isMyTurn() {
  return Boolean(gameState && gameState.current_player_id === gameState.your_player_id);
}
function myHand() { return gameState?.your_hand || []; }

function cupPoints(cup) {
  if (!cup.placed_card) return 0;
  if (cup.score_override !== null && cup.score_override !== undefined) return cup.score_override;
  const card = cup.placed_card;
  const value = card.value || 0;
  const gridColor = cup.color === "white" ? "normal" : cup.color;
  if (gridColor === "normal") return value;
  if (gridColor === card.color) return value * 2;
  return 0;
}

function renderGame() {
  if (!gameState) return;
  const me = gameState.players.find(p => p.player_id === gameState.your_player_id);
  const other = opponentPlayer();
  const active = currentPlayer();
  const myTurn = isMyTurn();
  const phase = gameState.phase;
  const waitingVeto = gameState.pending_action?.target_id === gameState.your_player_id;
  const myChoice = gameState.your_pending_choice;

  $("turnLabel").textContent = gameState.game_over
    ? "本局已结束"
    : (myTurn ? "轮到你行动" : `等待 ${active?.nickname || "对手"} 行动`);
  $("phaseBadge").textContent = phase === "function" ? "功能牌阶段" :
    phase === "number" ? "数字牌阶段" : "对局结束";
  $("opponentName").textContent = other?.nickname || "对手";
  $("opponentMeta").textContent = `手牌 ${gameState.opponent_hand_count ?? 0} 张`;
  $("selfName").textContent = me?.nickname || "你";
  $("selfMeta").textContent = `手牌 ${myHand().length} / 10 张`;
  $("handCount").textContent = `${myHand().length} 张`;
  $("opponentScore").textContent = gameState.scores?.[other?.player_id] ?? 0;
  $("selfScore").textContent = gameState.scores?.[gameState.your_player_id] ?? 0;
  $("numberDeckCount").textContent = gameState.number_deck_count ?? 0;
  $("functionDeckCount").textContent = gameState.function_deck_count ?? 0;
  $("discardCount").textContent = gameState.discard_count ?? 0;
  $("burnedCount").textContent = gameState.burned_count ?? 0;

  $("handHint").textContent = waitingVeto ? "对方正在等待你的否决响应" :
    myChoice ? "请完成当前功能牌的选择" :
    myTurn ? (phase === "function" ? "点击功能牌使用，或结束功能牌阶段" : "选择数字牌，再点击棋盘空格") :
    "等待对手行动";

  renderBoard();
  renderHand();
  renderPendingPanel();
  renderEventLog();

  const canAct = myTurn && !gameState.game_over && !gameState.pending_action && !myChoice;
  $("endFunctionBtn").classList.toggle("hidden", !(canAct && phase === "function"));
  $("endFunctionBtn").disabled = !canAct || phase !== "function";
  $("drawBtn").disabled = !(canAct && phase === "number");
  $("drawBtn").textContent = "摸一张数字牌并结束回合";

  if (gameState.game_over) {
    const winner = gameState.winner_id
      ? gameState.players.find(p => p.player_id === gameState.winner_id)?.nickname
      : null;
    $("gameOverPanel").classList.remove("hidden");
    $("gameOverPanel").textContent = winner
      ? `🏆 ${winner} 获胜！最终得分：${gameState.scores?.[gameState.players[0].player_id] ?? 0} : ${gameState.scores?.[gameState.players[1].player_id] ?? 0}`
      : `本局平局！最终得分：${gameState.scores?.[gameState.players[0].player_id] ?? 0} : ${gameState.scores?.[gameState.players[1].player_id] ?? 0}`;
  } else {
    $("gameOverPanel").classList.add("hidden");
  }
}

function renderBoard() {
  const board = $("cupBoard");
  board.replaceChildren();
  (gameState.cups || []).forEach(cup => {
    const button = document.createElement("button");
    button.className = "cup-slot";
    const canPlace = isMyTurn() && gameState.phase === "number" &&
      selectedNumberCardId && !cup.occupied && !gameState.pending_action &&
      !gameState.your_pending_choice && !gameState.game_over;
    if (canPlace) button.classList.add("selected-target");
    button.disabled = !canPlace;
    const color = COLOR_LABELS[cup.color] || cup.color;
    const index = document.createElement("span");
    index.className = "cup-index";
    index.textContent = `第 ${cup.index + 1} 格`;
    const colorEl = document.createElement("span");
    colorEl.className = "cup-color";
    colorEl.textContent = color;
    button.append(index, colorEl);

    if (cup.occupied && cup.placed_card) {
      const card = cup.placed_card;
      const placed = document.createElement("strong");
      placed.className = "placed-card";
      placed.textContent = card.kind === "number" ? `${card.value}` : card.name;
      if (card.color && COLOR_HEX[card.color]) placed.style.color = COLOR_HEX[card.color];
      const owner = gameState.players.find(p => p.player_id === cup.placed_by);
      const ownerEl = document.createElement("span");
      ownerEl.className = "cup-owner";
      ownerEl.textContent = owner?.nickname || "玩家";
      const points = document.createElement("span");
      points.className = "cup-points";
      points.textContent = `${cupPoints(cup)} 分`;
      button.append(placed, ownerEl, points);
      button.disabled = true;
    } else {
      const empty = document.createElement("span");
      empty.className = "cup-owner";
      empty.textContent = selectedNumberCardId ? "点击放置" : "空格";
      button.append(empty);
    }
    button.addEventListener("click", () => {
      if (!canPlace) return;
      sendAction("play_number", { card_instance_id: selectedNumberCardId, cup_index: cup.index });
      selectedNumberCardId = null;
    });
    board.append(button);
  });
}

function renderHand() {
  const container = $("handCards");
  container.replaceChildren();
  const hand = myHand();
  const myTurn = isMyTurn();
  hand.forEach(card => {
    const button = document.createElement("button");
    const isNumber = card.kind === "number";
    button.className = `game-card ${isNumber ? "number-card" : "function-card"}`;
    if (selectedNumberCardId === card.instance_id) button.classList.add("selected");
    if (isNumber && COLOR_HEX[card.color]) button.style.setProperty("--card-color", COLOR_HEX[card.color]);

    const value = document.createElement("span");
    value.className = "card-value";
    value.textContent = isNumber ? card.value : "🐾";
    if (isNumber && COLOR_HEX[card.color]) value.style.color = COLOR_HEX[card.color];
    const name = document.createElement("span");
    name.className = "card-name";
    name.textContent = card.name;
    const type = document.createElement("span");
    type.className = "card-type";
    type.textContent = isNumber ? `${COLOR_LABELS[card.color] || ""}数字牌` : "功能牌";
    button.append(value, name, type);

    const canUseFunction = myTurn && gameState.phase === "function" &&
      !gameState.pending_action && !gameState.your_pending_choice &&
      card.kind === "function" && card.effect_key !== "cancel_opponent_function" &&
      !gameState.game_over;
    const canSelectNumber = myTurn && gameState.phase === "number" &&
      !gameState.pending_action && !gameState.your_pending_choice &&
      isNumber && !gameState.game_over;
    button.disabled = !(canUseFunction || canSelectNumber);
    button.addEventListener("click", () => {
      if (canUseFunction) playFunctionCard(card);
      else if (canSelectNumber) {
        selectedNumberCardId = selectedNumberCardId === card.instance_id ? null : card.instance_id;
        renderBoard();
        renderHand();
      }
    });
    container.append(button);
  });
  if (!hand.length) {
    const empty = document.createElement("span");
    empty.className = "muted-text";
    empty.textContent = "当前没有手牌";
    container.append(empty);
  }
}

function playFunctionCard(card) {
  if (card.effect_key === "change_grid_to_another_color_or_normal") {
    showTargetPicker(card, "color");
  } else if (card.effect_key === "reduce_opponent_placed_cat_to_one_point" ||
             card.effect_key === "discard_card_from_any_occupied_cup") {
    showTargetPicker(card, "occupied");
  } else {
    sendAction("play_function", { card_instance_id: card.instance_id });
  }
}

function showTargetPicker(card, mode) {
  pendingTargetCard = card;
  const panel = $("pendingPanel");
  panel.classList.remove("hidden");
  panel.replaceChildren();
  const title = document.createElement("div");
  title.className = "pending-title";
  title.textContent = `使用「${card.name}」：请选择目标`;
  const desc = document.createElement("div");
  desc.className = "pending-desc";
  desc.textContent = mode === "color" ? "选择要改变颜色的格子和新颜色。" : "选择一个已经放置喵的格子。";
  const controls = document.createElement("div");
  controls.className = "pending-actions";

  const cupSelect = document.createElement("select");
  cupSelect.className = "text-input";
  cupSelect.style.maxWidth = "220px";
  (gameState.cups || []).filter(c => mode === "color" || c.occupied).forEach(cup => {
    if (mode === "occupied" && card.effect_key === "reduce_opponent_placed_cat_to_one_point" &&
        cup.placed_by === gameState.your_player_id) return;
    const option = document.createElement("option");
    option.value = String(cup.index);
    option.textContent = `第 ${cup.index + 1} 格 · ${COLOR_LABELS[cup.color] || cup.color}${cup.occupied ? "（已放置）" : "（空）"}`;
    cupSelect.append(option);
  });
  controls.append(cupSelect);

  let colorSelect = null;
  if (mode === "color") {
    colorSelect = document.createElement("select");
    colorSelect.className = "text-input";
    colorSelect.style.maxWidth = "180px";
    [["red","红色"],["blue","蓝色"],["green","绿色"],["yellow","黄色"],["normal","普通格"]].forEach(([value,label]) => {
      const option = document.createElement("option");
      option.value = value; option.textContent = label;
      colorSelect.append(option);
    });
    controls.append(colorSelect);
  }

  const confirm = document.createElement("button");
  confirm.className = "primary-btn";
  confirm.textContent = "确认使用";
  confirm.disabled = cupSelect.options.length === 0;
  confirm.addEventListener("click", () => {
    const params = { cup_index: Number(cupSelect.value) };
    if (colorSelect) params.new_color = colorSelect.value;
    sendAction("play_function", { card_instance_id: card.instance_id, params });
    pendingTargetCard = null;
    panel.classList.add("hidden");
  });
  const cancel = document.createElement("button");
  cancel.className = "secondary-btn";
  cancel.textContent = "取消";
  cancel.addEventListener("click", () => {
    pendingTargetCard = null;
    panel.classList.add("hidden");
    renderPendingPanel();
  });
  controls.append(confirm, cancel);
  panel.append(title, desc, controls);
}

function renderPendingPanel() {
  const panel = $("pendingPanel");
  if (pendingTargetCard) return;
  panel.replaceChildren();
  panel.classList.add("hidden");

  const pendingAction = gameState.pending_action;
  if (pendingAction && pendingAction.target_id === gameState.your_player_id) {
    panel.classList.remove("hidden");
    const title = document.createElement("div");
    title.className = "pending-title";
    title.textContent = `对方打出了「${pendingAction.card.name}」`;
    const desc = document.createElement("div");
    desc.className = "pending-desc";
    desc.textContent = "你可以使用手中的否决喵取消这张功能牌，也可以放弃响应。";
    const actions = document.createElement("div");
    actions.className = "pending-actions";
    const vetoCards = myHand().filter(c => c.effect_key === "cancel_opponent_function");
    vetoCards.forEach(card => {
      const button = document.createElement("button");
      button.className = "primary";
      button.textContent = `使用否决喵（${card.instance_id.slice(-3)}）`;
      button.addEventListener("click", () => sendAction("veto", { card_instance_id: card.instance_id }));
      actions.append(button);
    });
    const pass = document.createElement("button");
    pass.textContent = "放弃否决";
    pass.addEventListener("click", () => sendAction("pass_reaction"));
    actions.append(pass);
    panel.append(title, desc, actions);
    return;
  }

  const choice = gameState.your_pending_choice;
  if (choice) {
    panel.classList.remove("hidden");
    const title = document.createElement("div");
    title.className = "pending-title";
    title.textContent = choice.choice_type === "discard_own_one"
      ? "贪心喵：选择自己要丢弃的一张手牌"
      : "过河拆喵：选择对方展示的三张手牌之一丢弃";
    const desc = document.createElement("div");
    desc.className = "pending-desc";
    desc.textContent = "点击下方卡牌完成选择。";
    const actions = document.createElement("div");
    actions.className = "pending-actions";
    const sourceCards = choice.revealed_cards || myHand();
    const eligible = new Set(choice.eligible_card_ids || []);
    sourceCards.filter(card => eligible.has(card.instance_id)).forEach(card => {
      const button = document.createElement("button");
      button.textContent = card.name;
      button.addEventListener("click", () => sendAction("choose_discard", { card_instance_id: card.instance_id }));
      actions.append(button);
    });
    panel.append(title, desc, actions);
  }
}

function renderEventLog() {
  const container = $("eventLog");
  container.replaceChildren();
  [...events].reverse().forEach(event => {
    const row = document.createElement("div");
    row.className = "log-entry";
    const time = document.createElement("span");
    time.className = "log-time";
    time.textContent = event.time || "";
    const message = document.createElement("span");
    message.textContent = event.message || "";
    row.append(time, message);
    container.append(row);
  });
}

$("createBtn").addEventListener("click", async () => {
  if (!nickname()) return showMessage("请先输入昵称", true);
  $("createBtn").disabled = true;
  try {
    enterRoom(await api("/api/rooms", { nickname: nickname() }));
    showMessage("");
  } catch (error) {
    showMessage(error.message, true);
  } finally { $("createBtn").disabled = false; }
});

$("joinBtn").addEventListener("click", async () => {
  if (!nickname()) return showMessage("请先输入昵称", true);
  const code = $("roomCode").value.trim();
  if (!/^\d{6}$/.test(code)) return showMessage("请输入 6 位数字邀请码", true);
  $("joinBtn").disabled = true;
  try {
    enterRoom(await api(`/api/rooms/${code}/join`, { nickname: nickname() }));
    showMessage("");
  } catch (error) {
    showMessage(error.message, true);
  } finally { $("joinBtn").disabled = false; }
});

$("copyBtn").addEventListener("click", async () => {
  if (!activeRoom) return;
  try {
    await navigator.clipboard.writeText(activeRoom.code);
    $("copyBtn").textContent = "已复制 ✓";
    setTimeout(() => $("copyBtn").textContent = "复制邀请码", 1500);
  } catch {
    $("copyBtn").textContent = `邀请码：${activeRoom.code}`;
  }
});

$("startGameBtn").addEventListener("click", () => sendAction("start_game"));
$("endFunctionBtn").addEventListener("click", () => sendAction("end_function_phase"));
$("drawBtn").addEventListener("click", () => sendAction("draw_number"));

$("backBtn").addEventListener("click", () => {
  activeRoom = null;
  gameState = null;
  roomState = null;
  selectedNumberCardId = null;
  pendingTargetCard = null;
  if (reconnectTimer) clearTimeout(reconnectTimer);
  if (socket) socket.close();
  socket = null;
  $("room").classList.add("hidden");
  $("lobby").classList.remove("hidden");
});

$("roomCode").addEventListener("input", event => {
  event.target.value = event.target.value.replace(/\D/g, "").slice(0, 6);
});
