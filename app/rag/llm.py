"""统一的大模型工厂：直接连接接口地址，避免失效的系统代理导致请求失败。"""
import os

import httpx
from dotenv import load_dotenv
from langchain.chat_models import init_chat_model

load_dotenv()

API_KEY = os.getenv("ARK_API_KEY")
MODEL = os.getenv("MODEL")
BASE_URL = os.getenv("BASE_URL")

_http_client = httpx.Client(trust_env=False, timeout=httpx.Timeout(120.0, connect=10.0))
_http_async_client = httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(120.0, connect=10.0))


def create_model(model_name: str | None, temperature: float = 0.0):
    """返回 OpenAI 兼容的聊天模型；未配置密钥或模型名时返回 None。"""
    if not API_KEY or not model_name:
        return None
    return init_chat_model(
        model=model_name,
        model_provider="openai",
        api_key=API_KEY,
        base_url=BASE_URL,
        temperature=temperature,
        stream_usage=True,
        extra_body={"thinking": {"type": "disabled"}},
        http_client=_http_client,
        http_async_client=_http_async_client,
    )
