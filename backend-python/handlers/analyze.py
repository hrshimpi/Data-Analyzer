from __future__ import annotations
import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from models.api import AnalyzeRequest, SourceCitation
from models.db import DocumentChunk, MessageRole, User
from services import analysis_engine, dataset_service, retrieval_service, thread_service
from services.auth_service import get_current_user
from utils.response import error, success
from utils.validation import validate_prompt

logger = logging.getLogger(__name__)
router = APIRouter()

_SNIPPET_LENGTH = 200


def _build_sources(chunks: list[DocumentChunk]) -> list[SourceCitation]:
    """One citation per unique source filename, keeping the snippet from
    the closest-matching chunk — chunks arrive ordered by similarity, so
    the first chunk seen for a given filename is already its best match."""
    seen: set[str] = set()
    sources: list[SourceCitation] = []
    for chunk in chunks:
        filename = chunk.document.filename
        if filename in seen:
            continue
        seen.add(filename)
        snippet = chunk.content[:_SNIPPET_LENGTH]
        if len(chunk.content) > _SNIPPET_LENGTH:
            snippet += "…"
        sources.append(SourceCitation(filename=filename, snippet=snippet))
    return sources


@router.post("/analyze")
async def analyze(
    request: Request,
    body: AnalyzeRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> JSONResponse:
    req_id = getattr(request.state, "request_id", None)
    try:
        prompt_err = validate_prompt(body.prompt)
        if prompt_err:
            return error(prompt_err, "VALIDATION_ERROR", req_id, 400)

        record = await dataset_service.get_dataset_record(db, body.file_id, current_user.id)
        if record is None:
            return error("Dataset not found. Please re-upload your file.", "NOT_FOUND", req_id, 404)

        if body.thread_id:
            thread = await thread_service.get_thread(db, body.thread_id, current_user.id)
            if thread is None:
                return error("Thread not found. Please start a new chat.", "NOT_FOUND", req_id, 404)
        else:
            thread = await thread_service.create_thread(db, current_user.id, record.id, title=record.filename)

        # Record the question before running the (slower, more failure-prone)
        # AI call, so it's never lost even if analysis fails downstream —
        # committed separately from the assistant's reply below.
        await thread_service.append_message(db, thread, MessageRole.USER, body.prompt)
        await db.commit()

        # Retrieval happens before either Gemini call below — the written
        # analysis gets the retrieved context injected, chart generation
        # never does (it only ever needs the dataset itself). Returns []
        # (no embedding API call made at all) when this dataset has no
        # supporting documents, so behavior is unchanged for datasets that
        # predate this feature.
        chunks = await retrieval_service.retrieve_relevant_chunks(db, current_user.id, record.id, body.prompt)
        retrieved_context = retrieval_service.format_context_block(chunks) if chunks else None
        sources = _build_sources(chunks)

        # Row-level data is needed here (chart generation samples actual
        # rows), so re-fetch the file from storage and re-parse it.
        dataset = await dataset_service.load_parsed_dataset(record)
        result = await analysis_engine.process_analysis(dataset, body.prompt, retrieved_context)

        chart_configs = {
            "charts": [c.model_dump(by_alias=True) for c in result.charts],
            "chartStatus": result.chart_status,
            "chartMessage": result.chart_message,
            "retryAttempts": result.retry_attempts,
            # Persisted alongside the chart metadata so a reloaded thread's
            # message history still shows which documents informed this
            # answer, not just the live response.
            "sources": [s.model_dump() for s in sources],
        }
        await thread_service.append_message(db, thread, MessageRole.ASSISTANT, result.insights, chart_configs)
        await db.commit()

        return success(
            result.model_copy(update={"thread_id": str(thread.id), "title": thread.title, "sources": sources})
        )

    except Exception as exc:
        logger.exception("Analysis failed")
        return error(str(exc), "INTERNAL_ERROR", req_id, 500)
