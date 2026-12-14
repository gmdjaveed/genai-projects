# Optional Enterprise Upgrade: Amazon Cognito + ALB Authentication — Architecture & Impact Analysis

> **Project Context:** `05_northstar_ops_agent` (Northstar Cloud HR & Expense Operations Agent)  
> **Status:** **Optional Future / Enterprise Reference Only** — *Not implemented in the current `05_northstar_ops_agent` baseline (which uses Route 53 + ACM HTTPS `:443` + AWS WAFv2 + `APP_DEMO_USERS` + Server-Side Cross-Employee Authorization Hooks).*  
> **Purpose:** Documents how to upgrade `05_northstar_ops_agent` from demo login (`APP_DEMO_USERS`) to managed **Amazon Cognito OIDC** via **ALB Native Authentication (`authenticate-cognito`)**, including layer-by-layer impact severity, local PyCharm testing behavior, and production trade-offs.  
> **Companion Docs:** See [`../DESIGN.md`](../DESIGN.md), [`./acm_route53_alb_https_guide.md`](./acm_route53_alb_https_guide.md), and [`./env_config_substitution_local_vs_aws_guide.md`](./env_config_substitution_local_vs_aws_guide.md).

---

## 1. Why Cognito Is Optional for `05_*` — and Mandatory in Enterprise Production

| Concern | Current Baseline (`05_northstar_ops_agent`) | With Amazon Cognito + ALB (`authenticate-cognito`) |
| :--- | :--- | :--- |
| **Transport & Edge Security** | Route 53 + Free ACM HTTPS `:443` + AWS WAFv2 (Rate Limit + OWASP) | Identical |
| **User Authentication** | Persona-aware Gradio login via gitignored `APP_DEMO_USERS` env var | Managed OIDC Identity Provider (Cognito User Pool / Okta / SAML SSO federation) |
| **MFA / Password Reset / Rotation** | Manual demo passwords | Built-in MFA, self-service password reset, automatic JWT key rotation |
| **Cross-Employee Authorization** | Enforced server-side in Python (`BeforeToolCallEvent` + HITL ownership check) | **Identical — zero downstream changes needed!** |
| **Local PyCharm Dev Ergonomics** | Works identically on `http://127.0.0.1:7860` | Requires local fallback (no ALB locally) |

---

## 2. Recommended Integration Pattern: ALB Native Cognito Authentication

Rather than hand-coding OAuth2 authorization-code redirects, PKCE, and token refresh inside Gradio, AWS recommends terminating OIDC authentication directly on the **ALB HTTPS `:443` Listener**:

```mermaid
sequenceDiagram
    actor User as Employee Browser (Maya)
    participant ALB as ALB HTTPS :443 (authenticate-cognito)
    participant Cog as Amazon Cognito User Pool (Hosted UI)
    participant UI as Gradio UI (ECS Fargate :7860)
    participant Agent as AgentCore Runtime (Strands)

    User->>ALB: GET https://ops-agent.<YOUR_DOMAIN>
    Note over ALB: No valid AWSELBAuthSessionCookie yet
    ALB-->>User: 302 Redirect -> Cognito Hosted UI (/oauth2/authorize)

    User->>Cog: Signs in (maya + password + optional MFA)
    Cog-->>User: 302 Redirect -> https://ops-agent.<YOUR_DOMAIN>/oauth2/idpresponse?code=...
    User->>ALB: Delivers authorization code to ALB callback endpoint

    ALB->>Cog: Back-channel token exchange (code -> ID Token + Access Token)
    Cog-->>ALB: Signed OIDC JWTs (username, custom:employee_id=E-101, cognito:groups)
    ALB->>ALB: Encrypts session into AWSELBAuthSessionCookie

    ALB->>UI: Forward HTTP :7860 + signed header x-amzn-oidc-data (ES256 JWT)
    Note over UI: Verifies ES256 signature via AWS ALB regional public key<br/>Extracts employee_id="E-101", is_admin=false
    UI->>Agent: invoke_agent_runtime({employee_id: "E-101", is_admin: false, ...})
    Agent-->>UI: Guardrailed AgentResponse (server-side hook enforces E-101 scope)
    UI-->>User: Personalized UI + Live Trace + Scoped DB Inspector
```

### Java / Enterprise Mental Model
* **ALB `authenticate-cognito`** acts just like an **API Gateway / Spring Cloud Gateway OAuth2 Login Filter (or Envoy `ext_authz`)** that authenticates every browser session at the edge and passes a cryptographically signed identity header (`x-amzn-oidc-data`) downstream to internal services.

---

## 3. Layer-by-Layer Change & Impact Severity Matrix

| Layer / Files | Concrete Changes Required | Impact Severity | Est. Effort |
| :--- | :--- | :---: | :---: |
| **Agent Backend & Data Plane** (`app/agent_service.py`, `app/agent_server.py`, `app/tools.py`, `app/dynamodb_store.py`, MCP Lambda, Bedrock KB, AgentCore Memory) | **ZERO changes.** Our `/invocations` JSON envelope already accepts `{employee_id, is_admin}` and enforces cross-employee protection server-side in Python—it is completely decoupled from *how* the UI authenticated the user. | **None (0%)** | 0 min |
| **Terraform IaC** (`infra/cognito.tf` [new], `infra/dns_tls_waf.tf`, `infra/ecs_ui.tf`, `infra/outputs.tf`) | Create `aws_cognito_user_pool` (with `custom:employee_id` schema attribute), `aws_cognito_user_pool_domain`, `aws_cognito_user_pool_client` (callback URL `https://ops-agent.<YOUR_DOMAIN>/oauth2/idpresponse`), `aws_cognito_user_group` (`admins`), and add an `authenticate_cognito` action (order 1) before `forward` (order 2) on `aws_lb_listener.https`. Add a small AWS CLI script to seed the 5 users (`admin-create-user` + `admin-set-user-password` + `admin-add-user-to-group`). | **Medium** (~100 lines HCL + 1 user-seed script) | ~35–45 min |
| **Gradio UI & Config** (`app/ui.py`, `app/config.py`, `requirements-ui.txt`) | Add `PyJWT` + `cryptography` to `requirements-ui.txt`. In `APP_MODE=aws`, read `request.headers["x-amzn-oidc-data"]`, fetch the regional ALB public key from `https://public-keys.auth.elb.us-east-1.amazonaws.com/<kid>`, verify the ES256 signature, and extract `custom:employee_id` and `is_admin = "admins" in claims.get("cognito:groups", [])`. Remove Gradio's built-in `auth=` gate in AWS mode so users aren't prompted to log in twice. | **Low–Medium** (~50 lines Python) | ~30 min |
| **Automated Unit Tests** (`tests/test_agent_unit.py`) | Add offline unit tests validating JWT claim extraction (`maya → E-101, is_admin=False` vs. `admin → is_admin=True`) and rejection of invalid/missing headers in AWS mode. | **Low** | ~15 min |
| **Documentation** (`DESIGN.md`, `IMPLEMENTATION_PLAN.md`, `README.md`, `documents/env_config_substitution_local_vs_aws_guide.md`) | Update HLD diagram (§3.1), §4.1 auth section, §5.1 sequence diagram, and Pass-1/Pass-2 deployment instructions (adding the user-seeding step). | **Medium** (4–5 `.md` files) | ~20 min |
| **AWS Cost & `terraform destroy`** | **\$0.00** under Cognito Lite tier (10,000 Monthly Active Users free). Every Cognito resource is destroyed cleanly by `terraform destroy`. | **None** | — |

**Total Estimated Upgrade Effort:** ~2 hours (including live callback & cookie verification in AWS).

---

## 4. How Local PyCharm Testing Works With ALB + Cognito

Because **no ALB exists on `http://127.0.0.1:7860`**, ALB-terminated Cognito login runs **only in AWS (`APP_MODE=aws`)**:

| Mode | Authentication Source | What You Can Test |
| :--- | :--- | :--- |
| **Local PyCharm (`APP_MODE=local`)** | Local fallback (`APP_DEMO_USERS` Gradio login or local persona selector) | 100% of Strands Agent, Managed Bedrock KB, MCP Gateway Lambda, AgentCore Memory (STM+LTM), DynamoDB HITL, server-side cross-employee hooks, and `pytest` / `eval_trajectory.py`. |
| **Deployed AWS (`APP_MODE=aws`)** | Real ALB `authenticate-cognito` → Cognito Hosted UI → signed `x-amzn-oidc-data` header | Full end-to-end Cognito login, JWT verification, MFA/SSO, and cookie lifecycle. |

### Practical Operational Gotchas to Keep in Mind
1. **Gradio SSE / Queue + Session Cookie Expiry:** When `AWSELBAuthSessionCookie` expires, background Gradio `/queue/join` requests may receive an ALB `302` redirect to Cognito rather than JSON until the browser refreshes. Keeping `lb_cookie` stickiness enabled and setting a reasonable Cognito session timeout (e.g., 1–8 hours) avoids mid-demo interruptions.
2. **Never Trust Unsigned Headers:** Always verify the ES256 signature on `x-amzn-oidc-data` using the official regional ALB public key endpoint—never just base64-decode the JWT payload without signature verification.
3. **Zero-Change Alternative for Pure App-Level OAuth:** If you ever needed Cognito login to work *locally on `localhost:7860`* without an ALB, you would register `http://127.0.0.1:7860/callback` on the Cognito App Client and run an OAuth2 client (`authlib` / FastAPI middleware) directly inside Container 2 instead of ALB `authenticate-cognito` (higher app code effort, less AWS-native).

---

## 5. Architecture Interview Summary

> *"In `05_northstar_ops_agent`, we deliberately decoupled **authentication** (edge/UI layer) from **authorization** (server-side Strands `BeforeToolCallEvent` hooks + HITL ownership checks). For the portfolio deployment we used Route 53 + ACM HTTPS + WAFv2 + persona-bound `APP_DEMO_USERS`, and upgrading to enterprise SSO (Amazon Cognito or Okta OIDC) only touches the ALB HTTPS listener and ~50 lines of UI JWT verification—with **zero** changes to AgentCore Runtime, MCP Gateway, Bedrock KB, AgentCore Memory, or DynamoDB."*
