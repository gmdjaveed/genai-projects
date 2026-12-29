# Gradio + FastAPI + ASGI + Uvicorn Wiring Guide

> **Project Context:** `05_northstar_ops_agent` ([`../app/ui.py`](../app/ui.py))  
> **Purpose:** Plain-English, line-by-line guide explaining how **Gradio**, **FastAPI**, **ASGI**, and **Uvicorn** connect at **Startup Time** and **Click Time**, with Java web-stack equivalents and a minimal 30-line working example.  
> **Companion Doc:** See [`gradio_spa_sse_and_scaling_guide.md`](gradio_spa_sse_and_scaling_guide.md) for how Gradio handles browser SSE connections and ALB stickiness.

---

## 1. How the 4 Layers Fit Together (Java Mental Model)

Think of the UI container (`Dockerfile.ui`) as **4 nested layers**—an exact 1-to-1 match with Java's web stack:

| Python / AWS Piece | What It Actually Is | Exact Java / J2EE Equivalent | Separate Process? |
| :--- | :--- | :--- | :---: |
| **AWS ALB + ACM + WAFv2** | Edge Reverse Proxy, TLS 1.3 & Load Balancer | **Apache HTTP Server / Nginx** | **Yes** (AWS Public Subnets) |
| **`uvicorn`** | The **HTTP Web Server Engine** listening on `:7860` | **Tomcat / Netty** HTTP connector | **No — all 4 below run inside ONE Python process (`Dockerfile.ui`, like 1 Tomcat JVM)** |
| **`ASGI`** | *Asynchronous Server Gateway Interface* — the standard **contract/spec** between `uvicorn` and `FastAPI` | **Servlet API** (`HttpServlet`, `Filter`) | *(interface only — NOT a server)* |
| **`FastAPI`** | The **Web Framework** implementing ASGI + HTTP Filters (`@fastapi_app.middleware("http")`) | **Spring Boot / Spring MVC + Servlet `Filter`** | *(same Python process)* |
| **`Gradio`** | The **UI Component Framework** mounted inside FastAPI at `/` | **UI View Layer** (Vaadin / React SPA served by Spring) | *(same Python process)* |

### What Actually Runs Where (Edge LB vs. Single Container Process)

```mermaid
flowchart LR
    B["Browser\nHTTPS :443"] --> Edge["AWS ALB + ACM + WAFv2\n(Like Apache / Nginx)\nTLS 1.3 + Load Balancing"]

    Edge -->|"Plain HTTP :7860\n(Private VPC)"| Proc

    subgraph Proc["ONE Single Python Process inside ECS Container 2 (Like ONE Tomcat JVM)"]
        direction LR
        U["uvicorn\n(HTTP Engine :7860)"] -->|"calls via ASGI\ninterface"| FA["FastAPI\n+ Server-Timing\nFilter"] --> GR["Gradio ('/')\n+ on_send()"]
    end
```

---

## 2. Startup Time: Wrapping the "Nesting Dolls"

When you run `python -m app.ui`, Python executes the file top-to-bottom **once** to assemble the 3 layers inside each other. At startup, **event handlers (like `on_submit` or `on_send`) do NOT run yet**—`.click(...)` only *registers* them (just like `button.addActionListener(...)` in Java).

```mermaid
flowchart TD
    subgraph UVI["3. uvicorn.run(asgi_app, port=7860) — Outer Web Server (like Tomcat)"]
        direction TB
        subgraph FA["2. fastapi_app = FastAPI() — HTTP App + Middleware Filter (like Spring Boot)"]
            direction TB
            MW["@fastapi_app.middleware('http')\nattach_server_timing_header(request, call_next)\n(Runs BEFORE & AFTER every HTTP request)"]
            subgraph GR["1. demo = gr.Blocks() — Mounted at '/' via gr.mount_gradio_app()"]
                direction TB
                UI["Widgets: Textboxes, Dropdown, Chatbot, HITL Card, Live Trace"]
                WIRE["submit_btn.click(fn=on_submit, inputs=[...], outputs=[...])\n(Registers event listener — does NOT run yet!)"]
            end
            MW --> GR
        end
    end
```

---

## 3. Minimal 30-Line Example (2 Fields + 1 Submit Button)

This is the **exact same wiring** used in [`app/ui.py`](../app/ui.py), stripped down to 2 input fields:

```python
import gradio as gr
import uvicorn
from fastapi import FastAPI, Request

# 1. GRADIO LAYER: Define UI widgets + Python handler + click wiring
with gr.Blocks() as demo:
    name_box = gr.Textbox(label="Employee Name")
    days_box = gr.Number(label="PTO Days", value=2)
    submit_btn = gr.Button("Submit")
    result_box = gr.Textbox(label="Result", interactive=False)

    # Normal Python function: parameters match `inputs=[...]` in exact order
    def on_submit(name: str, days: float) -> str:
        return f"Submitted {int(days)} PTO days for {name}!"

    # Wiring: Click -> calls on_submit(name_box, days_box) -> writes return value to result_box
    submit_btn.click(
        fn=on_submit,
        inputs=[name_box, days_box],   # Passed as (name, days)
        outputs=[result_box],          # Return value goes into result_box
    )

# 2. FASTAPI (ASGI) LAYER: Wrap Gradio so we can add an HTTP Filter (Middleware)
fastapi_app = FastAPI()

@fastapi_app.middleware("http")
async def add_trace_header(request: Request, call_next):
    response = await call_next(request)            # Run Gradio / route first
    response.headers["Server-Timing"] = 'traceparent;desc="00-abc...-def...-01"'
    return response

# Mount Gradio inside FastAPI at "/" (returns an ASGI app)
asgi_app = gr.mount_gradio_app(fastapi_app, demo, path="/")

# 3. UVICORN LAYER: Start the HTTP server on port 7860
if __name__ == "__main__":
    uvicorn.run(asgi_app, host="127.0.0.1", port=7860)
```

---

## 4. Line-by-Line Plain-English Translation

| Exact Line of Code | What It Actually Does (Plain English) |
| :--- | :--- |
| `with gr.Blocks() as demo:` | Opens a blank web page container named `demo`. Every widget indented inside this block is placed onto that page. |
| `name_box = gr.Textbox(...)` | Creates an HTML input box on the page and assigns it to the Python variable `name_box`. |
| `def on_submit(name, days):` | Defines a normal Python function (nothing Gradio-specific). |
| `submit_btn.click(fn=on_submit, inputs=[name_box, days_box], outputs=[result_box])` | Tells Gradio: *"When the browser clicks `submit_btn`, grab the browser's current values from `name_box` and `days_box`, call `on_submit(name, days)`, and put the returned value back into `result_box`."* |
| `fastapi_app = FastAPI()` | Creates an empty web application (like `SpringApplication`) that speaks the ASGI interface. |
| `@fastapi_app.middleware("http")` | Tells FastAPI: *"Wrap EVERY incoming HTTP request with the function below (just like a Java Servlet `Filter`)."* |
| `response = await call_next(request)` | **The key line!** Passes the request inward to Gradio, waits (`await`) for Gradio + `on_submit` to finish, and hands back the HTTP `response`. *(Exact equivalent of `chain.doFilter(req, res)` in Java.)* |
| `response.headers["Server-Timing"] = ...` | Stamps our W3C trace header onto the `response` right before it leaves the server. |
| `asgi_app = gr.mount_gradio_app(fastapi_app, demo, path="/")` | Plugs the Gradio `demo` app into `fastapi_app` at URL `/` so all browser traffic goes through FastAPI's middleware first, then into Gradio. |
| `uvicorn.run(asgi_app, host="127.0.0.1", port=7860)` | Starts the web server (Tomcat) on port `7860` and hands it our wrapped `asgi_app`, which then listens for browser requests. |

---

## 5. Click Time: Following One Button Click End-to-End

When the user types `"Marcus"` and `2` in the browser and clicks **Submit**, follow steps **1 → 6**:

```mermaid
flowchart LR
    B["Browser\nname='Marcus', days=2\nClicks Submit"] -->|"1. HTTP POST :7860"| U["uvicorn\n(receives raw HTTP)"]
    U -->|"2. Calls ASGI app"| M1["add_trace_header()\nRuns BEFORE call_next()"]
    M1 -->|"3. await call_next(request)"| G["Gradio (mounted at '/')\nLooks up submit_btn.click wiring"]
    G -->|"4. Calls fn(name, days)"| F["on_submit('Marcus', 2)\nreturns 'Submitted 2 PTO days for Marcus!'"]
    F -->|"5. Gradio builds HTTP response\nfor result_box"| M2["add_trace_header()\nRuns AFTER call_next()\nSets Server-Timing header"]
    M2 -->|"6. HTTP 200 + header + JSON"| B2["Browser\nUpdates result_box!"]
```

### Sequence View (Browser → Uvicorn → FastAPI → Gradio → Python Handler)

```mermaid
sequenceDiagram
    actor Browser as User Browser
    participant Uvi as uvicorn (HTTP Server :7860)
    participant FA as FastAPI + Middleware (ASGI)
    participant GR as Gradio (Mounted at "/")
    participant PY as Python Handler on_submit()

    Browser->>Uvi: 1. Clicks Submit -> HTTP POST /gradio_api/... (["Marcus", 2])
    Uvi->>FA: 2. Translates raw HTTP into ASGI request
    Note over FA: 3. Middleware runs BEFORE handler -> await call_next(request)
    FA->>GR: 4. Forwards to mounted Gradio app (path="/")
    GR->>PY: 5. Calls on_submit("Marcus", 2)
    PY-->>GR: 6. Returns "Submitted 2 PTO days for Marcus!"
    GR-->>FA: 7. Packages JSON/SSE HTTP response
    Note over FA: 8. Middleware runs AFTER handler -> sets Server-Timing header
    FA-->>Uvi: 9. Returns ASGI HTTP response
    Uvi-->>Browser: 10. Sends HTTP 200 + Server-Timing -> Browser updates Result box
```

---

## 6. Why `await call_next(request)` Splits Middleware Into Before & After

```python
async def add_trace_header(request: Request, call_next):
    # <--- Anything written HERE runs BEFORE Gradio / on_submit
    response = await call_next(request)   # <--- Gradio + on_submit run HERE
    # <--- Anything written HERE runs AFTER Gradio / on_submit
    response.headers["Server-Timing"] = ...
    return response
```

Exact Java Servlet `Filter` equivalent:

```java
public void doFilter(ServletRequest req, ServletResponse res, FilterChain chain) {
    // Runs BEFORE controller
    chain.doFilter(req, res);   // === await call_next(request)
    // Runs AFTER controller
    ((HttpServletResponse) res).setHeader("Server-Timing", "...");
}
```

> [!NOTE]
> **Terminology Clarification ("Middleware" in J2EE vs. Web Frameworks):**
> - In **Enterprise / J2EE architecture**, *"middleware"* refers to separate integration/messaging brokers (**IBM MQ, TIBCO, Kafka, RabbitMQ, ESBs**).
> - In **modern web frameworks** (FastAPI, Django, Express.js, ASP.NET Core), *"middleware"* means an **in-process HTTP Request/Response Filter** sitting between the incoming HTTP request and your endpoint—equivalent to a **Java Servlet `Filter`** or **Spring `HandlerInterceptor`**. FastAPI itself is the web framework (like Spring Boot), and `@fastapi_app.middleware("http")` is its Servlet Filter hook.

### Why We Mount Gradio onto FastAPI Instead of Calling `demo.launch()`
* `demo.launch()` starts a hidden internal FastAPI + Uvicorn instance, which doesn't let you cleanly inject custom HTTP middleware.
* Mounting Gradio with `gr.mount_gradio_app(fastapi_app, demo, path="/")` gives us full control over HTTP response headers (`Server-Timing`) while still getting Gradio's automatic UI components, login screen (`auth=auth_fn`), and per-session `gr.State`.

---

## 7. Per-User State (`gr.State`), Scaling Limits & Inactivity Behavior

In [`app/ui.py`](../app/ui.py), each browser tab's session is held in `gr.State`:

```python
session_id_state = gr.State(generate_session_id("E-101"))
```

Think of **`gr.State`** as the exact Python equivalent of a **Java `HttpSession` attribute stored in Tomcat's RAM**:
* `generate_session_id("E-101")` is only the initial placeholder default; as soon as the page loads, `on_page_load()` overwrites it with a fresh unique `session_id` for the signed-in user (e.g., `ns-ops-e-102-<uuid>`).
* Gradio stores each tab's state in an in-memory Python `dict` (`session_hash -> value`) inside that ECS Fargate container.

### Capacity & Production Readiness
* **How many users it supports:** Each `gr.State` entry is only a few KB, so **1 ECS Fargate task (0.5 vCPU / 1 GB RAM)** easily holds **hundreds of active users' state** in RAM (and scales to a few thousand concurrent users with ECS Auto Scaling `1 -> 3+` tasks).
* **Why ALB Sticky Sessions (`lb_cookie`) are required:** Because `gr.State` lives in **local container RAM** (just like default non-replicated Tomcat `HttpSession`), multi-container ECS deployments must route a user back to the same container.
* **Production guidance:**
  * **Internal enterprise apps / admin portals / demos (dozens to low-thousands of users):** **Yes**, `gr.State` + ALB `lb_cookie` stickiness works well.
  * **Hyperscale / zero-downtime public production (100k–millions of users):** **No**—externalize state (Redis/DynamoDB) or swap Container 2 for a stateless **React/Next.js SPA on CloudFront** calling our unchanged AgentCore Runtime (Container 1).

### What Happens After Long Inactivity?

| Scenario | What Happens to `gr.State` (UI RAM) | What Happens to User Data & AI Memory? |
| :--- | :--- | :--- |
| **Short idle (e.g., 5–15 min, same ECS task alive)** | `gr.State` still holds the **same `session_id`**. | Even though AgentCore's microVM sleeps after **120s idle**, AgentCore spins up a fresh microVM for that same `session_id` and **reloads full chat history from STM (30-day TTL)** automatically. |
| **Long idle (hours), ECS task recycled/scaled-in, or browser refresh** | In-memory `gr.State` is **lost** (Gradio prompts a refresh or runs `on_page_load()`, minting a **new `session_id`** and clearing the chat window). | **Zero business data or LTM is lost:** DynamoDB preserves all PTO, expense, pending, and audit records, and AgentCore **LTM** (`/preferences/<actor>/`, `/facts/<actor>/`) automatically carries over into the new session. |
