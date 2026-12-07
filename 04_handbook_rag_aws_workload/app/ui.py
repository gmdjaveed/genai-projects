"""Gradio web UI entrypoint for the Northstar Cloud Handbook RAG workload.

Launch locally from `04_handbook_rag_aws_workload/`:
    python -m app.ui

In Docker / ECS Fargate, set `APP_HOST=0.0.0.0` and `APP_PORT=7860` via task
environment variables (leave `AWS_PROFILE` unset so boto3 uses the ECS Task Role).
"""

import logging

import gradio as gr

from app.config import AppSettings, load_settings
from app.rag_service import answer_with_citations, format_chunks_markdown

MODE_ANSWER = "Answer + Citations"
MODE_CHUNKS = "Retrieved Chunks Only"

logger = logging.getLogger(__name__)


def run_rag_ui(
    query: str,
    mode: str,
    top_k: int,
    settings: AppSettings | None = None,
) -> str:
    """Dispatch UI submissions to either raw chunk inspection or cited answer generation."""
    resolved_k = int(top_k) if top_k else None
    if mode == MODE_CHUNKS:
        return format_chunks_markdown(query, top_k=resolved_k, settings=settings)
    return answer_with_citations(query, top_k=resolved_k, settings=settings)


def build_app(settings: AppSettings | None = None) -> gr.Blocks:
    """Create the Gradio interface for querying the Northstar Cloud handbook."""
    cfg = settings if settings is not None else load_settings()
    kb_display = cfg.kb_id or "(not configured)"
    auth_display = (
        f"Profile `{cfg.aws_profile}`"
        if cfg.aws_profile
        else "Default AWS Credential Chain (IAM Task Role)"
    )
    default_k = max(1, min(10, cfg.num_results))

    def _handle_submit(query: str, mode: str, top_k: int) -> str:
        return run_rag_ui(query, mode, top_k, settings=cfg)

    with gr.Blocks(title="Northstar Cloud Handbook RAG") as demo:
        gr.Markdown(
            f"# Northstar Cloud Handbook Assistant\n"
            f"**Knowledge Base:** `{kb_display}` | **Model:** `{cfg.model_id}` | "
            f"**Region:** `{cfg.aws_region}` | **Auth:** {auth_display}"
        )

        with gr.Row():
            mode_radio = gr.Radio(
                choices=[MODE_ANSWER, MODE_CHUNKS],
                value=MODE_ANSWER,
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
            fn=_handle_submit,
            inputs=[query_box, mode_radio, top_k_slider],
            outputs=[output_md],
        )
        query_box.submit(
            fn=_handle_submit,
            inputs=[query_box, mode_radio, top_k_slider],
            outputs=[output_md],
        )

    return demo


def main() -> None:
    """Configure structured logging and launch the Gradio server."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
    )
    cfg = load_settings()
    logger.info(
        "Starting Northstar Cloud Handbook RAG UI on %s:%d (region=%s, kb_id=%s)",
        cfg.app_host,
        cfg.app_port,
        cfg.aws_region,
        cfg.kb_id or "<unset>",
    )
    demo = build_app(cfg)
    demo.launch(server_name=cfg.app_host, server_port=cfg.app_port)


if __name__ == "__main__":
    main()
