# Amazon Bedrock AgentCore Memory (STM + LTM) — Reference Guide

> **Project Context:** `05_northstar_ops_agent` (Northstar Cloud HR & Expense Operations Agent on Amazon Bedrock AgentCore + Strands Agents + DynamoDB + ECS Fargate)  
> **Purpose:** A practical reference guide explaining where **AgentCore Memory** stores data, how **Short-Term Memory (STM)** differs from **Long-Term Memory (LTM)**, the exact distinction between **`USER_PREFERENCE`** and **`SEMANTIC`** strategies with concrete examples, actor isolation, Terraform & Strands SDK configuration, and verification/troubleshooting tips.  
> **Companion Docs:** See [`../DESIGN.md`](../DESIGN.md), [`./mcp_and_agentcore_gateway_guide.md`](./mcp_and_agentcore_gateway_guide.md), [`../infra/agentcore.tf`](../infra/agentcore.tf), and [`../infra/iam.tf`](../infra/iam.tf).

---

## 1. Where Is Memory Data Saved? (3-Store State Separation)

A common misconception is that AgentCore Memory writes into your DynamoDB tables or S3 bucket. **It does not.** AgentCore Memory stores both STM events and LTM vector-indexed records inside **Amazon Bedrock AgentCore's own managed, encrypted storage** (`northstar_ops_05_memory` in `us-east-1`).

In `05_northstar_ops_agent`, state is cleanly separated across **three dedicated stores**:

| Store | What Lives There | Who Reads / Writes It | Scope & Lifespan |
| :--- | :--- | :--- | :--- |
| **Amazon S3 + Managed Bedrock KB** | Static company handbook Markdown files (`01..04*.md`) & vector embeddings | Read by `search_handbook_policy` (`bedrock:Retrieve`) | Shared across all employees; synced via `start-ingestion-job` |
| **Amazon DynamoDB (5 tables)** | Transactional HR/Expense records (`employees`, `pto_requests`, `expense_claims`, `pending_actions`, `audit_log`) | Read by MCP Lambda & UI Inspector; atomically written on HITL **Approve** | System of record (exact ACID transactions) |
| **Amazon Bedrock AgentCore Memory** (`northstar_ops_05_memory`) | **STM** (raw turn-by-turn messages) **+** **LTM** (AI-extracted preferences & semantic facts) | Managed automatically by Strands `AgentCoreMemorySessionManager` | Isolated per employee (`actor_id = E-101`, `E-102`, etc.) |

### Java / Enterprise Architecture Mental Model

| AgentCore Memory Concept | Plain-English Meaning | Java / Enterprise Equivalent |
| :--- | :--- | :--- |
| **Short-Term Memory (STM)** | Raw turn-by-turn conversation transcript for the current session (`event_expiry_duration = 30` days). | **Distributed `HttpSession` / Redis Session Store** keyed by `(userId, sessionId)` with TTL. |
| **Long-Term Memory (LTM)** | Distilled, semantically searchable facts & preferences extracted asynchronously from past conversations. | **Async Event Consumer + Vectorized User Profile Store** built from conversation events. |
| **`actor_id`** (`E-101`) | Stable identity of the human user/employee owning the memory records. | **Authenticated Principal / Tenant User ID** enforcing strict data isolation. |
| **`session_id`** (`runtimeSessionId`) | Unique identifier for a single chat session (must be ≥ 33 characters for AgentCore Runtime). | **Conversation / Correlation ID** scoping one active dialogue. |
| **`batch_size = 1`** | Flushes each chat turn to AgentCore STM immediately instead of buffering multiple turns in memory. | **Write-Through Cache / Immediate Flush** so recycled microVMs never lose the latest turn. |

---

## 2. `USER_PREFERENCE` vs. `SEMANTIC` LTM Strategies

Whenever a conversation turn is saved to **STM** (`CreateEvent`), AWS Bedrock AgentCore runs an **asynchronous background extraction pipeline** (~15–30 seconds) using your configured strategies and stores the extracted records under isolated namespaces.

Think of the difference simply as **HOW the user likes things** (`USER_PREFERENCE`) vs. **WHAT is factually true about the user** (`SEMANTIC`):

| Strategy | Namespace Template | What It Captures | Concrete Input from Maya (`E-101`) in Session 1 | What AgentCore Extracts & Saves in LTM | Effect in Session 2 (Brand-New `session_id`) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`USER_PREFERENCE`** | `/preferences/{actorId}/` *(e.g., `/preferences/E-101/`)* | **Style, format, habits, personal choices** (*how* the agent should behave for this person) | *"Please always keep answers to 3 short bullet points and bold dollar amounts."* | `"Prefers concise 3-bullet responses with bolded dollar figures."` | Maya asks *"What is the daily travel meal cap?"* → Agent automatically replies in 3 short bullets with **\$75/day** bolded without Maya repeating the instruction. |
| **`SEMANTIC`** | `/facts/{actorId}/` *(e.g., `/facts/E-101/`)* | **Durable objective facts & context** (*what* is true about the user's location, team, projects, situation) | *"I just relocated to Seattle and I'm setting up my home office for Project Aurora."* | `"Relocated to Seattle; setting up a home office; works on Project Aurora."` | Maya asks *"What are my core collaboration hours?"* → Agent combines handbook policy (`10:00 AM–3:00 PM local time`) + LTM fact (`Seattle`) and answers **10:00 AM–3:00 PM Pacific Time (Seattle)**. |

---

## 3. Architecture & Cross-Session Recall Flow

### 3.1 How STM & LTM Operate Across MicroVMs and Sessions

```mermaid
flowchart LR
    S1["Session 1 (runtimeSessionId A)<br/>Maya (actor_id = E-101)"]
    STM[("AgentCore Memory - STM<br/>Raw Turn Events (30d TTL)")]
    Ext["Async AWS Background<br/>LTM Extraction Pipeline (~15-30s)"]
    Pref[("LTM: USER_PREFERENCE<br/>/preferences/E-101/")]
    Fact[("LTM: SEMANTIC<br/>/facts/E-101/")]
    S2["Session 2 (New runtimeSessionId B)<br/>Maya (actor_id = E-101)"]

    S1 -->|"1. CreateEvent (batch_size=1)"| STM
    STM -->|"2. Async trigger"| Ext
    Ext -->|"3a. Extract style/prefs"| Pref
    Ext -->|"3b. Extract durable facts"| Fact
    Pref -->|"4a. RetrieveMemoryRecords"| S2
    Fact -->|"4b. RetrieveMemoryRecords"| S2
```

### 3.2 Sequence: Session 1 Write → Async LTM Extraction → Session 2 Recall

```mermaid
sequenceDiagram
    actor Maya as Maya Lin (Login: maya -> E-101)
    participant Agent as Strands Agent + SessionManager
    participant Mem as AgentCore Memory (northstar_ops_05_memory)
    participant Nova as Bedrock (Nova Lite)

    Note over Maya,Mem: Session 1 (session_id = ns-ops-e101-session-A...)
    Maya->>Agent: "I moved to Seattle for Project Aurora. Always reply in 3 bullets."
    Agent->>Nova: Converse(prompt)
    Nova-->>Agent: "Got it, welcome to Seattle!"
    Agent->>Mem: CreateEvent(actor_id="E-101", session_id=A, batch_size=1)
    Agent-->>Maya: Response rendered

    Note over Mem: Async Background Job (~15-30s) extracts LTM records into<br/>/preferences/E-101/ and /facts/E-101/

    Note over Maya,Mem: Session 2 (User clicks New Session -> brand-new session_id = B)
    Maya->>Agent: "What are my core collaboration hours?"
    Agent->>Mem: ListEvents(session_id=B) -> empty STM (new session)
    Agent->>Mem: RetrieveMemoryRecords(/preferences/E-101/ and /facts/E-101/)
    Mem-->>Agent: Pref: "3 bullets" + Fact: "Relocated to Seattle"
    Agent->>Nova: Converse(prompt + retrieved LTM + handbook KB policy)
    Nova-->>Agent: 3 concise bullets citing 10:00 AM - 3:00 PM Pacific Time (Seattle)
    Agent-->>Maya: Personalized, policy-grounded response
```

---

## 4. Step-by-Step Configuration in `05_northstar_ops_agent`

### Step 1 — Provision Memory & 2 LTM Strategies in Terraform ([`infra/agentcore.tf`](../infra/agentcore.tf))

```hcl
# IMPORTANT: AgentCore Memory names allow letters, digits, and UNDERSCORES ONLY (no hyphens!)
resource "aws_bedrockagentcore_memory" "ops" {
  name                  = "${local.agentcore_name_prefix}_memory" # northstar_ops_05_memory
  description           = "Short-term session memory + long-term preferences and facts"
  event_expiry_duration = 30 # STM raw turns retained for 30 days
}

resource "aws_bedrockagentcore_memory_strategy" "user_preference" {
  name        = "${local.agentcore_name_prefix}_user_prefs"
  memory_id   = aws_bedrockagentcore_memory.ops.id
  type        = "USER_PREFERENCE"
  description = "Extracts employee communication and operational preferences across sessions"

  namespace_templates = [
    "/preferences/{actorId}/"
  ]
}

resource "aws_bedrockagentcore_memory_strategy" "semantic" {
  name        = "${local.agentcore_name_prefix}_semantic_facts"
  memory_id   = aws_bedrockagentcore_memory.ops.id
  type        = "SEMANTIC"
  description = "Extracts durable employee context and project/team facts across sessions"

  namespace_templates = [
    "/facts/{actorId}/"
  ]
}
```

> **Terraform AWS Provider v6.64+ Note:** Always use `namespace_templates` (the legacy `namespaces` attribute was deprecated in `hashicorp/aws v6.57.1`).

### Step 2 — Scope Data-Plane IAM Permissions ([`infra/iam.tf`](../infra/iam.tf))

Both `northstar-ops-05-runtime-role` (AWS AgentCore Runtime) and `northstar-ops-05-workload-role` (local PyCharm STS) receive data-plane permissions scoped strictly to `aws_bedrockagentcore_memory.ops.arn`:
* **STM:** `CreateEvent`, `GetEvent`, `ListEvents`, `DeleteEvent`, `ListSessions`, `ListActors`
* **LTM:** `RetrieveMemoryRecords`, `ListMemoryRecords`, `GetMemoryRecord`, `GetMemory`

### Step 3 — Wire `AgentCoreMemorySessionManager` into Strands (`app/agent_service.py`)

```python
from bedrock_agentcore.memory.integrations.strands.config import (
    AgentCoreMemoryConfig,
    RetrievalConfig,
)
from bedrock_agentcore.memory.integrations.strands.session_manager import (
    AgentCoreMemorySessionManager,
)

memory_config = AgentCoreMemoryConfig(
    memory_id=settings.agentcore_memory_id,
    session_id=session_id,       # >= 33 chars
    actor_id=employee_id,        # e.g., "E-101" (enforces per-employee isolation)
    batch_size=1,                # Flush every turn immediately to STM
    retrieval_config={
        # MUST match Terraform `namespace_templates` character-for-character!
        "/preferences/{actorId}/": RetrievalConfig(top_k=5, relevance_score=0.5),
        "/facts/{actorId}/": RetrievalConfig(top_k=5, relevance_score=0.5),
    },
)

session_manager = AgentCoreMemorySessionManager(
    agentcore_memory_config=memory_config,
    region_name=settings.aws_region,
)
```

---

## 5. Actor Isolation & Multi-User Security (`APP_DEMO_USERS`)

When multi-user login is enabled (`APP_DEMO_USERS=maya:<PW>,marcus:<PW>,priya:<PW>,devon:<PW>,admin:<PW>`):
* Logging in as **`maya`** locks the UI to `employee_id = "E-101"`, which sets `actor_id = "E-101"` on every request.
* Strands only reads/writes `/preferences/E-101/` and `/facts/E-101/`.
* Logging in as **`marcus`** locks `actor_id = "E-102"`—Marcus can **never** retrieve Maya's preferences or semantic facts, even if he asks *"What project is Maya working on?"*

---

## 6. Inspecting Memory, Teardown & Top 5 Pitfalls Prevented

### How to Inspect Live STM & LTM Records
1. **AWS Console:** Navigate to **Amazon Bedrock AgentCore → Memory → `northstar_ops_05_memory`** to inspect STM events by `(actorId, sessionId)` and extracted LTM records under `/preferences/E-101/` and `/facts/E-101/`.
2. **AWS CLI (Cygwin / Bash — after Pass-1 `terraform apply`):**
   ```bash
   # Inspect the Memory resource and verify both LTM strategies are ACTIVE
   aws bedrock-agentcore-control get-memory \
     --memory-id <AGENTCORE_MEMORY_ID> \
     --region us-east-1 \
     --profile admin
   ```
3. **Cost & Teardown:** AgentCore Memory is pay-per-use (~pennies for dev testing; LTM ~\$0.75 per 1,000 extracted records). Running `terraform destroy` deletes `northstar_ops_05_memory`, both strategies, and all stored STM/LTM data back to **\$0**.

### Top 5 Pitfalls Already Prevented in `05_northstar_ops_agent`

| Pitfall | What Goes Wrong | How We Prevented It |
| :--- | :--- | :--- |
| **Hyphens in `memory.name`** | AWS rejects names like `northstar-ops-05-memory` (`^[a-zA-Z][a-zA-Z0-9_]{0,47}$`). | `replace(var.project_prefix, "-", "_")` → `northstar_ops_05_memory`. |
| **Namespace mismatch** | Terraform uses `/preferences/{actorId}/` but Python passes `/preferences/{actorId}` (missing trailing slash) → LTM returns 0 hits silently. | Both `infra/agentcore.tf` and `RetrievalConfig` use exact `/preferences/{actorId}/` and `/facts/{actorId}/`. |
| **Default `batch_size > 1`** | Turn 1 stays buffered in local RAM and never flushes to STM before microVM recycles or Session 2 starts. | Explicitly set `batch_size=1` in `AgentCoreMemoryConfig`. |
| **Testing Session 2 too fast** | LTM extraction is asynchronous (~15–30 seconds after Session 1 turn completes). | Verification plan explicitly waits ~30 seconds after Session 1 before clicking **New Session**. |
| **`runtimeSessionId` too short** | AgentCore Runtime rejects `session_id` shorter than 33 characters. | UI and client always generate UUID-based session IDs ≥ 33 chars (e.g., `ns-ops-e101-<32-hex-uuid>`). |
