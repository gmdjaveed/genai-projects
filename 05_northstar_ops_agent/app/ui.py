"""Gradio Web UI for Northstar Cloud HR & Expense Operations Agent (Container 2).

Supports persona-aware multi-user login (``APP_DEMO_USERS``), live Agent Execution Trace,
Human-in-the-Loop (HITL) Approve/Reject confirmation cards, New Session for LTM testing,
and a scoped collapsible Live DynamoDB State Inspector.
"""

from __future__ import annotations

import json
import logging

import gradio as gr
import uvicorn
from fastapi import FastAPI, Request

from app.client import AgentClient, generate_session_id
from app.config import (
    DEMO_EMPLOYEE_CHOICES,
    AppSettings,
    resolve_user_persona,
)
from app.dynamodb_store import DynamoDBStore
from app.models import AgentResponse
from app.observability import format_server_timing_header, get_current_trace_context

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)


def _format_trace_markdown(resp: AgentResponse) -> str:
    if not resp.trace:
        return "_No tool or guardrail steps recorded for this turn._"
    lines = [
        "| # | Type | Tool / Step | Latency (ms) | Status | Detail |",
        "| :---: | :--- | :--- | :---: | :--- | :--- |",
    ]
    for s in resp.trace:
        detail = s.detail.replace("|", "\\|")
        lines.append(
            f"| {s.step} | `{s.type}` | `{s.name}` | {s.latency_ms} | `{s.status}` | {detail} |"
        )
    lines.append(
        f"\n**Model:** `{resp.metrics.model_id}` · "
        f"**Total Latency:** `{resp.metrics.total_latency_ms} ms` · "
        f"**Steps:** `{resp.metrics.steps}`"
    )
    if resp.metrics.trace_id or resp.metrics.xray_trace_id:
        lines.append(
            f"\n**OTel Trace ID:** `{resp.metrics.trace_id}` · "
            f"**X-Ray Trace ID:** `{resp.metrics.xray_trace_id}`"
        )
    return "\n".join(lines)


def _format_db_snapshot(store: DynamoDBStore, employee_id: str, is_admin: bool) -> str:
    try:
        snapshot = store.get_state_snapshot(employee_id=employee_id, is_admin=is_admin)
        return json.dumps(snapshot, indent=2, default=str)
    except Exception as exc:
        return json.dumps({"error": f"Failed to read DynamoDB state: {exc}"}, indent=2)


def build_ui(
    settings: AppSettings | None = None,
    client: AgentClient | None = None,
    store: DynamoDBStore | None = None,
) -> gr.Blocks:
    """Construct the Gradio ``Blocks`` UI."""
    cfg = settings or AppSettings.from_env()
    agent_client = client or AgentClient(cfg)
    db_store = store or DynamoDBStore(cfg)

    with gr.Blocks(title="Northstar Cloud HR & Expense Operations Agent") as demo:
        session_id_state = gr.State(generate_session_id("E-101"))
        is_admin_state = gr.State(True)
        pending_action_id_state = gr.State("")

        gr.Markdown(
            "# Northstar Cloud — HR & Expense Operations Agent\n"
            f"Mode: **`{cfg.app_mode.upper()}`** · Region: **`{cfg.aws_region}`** · "
            "Powered by **Strands Agents + Amazon Bedrock AgentCore (Runtime, STM+LTM Memory, MCP Gateway) + DynamoDB**"
        )

        with gr.Row():
            employee_dropdown = gr.Dropdown(
                choices=DEMO_EMPLOYEE_CHOICES,
                value="E-101",
                label="Active Employee Persona",
                interactive=True,
                scale=3,
            )
            session_badge = gr.Textbox(
                label="Session ID (AgentCore runtimeSessionId)",
                value="",
                interactive=False,
                scale=3,
            )
            new_session_btn = gr.Button("New Session (Test LTM)", variant="secondary", scale=1)

        user_banner = gr.Markdown("")

        with gr.Row():
            with gr.Column(scale=3):
                chatbot = gr.Chatbot(
                    label="Operations Agent Chat",
                    height=420,
                )
                with gr.Row():
                    prompt_box = gr.Textbox(
                        placeholder="Ask about handbook policies, check PTO/stipend, or submit a PTO/expense request...",
                        show_label=False,
                        scale=5,
                    )
                    send_btn = gr.Button("Send", variant="primary", scale=1)

                with gr.Row():
                    q1_btn = gr.Button("Policy: Home Office Stipend", size="sm")
                    q2_btn = gr.Button("Check My PTO & Stipend", size="sm")
                    q3_btn = gr.Button("Submit $180 Ergonomic Chair (HITL)", size="sm")
                    q4_btn = gr.Button("Test Non-Compliant $88 Meal", size="sm")

                with gr.Group(visible=False) as hitl_card:
                    gr.Markdown("### Human-in-the-Loop (HITL) Confirmation Required")
                    hitl_summary = gr.Markdown("")
                    hitl_payload_json = gr.Code(label="Staged Action Payload", language="json")
                    with gr.Row():
                        approve_btn = gr.Button("Approve & Commit", variant="primary")
                        reject_btn = gr.Button("Reject (No DB Write)", variant="stop")

            with gr.Column(scale=2):
                gr.Markdown("### Live Agent Execution Trace")
                trace_md = gr.Markdown("_Send a message to see live KB, MCP Gateway, Compliance & HITL trace steps._")

                with gr.Accordion("Live DynamoDB State Inspector", open=False):
                    refresh_db_btn = gr.Button("Refresh DynamoDB Snapshot", size="sm")
                    db_snapshot_code = gr.Code(label="DynamoDB Tables Snapshot", language="json")

        def on_page_load(request: gr.Request):
            username = getattr(request, "username", None)
            bound_emp, is_admin = resolve_user_persona(username)
            active_emp = bound_emp or "E-101"
            new_sid = generate_session_id(active_emp)
            if username:
                role_label = "Admin (all personas unlocked)" if is_admin else f"Locked to `{active_emp}`"
                banner = f"Signed in as **`{username}`** — {role_label}."
            else:
                banner = "Local unauthenticated mode — **Admin** (all personas unlocked)."
            snapshot = _format_db_snapshot(db_store, active_emp, is_admin)
            return (
                gr.update(value=active_emp, interactive=is_admin),
                new_sid,
                new_sid,
                is_admin,
                banner,
                snapshot,
            )

        def on_employee_change(emp_id: str, is_admin: bool):
            new_sid = generate_session_id(emp_id)
            snapshot = _format_db_snapshot(db_store, emp_id, is_admin)
            return (
                new_sid,
                new_sid,
                [],
                "",
                gr.update(visible=False),
                "",
                "",
                "_Switched employee persona and started a fresh session._",
                snapshot,
            )

        def on_new_session(emp_id: str):
            new_sid = generate_session_id(emp_id)
            return (
                new_sid,
                new_sid,
                [],
                "",
                gr.update(visible=False),
                "",
                "",
                f"_Started new session `{new_sid}` for `{emp_id}` (LTM preferences & facts carry over!)._",
            )

        def on_send(
            prompt: str,
            history: list[dict[str, str]],
            emp_id: str,
            session_id: str,
            is_admin: bool,
        ):
            text = (prompt or "").strip()
            if not text:
                return (
                    history,
                    "",
                    gr.update(),
                    gr.update(),
                    gr.update(),
                    "",
                    gr.update(),
                    gr.update(),
                )

            updated_history = [*history, {"role": "user", "content": text}]
            resp = agent_client.send_chat(
                session_id=session_id,
                employee_id=emp_id,
                prompt=text,
                is_admin=is_admin,
            )
            logger.info(
                "ui_chat_completed session_id=%s employee_id=%s status=%s trace_id=%s xray_trace_id=%s latency_ms=%s",
                session_id,
                emp_id,
                resp.status,
                resp.metrics.trace_id,
                resp.metrics.xray_trace_id,
                resp.metrics.total_latency_ms,
            )
            updated_history.append({"role": "assistant", "content": resp.reply})
            trace_text = _format_trace_markdown(resp)
            snapshot = _format_db_snapshot(db_store, emp_id, is_admin)

            if resp.status == "awaiting_confirmation" and resp.pending_action is not None:
                pa = resp.pending_action
                card_summary = (
                    f"**Action ID:** `{pa.action_id}` · **Tool:** `{pa.tool_name}`\n\n"
                    f"{pa.summary}"
                )
                return (
                    updated_history,
                    "",
                    gr.update(visible=True),
                    card_summary,
                    json.dumps(pa.payload, indent=2),
                    pa.action_id,
                    trace_text,
                    snapshot,
                )

            return (
                updated_history,
                "",
                gr.update(visible=False),
                "",
                "",
                "",
                trace_text,
                snapshot,
            )

        def on_hitl_decision(
            decision: str,
            action_id: str,
            history: list[dict[str, str]],
            emp_id: str,
            session_id: str,
            is_admin: bool,
        ):
            if not action_id:
                return history, gr.update(visible=False), "", "", "", gr.update(), gr.update()

            resp = agent_client.send_confirm(
                session_id=session_id,
                employee_id=emp_id,
                action_id=action_id,
                decision=decision,
                is_admin=is_admin,
            )
            logger.info(
                "ui_hitl_completed session_id=%s employee_id=%s action_id=%s decision=%s status=%s trace_id=%s xray_trace_id=%s",
                session_id,
                emp_id,
                action_id,
                decision,
                resp.status,
                resp.metrics.trace_id,
                resp.metrics.xray_trace_id,
            )
            updated_history = [
                *history,
                {"role": "user", "content": f"[HITL Decision: {decision} for {action_id}]"},
                {"role": "assistant", "content": resp.reply},
            ]
            trace_text = _format_trace_markdown(resp)
            snapshot = _format_db_snapshot(db_store, emp_id, is_admin)
            return (
                updated_history,
                gr.update(visible=False),
                "",
                "",
                "",
                trace_text,
                snapshot,
            )

        demo.load(
            fn=on_page_load,
            outputs=[
                employee_dropdown,
                session_id_state,
                session_badge,
                is_admin_state,
                user_banner,
                db_snapshot_code,
            ],
        )

        employee_dropdown.change(
            fn=on_employee_change,
            inputs=[employee_dropdown, is_admin_state],
            outputs=[
                session_id_state,
                session_badge,
                chatbot,
                pending_action_id_state,
                hitl_card,
                hitl_summary,
                hitl_payload_json,
                trace_md,
                db_snapshot_code,
            ],
        )

        new_session_btn.click(
            fn=on_new_session,
            inputs=[employee_dropdown],
            outputs=[
                session_id_state,
                session_badge,
                chatbot,
                pending_action_id_state,
                hitl_card,
                hitl_summary,
                hitl_payload_json,
                trace_md,
            ],
        )

        send_inputs = [prompt_box, chatbot, employee_dropdown, session_id_state, is_admin_state]
        send_outputs = [
            chatbot,
            prompt_box,
            hitl_card,
            hitl_summary,
            hitl_payload_json,
            pending_action_id_state,
            trace_md,
            db_snapshot_code,
        ]
        send_btn.click(fn=on_send, inputs=send_inputs, outputs=send_outputs)
        prompt_box.submit(fn=on_send, inputs=send_inputs, outputs=send_outputs)

        q1_btn.click(
            fn=lambda: "What is Northstar Cloud's home office stipend policy?",
            outputs=[prompt_box],
        )
        q2_btn.click(
            fn=lambda emp: f"Check my current PTO balance and home office stipend eligibility for {emp}.",
            inputs=[employee_dropdown],
            outputs=[prompt_box],
        )
        q3_btn.click(
            fn=lambda emp: (
                f"Submit a $180 ergonomic chair expense under home_office_stipend for {emp} "
                "with an itemized receipt from 2 days ago."
            ),
            inputs=[employee_dropdown],
            outputs=[prompt_box],
        )
        q4_btn.click(
            fn=lambda emp: (
                f"Can I submit an $88 travel meal expense for {emp} without a receipt from 5 days ago?"
            ),
            inputs=[employee_dropdown],
            outputs=[prompt_box],
        )

        hitl_outputs = [
            chatbot,
            hitl_card,
            hitl_summary,
            hitl_payload_json,
            pending_action_id_state,
            trace_md,
            db_snapshot_code,
        ]
        approve_btn.click(
            fn=lambda aid, h, e, s, a: on_hitl_decision("APPROVE", aid, h, e, s, a),
            inputs=[
                pending_action_id_state,
                chatbot,
                employee_dropdown,
                session_id_state,
                is_admin_state,
            ],
            outputs=hitl_outputs,
        )
        reject_btn.click(
            fn=lambda aid, h, e, s, a: on_hitl_decision("REJECT", aid, h, e, s, a),
            inputs=[
                pending_action_id_state,
                chatbot,
                employee_dropdown,
                session_id_state,
                is_admin_state,
            ],
            outputs=hitl_outputs,
        )

        refresh_db_btn.click(
            fn=lambda emp, is_adm: _format_db_snapshot(db_store, emp, is_adm),
            inputs=[employee_dropdown, is_admin_state],
            outputs=[db_snapshot_code],
        )

    return demo


def create_asgi_app(cfg: AppSettings) -> FastAPI:
    """Mount Gradio onto FastAPI with W3C ``Server-Timing`` trace response header middleware."""
    demo = build_ui(cfg)

    users_map = cfg.demo_users_map
    auth_fn = None
    if users_map:

        def _authenticate(username: str, password: str) -> bool:
            return users_map.get(username.strip().lower()) == password

        auth_fn = _authenticate
        logger.info("Persona-aware Gradio login enabled for users: %s", sorted(users_map.keys()))
    else:
        logger.info("APP_DEMO_USERS not set; running in unauthenticated local dev mode.")

    fastapi_app = FastAPI(title="Northstar Cloud Ops Agent UI")

    @fastapi_app.middleware("http")
    async def attach_server_timing_header(request: Request, call_next):
        response = await call_next(request)
        trace_ctx = get_current_trace_context()
        server_timing = format_server_timing_header(trace_ctx["traceparent"])
        if server_timing:
            response.headers["Server-Timing"] = server_timing
        return response

    return gr.mount_gradio_app(
        fastapi_app,
        demo,
        path="/",
        auth=auth_fn,
        auth_message="Sign in with your Northstar Cloud demo persona (maya, marcus, priya, devon, or admin).",
    )


def main() -> None:
    cfg = AppSettings.from_env()
    asgi_app = create_asgi_app(cfg)
    uvicorn.run(asgi_app, host=cfg.app_host, port=cfg.app_port)


if __name__ == "__main__":
    main()
