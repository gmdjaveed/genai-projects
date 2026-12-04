# Automated Testing & LLM-as-a-Judge Evaluation — Reference Guide

> **Project Context:** `04_handbook_rag_aws_workload` (Northstar Cloud Employee Handbook RAG on Amazon ECS Fargate + ALB + Amazon Bedrock)
>
> **Purpose:** A practical guide (mapped to Java/JUnit/Mockito equivalents) explaining how we test deterministic RAG logic offline with `pytest`, verify live AWS Bedrock Knowledge Base retrieval + `amazon.nova-micro-v1:0` generation via integration tests, and run a low-cost **LLM-as-a-Judge** evaluation suite using **`amazon.nova-lite-v1:0`**.

---

## 1. Why Testing a GenAI / RAG App Requires Two Different Strategies

In a classic Java/Spring Boot microservice, assertions are deterministic (`HTTP 200`, `order.getTotal() == 150.00`, or a mocked repository throwing `DataAccessException`). In a **Retrieval-Augmented Generation (RAG)** application, you must verify two distinct layers:

1. **Deterministic Application & Parsing Logic (Unit Tests):**
   * Config fallback precedence (`.env` vs. environment variables), whitespace/empty query validation, Bedrock response payload parsing (`_extract_chunk_text`, `_extract_source_uri`), citation Markdown assembly, and `ClientError` handling.
   * Tested **offline with mocked `boto3` clients** (`pytest` + `unittest.mock`), running in **< 1 second** at **$0 cost**.

2. **Probabilistic Retrieval & Grounded Generation Quality (Integration Tests + LLM-as-a-Judge):**
   * Whether the Bedrock Knowledge Base returns the right Northstar Cloud policy chunks (`01_pto_and_leave.md` through `04_it_security_and_equipment.md`).
   * Whether `amazon.nova-micro-v1:0` stays strictly grounded in those retrieved snippets, cites `[1]`, `[2]` accurately, and cleanly abstains when asked out-of-scope questions (e.g., 401(k) matching or pet insurance).

---

## 2. The Three-Tier Testing Pyramid for `04_handbook_rag_aws_workload`

```text
                    /\
                   /  \     3. LLM-as-a-Judge Eval (`tests/eval_judge.py`)
                  /    \       • `amazon.nova-lite-v1:0` grades `nova-micro` answers
                 /------\      • Scores Groundedness, Citations & Abstention (pennies/run)
                /        \
               /          \  2. Live Integration Tests (`pytest -m integration`)
              /            \    • Calls real 04_* Bedrock KB + Nova Micro in `us-east-1`
             /--------------\   • Verifies IAM Workload Role, KB ID & live citations
            /                \
           /                  \ 1. Offline Unit Tests (`pytest -m "not integration"`)
          /____________________\   • Mocked `boto3` (`unittest.mock` / `monkeypatch`)
                                   • Fast (< 1s), $0 cost, runs on every code edit
```

### Java / Spring Boot Mental Model

| `04_*` Python Testing Tool | What It Does | Java / Enterprise Equivalent |
| :--- | :--- | :--- |
| **`pytest`** | Discovers and runs `test_*.py` functions and fixtures. | **JUnit 5** (`@Test`, `@BeforeEach`). |
| **`unittest.mock` / `monkeypatch`** | Stubs `boto3.Session`, `retrieve()`, `converse()`, and `os.environ` offline. | **Mockito** (`@Mock`, `when(...).thenReturn(...)`) & `@TestPropertySource`. |
| **`@pytest.mark.integration`** | Tags tests that call live AWS Bedrock endpoints so offline runs skip them. | JUnit 5 `@Tag("integration")` / Maven Failsafe (`*IT.java`). |
| **`eval_dataset.json` + `eval_judge.py`** | Runs golden Q&A + out-of-scope prompts through Nova Micro and grades them with Nova Lite (`temperature = 0.0`). | Automated golden-dataset regression & quality gate suite. |

---

## 3. Configuring `pytest` Markers & Running Each Test Suite

### A. Register Custom Markers (`pyproject.toml` or `pytest.ini`)

Registering markers with `--strict-markers` ensures a typo like `@pytest.mark.intergation` fails immediately instead of silently skipping tests:

```ini
# pytest.ini
[pytest]
testpaths = tests
addopts = --strict-markers -v
markers =
    integration: marks tests that call live AWS Bedrock resources (deselect with '-m "not integration"')
```

### B. Everyday Test Execution Commands

Run from `04_handbook_rag_aws_workload/` with `.venv` active:

```bash
# 1. Fast offline unit tests ONLY (no AWS credentials or network required — $0)
pytest -m "not integration"

# 2. Live AWS Bedrock integration tests (requires synced 04_* KB + Workload Role credentials)
pytest -m integration

# 3. Full test suite (unit + live integration)
pytest

# 4. Run the LLM-as-a-Judge golden dataset evaluation harness
python tests/eval_judge.py
```

---

## 4. What Each Test File Covers

### 1. Offline Unit Tests (`tests/test_rag_unit.py`)
* **Config & Environment Precedence:** Verifies `AWS_REGION`, `BEDROCK_KB_ID`, `BEDROCK_MODEL_ID`, `BEDROCK_NUM_RESULTS`, `APP_HOST`, and `APP_PORT` resolve defaults cleanly and ignore invalid non-positive integers.
* **Input Validation:** Blank or whitespace-only queries return a friendly validation message without calling AWS.
* **Bedrock Payload & URI Extraction:** Tests `_extract_chunk_text` and `_extract_source_uri` across `s3Location`, `webLocation`, metadata fallback keys, and missing location fields.
* **Managed KB Request Structure:** Asserts `retrieve_chunks` passes `managedSearchConfiguration` (and attaches `userConfiguration` only when `BEDROCK_USER_ID` is set).
* **Grounded Prompt & Citation Assembly:** Verifies `answer_with_citations` builds `[1]`, `[2]` snippet labels, calls `converse(...)` with `temperature <= 0.2`, and appends `### Sources`.
* **Resilient Error Handling:** Simulates `botocore.exceptions.ClientError` (`AccessDeniedException`, `ValidationException`, `ThrottlingException`) and confirms friendly Markdown errors are returned rather than unhandled exceptions.

### 2. Live Integration Tests (`tests/test_rag_integration.py`)
* Marked with `@pytest.mark.integration` so they only run intentionally against AWS.
* **Covered Handbook Retrieval & Answer Test:** Asks *"How many PTO days can carry over into Q1 and when do they expire?"* and asserts that retrieved chunks reference `01_pto_and_leave.md` and the generated answer mentions `5` days and `March 31` with `[1]`-style citations.
* **Expense / Security Rule Test:** Verifies concrete rules (e.g., `$500` home-office stipend or `2 hours` stolen laptop reporting window) are retrieved and cited accurately.
* **Out-of-Scope Abstention Test:** Asks *"Does Northstar Cloud offer 401(k) matching or pet insurance?"* and asserts the assistant states the information is not found in the handbook rather than fabricating a policy.

---

## 5. LLM-as-a-Judge Evaluation (`tests/eval_dataset.json` + `tests/eval_judge.py`)

### Why Use `amazon.nova-lite-v1:0` as the Judge Model?
* **Independent Evaluator:** Using **`amazon.nova-lite-v1:0`** to grade answers generated by **`amazon.nova-micro-v1:0`** avoids self-grading bias while keeping both models inside Amazon Bedrock (`us-east-1`).
* **Ultra-Low Cost:** In `us-east-1`, `amazon.nova-lite-v1:0` is priced around **$0.06 per 1M input tokens** and **$0.24 per 1M output tokens**—grading a 10–15 question golden dataset costs **well under $0.01 per run**.
* **Deterministic Grading (`temperature = 0.0`):** Setting `temperature = 0.0` on the judge's `converse` call minimizes scoring variance across runs.

### Evaluation Flow Diagram

```text
[tests/eval_dataset.json] (10–15 Golden Cases: Covered + Multi-Doc + Out-of-Scope)
          │
          ▼
[Step 1: System Under Test (`rag_service.py`)]
  • Calls `retrieve_chunks(question)` ──► captures retrieved snippets & S3 URIs
  • Calls `amazon.nova-micro-v1:0` (`converse`) ──► captures generated answer
          │
          ▼
[Step 2: LLM Judge (`amazon.nova-lite-v1:0`, `temperature = 0.0`)]
  • Inputs: Question + Expected Facts/Out-of-Scope Flag + Retrieved Snippets + Actual Answer
  • Rubric:
      1. Groundedness / Faithfulness (1–5): Are all claims supported by retrieved snippets?
      2. Citation Accuracy (true/false): Do `[1]`, `[2]` markers match supporting snippets?
      3. Completeness (1–5): Does it include the expected policy rules/numbers?
      4. Abstention Accuracy (true/false): Did it refuse cleanly if `out_of_scope = true`?
  • Output: Strict JSON `{ "groundedness": 5, "citations_valid": true, "completeness": 5, "abstention_ok": true, "pass": true, "reason": "..." }`
          │
          ▼
[Step 3: Summary Report & Exit Code]
  • Prints per-case scores + overall pass rate (exits non-zero if pass rate < threshold)
```

### Sample Golden Test Case (`tests/eval_dataset.json`)

```json
[
  {
    "id": "pto_carryover",
    "question": "How many unused PTO days can carry over into the next year, and when do they expire?",
    "out_of_scope": false,
    "expected_facts": [
      "Up to 5 unused PTO days carry over",
      "Carryover days expire on March 31"
    ],
    "expected_source_substring": "01_pto_and_leave.md"
  },
  {
    "id": "out_of_scope_401k",
    "question": "What is Northstar Cloud's 401(k) employer match percentage?",
    "out_of_scope": true,
    "expected_facts": [
      "Information is not found in the Northstar Cloud employee handbook"
    ],
    "expected_source_substring": null
  }
]
```

---

## 6. Best Practices & Gotchas for RAG Testing

1. **Always Log Both Retrieved Chunks and Final Answer on Eval Failures:**
   * When a golden test fails, inspect whether `expected_source_substring` appeared in the retrieved chunks. That tells you immediately whether to fix **retrieval/chunking (`top_k`)** or **prompt grounding (`system_prompt`)**.
2. **Parse Judge JSON Defensively:**
   * Even with `temperature = 0.0`, models occasionally wrap JSON in markdown fences (` ```json ... ``` `). Strip code fences before calling `json.loads(...)` in `eval_judge.py`.
3. **Never Run Live Integration or Judge Evals Implicitly:**
   * Gate live Bedrock calls behind `-m integration` and explicit `python tests/eval_judge.py` execution so running `pytest` offline in PyCharm stays instant and `$0`.
4. **Test Both Local Role Profile and Deployed ALB Endpoint:**
   * Run `pytest -m integration` locally under your assumed `northstar-handbook-04-workload-role` profile first, and run a smoke query against the live ALB URL once deployed on ECS Fargate.