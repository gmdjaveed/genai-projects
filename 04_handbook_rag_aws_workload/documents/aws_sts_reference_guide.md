# AWS Security Token Service (STS) — Basics & Project Reference Guide

> **Project Context:** `04_handbook_rag_aws_workload` (Northstar Cloud Employee Handbook RAG on Amazon ECS Fargate + ALB + Amazon Bedrock)  
> **Purpose:** A beginner-friendly reference explaining **AWS Security Token Service (STS)** (mapped to Java/Spring Security concepts), how temporary credentials and `AssumeRole` work, how STS connects local PyCharm testing to ECS Fargate cloud execution using a single dedicated workload role, and CLI verification/troubleshooting tips.  
> **Companion Guides:** See [`iam_roles_permissions_confused_deputy_guide.md`](./iam_roles_permissions_confused_deputy_guide.md) for visual IAM role & confused-deputy diagrams, and [`../infra/README.md`](../infra/README.md) for the step-by-step local STS profile setup & Terraform runbook.

---

## 1. What Is AWS STS & Why Does It Exist?

**AWS Security Token Service (STS)** is a global AWS service that issues **short-lived, temporary security credentials** so applications and developers can access AWS resources without relying on permanent passwords or long-lived IAM user access keys.

### Enterprise / Spring Security Mental Model

| AWS STS Concept | Plain-English Meaning | Java / Enterprise Security Equivalent |
| :--- | :--- | :--- |
| **AWS STS** | Token vending service that issues temporary, auto-expiring credentials. | Like an OAuth 2.0 Authorization Server / Security Token Service issuing short-lived bearer tokens. |
| **Temporary Credential Bundle** | Three values returned together: `AccessKeyId` (starts with `ASIA...`), `SecretAccessKey`, and `SessionToken`. | Like a short-lived JWT access token + signing context that expires automatically. |
| **Long-Lived IAM User Key** | Static `AccessKeyId` (starts with `AKIA...`) + `SecretAccessKey` that never expire until manually rotated or deleted. | Like a hardcoded service-account password or non-expiring API key (avoided in regulated environments). |
| **IAM Role + `AssumeRole`** | A permission bundle with **no permanent keys**; an authorized caller assumes it via STS to obtain temporary `ASIA...` credentials. | Like assuming a scoped service role / principal context for a single session. |
| **AWS CloudTrail Audit Event** | Logs every `AssumeRole` and `GetCallerIdentity` call with caller identity, target role ARN, timestamp, and session name. | Like enterprise security audit logs tracking principal impersonation / token issuance. |

---

## 2. How `AssumeRole` Works (Two-Sided Authorization)

For AWS STS to issue temporary credentials for an IAM Role, **both sides of the trust boundary must agree**:

1. **Caller Identity Policy ("Am I allowed to ask for this role?"):**
   * The calling principal (e.g., `genai-local-dev` via `northstar-handbook-local-dev-policy`) must have `sts:AssumeRole` permission targeting the Role ARN.
2. **Target Role Trust Policy ("Does this role trust me?"):**
   * The target role's trust policy must explicitly list the caller (an AWS account/principal or an AWS service principal such as `ecs-tasks.amazonaws.com` or `bedrock.amazonaws.com`) with `"Action": "sts:AssumeRole"`.

```text
[Local Developer Session / AWS Compute Service]
          │
          ├── 1. Requests temporary credentials from AWS STS
          ▼
     [AWS STS]
          ├── Check A: Does caller's IAM policy allow `sts:AssumeRole` on target role?
          └── Check B: Does target role's Trust Policy allow this caller/service?
                    │ (Both Pass)
                    ▼
          Issues Temporary Credentials:
            • AccessKeyId:     ASIA...
            • SecretAccessKey: <temporary-secret>
            • SessionToken:    <cryptographic-session-token>
            • Expiration:      e.g., 1 hour (auto-refreshed by boto3/ECS)
                    │
                    ▼
     [boto3 / AWS CLI] ──► Signs Bedrock KB (`retrieve`) & Nova Micro (`converse`) requests
```

---

## 3. Core STS APIs & CLI Commands

| STS Operation / CLI Command | What It Does | When We Use It in `04_*` |
| :--- | :--- | :--- |
| **`aws sts get-caller-identity`** | Returns `UserId`, `Account`, and `Arn` of the active AWS credentials (never requires extra IAM permissions). | Confirming whether your shell/PyCharm is using `user/...`, `assumed-role/northstar-handbook-04-workload-role/...`, or `admin`. |
| **`sts:AssumeRole`** | Exchanges caller authorization for temporary credentials (`ASIA...`) scoped to the target role's permissions. | Used automatically by AWS CLI / `boto3` when a `~/.aws/config` profile specifies `role_arn` + `source_profile`. |
| **`sts:GetSessionToken`** | Issues temporary credentials for an IAM user (commonly paired with MFA). | Obtaining short-lived MFA-backed session credentials when direct IAM user calls are needed. |
| **ECS Container Metadata / Task Role** | Amazon ECS invokes STS behind the scenes and injects rotating temporary credentials into the Fargate task environment. | Used automatically by `boto3` inside our ECS Fargate container—zero keys or `AWS_PROFILE` needed. |

> *(Note: `aws sts get-caller-identity` only reports **who** you are authenticating as—it does not list every IAM permission attached to that identity.)*

---

## 4. How STS Powers `04_handbook_rag_aws_workload` Across Local & Cloud

A key requirement of `04_handbook_rag_aws_workload` is **using the exact same dedicated workload role (`northstar-handbook-04-workload-role`) both locally in PyCharm and remotely on ECS Fargate**, without long-lived human group keys baked into the app:

```text
                       [northstar-handbook-04-workload-role]
                         Permissions (Least Privilege):
                           • bedrock:Retrieve (exact 04_* Knowledge Base ARN)
                           • bedrock:InvokeModel (amazon.nova-micro-v1:0 & amazon.nova-lite-v1:0)
                                  ▲                        ▲
         (Local PyCharm / CLI)    │                        │    (AWS ECS Fargate)
         STS AssumeRole via       │                        │    ECS Task Role attached
         ~/.aws/config profile    │                        │    to Task Definition
                 │                │                        │            │
                 └────────────────┘                        └────────────┘
                 boto3 gets temporary `ASIA...`            boto3 gets temporary `ASIA...`
                 credentials + SessionToken                credentials + SessionToken
```

### A. Configuring Local Role Assumption in `~/.aws/config` (PyCharm & CLI)

Once Terraform creates `northstar-handbook-04-workload-role` (and outputs `workload_role_arn`), add a role-assumption profile in `~/.aws/config`:

```ini
[profile northstar-04-workload]
role_arn = arn:aws:iam::<AWS_ACCOUNT_ID>:role/northstar-handbook-04-workload-role
source_profile = genai-dev
region = us-east-1
output = json
```

* When `AWS_PROFILE=northstar-04-workload` is set in `.env` (or PyCharm's Run Configuration), `boto3` automatically calls `sts:AssumeRole`, caches the temporary credentials in memory, and refreshes them before expiration.
* Verify your active STS session anytime with:

```bash
aws sts get-caller-identity --profile northstar-04-workload
```

Expected `Arn` format:

```text
arn:aws:sts::<AWS_ACCOUNT_ID>:assumed-role/northstar-handbook-04-workload-role/botocore-session-...
```

### B. Running Inside Amazon ECS on Fargate (Zero Config Credentials)

* In `infra/ecs_fargate.tf`, `task_role_arn = aws_iam_role.workload.arn` attaches `northstar-handbook-04-workload-role` directly to the running container.
* Inside ECS Fargate, **do not set `AWS_PROFILE`**. `boto3.Session(region_name="us-east-1")` automatically reads temporary STS credentials from the ECS container credentials endpoint and rotates them seamlessly.

---

## 5. Practical Guardrails & Troubleshooting

1. **Separate Provisioning (`admin`) from Runtime (`workload`):**
   * Run `terraform apply` and `terraform destroy` with your non-root `admin` profile (`iam:CreateRole`, `iam:PassRole`, ECS/ALB/S3/KB permissions).
   * Run `python -m app.ui`, `pytest`, and the ECS Fargate task with `northstar-handbook-04-workload-role`.
2. **Watch Shell Environment Variable Precedence:**
   * If `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, or `AWS_SESSION_TOKEN` are already exported in your shell, they override `AWS_PROFILE`. Check with `env | grep -E '^AWS_'` (Bash/Cygwin) or `Get-ChildItem Env:AWS_*` (PowerShell) if `get-caller-identity` shows an unexpected ARN.
3. **`AccessDenied` on `sts:AssumeRole`:**
   * Check two places: (a) ensure your `source_profile` identity (`genai-local-dev`) has permission to call `sts:AssumeRole` on `northstar-handbook-04-workload-role`, and (b) ensure `workload_assume_role_principals` in `infra/terraform.tfvars` (used by `infra/iam.tf`) includes your user ARN.
4. **Never Commit Session Tokens or Account IDs:**
   * Keep `.env` out of Git (`.gitignore`) and use `<AWS_ACCOUNT_ID>` placeholders in committed documentation and `.tfvars.example` templates.
