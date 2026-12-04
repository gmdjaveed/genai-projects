# Amazon ECS Networking (`awsvpc` vs. `bridge`), ENIs & Port-Mapping Hierarchy

> **Project Context:** `04_handbook_rag_aws_workload` (Northstar Cloud Employee Handbook RAG on Amazon ECS Fargate + ALB)
>
> **Purpose:** A clear visual and architectural reference explaining how **Elastic Network Interfaces (ENIs)** work in AWS VPCs, how **`awsvpc` network mode** behaves on AWS Fargate, how the **ECS Service** automatically registers and deregisters dynamic task IPs with the **Application Load Balancer (ALB)**, and how the **Node $\rightarrow$ Task $\rightarrow$ Container** hierarchy and port mappings differ between **EC2 `bridge` mode** and **Fargate `awsvpc` mode**.

---

## 1. What Is an Elastic Network Interface (ENI)?

An **Elastic Network Interface (ENI)** is a **virtual network card** inside an Amazon VPC. Just as a physical network interface card (NIC) connects a server to an on-premises network, an ENI attaches a network identity to an AWS resource inside a specific VPC subnet.

Every ENI carries:
* **Primary Private IPv4 Address:** Assigned dynamically from the subnet's CIDR range (for example, `10.40.11.24`).
* **Optional Public IPv4 Address:** Assigned only if placed in a public subnet with public IP auto-assignment enabled (in our `04_*` architecture, Fargate tasks run in **private subnets** with **no public IP**).
* **MAC Address:** Layer 2 virtual hardware address.
* **Attached Security Group(s):** Virtual stateful firewall rules controlling inbound and outbound traffic directly on that ENI.

---

## 2. What Is `awsvpc` Network Mode in Amazon ECS?

**`awsvpc`** is an Amazon ECS networking mode—and the **only** networking mode supported on **AWS Fargate**—in which **every running ECS Task receives its own dedicated ENI and private VPC IP address**, rather than sharing a host EC2 instance's network interface with other containers.

### Key Characteristics of `awsvpc` Mode

1. **First-Class VPC Citizen per Task:** Each ECS Task gets its own IP address inside your private subnet (`10.40.11.0/24` or `10.40.12.0/24`), visible in VPC Flow Logs and CloudTrail just like an EC2 instance.
2. **Task-Level Security Groups:** Security Groups attach directly to the Task's ENI (`aws_security_group.ecs_tasks`), allowing inbound port `7860` **exclusively** from the ALB Security Group (`aws_security_group.alb`).
3. **1:1 Direct Port Mapping (`hostPort == containerPort`):** Because each Task has its own IP address, there is no port collision between tasks. Container port `7860` maps directly to Task ENI port `7860` (`hostPort = 7860`, `containerPort = 7860`) without dynamic ephemeral port translation.
4. **Shared `localhost` Within Multi-Container Tasks:** If a single Task Definition runs multiple containers together (e.g., an application container + a sidecar proxy), they share the same Task ENI and communicate over `127.0.0.1` (`localhost`).

### `awsvpc` Network Flow Diagram (ALB $\rightarrow$ Target Group $\rightarrow$ Task ENI)

```text
                        [User Browser / Integration Test]
                                        │
                                        │ HTTP :80 (`http://<ALB_DNS_NAME>`)
                                        ▼
               [Application Load Balancer (Public Subnets)]
                 • ALB Security Group: allows :80 from `<YOUR_PUBLIC_IP>/32`
                                        │
                                        │ Forwards to Target Group (`target_type = "ip"`, Port 7860)
                                        ▼
               [ALB Target Group (Registered Dynamic Task ENI IPs)]
                 ├── Target 1: 10.40.11.24:7860  (Status: healthy)
                 └── Target 2: 10.40.12.58:7860  (Status: healthy — if scaled to 2 tasks)
                          │                                      │
                          ▼                                      ▼
┌──────────────────────────────────────────┐   ┌──────────────────────────────────────────┐
│ ECS Fargate Task 1 (`awsvpc` mode)       │   │ ECS Fargate Task 2 (`awsvpc` mode)       │
│  ┌────────────────────────────────────┐  │   │  ┌────────────────────────────────────┐  │
│  │ Gradio Container (`0.0.0.0:7860`)  │  │   │  │ Gradio Container (`0.0.0.0:7860`)  │  │
│  └─────────────────┬──────────────────┘  │   │  └─────────────────┬──────────────────┘  │
│                    │ 1:1 Direct Port     │   │                    │ 1:1 Direct Port     │
│                    ▼                     │   │                    ▼                     │
│  Dedicated ENI-1 (`10.40.11.24`)         │   │  Dedicated ENI-2 (`10.40.12.58`)         │
│  Attached SG: `ecs_tasks` (:7860 only)   │   │  Attached SG: `ecs_tasks` (:7860 only)   │
└────────────────────┼─────────────────────┘   └────────────────────┼─────────────────────┘
                     │                                              │
                     ▼                                              ▼
        [Private Subnet AZ-1 (`10.40.11.0/24`)]        [Private Subnet AZ-2 (`10.40.12.0/24`)]
```

---

## 3. Lifecycle Flow: How the ECS Service Registers & Deregisters Task ENI IPs

Because Fargate tasks are ephemeral—receiving a brand-new ENI and private IP every time a task starts, scales out, or deploys a new image—you never hardcode task IPs in the ALB. Instead, the **ECS Service** manages registration automatically:

```text
====================================================================================================
A. SCALE-OUT / DEPLOYMENT FLOW (Automatic Registration)
====================================================================================================
  [ECS Service (`desired_count = 1`)]
         │
         ├── 1. Provisions new Fargate Task in Private Subnet
         ├── 2. AWS Fargate attaches new ENI (e.g., `10.40.11.24`) & starts Gradio on `:7860`
         ├── 3. ECS Service automatically registers `10.40.11.24:7860` into ALB Target Group
         ├── 4. ALB sends HTTP `GET /` health checks to `10.40.11.24:7860`
         └── 5. Once `healthy_threshold` passes ──► Target status = `healthy` ──► Live traffic flows!

====================================================================================================
B. SCALE-IN / SHUTDOWN FLOW (Automatic Deregistration & Connection Draining)
====================================================================================================
  [ECS Service (`desired_count = 0` or Rolling Update)]
         │
         ├── 1. ECS Service instructs ALB Target Group to deregister `10.40.11.24:7860`
         ├── 2. ALB stops routing NEW requests to `10.40.11.24:7860` (status: `draining`)
         ├── 3. In-flight HTTP requests complete gracefully during `deregistration_delay`
         └── 4. ECS stops the container and detaches/deletes ENI `10.40.11.24`
```

---

## 4. Hierarchy & Port-Mapping Comparison: EC2 `bridge` Mode vs. Fargate `awsvpc` Mode

In Amazon ECS, understanding the hierarchy of **Node $\rightarrow$ Task $\rightarrow$ Container** explains why port mapping works differently depending on the launch type and network mode:

* **In EC2 `bridge` Mode:** Multiple tasks share **one EC2 host node's ENI and IP**. Because two containers on the same EC2 host cannot both bind to host port `7860`, Docker creates a virtual bridge (`docker0`) and assigns **dynamic ephemeral host ports** (e.g., `32768`, `32769`) that translate down to `containerPort = 7860`.
* **In Fargate `awsvpc` Mode (Our `04_*` Setup):** AWS Fargate manages the underlying compute invisibly, and **each Task owns its own ENI and IP**. Therefore, there is **no host-level port translation**—port `7860` on the Task ENI maps **1:1** to port `7860` inside the container.

```text
====================================================================================================
  OPTION 1: ECS ON EC2 — `bridge` NETWORK MODE (Shared Host Node ENI + Ephemeral Host Port Mapping)
====================================================================================================

[ALB Target Group (`target_type = "instance"`)]
   ├── Routes to `10.40.10.50:32768`  (EC2 Node IP + Dynamic Ephemeral Host Port 1)
   └── Routes to `10.40.10.50:32769`  (EC2 Node IP + Dynamic Ephemeral Host Port 2)
                 │
                 ▼
┌────────────────────────────────────────────────────────────────────────────────────────┐
│ EC2 Host Node (1 VM = 1 Shared ENI: `10.40.10.50`, Shared Node-Level Security Group)    │
│                                                                                        │
│   [Docker Virtual Bridge (`docker0`)]  ◄── Translates Ephemeral Host Port ──► Container│
│        │                                                                               │
│        ├── Host Port 32768 ──► ┌────────────────────────────────────────────────────┐  │
│        │                       │ ECS Task 1                                         │  │
│        │                       │  └── Container: Gradio App (`containerPort: 7860`) │  │
│        │                       └────────────────────────────────────────────────────┘  │
│        │                                                                               │
│        └── Host Port 32769 ──► ┌────────────────────────────────────────────────────┐  │
│                                │ ECS Task 2                                         │  │
│                                │  └── Container: Gradio App (`containerPort: 7860`) │  │
│                                └────────────────────────────────────────────────────┘  │
└────────────────────────────────────────────────────────────────────────────────────────┘


====================================================================================================
  OPTION 2: ECS ON FARGATE — `awsvpc` NETWORK MODE (Dedicated ENI per Task + 1:1 Direct Port)
====================================================================================================

[ALB Target Group (`target_type = "ip"`)]
   ├── Routes to `10.40.11.24:7860`  (Task 1 ENI Private IP + Direct Port 7860)
   └── Routes to `10.40.12.58:7860`  (Task 2 ENI Private IP + Direct Port 7860)
                 │                                              │
                 ▼                                              ▼
┌───────────────────────────────────────────┐    ┌───────────────────────────────────────────┐
│ AWS Fargate Serverless Compute (Managed)  │    │ AWS Fargate Serverless Compute (Managed)  │
│ ┌───────────────────────────────────────┐ │    │ ┌───────────────────────────────────────┐ │
│ │ ECS Task 1                            │ │    │ │ ECS Task 2                            │ │
│ │  • Dedicated ENI: `10.40.11.24`       │ │    │ │  • Dedicated ENI: `10.40.12.58`       │ │
│ │  • Task-Level Security Group          │ │    │ │  • Task-Level Security Group          │ │
│ │  • Port Mapping: `7860` ──► `7860`    │ │    │ │  • Port Mapping: `7860` ──► `7860`    │ │
│ │  ┌─────────────────────────────────┐  │ │    │ │  ┌─────────────────────────────────┐  │ │
│ │  │ Container: Gradio App (`:7860`) │  │ │    │ │  │ Container: Gradio App (`:7860`) │  │ │
│ │  └─────────────────────────────────┘  │ │    │ │  └─────────────────────────────────┘  │ │
│ └───────────────────────────────────────┘ │    │ └───────────────────────────────────────┘ │
└───────────────────────────────────────────┘    └───────────────────────────────────────────┘
```

---

## 5. Side-by-Side Comparison Matrix

| Dimension | ECS on EC2 (`bridge` Mode) | ECS on Fargate (`awsvpc` Mode — Used in `04_*`) |
| :--- | :--- | :--- |
| **Underlying Compute Node** | You provision, patch, and scale EC2 instances. | Serverless—AWS Fargate manages compute capacity invisibly. |
| **ENI & IP Ownership** | Shared by all tasks scheduled onto the same EC2 node. | Every Task receives its own dedicated ENI and private VPC IP. |
| **Port Mapping Behavior** | Dynamic (`hostPort = 0` $\rightarrow$ ephemeral `32768+` mapped to `containerPort = 7860`). | Direct 1:1 (`hostPort = 7860` $\rightarrow$ `containerPort = 7860`; no translation). |
| **Security Group Granularity** | Attached to the EC2 host node (shared across co-located tasks). | Attached directly to each Task's ENI (strict per-service isolation). |
| **ALB Target Group Type** | `target_type = "instance"` (registers EC2 instance ID + ephemeral port). | `target_type = "ip"` (registers Task ENI private IP + port `7860`). |
| **Container Bind Address** | `0.0.0.0:7860` | `0.0.0.0:7860` |

---

## 6. How This Maps Directly to Our Terraform Configuration (`infra/`)

* **`infra/ecs_fargate.tf` (`aws_ecs_task_definition`):**
  * Sets `requires_compatibilities = ["FARGATE"]` and `network_mode = "awsvpc"`.
  * Declares `portMappings = [{ containerPort = 7860, hostPort = 7860, protocol = "tcp" }]`.
* **`infra/ecs_fargate.tf` (`aws_ecs_service`):**
  * Attaches `network_configuration` with `subnets = aws_subnet.private[*].id`, `security_groups = [aws_security_group.ecs_tasks.id]`, and `assign_public_ip = false`.
  * Connects `load_balancer` to `aws_lb_target_group.app.arn` on `container_name` and `container_port = 7860`.
* **`infra/alb_network.tf` (`aws_lb_target_group`):**
  * Sets `target_type = "ip"`, `port = 7860`, `protocol = "HTTP"`, and health check path `/` so the ECS Service automatically registers and deregisters each Task's private ENI IP.