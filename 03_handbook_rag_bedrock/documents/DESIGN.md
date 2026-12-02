# Northstar Cloud Handbook Assistant (`03_handbook_rag_bedrock`) — Design & Beginner's Guide

## 1. Objective & Application Name

* **Application Name:** **Northstar Cloud Handbook Assistant** (`03_handbook_rag_bedrock/app.py`)
* **Objective:** Build a local, citation-backed **Retrieval-Augmented Generation (RAG)** application using **Python**, **Gradio**, and **Amazon Bedrock** (`us-east-1`) that answers employee questions grounded in **Northstar Cloud** Markdown handbook files stored in Amazon S3, while documenting a clean, repeatable setup for the `genai-projects` repository.
* **Core Capabilities:**
  * **Retrieved Chunks Only** mode to inspect raw retrieved handbook snippets, relevance scores, and S3 source URIs.
  * **Answer + Citations** mode to generate grounded responses via **Amazon Nova Micro 1.0** (`amazon.nova-micro-v1:0`) with inline snippet citations (`[1]`, `[2]`) and a source reference list.

---

## 2. Architectural Decisions & Why We Used This Approach

Building against an Amazon Bedrock **Managed Knowledge Base** (`northstar-handbook-kb`, embedded with **Titan Text Embeddings V2**) shaped three key architectural choices:

1. **Managed Knowledge Base API & Provisioning Nuances:**
   * Classic `RetrieveAndGenerate` raises `ValidationException: This operation is not supported for managed knowledge bases`.
   * Classic `vectorSearchConfiguration` inside `Retrieve` raises `ValidationException: Incompatible configuration: vectorSearchConfiguration is not supported for managed knowledge bases. Use managedSearchConfiguration instead`.
   * Therefore, `app.py` uses **`bedrock-agent-runtime.retrieve(...)`** with **`managedSearchConfiguration`** (`boto3 >= 1.43.0`).
   * At provisioning time, Managed Knowledge Bases (`type: "MANAGED"`) initialize asynchronously (`ACTIVE` check before attaching data sources) and use connector-based data sources (`MANAGED_KNOWLEDGE_BASE_CONNECTOR`) rather than customer-managed `S3` vector data sources.
2. **Two-Step Retrieve-Then-Generate Pipeline:**
   * `app.py` decouples retrieval (`bedrock-agent-runtime.retrieve`) from generation (`bedrock-runtime.converse` with `amazon.nova-micro-v1:0`).
   * This gives full control over system grounding instructions, low temperature (`0.2`), explicit snippet numbering (`[1]`, `[2]`), and deterministic out-of-scope refusals.
3. **Least-Privilege Identity Split:**
   * **Admin Identity (`admin1`):** Creates IAM roles/policies, provisions the Bedrock Managed Knowledge Base, and triggers data-source syncs.
   * **Service Role (`northstar-kb-service-role`):** Assumed by `bedrock.amazonaws.com` during ingestion to read `s3://<S3_BUCKET_NAME>/handbook/*` and invoke Titan Text Embeddings V2.
   * **Local Developer Identity (`genai-local-dev`):** Used locally via `AWS_PROFILE=genai-dev` with permissions scoped only to handbook S3 objects, `bedrock:Retrieve`, and Bedrock model invocation.

---

## 3. High-Level Design (HLD) Diagram

```text
+-----------------------------------------------------------------------------+
|                        LOCAL DEVELOPER MACHINE                              |
|  [genai-local-dev / AWS_PROFILE=genai-dev]                                  |
|                                                                             |
|   Browser (http://127.0.0.1:7860)                                           |
|         │                                                                   |
|         ▼                                                                   |
|   Gradio UI (app.py)                                                        |
|     ├── Mode 1: Retrieved Chunks Only                                       |
|     └── Mode 2: Answer + Citations                                          |
+─────────┬───────────────────────────────────────────┬───────────────────────+
          │ (1) retrieve()                            │ (2) converse()
          │     managedSearchConfiguration            │     Nova Micro 1.0
          ▼                                           ▼
+-----------------------------------------------------------------------------+
|                      AMAZON BEDROCK (us-east-1)                             |
|                                                                             |
|  [Managed Knowledge Base: northstar-handbook-kb / <KB_ID>]                  |
|    ├── Embeddings: Titan Text Embeddings V2                                 |
|    └── Data Source: northstar-handbook-kb-data-source                       |
|             ▲                                                               |
|             │ (3) Sync / Ingestion (assumes northstar-kb-service-role)      |
+─────────────┼───────────────────────────────────────────────────────────────+
              │
     ┌────────┴────────┐
     ▼                 ▼
[Amazon S3]      [Amazon Bedrock Runtime]
s3://<S3_BUCKET>  amazon.nova-micro-v1:0
/handbook/*.md    (Grounded Answer + Citations)
```

---

## 4. Low-Level Design (LLD) Diagram

```text
+---------------------------------------------------------------------------+
|                         app.py Internal Modules                           |
|                                                                           |
|  1. Configuration & Client Initialization:                                |
|     Path(__file__).parent / ".env" ──► load_dotenv(override=False)        |
|     _build_session() ──► boto3.Session(profile_name, region_name)         |
|     _get_clients()   ──► client("bedrock-agent-runtime")                  |
|                          client("bedrock-runtime")                        |
|                                                                           |
|  2. Retrieval Layer:                                                      |
|     retrieve_chunks(query, top_k)                                         |
|       ├── Rejects empty/whitespace queries cleanly                        |
|       ├── Calls agent_runtime.retrieve(                                   |
|       │       knowledgeBaseId=kb_id,                                      |
|       │       retrievalQuery={"text": query},                             |
|       │       retrievalConfiguration={                                    |
|       │         "managedSearchConfiguration": {"numberOfResults": top_k}  |
|       │       },                                                          |
|       │       userConfiguration={"userId": user_id}  # when configured    |
|       │     )                                                             |
|       ├── Extracts passage text & S3 URI (_extract_chunk_text / _uri)     |
|       └── Returns (chunks_list, error_str)                                |
|                                                                           |
|  3. Formatting & Answer Generation Layer:                                 |
|     format_chunks_markdown() ──► Renders ranked snippets, scores, URIs    |
|     answer_with_citations()  ──► Formats context blocks [1]..[k]          |
|                              ──► Calls bedrock_runtime.converse(          |
|                                      modelId=model_ref,                 |
|                                      system=[grounding_rules],          |
|                                      messages=[query + snippets],       |
|                                      inferenceConfig={temp:0.2, max:800}|
|                                    )                                      |
|                              ──► Appends "### Sources" section            |
+---------------------------------------------------------------------------+
```

---

## 5. End-to-End Flow Diagrams

### Flow A: Knowledge Base Setup & Ingestion Flow (Admin / Sync Time)

```text
[Admin] ──(1. Create role + custom trust policy for bedrock.amazonaws.com)──► [IAM Role]
   │                                                                           (northstar-kb-service-role)
   ├──(2. Attach S3 read + bedrock:InvokeModel policy)────────────────────────► │
   │                                                                             │
   └──(3. Create Managed KB pointing to s3://<S3_BUCKET>/handbook/ & Sync)──► [Bedrock KB]
                                                                                 │
                                                              (4. AssumeRole)  ▼
                                                                           [S3 Handbook .md]
                                                                                 │
                                                              (5. Embed text)  ▼
                                                                           [Titan Embeddings V2]
                                                                                 │
                                                              (6. Index)       ▼
                                                                           [Managed KB Store]
```

### Flow B: Runtime Query Flow (`Answer + Citations`)

```text
User submits question in Gradio UI (http://127.0.0.1:7860)
  │
  ▼
run_rag_ui(query, "Answer + Citations", top_k)
  │
  ▼
retrieve_chunks(query, top_k)
  ├── Passages found ──► Build numbered snippets [1]..[k] + source list
  │                        │
  │                        ▼
  │                      bedrock_runtime.converse(Nova Micro, context + query)
  │                        │
  │                        ▼
  │                      Return "### Answer ... ### Sources ..." to Gradio UI
  │
  └── Error / No matches ──► Return clear error or "not found in handbook" message
```

---

## 6. Beginner's Field Guide (Key AWS & GenAI Concepts)

### 6.1 Understanding `iam:PassRole` (Two-Phase Flow)

`iam:PassRole` often confuses newcomers because **two different actors** act at **two different times**:

```text
PHASE 1: Setup / Creation Time (Caller acts)
  [Caller / Admin] ──(1. Create KB & specify Role ARN)──► [Amazon Bedrock API]
         │
         └── IAM checks: Does caller have `iam:PassRole` on that Role ARN
             with Condition `iam:PassedToService = bedrock.amazonaws.com`?

PHASE 2: Sync / Ingestion Time (AWS Service acts)
  [Bedrock Sync] ────(2. sts:AssumeRole)────────────────► [northstar-kb-service-role]
                                                                 │
                                                                 ├──► Read S3 handbook/*.md
                                                                 └──► Invoke Titan Embeddings V2
```

* **Key takeaway:** Having `iam:PassRole` does **not** give you the permissions inside `northstar-kb-service-role`. It only authorizes you to hand that role to Amazon Bedrock so Bedrock can use it later during sync jobs.

### 6.2 Custom Trust Policy vs. Permissions Policy

Every IAM role has **two** separate JSON documents:
1. **Trust Policy ("Who can wear this badge?"):** Defines which principal can call `sts:AssumeRole` to assume the role. Because Amazon Bedrock does not always appear as a preset service card in the IAM console, choosing **Custom trust policy** lets you explicitly set `"Principal": { "Service": "bedrock.amazonaws.com" }`.
2. **Permissions Policy ("What doors can this badge open?"):** Defines what AWS APIs the role can call once assumed (such as `s3:GetObject`, `s3:ListBucket`, and `bedrock:InvokeModel`).

### 6.3 Why `admin1` vs. `genai-local-dev` Are Kept Separate

* Selecting *"Create and use a new service role"* inside the Bedrock Console requires `iam:CreateRole` on the caller. Creating `northstar-kb-service-role` once as an admin (`admin1`) and selecting *"Use an existing service role"* avoids giving broad IAM role-creation rights to local developer keys (`genai-local-dev`).
* Never attach a Bedrock service-role policy onto a human/developer IAM group; keep service roles for AWS services and user groups for developer/application runtime actions.

### 6.4 Practical Debugging Loop for Java / Traditional Enterprise Developers

* **Isolate Retrieval from Generation:** Always test **Retrieved Chunks Only** before **Answer + Citations**. If relevant handbook text is not in the retrieved chunks, adjust S3 sync, chunking, or `top_k` rather than tweaking prompts.
* **Watch `.env` Parsing & Precedence:** `python-dotenv` requires valid `KEY=VALUE` lines (or `#` comments). Because `load_dotenv(override=False)` respects already-exported shell variables, restart `app.py` after updating `.env`.
* **Validate Out-of-Scope Behavior:** Always test questions outside your S3 documents to confirm the system prompt keeps the model grounded instead of answering from general pretraining knowledge.