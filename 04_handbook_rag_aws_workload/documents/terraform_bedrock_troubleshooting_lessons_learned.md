# Terraform, AWS Bedrock & Cygwin — Troubleshooting & Lessons Learned (`04_handbook_rag_aws_workload`)

> **Project Context:** `04_handbook_rag_aws_workload` (Northstar Cloud Employee Handbook RAG on Amazon ECS Fargate + ALB + Amazon Bedrock)  
> **Purpose:** Real-world issues encountered and resolved while building, validating, provisioning, and scaling Steps 2–6 of this workload—documented with exact symptoms, root causes, and copy-pasteable fixes so anyone reproducing this project can resolve them quickly.  
> **Related Guides:** See [`../README.md`](../README.md) and [`../infra/README.md`](../infra/README.md) for the step-by-step execution runbooks and [`iam_roles_permissions_confused_deputy_guide.md`](./iam_roles_permissions_confused_deputy_guide.md) for IAM role diagrams.

---

## Quick Index of Issues Covered

| # | Category | Issue / Error Summary |
| :--- | :--- | :--- |
| 1 | **AWS IAM / Bedrock** | `Unable to verify the specified embedding model` during `terraform apply` (IAM propagation delay) |
| 2 | **Terraform AWS Provider** | `Provider produced inconsistent result after apply` on `media_extraction_configuration` (`0` → `1`) + `(tainted)` state |
| 3 | **Bedrock Managed KB** | Outer `MANAGED` KB vs. inner `CUSTOM` embedding (`amazon.titan-embed-text-v2:0`) |
| 4 | **Bedrock S3 Connector** | Wrong `connector_parameters` key (`bucketArn` vs. `bucketName`) & server-default drift |
| 5 | **Terraform Provider** | `hashicorp/aws` version floor (`>= 6.64.0`) for Managed KB & Connector blocks |
| 6 | **Terraform `fileset`** | Missing local `data/northstar_handbook/` silently uploads 0 S3 objects |
| 7 | **Networking / `tfvars`** | Using `ipconfig` private LAN IP (`192.168.x.x`) instead of public ISP IP for ALB `allowed_cidr` |
| 8 | **IAM & Dependencies** | Avoiding Terraform dependency cycles while hardening `kb_service` & `workload` roles |
| 9 | **Cygwin / Windows CLI** | Windows `\r` (CRLF) in `$(aws ...)` variables, binary `tfplan`, `[root]` in `terraform graph`, and `Ctrl+C` prompts |
| 10 | **Multi-AZ ALB / Gradio** | `HTTPException: 404` in `gradio/routes.py` (`sse_stream`) when scaling ECS to `desired_count = 2` without ALB sticky sessions |

---

## 1. IAM Propagation Delay on `CreateKnowledgeBase`

### Symptom
During a fresh `terraform apply`, VPC, S3, IAM roles, ALB, and ECR all succeed, but `aws_bedrockagent_knowledge_base.handbook` fails with:

```text
Error: creating Bedrock Agent Knowledge Base
ValidationException: Unable to verify the specified embedding model.
Please verify the role permissions and embedding model ARN, then retry.
```

### Root Cause
**AWS IAM eventual consistency.** Terraform creates `aws_iam_role.kb_service` and `aws_iam_role_policy.kb_service` and calls Bedrock `CreateKnowledgeBase` milliseconds later. Because IAM policy propagation takes ~10–15 seconds globally, Bedrock's immediate validation call to `amazon.titan-embed-text-v2:0` fails before the new policy is active everywhere.

### Resolution
1. Do **not** destroy anything—all previously created resources are safely saved in `terraform.tfstate`.
2. Wait ~15–20 seconds and re-run `plan` + `apply` (Terraform only creates the remaining resources blocked behind the KB):
   ```bash
   terraform plan -var-file="terraform.tfvars" -out=tfplan
   terraform apply tfplan
   ```
3. *(Optional for CI/CD pipelines)* Insert a 20-second `time_sleep` resource (from the `hashicorp/time` provider) between `aws_iam_role_policy.kb_service` and `aws_bedrockagent_knowledge_base.handbook` so fresh one-shot applies succeed without retry.

---

## 2. AWS Provider Bug: `media_extraction_configuration` Block Count Changed (`0` → `1`)

### Symptom
`aws_bedrockagent_data_source.handbook_s3` creates in AWS, then Terraform fails with:

```text
Error: Provider produced inconsistent result after apply
When applying changes to aws_bedrockagent_data_source.handbook_s3 ...
.data_source_configuration[0].managed_knowledge_base_connector_configuration[0].media_extraction_configuration:
block count changed from 0 to 1.
```

And inspecting state shows `# aws_bedrockagent_data_source.handbook_s3: (tainted)`.

### Root Cause
When `media_extraction_configuration` is omitted in HCL, Amazon Bedrock automatically populates a default `mediaExtractionConfiguration` (`image_extraction_status = "ENABLED"`) server-side. When Terraform reads back the newly created data source, the nested block count jumps from `0` (planned) to `1` (returned by AWS), tripping Terraform's consistency check and marking the resource tainted.

### Resolution
1. Inspect the exact defaults AWS returned (read-only):
   ```bash
   terraform state show aws_bedrockagent_data_source.handbook_s3
   ```
2. Mirror AWS's returned block explicitly inside `managed_knowledge_base_connector_configuration` in `infra/storage_kb.tf`:
   ```hcl
   media_extraction_configuration {
     image_extraction_configuration {
       image_extraction_status = "ENABLED"
     }
   }
   ```
3. Because the data source in AWS is healthy, remove the taint instead of recreating it, then confirm idempotency:
   ```bash
   terraform untaint aws_bedrockagent_data_source.handbook_s3
   rm -f tfplan
   terraform apply -var-file="terraform.tfvars"
   # Expected: Apply complete! Resources: 0 added, 0 changed, 0 destroyed.
   ```

---

## 3. Bedrock Managed KB: Outer `MANAGED` vs. Inner `CUSTOM` Embedding Model

### Symptom
Leaving `managed_knowledge_base_configuration {}` empty passes `terraform validate`, but silently uses AWS's default managed embeddings instead of `var.embedding_model_id` (`amazon.titan-embed-text-v2:0`).

### Root Cause
In Bedrock Managed Knowledge Bases, "Managed" operates at **two levels**:
* **Outer (`type = "MANAGED"`):** AWS manages the vector store (no OpenSearch Serverless / S3 Vectors to provision).
* **Inner (`embedding_model_type`):** Defaults to `"MANAGED"` unless explicitly set to `"CUSTOM"` with an embedding model ARN and dimensions.

### Resolution
Explicitly specify `CUSTOM` + `amazon.titan-embed-text-v2:0` (`1024` dimensions) in `infra/storage_kb.tf`:

```hcl
knowledge_base_configuration {
  type = "MANAGED"

  managed_knowledge_base_configuration {
    embedding_model_type = "CUSTOM"
    embedding_model_arn  = "arn:aws:bedrock:${var.aws_region}::foundation-model/${var.embedding_model_id}"

    embedding_model_configuration {
      bedrock_embedding_model_configuration {
        dimensions = 1024
      }
    }
  }
}
```

> **Related Runtime Reminder (Step 4):** Managed Knowledge Bases reject `vectorSearchConfiguration` in `bedrock-agent-runtime.retrieve(...)` and reject `RetrieveAndGenerate`. Always use **`managedSearchConfiguration`** (`boto3 >= 1.43.0`) in `app/rag_service.py`.

---

## 4. Managed S3 Connector `connector_parameters` Schema & Drift

### Symptom
* Passing classic `bucketArn` inside `managed_knowledge_base_connector_configuration.connector_parameters` passes `terraform validate` (because Terraform treats `jsonencode(...)` as an opaque string), but fails at `terraform apply`.
* Omitting AWS default keys causes perpetual plan diffs on subsequent runs.

### Resolution
Use `bucketName` + `bucketOwnerAccountId` and include AWS's server defaults explicitly in `infra/storage_kb.tf`:

```hcl
connector_parameters = jsonencode({
  type    = "S3"
  version = "1"
  connectionConfiguration = {
    bucketName           = aws_s3_bucket.handbook.bucket
    bucketOwnerAccountId = local.account_id
  }
  aclEnabled = false
  filterConfiguration = {
    inclusionPrefixes      = ["${var.handbook_s3_prefix}/"]
    maxFileSizeInMegaBytes = "500"
  }
})
```

---

## 5. `hashicorp/aws` Provider Version Floor (`>= 6.64.0`)

### Symptom
Older provider constraints (such as `~> 5.80` or `>= 5.100.0`) fail validation on `managed_knowledge_base_configuration` (introduced in `v6.56.0`) or `managed_knowledge_base_connector_configuration` (introduced in `v6.64.0`).

### Resolution
Pin `version = ">= 6.64.0"` in `infra/versions.tf` and run `terraform init -upgrade` if `.terraform.lock.hcl` holds an older release.

---

## 6. Missing Local Data Folder Silently Uploads 0 S3 Objects

### Symptom
`terraform validate` and `terraform apply` succeed with zero errors, yet S3 is empty and Bedrock KB ingestion indexes 0 documents.

### Root Cause
`fileset("${path.module}/${var.handbook_local_dir}", "*.md")` returns an empty set `[]` without error when `data/northstar_handbook/` does not exist yet.

### Resolution
1. Ensure all 4 handbook `.md` files exist under `04_handbook_rag_aws_workload/data/northstar_handbook/`.
2. During `terraform plan`, always verify 4 `aws_s3_object.handbook_docs[...]` resources are scheduled to be created.

---

## 7. `terraform.tfvars` Gotchas: Private LAN IP vs. Public ISP IP & Placeholders

### Symptoms
* Setting `allowed_cidr` to a Wi-Fi IP from Windows `ipconfig` (e.g., `192.168.x.x/32`) silently blocks your own browser from reaching the internet-facing ALB in Step 6.
* Leaving `<AWS_ACCOUNT_ID>` inside `workload_assume_role_principals` causes IAM `MalformedPolicyDocument` during `apply`.

### Resolution
Always fetch your **public** IPv4 address (not `ipconfig`) and verify `terraform.tfvars` before planning:

```bash
echo "Current Public IP: $(curl -s https://checkip.amazonaws.com)/32"
grep -E "allowed_cidr|aws_account_id|genai-local-dev" terraform.tfvars
```

---

## 8. IAM Hardening Without Creating Terraform Dependency Cycles

### Challenge
* Locking `workload`'s `bedrock:Retrieve` to `aws_bedrockagent_knowledge_base.handbook.arn` works cleanly because `aws_iam_role_policy.workload` is created **after** the Knowledge Base.
* Referencing `handbook.arn` inside `kb_service`'s trust policy would create a **circular dependency** (`kb_service` → `handbook` → `kb_service`).

### Resolution
In `infra/iam.tf`:
* Scope `workload`'s `bedrock:Retrieve` to the exact `aws_bedrockagent_knowledge_base.handbook.arn`.
* Protect `kb_service`'s trust policy against confused-deputy attacks using values known before KB creation:
  * `aws:SourceAccount = local.account_id`
  * `aws:SourceArn = "arn:aws:bedrock:${var.aws_region}:${local.account_id}:knowledge-base/*"`

---

## 9. Cygwin / Windows CLI Pitfalls & Quick Tips

### A. Windows `\r` (CRLF) Breaking Subshell Variables in Cygwin
* **Symptom:** Capturing Windows `aws.exe` output inside Cygwin like `DS_ID=$(aws ... --output text)` includes a hidden `\r`, causing cryptic AWS CLI validation errors:
  ```text
  ' at 'dataSourceId' failed to satisfy constraint: Member must satisfy regular expression pattern: [0-9a-zA-Z]{10}
  ```
* **Fix:** Strip carriage returns with `tr -d '\r'`:
  ```bash
  DS_ID=$(aws bedrock-agent list-data-sources \
    --knowledge-base-id <KB_ID> \
    --region us-east-1 \
    --query 'dataSourceSummaries[0].dataSourceId' \
    --output text | tr -d '\r')
  ```

### B. Inspecting a Saved `tfplan` File
* `tfplan` (created via `-out=tfplan`) is a **binary archive**, so editors and `cat tfplan` display garbled characters.
* **Fix:** Always read it with `terraform show tfplan` (or `terraform show -json tfplan`), delete it after applying (`rm -f tfplan`), and keep `tfplan`, `*.tfplan`, `*.tfstate`, and `*.tfstate.*` in `.gitignore`.

### C. `[root]` in `terraform graph` Does NOT Mean AWS Root User
* `[root]` in `terraform graph` refers strictly to your **root Terraform module** (`infra/`), not the AWS root account. Always confirm your active AWS IAM identity via `aws sts get-caller-identity`.

### D. Shell Syntax & Copy Shortcut in Cygwin
* Use `export AWS_PROFILE=admin` in Cygwin/Git Bash (PowerShell uses `$env:AWS_PROFILE = "admin"`).
* When `terraform apply` is paused at `Enter a value:`, use **Ctrl + Insert** or **Right-Click → Copy** instead of `Ctrl + C` (which cancels the apply prompt).

### E. Inspecting Progress After a Partial Apply
* `terraform state list` shows every resource already created and saved in state.
* `terraform plan -var-file="terraform.tfvars" | grep "will be created"` shows only the remaining resources still pending.
* `terraform apply tfplan 2>&1 | tee apply.log` (or `terraform apply -json tfplan > apply.jsonl`) captures full progress and timestamps when debugging.

---

## 10. Multi-AZ ECS (`desired_count = 2`): Gradio `sse_stream` 404 Without ALB Sticky Sessions

### Symptom
With `desired_count = 2` (one healthy task in `us-east-1a` and one in `us-east-1b`), `curl` HTTP checks return `200`, but submitting a question in the Gradio UI appears to silently refresh with no answer. CloudWatch Logs show **two different task streams firing milliseconds apart** for the same click:
* Task A logs `INFO app.rag_service - Retrieving chunks from KB ...` + `Generating grounded answer ...`
* Task B logs:
  ```text
  File ".../gradio/routes.py", line 1867, in sse_stream
      raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
  ```

### Root Cause
Gradio splits every button click into two HTTP requests—`POST /gradio_api/queue/join` (creates an in-memory session entry in container RAM) and `GET /gradio_api/queue/data` (`sse_stream` to read the streamed result). Under default ALB round-robin without sticky sessions, those two requests can hit **different** Fargate tasks across AZs; the second container has no record of the `session_hash` and returns `404`.

### Resolution
Enable **`lb_cookie` sticky sessions** on `aws_lb_target_group.app` in `infra/alb_network.tf` and apply in place (no Docker rebuild required):

```hcl
stickiness {
  type            = "lb_cookie"
  cookie_duration = 3600
  enabled         = true
}
```

```bash
terraform apply -var-file="terraform.tfvars" -var="desired_count=2"
```

* Each browser session receives an `AWSALB` cookie keeping `queue/join` and `sse_stream` pinned to the same container.
* To verify traffic hits the other AZ task, open a separate browser (e.g., Edge/Firefox) or delete `AWSALB`/`AWSALBCORS` cookies in DevTools (`F12` → **Application → Cookies**) and refresh.
