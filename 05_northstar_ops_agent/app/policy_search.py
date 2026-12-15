"""Handbook policy search via Managed Bedrock Knowledge Base (with offline fallback)."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import boto3

from app.config import HANDBOOK_DIR, AppSettings, create_boto3_session
from app.models import PolicyChunk

logger = logging.getLogger(__name__)


def parse_bedrock_retrieve_response(response: dict[str, Any]) -> list[PolicyChunk]:
    """Parse ``bedrock-agent-runtime.retrieve()`` results into ``PolicyChunk`` list."""
    chunks: list[PolicyChunk] = []
    for item in response.get("retrievalResults", []):
        content = item.get("content", {}) or {}
        text = str(content.get("text", "")).strip()
        if not text:
            continue

        location = item.get("location", {}) or {}
        s3_uri = str((location.get("s3Location") or {}).get("uri", "")).strip()
        source_file = s3_uri.rsplit("/", 1)[-1] if s3_uri else "unknown_handbook_doc.md"
        score = round(float(item.get("score", 0.0) or 0.0), 4)
        chunks.append(
            PolicyChunk(
                source_uri=s3_uri or source_file,
                source_file=source_file,
                snippet=text,
                score=score,
            )
        )
    return chunks


def search_local_handbook(
    query: str,
    *,
    top_k: int = 3,
    handbook_dir: Path | None = None,
) -> list[PolicyChunk]:
    """Offline keyword-scored search over ``data/northstar_handbook/*.md`` for unit tests."""
    root = handbook_dir or HANDBOOK_DIR
    tokens = {
        tok
        for tok in re.findall(r"[a-z0-9]+", query.lower())
        if len(tok) >= 2 and tok not in {"the", "and", "for", "with", "what", "how", "can", "are"}
    }
    scored: list[tuple[float, PolicyChunk]] = []

    for md_path in sorted(root.glob("*.md")):
        raw = md_path.read_text(encoding="utf-8")
        sections = [sec.strip() for sec in re.split(r"\n(?=## )", raw) if sec.strip()]
        for section in sections:
            sec_lower = section.lower()
            hits = sum(1 for tok in tokens if tok in sec_lower)
            if hits == 0 and tokens:
                continue
            score = round(hits / max(1, len(tokens)), 4)
            scored.append(
                (
                    score,
                    PolicyChunk(
                        source_uri=f"local://{md_path.name}",
                        source_file=md_path.name,
                        snippet=section,
                        score=score,
                    ),
                )
            )

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [chunk for _, chunk in scored[: max(1, top_k)]]


class PolicySearchService:
    """Queries the dedicated ``05_*`` Managed Bedrock Knowledge Base (or local fallback)."""

    def __init__(
        self,
        settings: AppSettings,
        session: boto3.Session | None = None,
        *,
        use_local_fallback: bool = False,
        handbook_dir: Path | None = None,
    ) -> None:
        self.settings = settings
        self.use_local_fallback = use_local_fallback
        self.handbook_dir = handbook_dir or HANDBOOK_DIR
        self._client = None
        if not use_local_fallback and settings.has_bedrock_kb:
            boto_session = session or create_boto3_session(settings)
            self._client = boto_session.client(
                "bedrock-agent-runtime",
                region_name=settings.aws_region,
            )

    def search(self, query: str, top_k: int | None = None) -> list[PolicyChunk]:
        """Retrieve relevant Northstar Cloud handbook policy passages."""
        k = max(1, min(10, top_k or self.settings.bedrock_num_results))
        if self._client is not None and not self.use_local_fallback:
            response = self._client.retrieve(
                knowledgeBaseId=self.settings.bedrock_kb_id,
                retrievalQuery={"text": query},
                retrievalConfiguration={
                    "managedSearchConfiguration": {"numberOfResults": k}
                },
            )
            return parse_bedrock_retrieve_response(response)

        logger.info("Using local Markdown handbook fallback for query=%r", query)
        return search_local_handbook(query, top_k=k, handbook_dir=self.handbook_dir)
