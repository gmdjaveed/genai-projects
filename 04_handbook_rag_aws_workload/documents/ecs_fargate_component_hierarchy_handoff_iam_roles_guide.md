# Amazon ECS on Fargate — Component Hierarchy, Control Handoff & IAM Roles

> **Project Context:** `04_handbook_rag_aws_workload` (Northstar Cloud Employee Handbook RAG)
>
> **Purpose:** Visual and architectural guide showing how Amazon ECS on Fargate components are structured hierarchically, what controls what during startup vs. runtime, and why **CloudWatch Logs** belongs on `northstar-handbook-04-ecs-execution-role` while **Amazon Bedrock** belongs on `northstar-handbook-04-workload-role`.

---

## 1. Component Hierarchy Diagram (What Controls What)

In **Amazon ECS on AWS Fargate**, infrastructure orchestration and application business execution live in clearly separated layers:

```text
+---------------------------------------------------------------------------------------------------+
| AWS VPC (us-east-1)                                                                               |
|                                                                                                   |
|  [Application Load Balancer (ALB)]  (Public Subnets, Port :80)                                    |
|     │  • Receives external HTTP requests from user browser / tests                                |
|     │  • Evaluates Listener Rules & forwards traffic to Target Group                              |
|     ▼                                                                                             |
|  [ALB Target Group]  (Port :7860, Health Check: HTTP GET `/`)                                    |
|     │  • Tracks healthy ECS Task private IPs                                                      |
|     │  • Routes incoming requests only to healthy containers                                      |
|     ▼                                                                                             |
|  [ECS Cluster: `northstar-handbook-04-cluster`]                                                   |
|     │  • Logical serverless compute boundary (zero EC2 servers to manage)                         |
|     ▼                                                                                             |
|  [ECS Service: `northstar-handbook-04-service`]                                                   |
|     │  • Supervises desired task count (`desired_count = 1`)                                      |
|     │  • Automatically replaces crashed or unhealthy tasks                                        |
|     │  • Registers/deregisters Task ENI private IPs with the ALB Target Group                     |
|     ▼                                                                                             |
|  [ECS Task Definition: `northstar-handbook-04-task` (Blueprint)]                                  |
|     ├── Compute Sizing: `0.5 vCPU`, `1 GB RAM`, `X86_64`, `awsvpc` network mode                   |
|     ├── Role #1 (`executionRoleArn`): `northstar-handbook-04-ecs-execution-role`  ◄── INFRA AGENT |
|     ├── Role #2 (`taskRoleArn`):      `northstar-handbook-04-workload-role`       ◄── PYTHON APP  |
|     ▼                                                                                             |
|  [Running ECS Task (`awsvpc` ENI + Private IP in Private Subnet)]                                 |
|     │                                                                                             |
|     ├──► [ECS / Fargate Platform Agent (Outside Container)]                                       |
|     │       • Uses Role #1 (`northstar-handbook-04-ecs-execution-role`)                           |
|     │       • Pulls image from Amazon ECR + streams `stdout`/`stderr` to CloudWatch Logs          |
|     │                                                                                             |
|     └──► [Docker Container (`python -m app.ui` listening on `0.0.0.0:7860`)]                      |
|             • Uses Role #2 (`northstar-handbook-04-workload-role` via STS metadata)               |
|             • Calls Bedrock KB (`retrieve`) + `amazon.nova-micro-v1:0` (`converse`)               |
+---------------------------------------------------------------------------------------------------+
```

---

## 2. Two-Phase Handoff Flow (Startup Control Plane vs. Runtime Data Plane)

Understanding **who performs each action** makes the IAM role split completely intuitive:

```text
=====================================================================================================
PHASE 1: INFRASTRUCTURE STARTUP & LOG SHIPPING (Controlled by ECS / Fargate Platform Agent)
         Active Identity: `northstar-handbook-04-ecs-execution-role`
=====================================================================================================

  [ECS Service] ──(1. Launches Task from Task Definition)──► [ECS / Fargate Agent]
                                                                    │
         ┌──────────────────────────────────────────────────────────┼───────────────────────┐
         │ (2a. ecr:BatchGetImage / GetDownloadUrlForLayer)         │ (2b. logs:CreateLogStream / PutLogEvents)
         ▼                                                          ▼                       │
   [Amazon ECR]                                           [Amazon CloudWatch Logs]          │
   Pulls Docker image                                     `/ecs/northstar-handbook-04`      │
   `northstar-handbook-04:latest`                                   ▲                       │
         │                                                          │                       │
         └──► (3. Starts container process `python -m app.ui`) ─────┴──(4. Captures stdout/stderr)


=====================================================================================================
PHASE 2: LIVE REQUEST PROCESSING (Controlled by Your Python Application Code)
         Active Identity: `northstar-handbook-04-workload-role` (Temporary STS Credentials)
=====================================================================================================

  [User Browser]
        │  1. HTTP :80 (`http://<ALB_DNS_NAME>`)
        ▼
  [Application Load Balancer] ──► [Target Group :7860] ──► [Container: `app.ui` + `app.rag_service`]
                                                                  │
                                                                  │ 2. `boto3` auto-fetches STS token
                                                                  │    from ECS Task Metadata endpoint
                                                                  ▼
                                                     [northstar-handbook-04-workload-role]
                                                       ├── 3a. `bedrock:Retrieve` ──► Bedrock KB (04_*)
                                                       └── 3b. `bedrock:InvokeModel` ──► Nova Micro 1.0
```

---

## 3. Why CloudWatch Logs Belongs on `ecs-execution-role` (Not `workload-role`)

| Question | Answer |
| :--- | :--- |
| **Who sends logs to CloudWatch?** | The **ECS / Fargate container runtime (`awslogs` log driver)**—an AWS infrastructure agent running *outside* your Python process—captures everything your container writes to `stdout` and `stderr` (`print(...)` or Python `logging`) and ships it to CloudWatch Logs. |
| **Does `app.py` / `rag_service.py` call CloudWatch APIs?** | **No.** Your Python code simply writes to standard console output (`stdout`/`stderr`) and never instantiates `boto3.client("logs")`. |
| **Why keep CloudWatch off `workload-role`?** | **Principle of Least Privilege & Blast-Radius Containment:** Because the Fargate agent owns container startup and log transport, those permissions stay on `northstar-handbook-04-ecs-execution-role`. Your application's `northstar-handbook-04-workload-role` holds *only* `bedrock:Retrieve` and `bedrock:InvokeModel`—even if application code has a bug, it cannot alter log groups or infrastructure resources. |

---

## 4. Summary Matrix of Responsibilities & Attached IAM Policies

| Layer / Component | Controller / Actor | Attached IAM Role | Exact Permissions Scope |
| :--- | :--- | :--- | :--- |
| **IaC Provisioning & Teardown** | Engineer CLI (`terraform apply` / `destroy`) | `admin` CLI profile | `iam:CreateRole`, `iam:PassRole`, `ec2:*`, `ecs:*`, `ecr:*`, `s3:*`, `bedrock:*` |
| **Bedrock KB Ingestion Sync** | Amazon Bedrock Service (`bedrock.amazonaws.com`) | `northstar-handbook-04-kb-service-role` | `s3:ListBucket` & `s3:GetObject` on `04_*` bucket; `bedrock:InvokeModel` on `amazon.titan-embed-text-v2:0` |
| **Container Image Pull & Log Shipping** | ECS / Fargate Agent (`ecs-tasks.amazonaws.com`) | `northstar-handbook-04-ecs-execution-role` | `ecr:GetAuthorizationToken`, `ecr:BatchGetImage`, `logs:CreateLogStream`, `logs:PutLogEvents` (`AmazonECSTaskExecutionRolePolicy`) |
| **RAG Query & Answer Generation** | Python Container (`boto3` inside `app.rag_service`) | `northstar-handbook-04-workload-role` | `bedrock:Retrieve` on `04_*` KB ARN; `bedrock:InvokeModel` on `amazon.nova-micro-v1:0` |