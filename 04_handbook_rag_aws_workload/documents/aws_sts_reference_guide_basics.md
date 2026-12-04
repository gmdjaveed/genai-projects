# AWS Security Token Service (STS) Reference Guide

## 1. What Is AWS STS?
**AWS Security Token Service (STS)** issues short-lived, temporary security credentials instead of relying on long-term passwords or static access keys.

### Core STS Concepts
* **Temporary Credential Tuple:** STS returns an `AccessKeyId` (typically prefixed with `ASIA`), a `SecretAccessKey`, and a `SessionToken`, along with an expiration timestamp.
* **Automatic Expiration & Rotation:** Temporary sessions expire automatically, reducing exposure if credentials are ever leaked.
* **Zero Static Keys in Workloads:** Compute services (such as ECS Fargate) receive temporary credentials automatically through IAM roles rather than storing long-lived keys in application code, `.env` files, or container images.
* **Auditability in CloudTrail:** STS calls such as `AssumeRole` and `GetCallerIdentity` are logged in AWS CloudTrail, helping teams trace which principal or session assumed a role and when.

---

## 2. Key STS Commands & Operations

| Operation / CLI Command | Purpose | Typical Use |
| :--- | :--- | :--- |
| `aws sts get-caller-identity` | Returns `Account`, `UserId`, and `Arn` of the currently resolved caller identity. | Verifying whether you are running as an IAM user, `assumed-role/...`, or `root` before running commands. |
| `sts:AssumeRole` | Exchanges permission to assume a target IAM Role for temporary session credentials. | Assuming a dedicated role locally via `~/.aws/config` (`role_arn` / `source_profile`) or across roles/environments. |
| `sts:GetSessionToken` | Issues temporary credentials for an IAM user (commonly paired with MFA). | Obtaining short-lived session credentials for CLI/SDK calls. |
| **ECS Task / Service Role Credentials** | AWS automatically provides rotating STS-backed credentials to the container runtime. | Running containerized workloads on ECS Fargate using a dedicated Task Role. |

*(Note: `sts:GetCallerIdentity` reports who you are authenticating as—it does not list every IAM permission attached to that identity.)*

---

## 3. How `AssumeRole` Works (Trust Policy + Caller Permission)
For a role assumption to succeed, **both** sides must permit it:
1. **Caller Identity Policy:** The calling user or session must be allowed to call `sts:AssumeRole` on the target Role ARN.
2. **Target Role Trust Policy:** The target role's trust policy must explicitly allow the caller principal (or AWS service principal such as `ecs-tasks.amazonaws.com` or `bedrock.amazonaws.com`) to perform `sts:AssumeRole`.

```text
[Caller / Local Profile / AWS Service]
   │
   ├── 1. Requests temporary credentials (AssumeRole / Container Metadata)
   ▼
[AWS STS]
   ├── Checks: Caller policy allows sts:AssumeRole?
   └── Checks: Role trust policy allows principal?
   │
   ├── 2. Returns temporary credentials (AccessKeyId, SecretAccessKey, SessionToken)
   ▼
[AWS CLI / boto3 SDK]
   └── Signs Bedrock KB (retrieve) & runtime (converse) requests and refreshes tokens