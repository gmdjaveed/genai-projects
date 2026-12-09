# Northstar Cloud Handbook Assistant — Standalone Runbook (`04_handbook_rag_aws_workload`)

> **Region:** `us-east-1` · **IaC Identity:** `admin` (non-root) · **Runtime Identity:** `northstar-handbook-04-workload-role` (STS locally / ECS Task Role in AWS)

This runbook contains every command needed to provision, configure, run, test, deploy, and tear down **`04_handbook_rag_aws_workload`** from start to finish without needing an AI assistant. All shell examples use **Cygwin / Git Bash** syntax on Windows.

---

## 0. Prerequisites

* **Python 3.13** virtual environment at repo root (`../.venv`) with packages installed:
  ```bash
  cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/04_handbook_rag_aws_workload
  ../.venv/Scripts/python.exe -m pip install -r requirements.txt
  ```
* **AWS CLI v2** configured with:
  * `admin` — non-root IAM admin profile (used **only** for Terraform, ECR push, and KB sync)
  * `genai-dev` — developer user (`genai-local-dev`) permitted to call `sts:AssumeRole` on `northstar-handbook-04-workload-role`
* **Terraform >= 1.6.0** (see [`documents/terraform_windows_setup_and_cli_guide.md`](documents/terraform_windows_setup_and_cli_guide.md))
* **Docker Desktop** (required for Step 6 container build and ECR push)

---

## 1. Provision AWS Infrastructure & Sync Knowledge Base (Steps 2–3)

> Full Terraform file map and `tfplan` details: [`infra/README.md`](infra/README.md)  
> Common IAM/Bedrock/Cygwin issues & fixes: [`documents/terraform_bedrock_troubleshooting_lessons_learned.md`](documents/terraform_bedrock_troubleshooting_lessons_learned.md)

### 1.1 Prepare `infra/terraform.tfvars` (Gitignored)
```bash
cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/04_handbook_rag_aws_workload/infra
cp terraform.tfvars.example terraform.tfvars
```
Edit `infra/terraform.tfvars` and set:
* `aws_account_id` = `"<AWS_ACCOUNT_ID>"`
* `allowed_cidr` = `"<YOUR_PUBLIC_IP>/32"` (check via `curl -s https://checkip.amazonaws.com`)
* `workload_assume_role_principals` = `["arn:aws:iam::<AWS_ACCOUNT_ID>:user/genai-local-dev"]`

### 1.2 Plan, Apply & Verify Idempotency (`admin` Profile)
```bash
export AWS_PROFILE=admin
aws sts get-caller-identity          # Confirm non-root admin identity

terraform init
terraform fmt -check -diff
terraform validate
terraform plan -var-file="terraform.tfvars" -out=tfplan
terraform show tfplan                # Optional: inspect binary plan before apply
terraform apply tfplan
rm -f tfplan

# Verify idempotency (expect: No changes. Your infrastructure matches the configuration.)
terraform plan -var-file="terraform.tfvars"

# Capture handoff values (knowledge_base_id, data_source_id, workload_role_arn, ecr_repository_url, alb_url)
terraform output
```
> **Note (IAM Propagation):** If `aws_bedrockagent_knowledge_base.handbook` fails on the very first apply with `Unable to verify the specified embedding model`, wait 15 seconds and re-run `terraform plan -var-file="terraform.tfvars" -out=tfplan && terraform apply tfplan`.

### 1.3 Trigger & Verify Knowledge Base Ingestion Sync
Replace `<KNOWLEDGE_BASE_ID>` and `<DATA_SOURCE_ID>` with values from `terraform output`:
```bash
# Start ingestion job
aws bedrock-agent start-ingestion-job \
  --knowledge-base-id <KNOWLEDGE_BASE_ID> \
  --data-source-id <DATA_SOURCE_ID> \
  --region us-east-1 \
  --profile admin

# Check status until COMPLETE (note: strip \r with tr -d '\r' if capturing Windows aws.exe output in Cygwin)
aws bedrock-agent list-ingestion-jobs \
  --knowledge-base-id <KNOWLEDGE_BASE_ID> \
  --data-source-id <DATA_SOURCE_ID> \
  --region us-east-1 \
  --profile admin \
  --query 'ingestionJobSummaries[0].{id:ingestionJobId,status:status,stats:statistics}'
```

### 1.4 Smoke-Test Live Retrieval via CLI
```bash
aws bedrock-agent-runtime retrieve \
  --knowledge-base-id <KNOWLEDGE_BASE_ID> \
  --retrieval-query '{"text":"What is the PTO carryover policy?"}' \
  --region us-east-1 \
  --profile admin \
  --query 'retrievalResults[].{score:score,source:location.s3Location.uri,snippet:content.text}'
```
Confirm results return passages from `handbook/01_pto_and_leave.md`.

---

## 2. Configure Local STS Auth & Run the App Locally (Step 4)

### 2.1 Configure Temporary STS Role-Assumption Profile (`~/.aws/config`)
Append the workload profile once (uses `genai-dev` to assume the Terraform-created workload role):
```bash
cat <<'EOF' >> ~/.aws/config

[profile northstar-04-workload]
role_arn = arn:aws:iam::<AWS_ACCOUNT_ID>:role/northstar-handbook-04-workload-role
source_profile = genai-dev
region = us-east-1
EOF
```
Verify temporary STS assumption works:
```bash
aws sts get-caller-identity --profile northstar-04-workload
```
**Expected:** `"Arn": "arn:aws:sts::<AWS_ACCOUNT_ID>:assumed-role/northstar-handbook-04-workload-role/..."`.

### 2.2 Create Local `.env` (Gitignored)
```bash
cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/04_handbook_rag_aws_workload
cp .env.example .env
```
Edit `.env` and set `BEDROCK_KB_ID=<KNOWLEDGE_BASE_ID>` (keep `AWS_PROFILE=northstar-04-workload`, `APP_HOST=127.0.0.1`, `APP_PORT=7860`).

### 2.3 Launch Locally (Cygwin or PyCharm)
> **Important (`override=False`):** `app/config.py` intentionally lets OS/container environment variables override `.env` (required for ECS Fargate). Always run `unset AWS_PROFILE` in a shell where you previously ran `export AWS_PROFILE=admin`, so the app uses `northstar-04-workload` from `.env`.

**Option A — Cygwin:**
```bash
cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/04_handbook_rag_aws_workload
unset AWS_PROFILE
../.venv/Scripts/python.exe -m app.ui
```

**Option B — PyCharm Run Configuration:**
* **Script / Module:** Module name → `app.ui`
* **Working directory:** `<REPO_ROOT>\04_handbook_rag_aws_workload`
* **Python interpreter:** Project `.venv` (`Python 3.13`)
* **Environment variables:** Ensure `AWS_PROFILE=admin` is **not** set (leave unset so `.env` provides `northstar-04-workload`, or set `AWS_PROFILE=northstar-04-workload` explicitly).

### 2.4 Local UI Verification Checklist (`http://127.0.0.1:7860`)
1. **Header check:** Confirms `Knowledge Base: <KNOWLEDGE_BASE_ID>`, `Model: amazon.nova-micro-v1:0`, `Auth: Profile northstar-04-workload`.
2. **Retrieved Chunks Only mode:** Ask `"What is the PTO carryover policy?"` → returns ranked chunks from `01_pto_and_leave.md` with similarity scores.
3. **Answer + Citations mode:** Ask `"What is the PTO carryover policy?"` and `"What is the hotel and meal limit for business travel?"` → returns grounded answers with `[1]`, `[2]` citations and a `### Sources` section.
4. **Out-of-scope abstention:** Ask `"Does Northstar Cloud offer 401(k) matching or pet insurance?"` → clearly states the information is not found in the handbook.
5. **Empty input guard:** Submit an empty/blank box → returns a friendly validation message without calling AWS.

Press `Ctrl+C` in the terminal to stop the local Gradio server when finished.

---

## 3. Automated Testing & Nova Lite LLM-as-a-Judge (Step 5)

Make sure `requirements.txt` (including `pytest`) is installed in `../.venv` first (§0):

```bash
cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/04_handbook_rag_aws_workload
unset AWS_PROFILE

# 1. Fast offline unit tests (no AWS calls, mocked boto3)
../.venv/Scripts/python.exe -m pytest -m "not integration" -v

# 2. Live AWS integration tests (uses northstar-04-workload via .env)
../.venv/Scripts/python.exe -m pytest -m integration -v

# 3. LLM-as-a-Judge evaluation (Nova Lite grading Nova Micro answers across 12 golden cases)
../.venv/Scripts/python.exe tests/eval_judge.py
# Optional quick 3-case smoke run or JSON report export:
# ../.venv/Scripts/python.exe tests/eval_judge.py --limit 3
# ../.venv/Scripts/python.exe tests/eval_judge.py --output eval_report.json
```

---

## 4. Containerize, Deploy to ECS Fargate & Zero-Cost Teardown (Step 6)

### 4.1 Build & Smoke-Test Docker Image Locally
Ensure **Docker Desktop** is running, then build for `linux/amd64` (matching `cpu_architecture = "X86_64"` in `infra/ecs_fargate.tf`):
```bash
cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/04_handbook_rag_aws_workload

# Build the zero-secret container image
docker build --platform linux/amd64 -t northstar-handbook-04:latest .

# Quick local container boot & HTTP 200 smoke test (no AWS secrets baked in)
docker run --rm -p 7860:7860 \
  -e AWS_REGION=us-east-1 \
  -e BEDROCK_KB_ID=<KNOWLEDGE_BASE_ID> \
  northstar-handbook-04:latest
```
Open `http://127.0.0.1:7860` to verify the containerized Gradio UI boots cleanly and displays **`Auth: Default AWS Credential Chain (IAM Task Role)`**, then press `Ctrl+C` to stop the container.

### 4.2 Push Image to Amazon ECR (`admin` Profile)
```bash
export AWS_PROFILE=admin
aws ecr get-login-password --region us-east-1 \
  | docker login --username AWS --password-stdin <AWS_ACCOUNT_ID>.dkr.ecr.us-east-1.amazonaws.com

docker tag northstar-handbook-04:latest <ECR_REPO_URL>:latest
docker push <ECR_REPO_URL>:latest
```

### 4.3 Scale ECS Fargate Service to 1 Task & Verify Cloud Deployment
First verify your current public IP still matches `allowed_cidr` in `infra/terraform.tfvars` (otherwise the ALB Security Group will block your browser):
```bash
cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/04_handbook_rag_aws_workload/infra
export AWS_PROFILE=admin
echo "Current IP: $(curl -s https://checkip.amazonaws.com)/32" && grep allowed_cidr terraform.tfvars

# Scale ECS service from 0 to 1 running Fargate task
terraform apply -var-file="terraform.tfvars" -var="desired_count=1"
```

Wait ~60–90 seconds for Fargate to pull the ECR image and pass the ALB `/` HTTP 200 health check, then check service status and CloudWatch Logs:
```bash
# Check running task count & deployment events
aws ecs describe-services \
  --cluster northstar-handbook-04-cluster \
  --services northstar-handbook-04-service \
  --region us-east-1 \
  --profile admin \
  --query 'services[0].{desired:desiredCount,running:runningCount,pending:pendingCount,events:events[0:5].message}'

# Tail live container logs from CloudWatch
aws logs tail /ecs/northstar-handbook-04 --since 10m --region us-east-1 --profile admin
```

Open your ALB URL from `terraform output alb_url` (or **AWS Console → EC2 → Load Balancers → `northstar-handbook-04-alb` → DNS name**), formatted like `http://<ALB_NAME>-<ALB_ID>.us-east-1.elb.amazonaws.com/` (e.g., `http://northstar-handbook-04-alb-<ALB_ID>.us-east-1.elb.amazonaws.com/`), in your browser and verify:
1. Header displays **`Auth: Default AWS Credential Chain (IAM Task Role)`** (no `AWS_PROFILE` or `.env` inside the container).
2. Covered question (e.g., `"What is the PTO carryover policy?"`) returns a grounded answer with `[1]`, `[2]` citations.
3. Out-of-scope question (`"Does Northstar Cloud offer 401(k) matching?"`) abstains cleanly.
4. Re-run CloudWatch Logs tail to confirm live Bedrock calls (`Retrieving chunks from KB ...` and `Generating grounded answer with model amazon.nova-micro-v1:0`):
   ```bash
   aws logs tail /ecs/northstar-handbook-04 --since 5m --region us-east-1 --profile admin
   ```

### 4.4 Optional: Multi-AZ Scaling & Sticky-Session Test (`desired_count=2`)
Because `infra/alb_network.tf` provisions private subnets across two Availability Zones (`us-east-1a` and `us-east-1b`) and enables **ALB Target Group sticky sessions (`lb_cookie`)** for Gradio's in-memory SSE queue, scaling to `2` tasks automatically places one Fargate task in each AZ:

```bash
cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/04_handbook_rag_aws_workload/infra
export AWS_PROFILE=admin

# 1. Scale ECS service to 2 tasks (1 in us-east-1a, 1 in us-east-1b)
terraform apply -var-file="terraform.tfvars" -var="desired_count=2"
```

Wait ~60–90 seconds, then verify both tasks, AZ placement, and ALB target health:
```bash
# 2. Verify 2 running tasks across us-east-1a and us-east-1b (note each task ID suffix)
TASK_ARNS=$(aws ecs list-tasks \
  --cluster northstar-handbook-04-cluster \
  --service-name northstar-handbook-04-service \
  --desired-status RUNNING \
  --region us-east-1 --profile admin \
  --query 'taskArns' --output text | tr -d '\r')

aws ecs describe-tasks \
  --cluster northstar-handbook-04-cluster \
  --tasks $TASK_ARNS \
  --region us-east-1 --profile admin \
  --query 'tasks[].{task:taskArn,az:availabilityZone,ip:containers[0].networkInterfaces[0].privateIpv4Address,status:lastStatus}' \
  --output table

# 3. Verify ALB Target Group reports both AZ IPs as healthy
TG_ARN=$(aws elbv2 describe-target-groups \
  --names northstar-handbook-04-tg \
  --region us-east-1 --profile admin \
  --query 'TargetGroups[0].TargetGroupArn' --output text | tr -d '\r')

aws elbv2 describe-target-health \
  --target-group-arn "$TG_ARN" \
  --region us-east-1 --profile admin \
  --query 'TargetHealthDescriptions[].{az:Target.AvailabilityZone,ip:Target.Id,state:TargetHealth.State}' \
  --output table

# 4. Smoke-test HTTP 200 responses across ALB requests
ALB_URL=$(terraform output -raw alb_url | tr -d '\r')
for i in $(seq 1 10); do
  curl -s -o /dev/null -w "Req $i -> HTTP %{http_code}\n" "$ALB_URL/"
done
```

**Verify browser traffic across both AZs (with ALB `lb_cookie` stickiness):**
1. Open `alb_url` in **Browser 1** (e.g., Chrome), submit a question, and confirm a clean response (no `sse_stream` 404 errors because the `AWSALB` cookie keeps `queue/join` and `queue/data` pinned to the same container).
2. Open `alb_url` in a **separate browser** (e.g., Edge/Firefox) — or clear the `AWSALB` and `AWSALBCORS` cookies in DevTools (`F12` → **Application → Cookies**) and refresh (`Ctrl+F5`) — then submit a question so the ALB assigns a fresh target.
3. Tail CloudWatch Logs and match the log stream suffix (`ecs/handbook-rag-app/<task-id>`) against the `describe-tasks` table above to confirm requests served from both AZ tasks:
   ```bash
   aws logs tail /ecs/northstar-handbook-04 --since 10m --region us-east-1 --profile admin
   ```

> **Why Sticky Sessions Are Required:** Gradio splits each submission into `POST /gradio_api/queue/join` and `GET /gradio_api/queue/data` (`sse_stream`), holding session state in container RAM. Without `stickiness { type = "lb_cookie" }` on `aws_lb_target_group.app`, round-robin routing splits those two requests across containers and triggers `HTTPException: 404` in `gradio/routes.py`.
>
> **NAT Gateway Sandbox Limitation & Network Routing Map:** To keep lab costs low, `infra/alb_network.tf` provisions a **single NAT Gateway** in `us-east-1a` shared by both private subnets. While compute is spread across `us-east-1a` and `us-east-1b`, a full outage of `us-east-1a` would break outbound Bedrock/ECR/CloudWatch traffic from `us-east-1b`. For true multi-AZ production HA, deploy **one NAT Gateway per AZ** (each with its own private route table) and/or **AWS PrivateLink VPC Interface Endpoints** — see [`DESIGN.md §5.5`](DESIGN.md#55-flow-e--network-routing-map-public-internet-vs-aws-backbone-vs-private-vpc) for the full Public Internet vs. AWS Backbone vs. Private VPC routing diagram and hop-by-hop breakdown.

### 4.5 Zero-Cost Teardown (`terraform destroy`)
> **Cost Reminder:** NAT Gateway (~$0.045/hr), ALB (~$0.0225/hr), and running Fargate tasks (~$0.025/hr per task) incur hourly charges while active. Run teardown as soon as cloud verification is complete.

```bash
cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/04_handbook_rag_aws_workload/infra
export AWS_PROFILE=admin
terraform destroy -var-file="terraform.tfvars"
```
Confirm in the AWS Console (or CLI) that the ECS service/cluster, ECR repo, Bedrock KB, S3 bucket, ALB, NAT Gateway, EIP, and `04` IAM roles are all removed so ongoing charges return to **$0**.

---

## 5. Project Documentation Map

| Document | Purpose |
| :--- | :--- |
| [`IMPLEMENTATION_PLAN.md`](IMPLEMENTATION_PLAN.md) | 6-step execution roadmap & verification checkpoints |
| [`DESIGN.md`](DESIGN.md) | HLD/LLD diagrams, end-to-end flows, IAM & cost breakdown |
| [`infra/README.md`](infra/README.md) | Terraform module map & detailed IaC execution order |
| [`documents/terraform_bedrock_troubleshooting_lessons_learned.md`](documents/terraform_bedrock_troubleshooting_lessons_learned.md) | Real issues encountered (IAM propagation, Bedrock provider drift, Cygwin CRLF) & fixes |
| [`documents/aws_sts_reference_guide.md`](documents/aws_sts_reference_guide.md) | AWS STS temporary credentials & local role-chaining guide |
| [`documents/iam_roles_permissions_confused_deputy_guide.md`](documents/iam_roles_permissions_confused_deputy_guide.md) | Visual IAM roles, permissions & confused-deputy protection guide |
| [`documents/amazon_ecs_on_fargate_alb_reference_guide.md`](documents/amazon_ecs_on_fargate_alb_reference_guide.md) | ECS Fargate + ALB architecture & operations reference |
| [`documents/automated_testing_and_llm_judge_guide.md`](documents/automated_testing_and_llm_judge_guide.md) | Pytest unit/integration testing & Nova Lite LLM-as-a-Judge guide |
