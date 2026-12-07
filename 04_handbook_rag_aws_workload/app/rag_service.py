"""Pure-Python Bedrock RAG service for the Northstar Cloud Handbook workload.

This module intentionally has zero Gradio imports so both the web UI (`app/ui.py`)
and automated tests/evaluations (`tests/`) execute the exact same retrieval and
generation logic.

Key Managed Knowledge Base runtime notes:
  - Amazon Bedrock Managed Knowledge Bases require `managedSearchConfiguration`
    inside `bedrock-agent-runtime.retrieve(...)` (requiring `boto3 >= 1.43.0`).
  - Answers are generated in a second step via `bedrock-runtime.converse(...)`
    with strict grounding and abstention instructions.
"""

import logging
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.config import AppSettings, load_settings

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "You are an assistant answering questions about the Northstar Cloud employee handbook. "
    "Use ONLY the provided handbook snippets to answer. "
    "Cite snippet numbers like [1], [2] for claims drawn from those snippets. "
    "If the provided snippets do not contain enough information to answer accurately, "
    "state clearly that the information is not found in the handbook."
)


def build_session(settings: AppSettings) -> boto3.Session:
    """Create a boto3 session using `aws_profile` locally or the default chain in ECS."""
    if settings.aws_profile:
        return boto3.Session(
            profile_name=settings.aws_profile,
            region_name=settings.aws_region,
        )
    return boto3.Session(region_name=settings.aws_region)


def get_bedrock_clients(settings: AppSettings) -> tuple[Any, Any]:
    """Build `(bedrock-agent-runtime, bedrock-runtime)` clients for the configured region."""
    session = build_session(settings)
    region = session.region_name or settings.aws_region
    agent_runtime = session.client("bedrock-agent-runtime", region_name=region)
    bedrock_runtime = session.client("bedrock-runtime", region_name=region)
    return agent_runtime, bedrock_runtime


def extract_chunk_text(result: dict[str, Any]) -> str:
    """Pull readable passage text from a single Bedrock retrieval result item."""
    content = result.get("content") or {}
    if isinstance(content, dict) and content.get("text"):
        return str(content["text"]).strip()
    if result.get("text"):
        return str(result["text"]).strip()
    return ""


def extract_source_uri(result: dict[str, Any], index: int) -> str:
    """Extract the best available source URI or metadata label for citations."""
    location = result.get("location") or {}
    s3_loc = location.get("s3Location") or {}
    if s3_loc.get("uri"):
        return str(s3_loc["uri"])
    web_loc = location.get("webLocation") or {}
    if web_loc.get("url"):
        return str(web_loc["url"])
    confluence_loc = location.get("confluenceLocation") or {}
    if confluence_loc.get("url"):
        return str(confluence_loc["url"])
    sharepoint_loc = location.get("sharePointLocation") or {}
    if sharepoint_loc.get("url"):
        return str(sharepoint_loc["url"])

    metadata = result.get("metadata") or {}
    if isinstance(metadata, dict):
        for key in ("x-amz-bedrock-kb-source-uri", "source", "uri"):
            if metadata.get(key):
                return str(metadata[key])

    return f"Source #{index}"


def retrieve_chunks(
    query: str,
    top_k: int | None = None,
    settings: AppSettings | None = None,
    agent_runtime: Any | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Query the Bedrock Managed Knowledge Base for passages relevant to `query`.

    Returns `(chunks, error_message)`. On success, `error_message` is `None`.
    Accepts optional `settings` and `agent_runtime` overrides for clean unit testing.
    """
    cleaned_query = (query or "").strip()
    if not cleaned_query:
        return [], "Please enter a question first."

    cfg = settings if settings is not None else load_settings()
    if not cfg.kb_id:
        return [], "BEDROCK_KB_ID is not configured. Set it in .env or environment variables."

    num_results = top_k if (top_k is not None and top_k > 0) else cfg.num_results

    try:
        client = (
            agent_runtime
            if agent_runtime is not None
            else get_bedrock_clients(cfg)[0]
        )

        request_kwargs: dict[str, Any] = {
            "knowledgeBaseId": cfg.kb_id,
            "retrievalQuery": {"text": cleaned_query},
            "retrievalConfiguration": {
                "managedSearchConfiguration": {
                    "numberOfResults": num_results,
                }
            },
        }
        if cfg.user_id:
            request_kwargs["userConfiguration"] = {"userId": cfg.user_id}

        logger.info(
            "Retrieving chunks from KB %s (top_k=%d)",
            cfg.kb_id,
            num_results,
        )
        response = client.retrieve(**request_kwargs)
        raw_results = response.get("retrievalResults", [])

        chunks: list[dict[str, Any]] = []
        for item in raw_results:
            text = extract_chunk_text(item)
            if not text:
                continue
            chunk_index = len(chunks) + 1
            source_uri = extract_source_uri(item, chunk_index)
            score = item.get("score")
            chunks.append(
                {
                    "index": chunk_index,
                    "text": text,
                    "source": source_uri,
                    "score": score,
                }
            )
        return chunks, None
    except (ClientError, BotoCoreError) as exc:
        logger.warning("AWS Bedrock retrieval error: %s", exc)
        return [], f"AWS Bedrock retrieval error: {exc}"
    except Exception as exc:
        logger.exception("Unexpected error during retrieval")
        return [], f"Unexpected error during retrieval: {exc}"


def format_chunks_markdown(
    query: str,
    top_k: int | None = None,
    settings: AppSettings | None = None,
    agent_runtime: Any | None = None,
) -> str:
    """Format retrieved chunks as Markdown for the 'Retrieved Chunks Only' debug mode."""
    chunks, err = retrieve_chunks(
        query,
        top_k=top_k,
        settings=settings,
        agent_runtime=agent_runtime,
    )
    if err:
        return f"**Error:** {err}"
    if not chunks:
        return "No relevant chunks were returned from the Knowledge Base for this query."

    lines: list[str] = [f"### Retrieved Chunks ({len(chunks)})\n"]
    for ch in chunks:
        score = ch.get("score")
        score_str = f" | Score: `{score:.4f}`" if isinstance(score, (int, float)) else ""
        lines.append(
            f"**[{ch['index']}] `{ch['source']}`**{score_str}\n\n{ch['text']}\n\n---"
        )
    return "\n".join(lines).rstrip("- \n")


def build_rag_prompts(
    query: str,
    chunks: list[dict[str, Any]],
) -> tuple[str, list[str]]:
    """Assemble the user prompt and Markdown source list from retrieved chunks."""
    context_blocks: list[str] = []
    source_map: list[str] = []
    for ch in chunks:
        label = f"[{ch['index']}]"
        source_map.append(f"- **{label}** `{ch['source']}`")
        context_blocks.append(
            f"Snippet {label} (Source: {ch['source']}):\n{ch['text']}"
        )

    context_text = "\n\n".join(context_blocks)
    user_prompt = (
        f"Question:\n{(query or '').strip()}\n\n"
        f"Handbook Snippets:\n{context_text}"
    )
    return user_prompt, source_map


def answer_with_citations(
    query: str,
    top_k: int | None = None,
    settings: AppSettings | None = None,
    agent_runtime: Any | None = None,
    bedrock_runtime: Any | None = None,
) -> str:
    """Two-step RAG answer flow for Managed Knowledge Bases.

    1. Retrieve top handbook chunks via `retrieve_chunks`.
    2. Send those numbered chunks to `bedrock-runtime.converse(...)` so the model
       answers strictly from the handbook and cites `[1]`, `[2]`, etc.
    """
    cfg = settings if settings is not None else load_settings()
    chunks, err = retrieve_chunks(
        query,
        top_k=top_k,
        settings=cfg,
        agent_runtime=agent_runtime,
    )
    if err:
        return f"**Error:** {err}"
    if not chunks:
        return (
            "I could not find any matching passages in the Northstar Cloud handbook "
            "to answer that question."
        )

    user_prompt, source_map = build_rag_prompts(query, chunks)

    try:
        runtime_client = (
            bedrock_runtime
            if bedrock_runtime is not None
            else get_bedrock_clients(cfg)[1]
        )
        logger.info("Generating grounded answer with model %s", cfg.model_id)
        converse_response = runtime_client.converse(
            modelId=cfg.model_id,
            system=[{"text": SYSTEM_PROMPT}],
            messages=[
                {
                    "role": "user",
                    "content": [{"text": user_prompt}],
                }
            ],
            inferenceConfig={
                "temperature": 0.2,
                "maxTokens": 800,
            },
        )

        output_message = (converse_response.get("output") or {}).get("message") or {}
        content_blocks = output_message.get("content") or []
        answer_parts = [
            str(block["text"]).strip()
            for block in content_blocks
            if isinstance(block, dict) and block.get("text")
        ]
        answer_text = (
            "\n\n".join(answer_parts).strip() or "No answer text returned by model."
        )

        citations_md = "### Sources\n" + "\n".join(source_map)
        return f"### Answer\n\n{answer_text}\n\n{citations_md}"
    except (ClientError, BotoCoreError) as exc:
        logger.warning("AWS Bedrock generation error: %s", exc)
        return f"**AWS Bedrock generation error:** {exc}"
    except Exception as exc:
        logger.exception("Unexpected error during generation")
        return f"**Unexpected error during generation:** {exc}"
