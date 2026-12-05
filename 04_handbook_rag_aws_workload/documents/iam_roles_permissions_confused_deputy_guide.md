# IAM Roles, Permissions & Confused-Deputy Protection Guide (`04_handbook_rag_aws_workload`)

> **Project Context:** `04_handbook_rag_aws_workload` (Northstar Cloud Employee Handbook RAG on Amazon ECS Fargate + ALB + Amazon Bedrock)
>
> **Purpose:** A beginner-friendly visual reference explaining every IAM identity and role in this workload, how Trust Policies vs. Permissions Policies work, which AWS resources each role unlocks, how Terraform avoids circular IAM dependencies, and how `aws:SourceAccount` / `aws:SourceArn` prevent confused-deputy attacks.

---

## 1. Meet the Entities & Their Roles

| Entity | Real-World Analogy | Exact Role in `04_handbook_rag_aws_workload` |
| :--- | :--- | :--- |
| **Terraform (`admin` profile)** | **Building contractor** | Reads `.tf` files, resolves dependencies in order, and creates/destroys IAM roles, S3, Bedrock, VPC, ALB, ECR, and ECS resources. |
| **`kb_service` Role**<br>(`northstar-handbook-04-kb-service-role`) | **Warehouse badge for Bedrock** | Service role assumed by Bedrock during ingestion sync to read `s3://.../handbook/*.md` and invoke Titan Text Embeddings V2. |
| **`ecs_execution` Role**<br>(`northstar-handbook-04-ecs-execution-role`) | **Building facilities badge for Fargate** | Service role assumed by the ECS Fargate platform agent to pull your Docker image from ECR and ship container logs to CloudWatch. |
| **`workload` Role**<br>(`northstar-handbook-04-workload-role`) | **Employee query badge for your app** | Runtime role used by your Python/Gradio application (locally via STS or inside ECS Fargate) to query the `04` Knowledge Base and invoke Nova Micro/Lite. |
| **Trust Policy** *(on a role)* | **Badge desk security check** | Decides **WHO** is allowed to assume the role (`sts:AssumeRole`) and under what conditions (`aws:SourceAccount`, `aws:SourceArn`). |
| **Permissions Policy** *(on a role)* | **Doors the badge unlocks** | Decides **WHAT** AWS APIs and resources the role can access once assumed (`s3:GetObject`, `bedrock:Retrieve`, `bedrock:InvokeModel`, etc.). |
| **`bedrock.amazonaws.com`** | **Shared courier service ("Deputy")** | Multi-tenant AWS service shared by *all* AWS customers. Acts on behalf of whichever Knowledge Base triggered it. |
| **AWS STS** (`sts:AssumeRole`) | **Badge-issuing security guard** | Evaluates the Trust Policy + AWS-injected metadata (`aws:SourceAccount`, `aws:SourceArn`) and issues short-lived temporary credentials (`ASIA...`). |
| **Knowledge Base (`handbook`)**<br>(`northstar-handbook-04-kb`) | **The vector search index** | Managed Bedrock Knowledge Base storing embedded handbook chunks. Needs `kb_service.arn` at creation time so it knows which badge to use when syncing. |

---

## 2. High-Level Architecture — All 4 Identities, Roles, Permissions & AWS Resources

```text
====================================================================================================
 PHASE 1: BUILD & TEARDOWN (One-time setup / deploy / destroy)
====================================================================================================

  [Developer CLI: `admin` profile (non-root)]
         │
         │  Permissions: IAM CreateRole / PassRole, S3, Bedrock, VPC, ALB, ECR, ECS
         ▼
  ┌──────────────────────────────────────────────────────────────────────────────────────────┐
  │ Provisions & tears down ALL AWS resources via Terraform (`infra/`):                      │
  │   • 3 IAM Roles below      • S3 Bucket + 4 `.md` files    • Bedrock KB + S3 Data Source  │
  │   • VPC / Subnets / ALB    • ECR Repo + CloudWatch Logs   • ECS Cluster / Task / Service │
  │ Also pushes Docker image to ECR and triggers `start-ingestion-job`                       │
  └──────────────────────────────────────────────────────────────────────────────────────────┘


====================================================================================================
 PHASE 2: KNOWLEDGE BASE INGESTION (Indexing handbook files into vectors)
====================================================================================================

  [Amazon Bedrock Service] ──(sts:AssumeRole)──► [IAM Role: northstar-handbook-04-kb-service-role]
   (`bedrock.amazonaws.com`)                        │
                                                    │  TRUST CHECK (Confused-Deputy Guard):
                                                    │   ✓ Principal: bedrock.amazonaws.com
                                                    │   ✓ aws:SourceAccount == <AWS_ACCOUNT_ID>
                                                    │   ✓ aws:SourceArn     == us-east-1:...:knowledge-base/*
                                                    │
         ┌──────────────────────────────────────────┴──────────────────────────────────────────┐
         │ s3:ListBucket, s3:GetBucketLocation,                                                │ bedrock:InvokeModel
         │ s3:GetObject                                                                        │
         ▼                                                                                     ▼
  ┌────────────────────────────────────────────┐                        ┌─────────────────────────────────────────┐
  │ Amazon S3 Bucket                           │                        │ Amazon Bedrock Embedding Model          │
  │ `northstar-handbook-04-kb-<account>`       │                        │ `amazon.titan-embed-text-v2:0`          │
  │  └─ `handbook/*.md` (4 policy files)       │                        │  (1024-dim vectors → Managed KB store)  │
  └────────────────────────────────────────────┘                        └─────────────────────────────────────────┘


====================================================================================================
 PHASE 3A: CONTAINER STARTUP (AWS Fargate platform boots your container)
====================================================================================================

  [ECS Fargate Platform Agent] ──(sts:AssumeRole)──► [IAM Role: northstar-handbook-04-ecs-execution-role]
   (`ecs-tasks.amazonaws.com`)                          │
                                                        │  TRUST CHECK:
                                                        │   ✓ Principal: ecs-tasks.amazonaws.com
                                                        │  POLICY: AmazonECSTaskExecutionRolePolicy
         ┌──────────────────────────────────────────────┴──────────────────────────────────────┐
         │ ecr:GetAuthorizationToken,                                                          │ logs:CreateLogStream,
         │ ecr:BatchGetImage, ecr:GetDownloadUrlForLayer                                       │ logs:PutLogEvents
         ▼                                                                                     ▼
  ┌────────────────────────────────────────────┐                        ┌─────────────────────────────────────────┐
  │ Amazon ECR Repository                      │                        │ Amazon CloudWatch Log Group             │
  │ `northstar-handbook-04-app:latest`         │                        │ `/ecs/northstar-handbook-04`            │
  │  (Pulls Docker image to start container)   │                        │  (Captures app stdout/stderr logs)      │
  └────────────────────────────────────────────┘                        └─────────────────────────────────────────┘


====================================================================================================
 PHASE 3B: APPLICATION RUNTIME (Answering user questions — Local PyCharm OR AWS Fargate)
====================================================================================================

  ┌──────────────────────────────┐                ┌──────────────────────────────┐
  │ Local PyCharm / pytest       │                │ Running ECS Fargate Container│
  │ (`genai-local-dev` user)     │                │ (Python + Gradio on :7860    │
  │  └─ needs `sts:AssumeRole`   │                │  behind ALB on :80)          │
  └──────────────┬───────────────┘                └──────────────┬───────────────┘
                 │ sts:AssumeRole                                │ sts:AssumeRole (automatic)
                 └──────────────────────┐  ┌─────────────────────┘
                                        ▼  ▼
                     [IAM Role: northstar-handbook-04-workload-role]
                                        │
                                        │  TRUST CHECK:
                                        │   ✓ Service: ecs-tasks.amazonaws.com
                                        │   ✓ AWS ARN: arn:aws:iam::<AWS_ACCOUNT_ID>:user/genai-local-dev
                                        │
         ┌──────────────────────────────┴──────────────────────────────────────────────────────┐
         │ bedrock:Retrieve                                                                    │ bedrock:InvokeModel
         │                                                                                     │ bedrock:InvokeModelWithResponseStream
         ▼                                                                                     ▼
  ┌────────────────────────────────────────────┐                        ┌─────────────────────────────────────────┐
  │ Amazon Bedrock Managed Knowledge Base      │                        │ Amazon Bedrock Runtime Models           │
  │ `northstar-handbook-04-kb`                 │                        │  • `amazon.nova-micro-v1:0` (Answers)   │
  │  (EXACT KB ARN — cannot touch `03` KB!)    │                        │  • `amazon.nova-lite-v1:0`  (Eval Judge)│
  └────────────────────────────────────────────┘                        └─────────────────────────────────────────┘
```

---

## 3. End-to-End Lifecycle Timeline (When Each Role Wakes Up)

```text
  [1. Terraform Apply]         [2. KB Sync Job]            [3. Fargate Boot]           [4. User Asks Question]
   Identity: `admin`            Identity: `kb_service`      Identity: `ecs_execution`   Identity: `workload`
         │                            │                           │                           │
         ▼                            ▼                           ▼                           ▼
   Creates IAM, S3,             Bedrock reads S3            Fargate pulls Docker        Browser → ALB (:80)
   Bedrock KB, VPC,             `handbook/*.md` &           image from ECR &            → Gradio (:7860)
   ALB, ECR, ECS                embeds via Titan V2         opens CloudWatch logs       → Retrieve (KB)
                                                                                        → Converse (Nova Micro)
```

---

## 4. Quick-Reference Permissions Summary

| IAM Identity / Role | Who Can Assume It (**Trust Policy**) | Key Permissions (**Permissions Policy**) | Target AWS Resources |
| :--- | :--- | :--- | :--- |
| **`admin`** *(CLI profile)* | Human admin (non-root) | Full IaC provisioning (`iam:CreateRole`, `iam:PassRole`, S3, Bedrock, VPC, ALB, ECR, ECS) | All `04_*` resources (create, sync, destroy) |
| **`kb_service`** *(Role)* | `bedrock.amazonaws.com` **only** when `aws:SourceAccount` = `<AWS_ACCOUNT_ID>` and `aws:SourceArn` = `us-east-1` KB | `s3:ListBucket`, `s3:GetBucketLocation`, `s3:GetObject`, `bedrock:InvokeModel` | S3 `handbook/*` + `amazon.titan-embed-text-v2:0` |
| **`ecs_execution`** *(Role)* | `ecs-tasks.amazonaws.com` | `AmazonECSTaskExecutionRolePolicy` (ECR pull + CloudWatch log writes) | ECR repo `northstar-handbook-04-app` + Log group `/ecs/northstar-handbook-04` |
| **`workload`** *(Role)* | `ecs-tasks.amazonaws.com` **and** `user/genai-local-dev` (via STS) | `bedrock:Retrieve`, `bedrock:InvokeModel`, `bedrock:InvokeModelWithResponseStream` | **Exact** `04` KB ARN + `amazon.nova-micro-v1:0` + `amazon.nova-lite-v1:0` |

### Why This Separation Matters (Least Privilege)
* **`workload`** cannot touch S3, ECR, or IAM—it can **only** query the exact `04` Knowledge Base and invoke Nova Micro / Nova Lite.
* **`ecs_execution`** cannot call Bedrock or read S3—it only pulls container images and delivers CloudWatch logs.
* **`kb_service`** cannot be hijacked by another AWS account—it only reads your S3 handbook prefix and calls Titan Embed V2 for a Knowledge Base inside your account and region.

---

## 5. Deep-Dive: Two Key Technical Challenges Explained

### Challenge #1 — The Chicken-and-Egg Problem (Terraform Creation Order)

Why can we lock `workload`'s `bedrock:Retrieve` to the **exact KB ARN**, while `kb_service`'s trust policy uses **`knowledge-base/*`** scoped to your account and region?

#### Why `kb_service` CANNOT Reference `handbook.arn` (Circular Dependency ❌)

```text
   Step 1: Create kb_service role?
   "Wait — I need handbook.arn to write my trust policy!"
                 │                                  ▲
                 │ (blocked waiting for KB)         │ (blocked waiting for Role)
                 ▼                                  │
   Step 2: Create Bedrock Knowledge Base (handbook)?
   "Wait — AWS requires role_arn = kb_service.arn before I can be created!"

   ==> DEADLOCK! Terraform fails with: Error: Cycle
```

#### How `knowledge-base/*` + `aws:SourceAccount` Solves It (Clean One-Way Order ✅)

```text
  [1. aws_iam_role.kb_service]
        Trust Policy uses values KNOWN BEFORE KB EXISTS:
          • aws:SourceAccount = "<AWS_ACCOUNT_ID>"
          • aws:SourceArn     = "arn:aws:bedrock:us-east-1:<AWS_ACCOUNT_ID>:knowledge-base/*"
                │
                ▼  (passes kb_service.arn)
  [2. aws_bedrockagent_knowledge_base.handbook]
        AWS creates the KB and generates its unique ID & ARN:
          arn:aws:bedrock:us-east-1:<AWS_ACCOUNT_ID>:knowledge-base/<KB_ID>
                │
                ▼  (now handbook.arn EXISTS!)
  [3. aws_iam_role_policy.workload]
        Permissions Policy CAN lock bedrock:Retrieve to the EXACT ARN:
          Resource = aws_bedrockagent_knowledge_base.handbook.arn
                │
                ▼
  [4. aws_ecs_task_definition.app  ──►  aws_ecs_service.app]
```

---

### Challenge #2 — Confused-Deputy Protection at Runtime (`aws:SourceAccount` & `aws:SourceArn`)

`bedrock.amazonaws.com` is a shared service used by every AWS customer. Without a `Condition` block, any other AWS account that learns your `kb_service` role ARN could trick Bedrock (the shared "deputy") into assuming your role on their behalf.

Whenever `bedrock.amazonaws.com` calls `sts:AssumeRole`, AWS automatically attaches unforgeable metadata (`aws:SourceAccount` and `aws:SourceArn`) identifying which account and resource initiated the request.

#### Path A — Your Own `04` Knowledge Base Syncs (ALLOWED ✅)

```text
  [Your Account: <AWS_ACCOUNT_ID>]
  [Bedrock KB: northstar-handbook-04-kb (us-east-1)]
        │
        │  1. Triggers ingestion sync
        ▼
  [bedrock.amazonaws.com (Shared AWS Service)]
        │
        │  2. Calls sts:AssumeRole(northstar-handbook-04-kb-service-role)
        │     AWS automatically attaches trusted context:
        │       • Principal:         bedrock.amazonaws.com
        │       • aws:SourceAccount: "<AWS_ACCOUNT_ID>"
        │       • aws:SourceArn:     "arn:aws:bedrock:us-east-1:<AWS_ACCOUNT_ID>:knowledge-base/<KB_ID>"
        ▼
  [AWS STS / IAM Trust Policy Check]
        │  ✓ Principal == bedrock.amazonaws.com?              YES
        │  ✓ SourceAccount == <AWS_ACCOUNT_ID>?               YES
        │  ✓ SourceArn matches us-east-1:...:knowledge-base/*? YES
        ▼
  [Temporary STS Credentials Issued]
        │
        ├──► Reads s3://northstar-handbook-04-kb-<AWS_ACCOUNT_ID>/handbook/*.md
        └──► Calls amazon.titan-embed-text-v2:0 to embed chunks
```

#### Path B — Another Account Tries to Abuse Your Role ARN (BLOCKED ❌)

```text
  [Other Account: 999999999999 (Attacker / Misconfigured Account)]
  [Their Bedrock KB passes YOUR role ARN: .../northstar-handbook-04-kb-service-role]
        │
        ▼
  [bedrock.amazonaws.com (Shared "Deputy")]
        │
        │  Calls sts:AssumeRole(YOUR kb_service role)
        │  AWS automatically attaches REAL caller metadata (cannot be spoofed):
        │    • Principal:         bedrock.amazonaws.com
        │    • aws:SourceAccount: "999999999999"              <-- NOT YOUR ACCOUNT!
        │    • aws:SourceArn:     "arn:aws:bedrock:...:999999999999:knowledge-base/OTHER99"
        ▼
  [AWS STS / IAM Trust Policy Check]
        │  ✓ Principal == bedrock.amazonaws.com?              YES (without Condition, this alone would pass!)
        │  ✗ SourceAccount == <AWS_ACCOUNT_ID>?               NO  --> ACCESS DENIED!
        │  ✗ SourceArn matches your account + us-east-1?      NO  --> ACCESS DENIED!
        ▼
  [Request Rejected — Your S3 Bucket & Bedrock Billing Stay Safe]
```

#### Resulting Hardened Trust Policy Snippet (`infra/iam.tf`)

```hcl
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "AllowBedrockAssumeRole"
        Effect = "Allow"
        Principal = {
          Service = "bedrock.amazonaws.com"
        }
        Action = "sts:AssumeRole"
        Condition = {
          StringEquals = {
            "aws:SourceAccount" = local.account_id
          }
          ArnLike = {
            "aws:SourceArn" = "arn:aws:bedrock:${var.aws_region}:${local.account_id}:knowledge-base/*"
          }
        }
      }
    ]
  })
```
