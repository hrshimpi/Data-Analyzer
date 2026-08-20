from __future__ import annotations
import logging
import uuid

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from models.db import Document, DocumentChunk, DocumentStatus
from services import gemini

logger = logging.getLogger(__name__)

DEFAULT_TOP_K = 5


async def _has_any_documents(db: AsyncSession, user_id: uuid.UUID, dataset_id: uuid.UUID) -> bool:
    """Cheap existence check so a dataset with no supporting documents never
    pays for a query-embedding API call it can't use — the fallback the
    prompt asks for ("skip retrieval entirely rather than wasting a call").
    """
    stmt = select(
        exists().where(
            Document.user_id == user_id,
            Document.status == DocumentStatus.READY,
            (Document.dataset_id == dataset_id) | (Document.dataset_id.is_(None)),
        )
    )
    result = await db.execute(stmt)
    return bool(result.scalar())


async def retrieve_relevant_chunks(
    db: AsyncSession,
    user_id: uuid.UUID,
    dataset_id: uuid.UUID,
    query: str,
    top_k: int = DEFAULT_TOP_K,
) -> list[DocumentChunk]:
    """Top-k DocumentChunk rows most similar to `query`, scoped to this
    user's ready documents — either scoped to the current dataset or
    general-purpose (dataset_id IS NULL on the document). Each returned
    chunk has `.document` eagerly loaded so callers can read
    `chunk.document.filename` for citation without a lazy-load round trip
    (plain attribute access on an async-loaded ORM object would otherwise
    risk a MissingGreenlet error outside an awaited context).

    Returns [] without calling the embedding API at all if this user/
    dataset scope has no ready documents — the fallback that keeps a
    document-less dataset's /analyze behavior identical to before this
    feature existed.
    """
    if not await _has_any_documents(db, user_id, dataset_id):
        return []

    query_vector = await gemini.generate_embedding(query, task_type="RETRIEVAL_QUERY")

    stmt = (
        select(DocumentChunk)
        .join(Document, DocumentChunk.document_id == Document.id)
        .where(
            Document.user_id == user_id,
            Document.status == DocumentStatus.READY,
            (Document.dataset_id == dataset_id) | (Document.dataset_id.is_(None)),
            DocumentChunk.embedding.isnot(None),
        )
        .options(selectinload(DocumentChunk.document))
        .order_by(DocumentChunk.embedding.cosine_distance(query_vector))
        .limit(top_k)
    )
    result = await db.execute(stmt)
    chunks = list(result.scalars().all())
    logger.info("Retrieved %d chunk(s) for query scoped to dataset %s", len(chunks), dataset_id)
    return chunks


def format_context_block(chunks: list[DocumentChunk]) -> str:
    """Plain-text block for injection into the Gemini analysis prompt —
    each chunk labeled with its source filename so the model can (and is
    asked to) attribute what it uses."""
    parts = [f"[{c.document.filename}]: {c.content}" for c in chunks]
    return "\n\n".join(parts)
