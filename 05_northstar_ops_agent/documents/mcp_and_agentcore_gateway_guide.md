# Model Context Protocol (MCP) & Amazon Bedrock AgentCore Gateway — Reference Guide

> **Project Context:** `05_northstar_ops_agent` (Northstar Cloud HR & Expense Operations Agent on Amazon Bedrock AgentCore + Strands Agents + DynamoDB + ECS Fargate)  
> **Purpose:** A practical, architecture-first guide explaining **Model Context Protocol (MCP)** (mapped to Java/Enterprise concepts), why **Amazon Bedrock AgentCore Gateway** is used as a managed serverless MCP server, step-by-step configuration in `05_northstar_ops_agent` (`MCP → AWS Lambda → DynamoDB`), wire-level payloads, and troubleshooting guardrails.  
> **Companion Docs:** See [`../DESIGN.md`](../DESIGN.md), [`../IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md), [`../infra/lambda_gateway.tf`](../infra/lambda_gateway.tf), and [`../lambda/get_employee_record/handler.py`](../lambda/get_employee_record/handler.py).

---

## 1. What Is MCP & Why Does It Exist?

**Model Context Protocol (MCP)** is an open standard (built on **JSON-RPC 2.0** over Streamable HTTP or stdio) that standardizes how AI agents **discover** and **invoke** external tools, APIs, and data sources.

* **Without MCP (`N × M` problem):** Every agent framework (Strands, LangGraph, CrewAI, IDE assistants) has to write bespoke integration code, maintain duplicate schemas, and hold direct credentials for every backend database or microservice.
* **With MCP (`N + M` solution):** Backend teams publish governed tools once behind an **MCP Server**. Any MCP-compatible agent connects to that single endpoint and speaks two universal primitives:
  1. **`tools/list`** — Dynamically discovers tool names, descriptions, and JSON input schemas at runtime.
  2. **`tools/call`** — Invokes a tool with structured JSON arguments and receives a standardized JSON result.

### Java / Enterprise Architecture Mental Model

| MCP / AgentCore Concept | Plain-English Meaning | Java / Enterprise Equivalent |
| :--- | :--- | :--- |
| **MCP Protocol** | Open JSON-RPC contract between AI agents and external tool servers. | **JDBC / OpenAPI / gRPC** — decouples callers from backend implementations. |
| **MCP Client** (`Strands MCPClient`) | Client library inside the agent that calls `tools/list` and `tools/call`. | **Feign / RestClient / JDBC Driver** consuming a standardized contract. |
| **Amazon Bedrock AgentCore Gateway** | Fully managed, serverless AWS MCP server with built-in **IAM (SigV4)** or **JWT/OAuth** auth. | **API Gateway / Enterprise Integration Bus** purpose-built for AI agent tools. |
| **Gateway Target** (`hr-employee-directory`) | A backend integration registered behind the Gateway (Lambda, OpenAPI, Smithy, or another MCP server). | **Backend Microservice Route / Upstream Target** behind API Gateway. |
| **Inline Tool Schema (`tool_schema`)** | JSON Schema published by the Gateway so LLMs know what arguments a tool expects. | **OpenAPI / Swagger Schema** describing request parameters and required fields. |
| **`mcp-proxy-for-aws`** | Lightweight transport adapter that signs outbound MCP HTTP calls with **AWS SigV4**. | **AWS SDK Request Signer / Auth Interceptor** injecting signed auth headers. |

---

## 2. Architecture & End-to-End Flow (`MCP → Lambda → DynamoDB`)

### 2.1 Component & 3-Hop Least-Privilege IAM Chain

Instead of giving every AI agent direct read access to every enterprise database—or maintaining your own MCP server container—AgentCore Gateway enforces a strict **3-hop trust chain**:

```mermaid
flowchart LR
    Agent["Strands Agent<br/>(Local PyCharm OR AgentCore microVM)"]
    Proxy["MCPClient + mcp-proxy-for-aws<br/>(AWS SigV4 Streamable HTTP)"]
    GW["Bedrock AgentCore Gateway<br/>(Managed MCP Server, AWS_IAM)"]
    Lambda["AWS Lambda (Python 3.13)<br/>northstar-ops-05-get-employee-record"]
    DDB[("Amazon DynamoDB<br/>northstar-ops-05-employees")]

    Agent --> Proxy
    Proxy -->|"HTTPS /mcp<br/>(SigV4: bedrock-agentcore:InvokeGateway)"| GW
    GW -->|"Gateway IAM Role<br/>(lambda:InvokeFunction only)"| Lambda
    Lambda -->|"Lambda IAM Role<br/>(dynamodb:GetItem on employees only)"| DDB
```

### 2.2 Runtime Sequence: Dynamic Discovery (`tools/list`) & Execution (`tools/call`)

```mermaid
sequenceDiagram
    participant Strands as Strands Agent + MCPClient
    participant Nova as Bedrock (Nova Lite)
    participant GW as AgentCore Gateway (MCP)
    participant Lambda as AWS Lambda (handler.py)
    participant DDB as DynamoDB (employees)

    Note over Strands,GW: Phase 1 - Dynamic Tool Discovery (at turn start)
    Strands->>GW: POST /mcp (SigV4 signed) JSON-RPC tools/list
    GW-->>Strands: Tool catalog [hr-employee-directory___get_employee_record + input_schema]

    Note over Strands,Nova: Phase 2 - LLM Planning and MCP Tool Execution
    Strands->>Nova: Converse(prompt="Check stipend for E-101", tools=[local @tools + MCP tools])
    Nova-->>Strands: toolUse: hr-employee-directory___get_employee_record(employee_id="E-101")

    Strands->>GW: POST /mcp (SigV4 signed) JSON-RPC tools/call (employee_id="E-101")
    GW->>Lambda: InvokeFunction(event={"employee_id":"E-101"}, client_context.custom.bedrockAgentCoreToolName)
    Lambda->>DDB: GetItem(Key={"employee_id": "E-101"})
    DDB-->>Lambda: Raw DynamoDB item (Decimal fields)
    Lambda-->>GW: Enriched native JSON (days_since_hire=45, stipend_remaining=300.0)
    GW-->>Strands: MCP ToolResult JSON

    Strands->>Nova: toolResult (employee profile JSON)
    Nova-->>Strands: "Maya Lin (E-101) was hired 45 days ago and has $300.00 stipend remaining."
```

---

## 3. Step-by-Step Configuration in `05_northstar_ops_agent`

### Step 1 — Implement the Read-Only Lambda Backend (`lambda/get_employee_record/handler.py`)

When AgentCore Gateway invokes a Lambda target, it separates **tool arguments** from **MCP metadata**:

* **`event`** is a **flat JSON dict** containing *only* the arguments defined in `input_schema` (e.g., `{"employee_id": "E-101"}`). There is no API Gateway wrapper.
* **`context.client_context.custom`** carries Gateway metadata, including **`bedrockAgentCoreToolName`**, which AgentCore automatically prefixes with the target name and **three underscores (`___`)**:
  ```text
  hr-employee-directory___get_employee_record
  ```

In [`lambda/get_employee_record/handler.py`](../lambda/get_employee_record/handler.py):
1. `_extract_tool_name(context)` splits on `"___"` so the handler works cleanly both via AgentCore Gateway *and* via direct Lambda console/CLI test invokes.
2. `_get_employees_table()` reads the table name from the `EMPLOYEES_TABLE` environment variable and calls read-only `table.get_item(Key={"employee_id": employee_id})`.
3. `_to_native()` converts DynamoDB `Decimal` objects into standard JSON `int`/`float` types (critical—raw `Decimal` breaks JSON serialization!).
4. `_compute_derived_fields()` calculates deterministic HR fields (`days_since_hire`, `tenure_years`, `pto_annual_entitlement` 15 vs. 20 days, `home_office_stipend_remaining`, and `home_office_stipend_window_eligible`) so the LLM never has to do date math.

---

### Step 2 — Configure the 3-Hop Least-Privilege IAM Chain (`infra/iam.tf`)

Every role in [`infra/iam.tf`](../infra/iam.tf) gets strictly the minimum privilege required for its hop (plus `aws:SourceAccount` and `aws:SourceArn` confused-deputy conditions):

| Hop | IAM Role | Assumed By | Exact Permission & Resource Scope |
| :--- | :--- | :--- | :--- |
| **Hop 1 (Caller → Gateway)** | `northstar-ops-05-runtime-role` *(AWS)* and `northstar-ops-05-workload-role` *(Local STS)* | `bedrock-agentcore.amazonaws.com` / `genai-local-dev` | `bedrock-agentcore:InvokeGateway` on `aws_bedrockagentcore_gateway.ops.gateway_arn` |
| **Hop 2 (Gateway → Lambda)** | `northstar-ops-05-gateway-role` | `bedrock-agentcore.amazonaws.com` | `lambda:InvokeFunction` exclusively on `aws_lambda_function.get_employee_record.arn` |
| **Hop 3 (Lambda → DynamoDB)** | `northstar-ops-05-lambda-role` | `lambda.amazonaws.com` | **Read-only** `dynamodb:GetItem` exclusively on `aws_dynamodb_table.employees.arn` + CloudWatch Logs |

---

### Step 3 — Provision Lambda, Gateway & MCP Target in Terraform (`infra/lambda_gateway.tf`)

[`infra/lambda_gateway.tf`](../infra/lambda_gateway.tf) wires four Terraform resources together:

1. **`data "archive_file" "employee_record_lambda"`** — Zips `lambda/get_employee_record/handler.py` into `.terraform/get_employee_record.zip` (zero external pip dependencies—uses Lambda's built-in Python 3.13 + `boto3`).
2. **`aws_lambda_function.get_employee_record`** — Deploys the ZIP with `EMPLOYEES_TABLE = aws_dynamodb_table.employees.name`.
3. **`aws_bedrockagentcore_gateway.ops`** — Creates the managed MCP endpoint:
   ```hcl
   resource "aws_bedrockagentcore_gateway" "ops" {
     name            = "${var.project_prefix}-mcp-gateway"
     role_arn        = aws_iam_role.gateway.arn
     authorizer_type = "AWS_IAM" # SigV4 authentication (no static API keys)
     protocol_type   = "MCP"     # Exposes Streamable HTTP JSON-RPC MCP endpoint
   }
   ```
4. **`aws_bedrockagentcore_gateway_target.employee_record`** — Registers the Lambda behind the Gateway and publishes its MCP tool schema:
   ```hcl
   resource "aws_bedrockagentcore_gateway_target" "employee_record" {
     name               = "hr-employee-directory"
     gateway_identifier = aws_bedrockagentcore_gateway.ops.gateway_id

     credential_provider_configuration {
       gateway_iam_role {} # Required for Lambda targets; uses gateway's IAM role
     }

     target_configuration {
       mcp {
         lambda {
           lambda_arn = aws_lambda_function.get_employee_record.arn

           tool_schema {
             inline_payload {
               name        = "get_employee_record"
               description = "Look up a Northstar Cloud employee's HR profile, hire date, tenure, PTO entitlement & balance, and home office stipend usage/eligibility by employee_id (e.g., E-101)."

               input_schema {
                 type = "object"
                 property {
                   name        = "employee_id"
                   type        = "string"
                   description = "Employee ID such as E-101, E-102, E-103, or E-104"
                   required    = true
                 }
               }
             }
           }
         }
       }
     }
   }
   ```

After `terraform apply`, Terraform exports **`agentcore_gateway_url`** in [`infra/outputs.tf`](../infra/outputs.tf), which you set as `AGENTCORE_GATEWAY_URL` in your local `.env` (and Terraform automatically injects into `aws_bedrockagentcore_agent_runtime.ops` in Pass 2).

---

### Step 4 — Connect Strands Agents to the Gateway (`app/agent_service.py`)

Because the Gateway enforces `authorizer_type = "AWS_IAM"`, our Strands agent uses `mcp-proxy-for-aws` to sign every Streamable HTTP MCP call with AWS SigV4 using the active `boto3` credentials (local STS `northstar-05-workload` profile in PyCharm, or `runtime-role` inside AgentCore Runtime):

```python
from mcp_proxy_for_aws.client import aws_iam_streamablehttp_client
from strands import Agent
from strands.tools.mcp import MCPClient

def build_mcp_client(gateway_url: str, aws_region: str) -> MCPClient:
    return MCPClient(
        lambda: aws_iam_streamablehttp_client(
            endpoint=gateway_url,
            aws_region=aws_region,
            aws_service="bedrock-agentcore",  # Must match SigV4 service name!
        )
    )

# IMPORTANT: Keep the `with mcp_client:` context open while invoking `agent(...)`
# so the MCP session stays alive for both discovery (`list_tools_sync`) and execution (`tools/call`).
with build_mcp_client(settings.agentcore_gateway_url, settings.aws_region) as mcp_client:
    mcp_tools = mcp_client.list_tools_sync()
    agent = Agent(
        model=bedrock_model,
        system_prompt=SYSTEM_PROMPT,
        tools=[*local_strands_tools, *mcp_tools],
        session_manager=memory_session_manager,
    )
    response = agent(user_prompt)
```

> **Local-to-Cloud Parity:** Notice there is **zero branching** between local PyCharm and AWS AgentCore Runtime for MCP. Both environments talk to the exact same live `us-east-1` AgentCore Gateway URL over SigV4.

---

## 4. Design Decision: Local `@tool` vs. Remote MCP Gateway Tool

A common architecture interview question is: *"Why not put every tool behind MCP, or keep every tool local?"*

| Tool in `05_northstar_ops_agent` | Placement | Why This Placement Fits Best |
| :--- | :--- | :--- |
| **`get_employee_record`** | **AgentCore Gateway (MCP) → Lambda → DynamoDB** | Represents a **shared enterprise HR directory service** that multiple agents/teams may consume under central IAM governance, schema discovery, and read-only DB isolation. |
| **`search_handbook_policy`** | Local Strands `@tool` → **Managed Bedrock KB (`retrieve`)** | Direct first-party AWS SDK call (`bedrock-agent-runtime.retrieve`) with clean offline unit-test fallback. |
| **`check_expense_compliance`** | Local Strands `@tool` (Pure Python) | Pure deterministic policy rules—zero I/O, ~1 ms execution, reusable directly inside `submit_expense_claim` as a hard defense-in-depth guardrail. |
| **`submit_pto_request` / `submit_expense_claim`** | Local Strands `@tool` (HITL Gate) | Tightly coupled to the agent's session state, Live Trace capture, and `PendingAction` HITL pause-and-confirm workflow. |

---

## 5. Wire-Level Payload Reference

### 1. Lambda `event` Received from AgentCore Gateway
```json
{
  "employee_id": "E-101"
}
```

### 2. Lambda `context.client_context.custom` Sent by AgentCore Gateway
```json
{
  "bedrockAgentCoreMessageVersion": "1.0",
  "bedrockAgentCoreGatewayId": "northstar-ops-05-mcp-gateway-xxxxxxxxxx",
  "bedrockAgentCoreTargetId": "TARGET0123456789",
  "bedrockAgentCoreToolName": "hr-employee-directory___get_employee_record"
}
```

### 3. JSON Returned by Lambda (Wrapped into MCP `ToolResult` by Gateway)
```json
{
  "found": true,
  "source": "agentcore_gateway_mcp_lambda",
  "employee": {
    "employee_id": "E-101",
    "name": "Maya Lin",
    "role": "Software Engineer",
    "department": "Engineering",
    "manager_name": "Elena Rostova",
    "hire_date": "2026-10-28",
    "pto_balance_days": 10.5,
    "pto_carryover_days": 0,
    "days_since_hire": 45,
    "tenure_years": 0.12,
    "pto_annual_entitlement": 15,
    "home_office_stipend_limit": 500.0,
    "home_office_stipend_used": 200.0,
    "home_office_stipend_remaining": 300.0,
    "home_office_stipend_window_eligible": true
  }
}
```

---

## 6. Verification & Common Troubleshooting Guardrails

### Quick CLI Verification (Cygwin / Bash — After Pass-1 `terraform apply` & Seeding)

```bash
# 1. Verify the Lambda backend directly (bypasses Gateway to isolate Lambda + DynamoDB)
aws lambda invoke \
  --function-name northstar-ops-05-get-employee-record \
  --cli-binary-format raw-in-base64-out \
  --payload '{"employee_id":"E-101"}' \
  --region us-east-1 \
  --profile admin \
  /tmp/lambda_out.json && cat /tmp/lambda_out.json

# 2. Verify AgentCore Gateway & Target status in AWS
aws bedrock-agentcore-control list-gateways --region us-east-1 --profile admin
```

### Top 5 Pitfalls Already Prevented in `05_northstar_ops_agent`

| Symptom | Root Cause | How We Prevented It |
| :--- | :--- | :--- |
| **`403 Forbidden` / SigV4 signature error** | Wrong `aws_service` name or missing `bedrock-agentcore:InvokeGateway` permission. | `aws_service="bedrock-agentcore"` + explicit `InvokeGateway` on `gateway_arn` in `infra/iam.tf`. |
| **MCP tool call fails with `ClosedResourceError` / session closed** | Calling `agent(...)` *outside* the `with mcp_client:` context manager. | Always keep `with mcp_client:` open across both `list_tools_sync()` and `agent(prompt)`. |
| **`Unsupported MCP tool: hr-employee-directory___get_employee_record`** | Forgetting that AgentCore Gateway prefixes tool names with `<target_name>___`. | `_extract_tool_name()` splits on `"___"` before checking `tool_name == "get_employee_record"`. |
| **`TypeError: Object of type Decimal is not JSON serializable`** | Returning raw `boto3` DynamoDB items directly from Lambda. | `_to_native()` recursively converts `Decimal` → `int`/`float`. |
| **Terraform `gateway_target` validation error** | Omitting `credential_provider_configuration { gateway_iam_role {} }` on a Lambda MCP target. | Explicitly configured in `infra/lambda_gateway.tf`. |
