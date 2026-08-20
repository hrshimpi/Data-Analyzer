from __future__ import annotations
import uuid

from langchain_core.tools import BaseTool, tool
from sqlalchemy.ext.asyncio import AsyncSession

from models.dataset import sample_rows as parse_sample_rows
from services import dataset_service, retrieval_service, storage_service

_MAX_SAMPLE_ROWS = 50


def _format_stats_text(columns, summary) -> str:
    lines = []
    for col in columns:
        stats = summary.get(col.name)
        if stats is None:
            continue
        if col.type == "number":
            lines.append(
                f"- {col.name} (number): min={stats.min}, max={stats.max}, mean={stats.mean}, "
                f"median={stats.median}, stdDev={stats.std_dev}, nulls={stats.null_count}, total={stats.total_count}"
            )
        else:
            lines.append(
                f"- {col.name} (string): {stats.unique_count} unique values, "
                f"{stats.null_count} nulls, {stats.total_count} total"
            )
    return "Dataset columns and statistics:\n" + "\n".join(lines) if lines else "This dataset has no columns."


def _format_sample_rows_text(rows: list[dict]) -> str:
    if not rows:
        return "The dataset has no rows to sample."
    lines = []
    for i, row in enumerate(rows, start=1):
        pairs = ", ".join(f"{k}={v}" for k, v in row.items())
        lines.append(f"{i}. {pairs}")
    return f"Sample of {len(rows)} row(s) from the dataset:\n" + "\n".join(lines)


def build_tools_for_request(db: AsyncSession, user_id: str, dataset_id: str) -> list[BaseTool]:
    """Builds the tool instances available to the analyze node for one
    request, bound to this specific user/dataset via closures.

    user_id and dataset_id are deliberately closed over here rather than
    accepted as parameters on the tools themselves -- this is a security
    boundary, not a convenience: an LLM choosing to call a tool only ever
    supplies the arguments in that tool's schema (`query`, `n`), and
    user_id/dataset_id never appear there, so there's no prompt-injection
    path by which a malicious document chunk or crafted question could
    make the model ask for a different user's or dataset's data. `db` is
    accepted explicitly (not part of the prompt's literal signature) since
    all three tools need it and the caller already has a request-scoped
    session open -- cheaper than each tool opening its own.

    This factory itself is synchronous (it only builds closures); the
    actual DB/S3 work happens lazily inside each tool's async body, the
    first time the agent actually calls it.
    """

    @tool
    async def retrieve_context(query: str) -> str:
        """Search the user's supporting documents (PDF/TXT/Markdown) for
        passages relevant to a query, and return the matching excerpts
        labeled with their source filenames. Use this when the question
        might be explained by background context beyond the raw dataset
        (e.g. "why did X happen" rather than "what is the average of X").
        Returns a message saying none were found if the dataset has no
        supporting documents or nothing relevant matched -- that's a
        normal outcome, not an error."""
        chunks = await retrieval_service.retrieve_relevant_chunks(
            db, uuid.UUID(user_id), uuid.UUID(dataset_id), query
        )
        if not chunks:
            return "No relevant supporting documents were found for this query."
        return retrieval_service.format_context_block(chunks)

    @tool
    async def get_dataset_stats() -> str:
        """Get the dataset's column names, types, and precomputed
        statistics (min/max/mean/median/std-dev for numeric columns,
        unique/null counts for text columns). Use this to check whether a
        column you're considering referencing actually exists and what
        type it is, before relying on it in your analysis."""
        record = await dataset_service.get_dataset_record(db, dataset_id, uuid.UUID(user_id))
        if record is None:
            return "Dataset not found."
        columns, summary = dataset_service.schema_from_record(record)
        return _format_stats_text(columns, summary)

    @tool
    async def get_sample_rows(n: int = 5) -> str:
        """Get a small sample of actual rows from the dataset (real
        values, not statistics). Use this to see what the data actually
        looks like -- e.g. the real format of a date column or the
        typical values in a category column -- before making claims
        about it."""
        record = await dataset_service.get_dataset_record(db, dataset_id, uuid.UUID(user_id))
        if record is None:
            return "Dataset not found."
        capped_n = max(1, min(n, _MAX_SAMPLE_ROWS))
        raw_bytes = await storage_service.get_file(record.s3_key)
        rows = parse_sample_rows(record.filename, raw_bytes, capped_n)
        return _format_sample_rows_text(rows)

    return [retrieve_context, get_dataset_stats, get_sample_rows]
