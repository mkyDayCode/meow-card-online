"""喵喵牌规则问答：本地 RAG 检索 + 流式回答（SSE）。"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import AsyncIterator

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from .llm import create_model
from .rag_pipeline import run_rag_graph
from .steps import set_rag_step_queue

load_dotenv()

HISTORY_PATH = Path(__file__).resolve().parent.parent / "data" / "ai_history.json"
HISTORY_LIMIT = 12

NO_CONTEXT_MESSAGE = (
    "知识库中暂时没有检索到与问题相关的内容，"
    "请先通过 /knowledge 页面上传喵喵牌规则文档。"
)
UNAVAILABLE_MESSAGE = (
    "知识库暂时不可用，请确认 Milvus 已启动，并且已经上传规则文档。"
)
NO_MODEL_MESSAGE = "尚未配置大模型，请在 .env 中设置 ARK_API_KEY、MODEL 和 BASE_URL。"

SYSTEM_PROMPT = (
    "你是《喵喵牌》桌游的规则助手。请只依据下面提供的规则片段回答问题，"
    "不要编造片段中没有的规则，也不参与对局结算。"
    "如果片段不足以回答，请直接说明知识库中没有相关规则。"
    "使用简体中文，回答简洁清晰。\n\n"
    "规则片段：\n{context}"
)

_model = None


def _get_model():
    global _model
    if _model is None:
        _model = create_model(os.getenv("MODEL"), temperature=0.3)
    return _model


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _chunk_text(chunk) -> str:
    content = getattr(chunk, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
        return "".join(parts)
    return ""


def _load_history(user_id: str, session_id: str) -> list[dict]:
    try:
        data = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    history = (data.get(user_id) or {}).get(session_id) or []
    return history[-HISTORY_LIMIT:]


def _save_history(user_id: str, session_id: str, history: list[dict]) -> None:
    try:
        data = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    data.setdefault(user_id, {})[session_id] = history[-HISTORY_LIMIT:]
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = HISTORY_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(HISTORY_PATH)


def _failure_message(trace: dict | None) -> str:
    meta = trace or {}
    if meta.get("retrieval_mode") == "failed":
        return UNAVAILABLE_MESSAGE
    return NO_CONTEXT_MESSAGE


async def stream_chat(question: str, user_id: str, session_id: str) -> AsyncIterator[str]:
    """先执行 RAG 检索，再流式生成回答，按既有 SSE 协议输出。"""
    queue: asyncio.Queue = asyncio.Queue()

    class _StepProxy:
        def put_nowait(self, step):
            queue.put_nowait({"type": "rag_step", "step": step})

    set_rag_step_queue(_StepProxy())
    retrieval_task = asyncio.create_task(asyncio.to_thread(run_rag_graph, question))
    try:
        # 检索在工作线程执行，期间持续把检索步骤推给前端
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=0.1)
            except asyncio.TimeoutError:
                if retrieval_task.done() and queue.empty():
                    break
                continue
            yield _sse(event)

        try:
            result = await retrieval_task
        except Exception as exc:
            yield _sse({"type": "content", "content": f"知识库检索失败：{exc}"})
            yield "data: [DONE]\n\n"
            return
    finally:
        set_rag_step_queue(None)

    docs = result.get("docs") or []
    trace = result.get("rag_trace")
    context = (result.get("context") or "").strip()

    if not docs or not context:
        yield _sse({"type": "content", "content": _failure_message(trace)})
        yield "data: [DONE]\n\n"
        return

    model = _get_model()
    if model is None:
        yield _sse({"type": "content", "content": NO_MODEL_MESSAGE})
        yield "data: [DONE]\n\n"
        return

    history = _load_history(user_id, session_id)
    messages = [SystemMessage(content=SYSTEM_PROMPT.format(context=context))]
    for item in history:
        cls = HumanMessage if item.get("role") == "user" else AIMessage
        messages.append(cls(content=item.get("content", "")))
    messages.append(HumanMessage(content=question))

    answer = ""
    try:
        async for chunk in model.astream(messages):
            text = _chunk_text(chunk)
            if not text:
                continue
            answer += text
            yield _sse({"type": "content", "content": text})
    except Exception as exc:
        yield _sse({"type": "content", "content": f"\n回答生成失败：{exc}"})

    if answer:
        history.extend([
            {"role": "user", "content": question},
            {"role": "assistant", "content": answer},
        ])
        try:
            _save_history(user_id, session_id, history)
        except OSError:
            pass

    if trace:
        yield _sse({"type": "trace", "rag_trace": trace})
    yield "data: [DONE]\n\n"
