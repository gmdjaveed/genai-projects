# Amazon ECS on AWS Fargate + Application Load Balancer (ALB) — Reference Guide

> **Project Context:** `04_handbook_rag_aws_workload` (Northstar Cloud Employee Handbook RAG)  
> **Purpose:** A beginner-friendly, enterprise-aligned reference explaining how our containerized Python/Gradio + Amazon Bedrock RAG application runs on **Amazon ECS with AWS Fargate** behind an **Application Load Balancer (ALB)**, mapped to familiar Java/Spring Boot concepts.

---

## 1. Core Building Blocks (Mental Model)

Deploying a containerized application on ECS Fargate with an ALB involves six primary AWS components working together:

| AWS Component | What It Is (Plain English) | Java / Enterprise Equivalent |
| :--- | :--- | :--- |
| **Amazon ECR** *(Elastic Container Registry)* | Private Docker container image registry in AWS. | Like JFrog Artifactory or Nexus storing your built WAR/JAR—except it stores versioned Docker images. |
| **Application Load Balancer (ALB)** | Layer 7 HTTP/HTTPS load balancer that sits in public subnets, exposes a stable DNS endpoint, performs health checks, and forwards traffic to healthy containers. | Like an enterprise reverse proxy / API gateway / F5 load balancer in front of application nodes. |
| **ALB Target Group** | Logical pool of backend targets (ECS task IPs) registered with the ALB on port `7860`, continuously checked via `/health` or `/`. | Like a backend server pool / upstream cluster in NGINX or F5. |
| **ECS Cluster** | Logical grouping/namespace where services and tasks execute. With **AWS Fargate**, AWS manages the underlying compute—there are **zero EC2 servers** to patch or maintain. | Like an isolated deployment namespace/environment (e.g., `dev` or `prod` cluster). |
| **ECS Task Definition** | Versioned blueprint describing **how** to run the container: ECR image URI, CPU & memory (`0.5 vCPU` / `1 GB`), container port (`7860`), non-secret environment variables (`AWS_REGION`, `BEDROCK_KB_ID`, `BEDROCK_MODEL_ID`), CloudWatch log group, and IAM roles. | Like `docker-compose.yml` or an application deployment descriptor. |
| **ECS Service & Task** | A **Task** is one running container instance. The **ECS Service** ensures `desired_count` tasks stay healthy, registers task IPs into the ALB Target Group, and replaces failed tasks automatically. | Like systemd / Kubernetes Deployment keeping the service alive and registered with the load balancer. |

---

## 2. Production-Style Network Topology (ALB + Private Fargate Tasks)

In regulated enterprise and financial-services environments, application containers are **not** exposed directly to the public internet with public IP addresses. Instead, traffic flows through a layered VPC design:

```text
                        [User / Browser / Integration Test]
                                         │
                                         │ HTTP :80 (or HTTPS :443)
                                         ▼
+-----------------------------------------------------------------------------------+
| AWS VPC (us-east-1)                                                               |
|                                                                                   |
|  +-----------------------------------------------------------------------------+  |
|  | PUBLIC SUBNETS (AZ-1, AZ-2)                                                 |  |
|  |                                                                             |  |
|  |   [Application Load Balancer (ALB)]                                         |  |
|  |     • Security Group: allows inbound HTTP/HTTPS from restricted CIDR/user   |  |
|  |     • Health Checks: verifies container responds on port 7860               |  |
|  +-------------------------------------+---------------------------------------+  |
|                                        │                                          |
|                                        │ Forwards traffic to Target Group (:7860) |
|                                        ▼                                          |
|  +-----------------------------------------------------------------------------+  |
|  | PRIVATE SUBNETS (AZ-1, AZ-2)                                                |  |
|  |                                                                             |  |
|  |   [ECS Fargate Service -> Running Task (awsvpc mode, private IP only)]      |  |
|  |     • Security Group: allows inbound :7860 ONLY from ALB Security Group     |  |
|  |     • Outbound Access (via NAT Gateway or VPC Endpoints) to AWS APIs:       |  |
|  |         ├── Amazon ECR (pull container image)                               |  |
|  |         ├── Amazon CloudWatch Logs (ship stdout/stderr logs)                |  |
|  |         └── Amazon Bedrock (retrieve from KB + converse with Nova Micro)    |  |
|  +-----------------------------------------------------------------------------+  |
+-----------------------------------------------------------------------------------+
```

### Why Financial & Enterprise Teams Use This Pattern
1. **No Direct Public IP on Containers:** Fargate tasks run in private subnets; only the ALB accepts external connections.
2. **Security Group Chaining:** The ECS Task Security Group accepts inbound port `7860` **exclusively** from the ALB's Security Group (`source_security_group_id`), blocking lateral or direct internet traffic.
3. **Zero-Downtime Rolling Deployments:** When you push a new Docker image and update the ECS Service, ECS launches the new Task, waits for ALB health checks to pass, shifts traffic over, and drains the old Task cleanly.

---

## 3. Two Distinct IAM Roles in Every ECS Task Definition

Every ECS Fargate Task Definition enforces a strict separation between **platform infrastructure actions** and **application runtime actions**:

```text
[ECS Fargate Task Definition]
   │
   ├── 1. Task Execution Role (ecs-execution-role)
   │       Used by: Amazon ECS / Fargate platform agent
   │       Permissions:
   │         • ecr:GetAuthorizationToken, ecr:BatchGetImage, ecr:GetDownloadUrlForLayer
   │         • logs:CreateLogStream, logs:PutLogEvents (CloudWatch Logs)
   │         • secretsmanager:GetSecretValue / ssm:GetParameters (if secrets injected)
   │
   └── 2. Task Role / Workload Role (northstar-handbook-04-workload-role)
           Used by: Your Python code (`boto3`) inside the container
           Permissions:
             • bedrock:Retrieve on arn:aws:bedrock:us-east-1:<AWS_ACCOUNT_ID>:knowledge-base/<KB_ID>
             • bedrock:InvokeModel on amazon.nova-micro-v1:0
           How boto3 uses it:
             • Automatically retrieves short-lived STS credentials from the ECS container
               metadata endpoint—zero access keys, no `.env` secrets, and no `AWS_PROFILE`.
```

> **Note on Administrative Provisioning (`admin` profile):**  
> Creating IAM roles (`iam:CreateRole`), passing roles to ECS (`iam:PassRole` with `iam:PassedToService = ecs-tasks.amazonaws.com`), and provisioning the VPC, ALB, ECR, S3, Bedrock KB, and ECS resources are performed **only** by the `admin` CLI profile running Terraform—never by the runtime workload role.

---

## 4. End-to-End Lifecycle: Local Laptop to ECS Fargate + ALB

1. **Develop & Test Locally in PyCharm (`127.0.0.1:7860`):**
   * Authenticate via a local AWS CLI role-assumption profile (`role_arn` pointing to `northstar-handbook-04-workload-role`) so local runs mirror cloud permissions.
   * Run offline unit tests (`pytest -m "not integration"`), live integration tests (`pytest -m integration`), and the `amazon.nova-lite-v1:0` LLM-as-a-Judge evaluation suite.
2. **Build & Verify Docker Container Locally:**
   * Package the app with a `Dockerfile` (`python:3.13-slim`, non-root container user, `APP_HOST=0.0.0.0`, `APP_PORT=7860`).
   * Smoke-test locally with `docker build` and `docker run -p 7860:7860`.
3. **Push Image to Amazon ECR:**
   * Authenticate Docker to ECR (`aws ecr get-login-password`), tag the image, and `docker push` to `<ECR_REPO_URL>:latest`.
4. **Deploy via Terraform (`terraform apply`):**
   * Terraform ensures the ALB, Target Group, Security Groups, ECS Cluster, Task Definition, and ECS Service are configured idempotently.
   * ECS pulls the image using the **Task Execution Role**, starts the container with the **Workload Task Role**, passes health checks on the **ALB Target Group**, and serves the Gradio UI via the ALB DNS URL.
5. **Observe & Verify in AWS:**
   * Query the app through the ALB URL (`http://<ALB_DNS_NAME>`).
   * Inspect structured logs in **Amazon CloudWatch Logs** (`/ecs/northstar-handbook-04`).

---

## 5. Key Engineering Guardrails & Gotchas

* **Bind to `0.0.0.0` Inside Containers:** `127.0.0.1` only accepts traffic from inside the same container, which causes ALB health checks to fail (`502 Bad Gateway` / unhealthy target). Always bind Gradio to `0.0.0.0` in ECS via environment variable (`APP_HOST=0.0.0.0`).
* **CPU Architecture Match (`X86_64`):** When building Docker images on a Windows x86_64 workstation, set `runtime_platform { cpu_architecture = "X86_64" operating_system_family = "LINUX" }` in the ECS Task Definition so image architecture matches Fargate compute.
* **ALB Health Check Path & Grace Period:** Gradio serves `200 OK` on `/`. Configure the ALB Target Group health check path to `/` and give the ECS Service a `health_check_grace_period_seconds` (e.g., `60` seconds) so Python/Gradio finishes booting before the ALB marks the task unhealthy.
* **Run Container as Non-Root User:** Follow container security hygiene by creating a non-root user (e.g., `appuser`) in the `Dockerfile` rather than running the Python process as `root`.
* **No Login Screen by Default on Gradio:** Because an internet-facing ALB exposes Gradio directly, restrict the ALB Security Group ingress CIDR to your workstation IP (`<YOUR_PUBLIC_IP>/32`) during testing and tear down resources promptly afterward.

---

## 6. Cost & Zero-Cost Teardown Hygiene

Because this setup includes production-grade networking and compute components, keep track of hourly vs. usage-based charges during your 1–2 day test window:

| Resource | Billing Model While Active | How to Stop Charges |
| :--- | :--- | :--- |
| **Application Load Balancer (ALB)** | Billed per hour (~$0.0225/hr + LCU usage) as long as the ALB exists. | Removed completely by `terraform destroy`. |
| **NAT Gateway** *(if private subnets route to internet via NAT)* | Billed per hour (~$0.045/hr + data processing) while provisioned. | Removed completely by `terraform destroy`. |
| **ECS Fargate Task (`0.5 vCPU`, `1 GB`)** | Billed per second while running (~$0.025/hr). | Setting `desired_count = 0` pauses task cost immediately; `terraform destroy` deletes the service/cluster. |
| **Bedrock Knowledge Base + S3 + ECR** | Storage billed per GB-month (pennies for small test datasets). | Removed completely by `terraform destroy` (with `force_destroy = true` on S3/ECR). |
| **Bedrock Model Calls (`Nova Micro` / `Nova Lite`) & IAM Roles** | Models are pay-per-token (`$0` when idle); IAM roles/policies are always `$0`. | `$0` when not actively sending queries or running evals. |

### Teardown Checklist When Testing Finishes
```bash
cd 04_handbook_rag_aws_workload/infra
terraform destroy -var-file="terraform.tfvars"
```
After `terraform destroy` completes, verify in the AWS Console (or CLI) that the **ALB**, **NAT Gateway**, **ECS Service**, **ECR Repository**, **Bedrock Knowledge Base**, and **S3 Bucket** are gone so ongoing AWS charges return to **`$0`**.