# AWS IAM Policy Types, Role Trust Policies (`:root`), and `infra/iam.tf` — Reference Guide

> **Project Context:** `05_northstar_ops_agent` (Northstar Cloud HR & Expense Operations Agent on Amazon Bedrock AgentCore + Strands Agents + DynamoDB + ECS Fargate)  
> **Purpose:** Explains the 6 AWS IAM policy types, how AWS evaluates them together, why `arn:aws:iam::<account-id>:root` is used as a fallback in the local developer `workload` role, how the Terraform `locals` block structures reusable ARNs, and how all 7 IAM roles in `infra/iam.tf` enforce least privilege.  
> **Companion Docs:** See [`../infra/iam.tf`](../infra/iam.tf), [`../infra/variables.tf`](../infra/variables.tf), and [`../infra/terraform.tfvars.example`](../infra/terraform.tfvars.example).

---

## 1. The 6 Types of AWS IAM Policies

AWS IAM separates **"what a caller is allowed to do"** from **"who is allowed to touch a resource"** and **"maximum upper-bound guardrails."**

| Policy Type | Attached To | Has `Principal`? | Grants Permissions? | Role in Evaluation | Usage in `infra/iam.tf` |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **1. Identity-based (Inline)** | IAM User, Group, or Role (1-to-1) | No | Yes | Grants actions the identity can perform | `aws_iam_role_policy` (`kb_service`, `runtime`, `gateway`, `lambda`, `ui_task`, `workload`) |
| **1. Identity-based (Managed)** | Standalone policy attached to 1+ Identities | No | Yes | Reusable AWS- or customer-managed grants | `aws_iam_role_policy_attachment.ecs_execution_managed` (`AmazonECSTaskExecutionRolePolicy`) |
| **2. Resource-based** | AWS Resource (IAM Role Trust Policy, S3 Bucket, KMS Key, Lambda, SQS) | **Yes** | Yes | Specifies *who* can access that resource | Every `assume_role_policy` block on `aws_iam_role` |
| **3. Permissions Boundary** | IAM User or Role (Managed Policy) | No | **No** (caps only) | Sets maximum permissions an identity can receive | Not required in single-account demo; common in enterprise multi-team accounts |
| **4. Organizations SCP / RCP** | AWS Organization, OU, or Account | SCP: No / RCP: Yes | **No** (caps only) | Account-wide upper-bound guardrails (SCP = identities, RCP = resources) | Applied at AWS Organizations level (outside Terraform repo) |
| **5. Session Policy** | Passed dynamically in `sts:AssumeRole` API call | No | **No** (caps only) | Narrows permissions for a single temporary STS session | Optional runtime narrowing when assuming roles programmatically |
| **6. Access Control Lists (ACLs)** | S3 Buckets / Objects (legacy) | Grantee | Yes | Basic cross-account read/write (AWS recommends bucket policies instead) | Not used |

### Key Distinction: Identity-Based vs. Resource-Based

- **Identity-based policy** answers: *"What can this IAM role/user do?"*  
  Example in [`infra/iam.tf`](../infra/iam.tf): `aws_iam_role_policy.lambda` allows the Lambda execution role to call `dynamodb:GetItem` on the `employees` table and write CloudWatch logs.
- **Resource-based policy** answers: *"Who is allowed to access this specific resource?"*  
  An IAM Role's **`assume_role_policy` (trust policy)** is a resource-based policy attached to the role itself. It declares which AWS service (`bedrock-agentcore.amazonaws.com`, `lambda.amazonaws.com`, `ecs-tasks.amazonaws.com`) or IAM principal is allowed to call `sts:AssumeRole` to step into that role.

---

## 2. How AWS Evaluates IAM Policies Together

Every AWS API request starts with an **implicit deny** and passes through a strict evaluation pipeline. An **explicit `Deny`** in *any* applicable policy always overrides every `Allow`.

```mermaid
flowchart TD
    Req["Incoming AWS API Request"] --> ExplicitDeny{"Explicit Deny in ANY policy\n(SCP, RCP, Identity, Resource,\nBoundary, or Session)?"}
    ExplicitDeny -- "Yes" --> Deny1["FINAL DECISION: DENY"]
    ExplicitDeny -- "No" --> OrgGuard{"Allowed by Org SCP and RCP\n(if AWS Organizations is used)?"}
    OrgGuard -- "No" --> Deny2["FINAL DECISION: DENY"]
    OrgGuard -- "Yes" --> SameAcctRes{"Same-account Resource-based policy\nexplicitly allows this exact Principal?"}
    SameAcctRes -- "Yes" --> Allow1["FINAL DECISION: ALLOW"]
    SameAcctRes -- "No (or cross-account / :root delegation)" --> Boundary{"Allowed by Permissions Boundary\n(if attached to caller)?"}
    Boundary -- "No" --> Deny3["FINAL DECISION: DENY"]
    Boundary -- "Yes" --> Session{"Allowed by Session Policy\n(if passed in STS call)?"}
    Session -- "No" --> Deny4["FINAL DECISION: DENY"]
    Session -- "Yes" --> IdPolicy{"Explicit Allow in Caller's\nIdentity-Based Policy?"}
    IdPolicy -- "No" --> Deny5["FINAL DECISION: IMPLICIT DENY"]
    IdPolicy -- "Yes" --> CrossAcct{"Cross-account request?"}
    CrossAcct -- "No (same account)" --> Allow2["FINAL DECISION: ALLOW"]
    CrossAcct -- "Yes" --> TargetRes{"Explicit Allow in Target's\nResource-Based / Trust Policy?"}
    TargetRes -- "Yes" --> Allow3["FINAL DECISION: ALLOW"]
    TargetRes -- "No" --> Deny6["FINAL DECISION: DENY"]
```

> **Rule of Thumb:**
> - **Guardrails** (SCPs, RCPs, Permissions Boundaries, Session Policies) compute an **intersection** — they only *shrink* what is allowed; they never grant permissions on their own.
> - **Grants** (Identity-based + Resource-based policies) provide the `Allow`.
> - **Explicit `Deny`** anywhere immediately stops evaluation and denies the request.

---

## 3. Why `arn:aws:iam::${local.account_id}:root` Is Used in `aws_iam_role.workload`

In [`infra/iam.tf`](../infra/iam.tf), the local developer workload role uses a conditional trust policy:

```hcl
resource "aws_iam_role" "workload" {
  name = "${var.project_prefix}-workload-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = length(var.workload_assume_role_principals) > 0 ? [
      {
        Sid    = "AllowLocalDevAssumeWorkloadRole"
        Effect = "Allow"
        Principal = {
          AWS = var.workload_assume_role_principals
        }
        Action = "sts:AssumeRole"
      }
      ] : [
      {
        Sid    = "AllowAccountRootFallback"
        Effect = "Allow"
        Principal = {
          AWS = ["arn:aws:iam::${local.account_id}:root"]
        }
        Action = "sts:AssumeRole"
      }
    ]
  })
}
```

### Common Misconception vs. Reality
- **Misconception:** `:root` means *"only the AWS account root user"* or *"grants everyone in the account access."*
- **Reality:** In a trust/resource policy, `arn:aws:iam::<account-id>:root` represents **the AWS account itself** and **delegates authorization to identity-based IAM policies inside that account**. An IAM user or role in the account can assume `northstar-ops-05-workload-role` **only if** its own identity-based IAM policy explicitly allows `sts:AssumeRole` on this role.

### Why the Fallback Exists
1. `var.workload_assume_role_principals` defaults to `[]` in [`infra/variables.tf`](../infra/variables.tf).
2. AWS IAM **rejects** an `assume_role_policy` with an empty `Statement` or empty `Principal.AWS` array — `terraform apply` would fail if the variable were unset.
3. Falling back to `:root` keeps `terraform apply` valid out of the box, while populating `workload_assume_role_principals` in `terraform.tfvars` (see [`infra/terraform.tfvars.example`](../infra/terraform.tfvars.example)) locks trust down to specific developer ARNs.

### `sts:AssumeRole` Evaluation Flow (Explicit ARN vs. `:root` Fallback)

```mermaid
sequenceDiagram
    participant Dev as Local Dev IAM User (e.g. genai-local-dev)
    participant STS as AWS STS (AssumeRole)
    participant Trust as Workload Role Trust Policy (Resource-Based)
    participant IdPol as Caller's Identity-Based Policy
    participant RolePol as Workload Role Policy (Identity-Based)

    Dev->>STS: 1. sts:AssumeRole(northstar-ops-05-workload-role)
    STS->>Trust: 2. Check assume_role_policy

    alt Branch A: workload_assume_role_principals is SET
        Trust-->>STS: Exact ARN matches genai-local-dev (Allow)
        Note over STS: Same-account exact principal Allow succeeds directly
    else Branch B: workload_assume_role_principals is EMPTY (:root fallback)
        Trust-->>STS: Trusts account root (delegates to account IAM)
        STS->>IdPol: 3. Does caller have identity-based Allow for sts:AssumeRole?
        alt Caller has sts:AssumeRole Allow
            IdPol-->>STS: Allow
        else No sts:AssumeRole Allow on caller
            IdPol-->>STS: Implicit Deny (AssumeRole rejected)
        end
    end

    STS-->>Dev: 4. Returns temporary credentials (AccessKey, SecretKey, SessionToken)
    Dev->>RolePol: 5. Calls Bedrock / DynamoDB / AgentCore using temp creds
    Note over RolePol: Scoped strictly to aws_iam_role_policy.workload
```

### Trust Policy Modes Compared

| Mode | Trust Policy `Principal.AWS` | Who Can Assume the Role? | Security Posture |
| :--- | :--- | :--- | :--- |
| **Explicit ARN (Recommended)** | `["arn:aws:iam::<ID>:user/genai-local-dev"]` | **Only** the listed ARN(s) | **Strictest** — even another IAM admin with `sts:AssumeRole` on `*` is blocked unless listed |
| **`:root` Fallback** | `["arn:aws:iam::<ID>:root"]` | Any IAM user/role in the account whose **identity-based policy** allows `sts:AssumeRole` on this role | **Safe default** — blocks identities without `sts:AssumeRole`, but allows admins or broad roles in the same account |
| **Cross-Account** | `["arn:aws:iam::<OTHER_ID>:root"]` (or role ARN) | Principals in `<OTHER_ID>` that **also** have an identity-based `sts:AssumeRole` allow | Requires explicit `Allow` on **both** accounts |

---

## 4. Terraform `locals` Block in [`infra/iam.tf`](../infra/iam.tf)

A Terraform `locals` block defines reusable, module-scoped expressions (referenced via `local.<name>`) so IAM ARNs and conditions are computed once and shared cleanly across roles.

| Local Name | Expression / Purpose | Where It Is Reused |
| :--- | :--- | :--- |
| `local.account_id` | Uses `var.aws_account_id` if overridden from `"<AWS_ACCOUNT_ID>"`; otherwise resolves dynamically via `data.aws_caller_identity.current.account_id`. | Trust policy `aws:SourceAccount` conditions, Log/Bedrock/AgentCore ARNs, `:root` fallback |
| `local.agentcore_name_prefix` | `replace(var.project_prefix, "-", "_")` (e.g., `northstar-ops-05` -> `northstar_ops_05`) to satisfy Bedrock AgentCore underscore naming rules. | `InvokeAgentRuntime` ARN scope in `ui_task` and `workload` policies |
| `local.dynamodb_table_arns` | List of all 5 DynamoDB table ARNs (`employees`, `pto_requests`, `expense_claims`, `pending_actions`, `audit_log`). | `runtime` (read/write), `ui_task` (read-only), `workload` (read/write) |
| `local.bedrock_model_arns` | 3 ARN patterns for `var.foundation_model_id` (`amazon.nova-lite-v1:0`): regional foundation model, wildcard-region foundation model (`*` for cross-region routing), and account-scoped `inference-profile/us.<model_id>`. | `runtime` and `workload` policies |
| `local.bedrock_judge_model_arns` | Same 3 ARN patterns for `var.judge_model_id` (`amazon.nova-pro-v1:0`). | Concatenated with `bedrock_model_arns` in `workload` only (offline LLM-as-a-Judge evals) |

---

## 5. Complete IAM Role & Permission Topology in [`infra/iam.tf`](../infra/iam.tf)

Each component in `05_northstar_ops_agent` gets its own dedicated IAM role following least privilege.

```mermaid
flowchart LR
    subgraph Callers["Trusted Services & Principals (Resource-Based Trust Policies)"]
        S_Bedrock["bedrock.amazonaws.com"]
        S_AC_RT["bedrock-agentcore.amazonaws.com\n(Runtime microVM)"]
        S_AC_GW["bedrock-agentcore.amazonaws.com\n(MCP Gateway)"]
        S_Lambda["lambda.amazonaws.com"]
        S_ECS["ecs-tasks.amazonaws.com"]
        U_Dev["Local Dev IAM Principal\n(or :root fallback)"]
    end

    subgraph Roles["IAM Roles in infra/iam.tf"]
        R1["1. kb_service"]
        R2["2. runtime"]
        R3["3. gateway"]
        R4["4. lambda"]
        R5["5. ui_task"]
        R6["6. ecs_execution"]
        R7["7. workload"]
    end

    subgraph Resources["Scoped AWS Resources (Identity-Based Policies)"]
        Res_S3["S3 Handbook Bucket +\nTitan Embeddings Model"]
        Res_Agent["Nova Lite + KB Retrieve +\nGateway + Memory + 5 DDB Tables +\nECR + Logs + X-Ray + CW Metrics"]
        Res_Lfn["Lambda: get_employee_record"]
        Res_Emp["DynamoDB: employees (GetItem)\n+ Lambda Log Group"]
        Res_UI["AgentCore Runtime Invoke +\n5 DDB Tables (Read-Only)"]
        Res_EcsExec["Managed Policy:\nAmazonECSTaskExecutionRolePolicy"]
        Res_Dev["Nova Lite + Nova Pro Judge +\nKB + Gateway + Memory +\nRuntime Invoke + 5 DDB Tables"]
    end

    S_Bedrock -- "AssumeRole\n(SourceAccount + KB SourceArn)" --> R1 --> Res_S3
    S_AC_RT -- "AssumeRole\n(SourceAccount + AC SourceArn)" --> R2 --> Res_Agent
    S_AC_GW -- "AssumeRole\n(SourceAccount + AC SourceArn)" --> R3 --> Res_Lfn
    S_Lambda -- "AssumeRole" --> R4 --> Res_Emp
    S_ECS -- "AssumeRole" --> R5 --> Res_UI
    S_ECS -- "AssumeRole" --> R6 --> Res_EcsExec
    U_Dev -- "AssumeRole" --> R7 --> Res_Dev
```

### Summary of All 7 Roles

| # | Terraform Role Resource | Trusted Principal (Resource-Based Trust Policy) | Identity-Based Policy Type | Least-Privilege Scope |
| :---: | :--- | :--- | :--- | :--- |
| **1** | `aws_iam_role.kb_service` | `bedrock.amazonaws.com` (scoped by `SourceAccount` + KB `SourceArn`) | Inline (`aws_iam_role_policy.kb_service`) | Read handbook S3 prefix + invoke `amazon.titan-embed-text-v2:0` |
| **2** | `aws_iam_role.runtime` | `bedrock-agentcore.amazonaws.com` (scoped by `SourceAccount` + `SourceArn`) | Inline (`aws_iam_role_policy.runtime`) | Invoke Nova Lite, KB `Retrieve`, Gateway, Memory, 5 DynamoDB tables, ECR pull, CloudWatch Logs/Metrics, X-Ray |
| **3** | `aws_iam_role.gateway` | `bedrock-agentcore.amazonaws.com` (scoped by `SourceAccount` + `SourceArn`) | Inline (`aws_iam_role_policy.gateway`) | `lambda:InvokeFunction` on `get_employee_record` only |
| **4** | `aws_iam_role.lambda` | `lambda.amazonaws.com` | Inline (`aws_iam_role_policy.lambda`) | `dynamodb:GetItem` on `employees` table only + own log group + X-Ray Active Tracing |
| **5** | `aws_iam_role.ui_task` | `ecs-tasks.amazonaws.com` | Inline (`aws_iam_role_policy.ui_task`) | `InvokeAgentRuntime` (+ `InvokeAgentRuntimeForUser`) + read-only DynamoDB Inspector + X-Ray OTel export |
| **6** | `aws_iam_role.ecs_execution` | `ecs-tasks.amazonaws.com` | AWS Managed (`AmazonECSTaskExecutionRolePolicy`) | ECS agent pulling UI container image from ECR and shipping `awslogs` |
| **7** | `aws_iam_role.workload` | `var.workload_assume_role_principals` or `arn:aws:iam::<account>:root` fallback | Inline (`aws_iam_role_policy.workload`) | Local PyCharm / `pytest -m integration` access: Nova Lite + Nova Pro Judge, KB, Gateway, Memory, Runtime Invoke (+ForUser), 5 DynamoDB tables |

> **Confused Deputy Protection:** Roles 1, 2, and 3 include `Condition` blocks (`aws:SourceAccount` and `aws:SourceArn`) in their trust policies so AWS services can only assume those roles on behalf of resources belonging to your specific account and region.

---

## 6. AWS Service-to-Service Authorization Patterns & STS Token Lifecycle

Not every AWS service-to-service call uses `sts:AssumeRole`. Depending on how the two services interact, AWS uses **one of three authorization patterns**:

| Pattern | Caller Uses STS `AssumeRole`? | Where Permission Lives | Real-World Examples |
| :--- | :---: | :--- | :--- |
| **1. Push / Event-Driven (No Caller Role)** | **No** *(AWS Service Principal)* | **Target's Resource-Based Policy** (e.g., `aws_lambda_permission` with `SourceAccount` + `SourceArn`) | `S3 → Lambda`, `SNS → Lambda`, `API Gateway → Lambda`, `EventBridge Rule → Lambda` |
| **2. IAM Service / Execution Role** *(used in `05_*`)* | **Yes** *(temp `ASIA...` STS creds)* | **Caller Role's Identity-Based Policy** (+ Role's Trust Policy) | `AgentCore Gateway → Lambda`, `ECS UI → AgentCore`, `Bedrock KB → S3`, `Step Functions → Lambda` |
| **3. Event-Source Polling (Pull)** | **Target uses its own Role** | **Target Role's Identity-Based Policy** | `SQS → Lambda`, `Kinesis → Lambda`, `DynamoDB Streams → Lambda` |

### How AWS STS Issues & Delivers Temporary Credentials (`ASIA...`)
**AWS STS (Security Token Service)** is the single token issuer behind **every** IAM Role in AWS. It mints short-lived credentials (`AccessKeyId` starting with `ASIA...`, `SecretAccessKey`, `SessionToken`) and rotates them automatically. Services differ only in **how they hand those credentials to your code**:
* **AWS Lambda:** Assumes the Execution Role before invoking `handler.py` and injects `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, and `AWS_SESSION_TOKEN` directly into the container's environment variables.
* **ECS Fargate:** Assumes the Task Role and serves rotating STS credentials via the task's private local metadata endpoint (`169.254.170.2` / `AWS_CONTAINER_CREDENTIALS_RELATIVE_URI`).
* **EC2:** Serves rotating STS credentials via IMDSv2 (`169.254.169.254`).
* **Bedrock AgentCore / Bedrock KB:** The managed AWS service plane assumes your service/runtime role and signs downstream SDK calls automatically.

*(The only two cases that do **not** use STS are static IAM User keys `AKIA...` and direct service-principal pushes like `S3 → Lambda`.)*

### When Is Each Policy Checked? — Two-Hop Example (`AgentCore Gateway → Lambda → DynamoDB`)

A key rule of AWS IAM: **STS checks the Trust Policy when minting a token**, whereas **the receiving AWS API checks the Identity-Based Policy at the front door *before* executing the request**.

```mermaid
sequenceDiagram
    participant GW as AgentCore Gateway
    participant STS as AWS STS
    participant LAPI as AWS Lambda API + IAM
    participant Lfn as Lambda (handler.py)
    participant DAPI as DynamoDB API + IAM

    Note over GW,LAPI: HOP 1 — Gateway invokes Lambda (gateway-role has ZERO DynamoDB permissions)
    GW->>STS: 1. sts:AssumeRole(northstar-ops-05-gateway-role)
    Note over STS: Checks gateway-role TRUST POLICY (SourceAccount + SourceArn)
    STS-->>GW: Temp Creds #1 (ASIA_GW)
    GW->>LAPI: 2. SigV4-signed lambda:InvokeFunction (using ASIA_GW)
    Note over LAPI: IAM CHECK #1 (BEFORE Lambda starts): Does gateway-role IDENTITY POLICY allow InvokeFunction on get_employee_record?
    LAPI->>Lfn: 3. Allowed -> Launch handler.py

    Note over Lfn,DAPI: HOP 2 — Lambda reads DynamoDB (lambda-role has GetItem on employees ONLY)
    Lfn->>STS: 4. Lambda service assumes northstar-ops-05-lambda-role (checks TRUST POLICY)
    STS-->>Lfn: Temp Creds #2 (ASIA_LMD injected into Lambda env vars)
    Lfn->>DAPI: 5. SigV4-signed dynamodb:GetItem (using ASIA_LMD)
    Note over DAPI: IAM CHECK #2 (BEFORE reading row): Does lambda-role IDENTITY POLICY allow GetItem on employees?
    DAPI-->>Lfn: 6. Allowed -> Returns employee record
```

> **Contrast with `S3 → Lambda` (Pattern 1):** An S3 bucket has no IAM role, so S3 skips Step 1 (`sts:AssumeRole`) and calls the Lambda API directly as `s3.amazonaws.com`. Lambda checks its own resource-based policy (`aws_lambda_permission`) at Step 3, and **then** Lambda performs Hop 2 (assuming its own Execution Role via STS to call DynamoDB or CloudWatch Logs).
