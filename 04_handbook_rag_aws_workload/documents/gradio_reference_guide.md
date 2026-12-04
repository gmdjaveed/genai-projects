# Gradio UI Basics & Reference Guide — `04_handbook_rag_aws_workload`

> **Project Context:** `04_handbook_rag_aws_workload` (Northstar Cloud Employee Handbook RAG on Amazon ECS Fargate + ALB + Amazon Bedrock)
>
> **Purpose:** A practical reference guide explaining how **Gradio** works (mapped to Java/Spring Boot concepts), why we decouple the RAG business logic from the UI layer, how `server_name` and `server_port` switch cleanly between local PyCharm testing and AWS ECS Fargate + ALB, and security/architecture best practices.

---

## 1. What Is Gradio & Is It Still Used?

**Gradio** is an open-source Python framework for building interactive web UIs (and auto-generated REST/MCP endpoints) around Python functions—without writing HTML, CSS, or JavaScript.

* **Current Relevance:** Gradio remains widely used across Python AI engineering for internal RAG tools, interactive model/agent playgrounds, evaluation viewers, and rapid prototypes.
* **Where It Fits vs. Enterprise Backends:**
  * **Gradio** is ideal for human-facing AI interfaces, internal knowledge assistants, and quick visual inspection of retrieved chunks and citations.
  * For strict production microservice APIs, high-concurrency REST contracts, or enterprise SSO/RBAC gateways, teams typically pair AI logic with **FastAPI** (in Python) or **Spring Boot + Spring AI** (in Java).

### Java / Spring Boot Mental Model

| Gradio Concept | Plain-English Meaning | Java / Enterprise Equivalent |
| :--- | :--- | :--- |
| **`gr.Blocks`** | Container for custom multi-row/column layouts and explicit event bindings. | Like a view template + controller wiring actions to components. |
| **Components (`gr.Textbox`, `gr.Radio`, `gr.Slider`, `gr.Markdown`)** | Typed UI widgets that hold user inputs and render formatted outputs. | Like form input fields and server-rendered output panels. |
| **Event Listeners (`.click(...)`, `.submit(...)`)** | Binds a specific user action to a Python handler function (`run_rag_ui`), updating only targeted output components. | Like an AJAX/REST button handler (`onClick` $\rightarrow$ backend controller method), **not** a full-page rerun. |
| **`demo.launch(server_name, server_port)`** | Starts the embedded Uvicorn/FastAPI web server hosting the UI. | Like starting an embedded Tomcat/Netty server on `host:port`. |

---

## 2. Clean Architectural Separation (`app/ui.py` vs. `app/rag_service.py`)

In `03_handbook_rag_bedrock`, everything lived in a single `app.py` file. In **`04_handbook_rag_aws_workload`**, we split the UI from the RAG engine so both Gradio and `pytest` / `eval_judge.py` call the exact same Python functions:

```text
[Browser / ALB Traffic]
         │
         ▼
  [app/ui.py]  (Gradio `gr.Blocks` Presentation Layer)
    • Renders Mode radio ("Answer + Citations" vs. "Retrieved Chunks Only")
    • Renders `top_k` slider, question `Textbox`, and `Markdown` output
    • Calls `run_rag_ui(query, mode, top_k)`
         │
         ▼
  [app/rag_service.py]  (Pure Python RAG Business Logic — Zero Gradio Imports)
    ├── `retrieve_chunks(query, top_k)`        ──► Bedrock KB (`retrieve`)
    ├── `format_chunks_markdown(query, top_k)` ──► Debug chunk formatter
    └── `answer_with_citations(query, top_k)`  ──► Nova Micro (`converse`)
         ▲
         │ (Tested directly without launching a browser!)
  [tests/test_rag_unit.py, test_rag_integration.py, eval_judge.py]
```

---

## 3. Local PyCharm vs. AWS ECS Fargate + ALB Launch Settings

Gradio's `.launch(...)` parameters are controlled via environment variables (`app/config.py`) so the **exact same code** runs safely on your Windows laptop and inside an ECS Fargate container behind an Application Load Balancer:

| Setting | Local PyCharm / Windows | AWS ECS Fargate + ALB | Why It Matters |
| :--- | :--- | :--- | :--- |
| **`APP_HOST` (`server_name`)** | `127.0.0.1` | `0.0.0.0` | `127.0.0.1` restricts access to your local machine; `0.0.0.0` inside Docker lets the ALB Target Group reach port `7860`. |
| **`APP_PORT` (`server_port`)** | `7860` | `7860` | Must match `EXPOSE 7860` in `Dockerfile`, containerPort `7860` in ECS Task Definition, and ALB Target Group port `7860`. |
| **ALB Health Check Path** | N/A | `/` (HTTP `200`) | Gradio responds with `HTTP 200` on `/`, allowing the ALB to verify container health automatically. |

### Reference `app/ui.py` Pattern

```python
import gradio as gr
from app.config import load_settings
from app.rag_service import answer_with_citations, format_chunks_markdown


def run_rag_ui(query: str, mode: str, top_k: int) -> str:
    if mode == "Retrieved Chunks Only":
        return format_chunks_markdown(query, top_k)
    return answer_with_citations(query, top_k)


def build_app() -> gr.Blocks:
    settings = load_settings()

    with gr.Blocks(title="Northstar Cloud Handbook RAG") as demo:
        gr.Markdown(
            f"# Northstar Cloud Handbook Assistant\n"
            f"**Knowledge Base:** `{settings.kb_id}` | **Model:** `{settings.model_id}`"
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
                value=settings.num_results,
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
    settings = load_settings()
    app = build_app()
    app.launch(server_name=settings.app_host, server_port=settings.app_port)
```

---

## 4. Practical Tips & Security Guardrails

1. **No Built-In Enterprise Authentication by Default:**
   * An internet-facing ALB forwarding to Gradio exposes the UI directly without SSO/login unless you add authentication (`auth=...` in Gradio, ALB OIDC/Cognito auth, or IP CIDR restrictions).
   * In `04_handbook_rag_aws_workload`, we restrict the ALB Security Group ingress CIDR to your workstation IP (`<YOUR_PUBLIC_IP>/32`) and tear down with `terraform destroy` when finished.
2. **Keep Handler Functions Stateless:**
   * Avoid storing user-specific query state in global Python variables inside `ui.py`—if ECS scales to 2 tasks behind an ALB, requests can hit different containers.
3. **Use `gr.Markdown()` for Cited RAG Responses:**
   * `gr.Markdown()` renders headings (`### Answer`, `### Sources`), bold citations (`[1]`), and code-formatted S3 URIs cleanly out of the box.
4. **Never Hardcode `share=True` in Cloud Workloads:**
   * `demo.launch(share=True)` creates an external public tunnel via Gradio's proxy servers—never enable `share=True` in enterprise or AWS ALB deployments.