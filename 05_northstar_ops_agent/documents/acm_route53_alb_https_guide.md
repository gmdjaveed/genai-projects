# AWS Certificate Manager (ACM), Route 53 DNS Validation & ALB HTTPS `:443` — Reference Guide

> **Project Context:** `05_northstar_ops_agent` (Northstar Cloud HR & Expense Operations Agent on Amazon Bedrock AgentCore + Strands Agents + DynamoDB + ECS Fargate)  
> **Purpose:** Explains how **Route 53**, **AWS Certificate Manager (ACM)**, **AWS WAFv2**, and **Application Load Balancer (ALB)** work together to deliver free, auto-renewing HTTPS (`https://ops-agent.<YOUR_DOMAIN>`) in `05_northstar_ops_agent`, covering both **provision-time DNS validation** (`terraform apply`) and **runtime TLS termination**, plus teardown safety for your pre-existing Hosted Zone.  
> **Companion Docs:** See [`../DESIGN.md`](../DESIGN.md), [`../infra/dns_tls_waf.tf`](../infra/dns_tls_waf.tf), and [`../infra/network_alb.tf`](../infra/network_alb.tf).

---

## 1. Two Distinct Phases: Provision Time vs. Runtime

Understanding HTTPS on AWS is much easier when you separate what happens **once during `terraform apply`** from what happens **on every browser request**:

1. **Provision Time (`terraform apply`):** Proving you control `<YOUR_DOMAIN>` via a Route 53 `CNAME` record so ACM issues a free public TLS certificate and attaches it to the ALB `:443` listener.
2. **Runtime (Every Browser Request):** Route 53 routes traffic to the ALB, the ALB terminates HTTPS/TLS 1.3 on `:443` behind WAFv2, and forwards plain HTTP `:7860` inside your private VPC subnet to ECS Fargate.

### Java / Enterprise Architecture Mental Model

| AWS Component | Plain-English Role | Java / Enterprise Equivalent |
| :--- | :--- | :--- |
| **Route 53 Public Hosted Zone** | Authoritative DNS zone for `<YOUR_DOMAIN>` (pre-existing; read-only in `05_*`). | Corporate DNS / Infoblox zone hosting your domain records. |
| **AWS Certificate Manager (ACM)** | Free public Certificate Authority + automated renewal for AWS edge services (ALB, CloudFront). | Internal PKI / Let's Encrypt + DigiCert automation with zero manual keystore rotation. |
| **DNS Validation (`CNAME` record)** | Automated proof of domain ownership written into Route 53 so ACM issues the cert. | ACME DNS-01 domain ownership challenge. |
| **ALB HTTPS `:443` Listener (TLS Termination)** | Decrypts browser TLS traffic at the edge and forwards HTTP `:7860` inside the private VPC. | **Nginx / F5 BIG-IP / Apache** terminating SSL in front of internal **Spring Boot / Tomcat** on HTTP. |
| **ALB HTTP `:80` → `:443` Redirect** | Automatically upgrades `http://` requests via `301 Moved Permanently`. | Edge HTTP-to-HTTPS redirect rule. |

---

## 2. Phase 1 — Provision Time: Automated ACM Issuance & DNS Validation

ACM will **not** issue a public TLS certificate for `ops-agent.<YOUR_DOMAIN>` until it verifies you own `<YOUR_DOMAIN>`. Because your root Public Hosted Zone lives in Route 53, Terraform automates the entire issuance and validation handshake in ~1–2 minutes:

```mermaid
sequenceDiagram
    participant TF as Terraform (apply)
    participant R53 as Route 53 Hosted Zone (<YOUR_DOMAIN>)
    participant ACM as AWS Certificate Manager (us-east-1)
    participant ALB as Application Load Balancer

    TF->>R53: 1. Read-only lookup: data.aws_route53_zone.primary
    R53-->>TF: Returns existing zone_id (root zone NOT managed by Terraform)

    TF->>ACM: 2. Request cert for ops-agent.<YOUR_DOMAIN> (validation_method = DNS)
    ACM-->>TF: Status = PENDING_VALIDATION + unique CNAME challenge token

    TF->>R53: 3. Create validation CNAME (_abc123.ops-agent.<YOUR_DOMAIN> -> _xyz.acm-validations.aws)
    TF->>ACM: 4. aws_acm_certificate_validation (blocks and polls)
    ACM->>R53: Queries public DNS for the CNAME challenge record
    R53-->>ACM: CNAME token verified!
    ACM-->>TF: Status = ISSUED (Free cert, auto-renews while CNAME exists)

    TF->>ALB: 5. Create HTTPS :443 listener referencing validated certificate_arn
    TF->>ALB: 6. Configure HTTP :80 listener -> 301 Redirect to HTTPS :443
    TF->>R53: 7. Create A-Alias record: ops-agent.<YOUR_DOMAIN> -> ALB DNS name
```

### Exact Terraform Resource Chain ([`infra/dns_tls_waf.tf`](../infra/dns_tls_waf.tf) & [`infra/network_alb.tf`](../infra/network_alb.tf))

| Step | Terraform Block | File | Purpose |
| :--- | :--- | :--- | :--- |
| **1** | `data "aws_route53_zone" "primary"` | `infra/dns_tls_waf.tf` | **Read-only** lookup of `<YOUR_DOMAIN>` Hosted Zone. Because it is a `data` source (not a `resource`), `terraform destroy` **never** deletes your root Hosted Zone. |
| **2** | `resource "aws_acm_certificate" "ui"` | `infra/dns_tls_waf.tf` | Requests a **free** public TLS cert for `ops-agent.<YOUR_DOMAIN>` using `validation_method = "DNS"` with `create_before_destroy = true`. |
| **3** | `resource "aws_route53_record" "acm_validation"` | `infra/dns_tls_waf.tf` | Inserts ACM's DNS challenge `CNAME` record into Route 53 (`ttl = 60`). |
| **4** | `resource "aws_acm_certificate_validation" "ui"` | `infra/dns_tls_waf.tf` | **Blocking synchronization gate** — pauses Terraform until ACM flips the certificate status from `PENDING_VALIDATION` to `ISSUED`. |
| **5** | `resource "aws_lb_listener" "https"` | `infra/dns_tls_waf.tf` | Opens port `443` (`HTTPS`) with modern TLS policy (`ELBSecurityPolicy-TLS13-1-2-2021-06`) using `aws_acm_certificate_validation.ui[0].certificate_arn`. |
| **6** | `resource "aws_lb_listener" "http"` | `infra/network_alb.tf` | Redirects any `http://` request on port `80` with `HTTP_301` → `https://...:443` when custom domain is enabled (falls back to direct HTTP forward if `domain_name = ""`). |
| **7** | `resource "aws_route53_record" "ui_alias"` | `infra/dns_tls_waf.tf` | Creates an `A` **Alias** record pointing `ops-agent.<YOUR_DOMAIN>` to `aws_lb.main.dns_name` with `evaluate_target_health = true`. |

---

## 3. Phase 2 — Runtime: End-to-End HTTPS Request & TLS Termination Flow

```mermaid
flowchart LR
    Browser["User Browser<br/>https://ops-agent.&lt;YOUR_DOMAIN&gt;"]
    R53["Route 53<br/>A-Alias Record"]
    WAF["AWS WAFv2 Regional ACL<br/>IP Rate Limit + OWASP Rules"]
    ALB["ALB (Public Subnets)<br/>HTTPS :443 + ACM Cert<br/>(TLS Termination Here)"]
    ECS["ECS Fargate Gradio UI<br/>(Private Subnets, HTTP :7860)<br/>(ALB SG Ingress Only)"]

    Browser -->|"1. DNS Lookup"| R53
    R53 -->|"Returns ALB Public IPs"| Browser
    Browser -->|"2. TLS 1.3 Handshake +<br/>Encrypted HTTPS :443"| WAF
    WAF -->|"3. Evaluates Decrypted HTTP<br/>Headers/Body at ALB"| ALB
    ALB -->|"4. Plain HTTP :7860 inside Private VPC<br/>(lb_cookie sticky sessions)"| ECS
```

### Concrete Request Walkthrough
1. **DNS Resolution:** Browser requests `https://ops-agent.<YOUR_DOMAIN>` (or `http://...`). Route 53 returns the ALB's public IP addresses via the `A` Alias record.
2. **HTTP → HTTPS Upgrade (if `:80`):** If the user typed `http://`, the ALB immediately returns `301 Moved Permanently` to `https://ops-agent.<YOUR_DOMAIN>`.
3. **TLS 1.3 Handshake on `:443`:** The ALB presents the ACM certificate (signed by Amazon Trust Services, trusted natively by Chrome, Edge, Safari, Firefox, and mobile OSes → valid browser padlock).
4. **TLS Termination & WAF Inspection:** The ALB decrypts HTTPS traffic, AWS WAFv2 inspects the request (100 req/5 min IP rate limit + `AWSManagedRulesCommonRuleSet` + `AWSManagedRulesKnownBadInputsRuleSet`), and blocks bots/floods/OWASP exploits before they reach your container.
5. **Private VPC Forwarding (`:7860`):** The ALB forwards clean requests as plain HTTP on port `7860` to your ECS Fargate Gradio container (`northstar-ops-05-ecs-ui-sg` permits port `7860` **exclusively** from `northstar-ops-05-alb-sg`). Your Gradio container never manages private keys, JKS/PEM files, or certificate renewals.

---

## 4. Verification Commands & Teardown Safety

### Verify ACM, DNS & HTTPS Live (Cygwin / Bash — After Pass 1 / Pass 2)

```bash
# 1. Confirm ACM certificate status is ISSUED in us-east-1
aws acm list-certificates --region us-east-1 --profile admin

# 2. Confirm DNS A-Alias resolves to ALB IPs
nslookup ops-agent.<YOUR_DOMAIN> 8.8.8.8

# 3. Verify HTTP :80 redirects 301 -> HTTPS :443 (after Pass 2 when UI is running)
curl -I http://ops-agent.<YOUR_DOMAIN>
```

### What `terraform destroy` Deletes vs. Preserves
* **Deleted (returns `05_*` cost to \$0.00):** ALB, HTTPS `:443` & HTTP `:80` listeners, AWS WAFv2 Web ACL, ACM TLS certificate, `_...` ACM validation `CNAME` record, and `ops-agent.<YOUR_DOMAIN>` `A`-Alias record.
* **Preserved Untouched:** Your pre-existing Route 53 Public Hosted Zone (`<YOUR_DOMAIN>`) and registrar NS delegation—ready to reuse for future subdomains (`*.<YOUR_DOMAIN>`).

### Key Requirement to Remember (Region Matching)
* For an **ALB** in `us-east-1`, the ACM certificate **must** be created in the **same region (`us-east-1`)** as the ALB. (By contrast, CloudFront always requires `us-east-1` regardless of origin region.) In `05_northstar_ops_agent`, all resources are single-region `us-east-1`, so they match cleanly.
