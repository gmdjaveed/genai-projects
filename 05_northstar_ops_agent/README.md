# Northstar Cloud HR & Expense Operations Agent (`05_northstar_ops_agent`)

An enterprise **Agentic RAG + Operations Agent** built with **Strands Agents**, **Amazon Bedrock (`amazon.nova-lite-v1:0` + Managed Bedrock Knowledge Base)**, **Amazon Bedrock AgentCore (Runtime V2, STM + LTM Memory, MCP Gateway → Lambda, ADOT OpenTelemetry)**, **DynamoDB**, **Gradio on ECS Fargate**, and **Terraform**.

---

## Documentation Navigation

| Document | Purpose |
| :--- | :--- |
| **[`IMPLEMENTATION_PLAN.md`](IMPLEMENTATION_PLAN.md)** | **Start here to build, run, test, deploy & tear down** — single linear 6-step runbook (no jumping between files). |
| **[`DESIGN.md`](DESIGN.md)** | Architecture (HLD/LLD), DynamoDB ER diagram, payload/tool/MCP contracts, HITL state machine, IAM & cost design. |
| **[`infra/README.md`](infra/README.md)** | Terraform infrastructure reference (`.tf` file map, variables, Pass-1/Pass-2 toggles, outputs, cost & troubleshooting). |
| **[`documents/`](documents/)** | Deep-dive reference guides (IAM, MCP, Memory STM/LTM, ACM/ALB HTTPS, Gradio/SSE, End-to-End Traceability), **[`northstar_05_presentation.pptx`](documents/northstar_05_presentation.pptx)** / [`presentation_deck.md`](documents/presentation_deck.md), and **[`northstar_05_aws_cost_estimate.xlsx`](documents/northstar_05_aws_cost_estimate.xlsx)**. |

---

## Prerequisites

* **Tools:** `Terraform >= 1.6.0`, `AWS CLI v2`, `Python 3.13`, and **Docker Desktop** (with `buildx` for `linux/arm64` + `linux/amd64` container builds).
* **AWS CLI Profiles (`~/.aws/credentials`):** `[admin]` (non-root IaC/ECR admin) and `[genai-dev]` (`source_profile` for STS assumption of `northstar-ops-05-workload-role`).
* **Shared Virtual Environment:** `../.venv` (`python -m venv .venv` from `genai-projects/` if not yet created).

---

## Day-to-Day Local Dev & Test Cheatsheet

*(For full initial setup, Pass 1/Pass 2 Terraform deployment, and `$0` teardown, follow [`IMPLEMENTATION_PLAN.md`](IMPLEMENTATION_PLAN.md).)*

```bash
cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/05_northstar_ops_agent

# Reset all 5 DynamoDB tables back to fresh seed data (E-101..E-104)
unset AWS_PROFILE
../.venv/Scripts/python.exe scripts/seed_dynamodb.py --reset

# Terminal 1 — Start BedrockAgentCoreApp server (:8080)
unset AWS_PROFILE
../.venv/Scripts/python.exe -m app.agent_server

# Terminal 2 — Health-check agent & start Gradio UI (:7860)
curl -s http://127.0.0.1:8080/ping
unset AWS_PROFILE
../.venv/Scripts/python.exe -m app.ui

# Offline unit tests (< 8s, $0)
../.venv/Scripts/python.exe -m pytest -m "not integration" -v

# Live AWS integration tests & Golden Trajectory Eval Scorecard
unset AWS_PROFILE
../.venv/Scripts/python.exe -m pytest -m integration -v
../.venv/Scripts/python.exe tests/eval_trajectory.py
../.venv/Scripts/python.exe tests/eval_trajectory.py --with-judge
```
