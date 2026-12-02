"""
Northstar Cloud Handbook RAG Assistant (Gradio + Amazon Bedrock)
===============================================================

What this app does:
  1. Loads environment settings from `.env` (AWS region, profile, Knowledge Base ID,
     model ID/ARN, and default number of retrieved chunks).
  2. Queries an Amazon Bedrock **Managed Knowledge Base** (`5YJIMOSHGB`) using
     `bedrock-agent-runtime.retrieve(...)` with `managedSearchConfiguration`
     (which is required for managed knowledge bases rather than classic vector
     search or `RetrieveAndGenerate`).
  3. Supports two modes in the Gradio UI:
     - **Retrieved Chunks Only**: Shows raw matching handbook passages and source URIs.
     - **Answer + Citations**: Sends retrieved passages to Amazon Bedrock
       (`bedrock-runtime.converse(...)`, defaulting to `amazon.nova-micro-v1:0`)
       and formats an answer grounded in those snippets with source citations.

Expected `.env` keys (keep `.env` out of Git):
  - `AWS_REGION` (default: `us-east-1`)
  - `AWS_PROFILE` (optional CLI profile name, e.g., `genai-dev`)
  - `BEDROCK_KB_ID` (e.g., `5YJIMOSHGB`)
  - `BEDROCK_MODEL_ARN` or `BEDROCK_MODEL_ID` (default: `amazon.nova-micro-v1:0`)
  - `BEDROCK_NUM_RESULTS` (default: `5`)
  - `BEDROCK_USER_ID` (optional user ID if your KB uses `User ID from request`)
"""

import os
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv
import gradio as gr

# Load `.env` next to `app.py` first so running from any folder picks up project settings.
APP_DIR = Path(__file__).resolve().parent
ENV_PATH = APP_DIR / ".env"
if ENV_PATH.exists():
    load_dotenv(dotenv_path=ENV_PATH, override=False)
else:
    load_dotenv(override=False)

# Safe fallback defaults so the app is clear and predictable during local development.
DEFAULT_REGION = "us-east-1"
DEFAULT_KB_ID = "5YJIMOSHGB"
DEFAULT_MODEL_ID_OR_ARN = "amazon.nova-micro-v1:0"
DEFAULT_NUM_RESULTS = 5


def _get_int_env(name: str, default: int) -> int:
    """Read a positive integer from an environment variable, falling back to `default`."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
        return value if value > 0 else default
    except ValueError:
        return default


def _build_session() -> boto3.Session:
    """Create a boto3 session using `AWS_PROFILE` (if set) and `AWS_REGION`."""
    region = os.getenv("AWS_REGION", DEFAULT_REGION).strip() or DEFAULT_REGION
    profile = os.getenv("AWS_PROFILE", "").strip()
    if profile:
        return boto3.Session(profile_name=profile, region_name=region)
    return boto3.Session(region_name=region)


def _get_clients() -> tuple[Any, Any, str, str, int]:
    """
    Build and return Bedrock clients and resolved runtime configuration:
      - `agent_runtime`: queries the Knowledge Base (`retrieve`)
      - `bedrock_runtime`: calls the chat/generation model (`converse`)
      - `kb_id`, `model_ref`, `num_results`: runtime parameters from environment/defaults
    """
    session = _build_session()
    region = session.region_name or DEFAULT_REGION
    kb_id = os.getenv("BEDROCK_KB_ID", DEFAULT_KB_ID).strip() or DEFAULT_KB_ID
    model_ref = (
        os.getenv("BEDROCK_MODEL_ARN", "").strip()
        or os.getenv("BEDROCK_MODEL_ID", "").strip()
        or DEFAULT_MODEL_ID_OR_ARN
    )
    num_results = _get_int_env("BEDROCK_NUM_RESULTS", DEFAULT_NUM_RESULTS)

    agent_runtime = session.client("bedrock-agent-runtime", region_name=region)
    bedrock_runtime = session.client("bedrock-runtime", region_name=region)
    return agent_runtime, bedrock_runtime, kb_id, model_ref, num_results


def _extract_chunk_text(result: dict[str, Any]) -> str:
    """Pull readable passage text from a single Bedrock retrieval result item."""
    content = result.get("content") or {}
    if isinstance(content, dict) and content.get("text"):
        return str(content["text"]).strip()
    if result.get("text"):
        return str(result["text"]).strip()
    return ""


def _extract_source_uri(result: dict[str, Any], index: int) -> str:
    """Extract the best available source location (S3 URI, URL, or metadata) for citation."""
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


def retrieve_chunks(query: str, top_k: int | None = None) -> tuple[list[dict[str, Any]], str | None]:
    """
    Query the Bedrock Managed Knowledge Base for passages relevant to `query`.

    Returns `(chunks, error_message)`. On success, `error_message` is `None`.
    Managed knowledge bases require `managedSearchConfiguration` inside `retrieve`.
    """
    cleaned_query = (query or "").strip()
    if not cleaned_query:
        return [], "Please enter a question first."

    try:
        agent_runtime, _, kb_id, _, env_top_k = _get_clients()
        num_results = top_k if (top_k is not None and top_k > 0) else env_top_k

        request_kwargs: dict[str, Any] = {
            "knowledgeBaseId": kb_id,
            "retrievalQuery": {"text": cleaned_query},
            "retrievalConfiguration": {
                "managedSearchConfiguration": {
                    "numberOfResults": num_results,
                }
            },
        }

        # Include `userConfiguration` only when a user ID is explicitly provided.
        user_id = os.getenv("BEDROCK_USER_ID", "").strip()
        if user_id:
            request_kwargs["userConfiguration"] = {"userId": user_id}

        response = agent_runtime.retrieve(**request_kwargs)
        raw_results = response.get("retrievalResults", [])

        chunks: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_results, start=1):
            text = _extract_chunk_text(item)
            if not text:
                continue
            source_uri = _extract_source_uri(item, idx)
            score = item.get("score")
            chunks.append(
                {
                    "index": idx,
                    "text": text,
                    "source": source_uri,
                    "score": score,
                }
            )
        return chunks, None
    except (ClientError, BotoCoreError) as exc:
        return [], f"AWS Bedrock retrieval error: {exc}"
    except Exception as exc:
        return [], f"Unexpected error during retrieval: {exc}"


def format_chunks_markdown(query: str, top_k: int) -> str:
    """Format retrieved chunks as Markdown for the 'Retrieved Chunks Only' debug mode."""
    chunks, err = retrieve_chunks(query, top_k=top_k)
    if err:
        return f"**Error:** {err}"
    if not chunks:
        return "No relevant chunks were returned from the Knowledge Base for this query."

    lines: list[str] = [f"### Retrieved Chunks ({len(chunks)})\n"]
    for ch in chunks:
        score_str = f" | Score: `{ch['score']:.4f}`" if isinstance(ch["score"], (int, float)) else ""
        lines.append(f"**[{ch['index']}] `{ch['source']}`**{score_str}\n\n{ch['text']}\n\n---")
    return "\n".join(lines).rstrip("- \n")


def answer_with_citations(query: str, top_k: int) -> str:
    """
    Two-step RAG answer flow for Managed Knowledge Bases:
      1. Retrieve top handbook chunks via `retrieve_chunks`.
      2. Pass those chunks as grounding context to `bedrock_runtime.converse(...)`
         so the model answers from the handbook and cites snippet numbers `[1]`, `[2]`, etc.
    """
    chunks, err = retrieve_chunks(query, top_k=top_k)
    if err:
        return f"**Error:** {err}"
    if not chunks:
        return (
            "I could not find any matching passages in the Northstar Cloud handbook "
            "to answer that question."
        )

    context_blocks: list[str] = []
    source_map: list[str] = []
    for ch in chunks:
        label = f"[{ch['index']}]"
        source_map.append(f"- **{label}** `{ch['source']}`")
        context_blocks.append(
            f"Snippet {label} (Source: {ch['source']}):\n{ch['text']}"
        )

    context_text = "\n\n".join(context_blocks)
    system_prompt = (
        "You are an assistant answering questions about the Northstar Cloud employee handbook. "
        "Use ONLY the provided handbook snippets to answer. "
        "Cite snippet numbers like [1], [2] for claims drawn from those snippets. "
        "If the provided snippets do not contain enough information to answer accurately, "
        "state clearly that the information is not found in the handbook."
    )
    user_prompt = (
        f"Question:\n{(query or '').strip()}\n\n"
        f"Handbook Snippets:\n{context_text}"
    )

    try:
        _, bedrock_runtime, _, model_ref, _ = _get_clients()
        converse_response = bedrock_runtime.converse(
            modelId=model_ref,
            system=[{"text": system_prompt}],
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
        answer_text = "\n\n".join(answer_parts).strip() or "No answer text returned by model."

        citations_md = "### Sources\n" + "\n".join(source_map)
        return f"### Answer\n\n{answer_text}\n\n{citations_md}"
    except (ClientError, BotoCoreError) as exc:
        return f"**AWS Bedrock generation error:** {exc}"
    except Exception as exc:
        return f"**Unexpected error during generation:** {exc}"


def run_rag_ui(query: str, mode: str, top_k: int) -> str:
    """Dispatch UI submissions to either raw chunk inspection or cited answer generation."""
    if mode == "Retrieved Chunks Only":
        return format_chunks_markdown(query, top_k)
    return answer_with_citations(query, top_k)


def build_app() -> gr.Blocks:
    """Create the Gradio interface for querying the Northstar Cloud handbook."""
    kb_id_display = os.getenv("BEDROCK_KB_ID", DEFAULT_KB_ID).strip() or DEFAULT_KB_ID
    model_display = (
        os.getenv("BEDROCK_MODEL_ARN", "").strip()
        or os.getenv("BEDROCK_MODEL_ID", "").strip()
        or DEFAULT_MODEL_ID_OR_ARN
    )
    default_k = _get_int_env("BEDROCK_NUM_RESULTS", DEFAULT_NUM_RESULTS)

    with gr.Blocks(title="Northstar Cloud Handbook RAG") as demo:
        gr.Markdown(
            f"# Northstar Cloud Handbook Assistant\n"
            f"**Knowledge Base:** `{kb_id_display}` | **Model:** `{model_display}`"
        )

        with gr.Row():
            mode_radio = gr.Radio(
                choices=["Answer + Citations", "Retrieved Chunks Only"],
                value="Answer + Citations",
                label="Mode",
            )
            top_k_slider = gr.Slider(
                minimum=1,
                maximum=10,
                step=1,
                value=default_k,
                label="Number of Results (top_k)",
            )

        query_box = gr.Textbox(
            label="Ask a question about the Northstar Cloud handbook",
            placeholder="Example: What is the PTO carryover policy?",
            lines=2,
        )
        submit_btn = gr.Button("Submit", variant="primary")
        output_md = gr.Markdown()

        submit_btn.click(
            fn=run_rag_ui,
            inputs=[query_box, mode_radio, top_k_slider],
            outputs=[output_md],
        )
        query_box.submit(
            fn=run_rag_ui,
            inputs=[query_box, mode_radio, top_k_slider],
            outputs=[output_md],
        )

    return demo


if __name__ == "__main__":
    # Run locally on loopback only (`127.0.0.1:7860`) for safe local testing.
    app = build_app()
    app.launch(server_name="127.0.0.1", server_port=7860)