"""知识库文档管理：上传入库、列表查询、删除。"""
from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import HTTPException, UploadFile

from .document_loader import DocumentLoader
from .embedding import embedding_service
from .milvus_client import MilvusManager
from .milvus_writer import MilvusWriter
from .parent_chunk_store import ParentChunkStore

UPLOAD_DIR = Path(__file__).resolve().parent.parent / "data" / "documents"
ALLOWED_SUFFIXES = (".pdf", ".docx", ".doc", ".xlsx", ".xls")
MAX_FILENAME_LENGTH = 120

loader = DocumentLoader()
parent_chunk_store = ParentChunkStore()
milvus_manager = MilvusManager()
milvus_writer = MilvusWriter(embedding_service=embedding_service, milvus_manager=milvus_manager)


def clean_filename(raw: str) -> str:
    """只保留文件名本身，拒绝路径穿越和会破坏 Milvus 过滤表达式的字符。"""
    name = Path((raw or "").replace("\\", "/")).name.strip()
    if not name or name in (".", ".."):
        raise HTTPException(status_code=400, detail="文件名无效")
    if len(name) > MAX_FILENAME_LENGTH:
        raise HTTPException(status_code=400, detail="文件名过长")
    if '"' in name or any(ch in name for ch in "\r\n\t"):
        raise HTTPException(status_code=400, detail="文件名包含非法字符")
    return name


def _remove_bm25_stats_for_filename(filename: str) -> None:
    """删除 Milvus 分块前，先把对应文本从 BM25 统计中扣减。"""
    rows = milvus_manager.query_all(
        filter_expr=f'filename == "{filename}"',
        output_fields=["text"],
    )
    embedding_service.increment_remove_documents([r.get("text") or "" for r in rows])


def knowledge_status() -> dict:
    """本地知识库是否可用及文档数量。"""
    try:
        milvus_manager.init_collection()
        rows = milvus_manager.query(
            output_fields=["filename"],
            limit=10000,
            consistency_level="Strong",
        )
        return {
            "available": True,
            "document_count": len({row.get("filename", "") for row in rows if row.get("filename")}),
        }
    except Exception as exc:
        return {"available": False, "detail": f"知识库不可用：{exc}"}


async def list_documents() -> dict:
    try:
        milvus_manager.init_collection()
        rows = milvus_manager.query(
            output_fields=["filename", "file_type"],
            limit=10000,
            consistency_level="Strong",
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"知识库不可用：{exc}")

    stats: dict[str, dict] = {}
    for row in rows:
        name = row.get("filename", "")
        if not name:
            continue
        entry = stats.setdefault(
            name,
            {"filename": name, "file_type": row.get("file_type", ""), "chunk_count": 0},
        )
        entry["chunk_count"] += 1
    return {"documents": sorted(stats.values(), key=lambda item: item["filename"])}


async def upload_document(file: UploadFile) -> dict:
    filename = clean_filename(file.filename or "")
    if not filename.lower().endswith(ALLOWED_SUFFIXES):
        raise HTTPException(status_code=400, detail="仅支持 PDF、Word 和 Excel 文档")

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="文件内容为空")

    def _ingest() -> tuple[int, int]:
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        milvus_manager.init_collection()

        # 同名文件重新上传时先清理旧数据，避免重复分块
        try:
            _remove_bm25_stats_for_filename(filename)
        except Exception:
            pass
        try:
            milvus_manager.delete(f'filename == "{filename}"')
        except Exception:
            pass
        try:
            parent_chunk_store.delete_by_filename(filename)
        except Exception:
            pass

        file_path = UPLOAD_DIR / filename
        file_path.write_bytes(content)

        new_docs = loader.load_document(str(file_path), filename)
        if not new_docs:
            raise ValueError("未能从文档中提取内容")

        parent_docs = [doc for doc in new_docs if int(doc.get("chunk_level", 0) or 0) in (1, 2)]
        leaf_docs = [doc for doc in new_docs if int(doc.get("chunk_level", 0) or 0) == 3]
        if not leaf_docs:
            raise ValueError("未生成可检索叶子分块")

        parent_chunk_store.upsert_documents(parent_docs)
        milvus_writer.write_documents(leaf_docs)
        return len(leaf_docs), len(parent_docs)

    try:
        leaf_count, parent_count = await asyncio.to_thread(_ingest)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"文档入库失败：{exc}")

    return {
        "filename": filename,
        "chunks_processed": leaf_count,
        "message": f"已入库 {filename}：叶子分块 {leaf_count} 个，父级分块 {parent_count} 个",
    }


async def delete_document(filename: str) -> dict:
    name = clean_filename(filename)
    try:
        milvus_manager.init_collection()
        _remove_bm25_stats_for_filename(name)
        milvus_manager.delete(f'filename == "{name}"')
        parent_chunk_store.delete_by_filename(name)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"删除文档失败：{exc}")
    return {"filename": name, "message": "已删除该文档的向量数据（本地文件保留）"}
