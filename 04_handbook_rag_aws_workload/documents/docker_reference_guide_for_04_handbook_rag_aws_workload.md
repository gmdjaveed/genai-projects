# Docker Basics & Containerization Guide — `04_handbook_rag_aws_workload`

> **Project Context:** `04_handbook_rag_aws_workload` (Northstar Cloud Employee Handbook RAG on Amazon ECS Fargate + ALB + Amazon Bedrock)
>
> **Purpose:** A beginner-friendly reference explaining Docker concepts (mapped to Java/Spring Boot equivalents), how our `Dockerfile` and `.dockerignore` are structured, how we test containers locally before pushing to Amazon ECR, and key security/runtime guardrails.

---

## 1. What Is Docker & Why Use It?

**Docker** packages an application, its language runtime (Python 3.13), and all third-party libraries (`boto3`, `gradio`, `python-dotenv`) into a single, self-contained, portable artifact called a **Docker Image**.

### Java / Spring Boot Mental Model

| Docker Concept | Plain-English Meaning | Java / Enterprise Equivalent |
| :--- | :--- | :--- |
| **`Dockerfile`** | A step-by-step build recipe describing how to assemble the image (`FROM`, `COPY`, `RUN`, `CMD`). | Like `pom.xml` / `build.gradle` packaging instructions. |
| **`.dockerignore`** | Excludes local files/folders (`.venv/`, `.env`, `.git/`, `tests/`) from the Docker build context so images stay small and leak zero secrets. | Like `.gitignore` for container builds. |
| **Docker Image** | An immutable, layered read-only template produced by `docker build`. | Like an immutable fat JAR/WAR bundled with its exact JRE. |
| **Docker Container** | A running, isolated instance of an image started via `docker run` (locally) or an ECS Fargate Task (in AWS). | Like a live JVM process running from that JAR. |
| **Container Registry (Amazon ECR)** | Private cloud storage for versioned Docker images so AWS compute services can pull them. | Like JFrog Artifactory or Sonatype Nexus. |

### Why Docker Matters for This Project

1. **Eliminates Environment Drift:** The exact same image tested locally in Docker runs inside AWS Fargate—no surprises from differing Python versions or missing OS packages.
2. **Required for Amazon ECS on Fargate:** Fargate runs Docker containers pulled from **Amazon ECR**.
3. **Twelve-Factor Config Separation:** We build **one immutable image** and inject runtime configuration (`AWS_REGION`, `BEDROCK_KB_ID`, `BEDROCK_MODEL_ID`, `APP_HOST`) via environment variables at startup—never baking `.env` files or AWS keys into the image.

---

## 2. Reference `Dockerfile` & `.dockerignore` for `04_handbook_rag_aws_workload`

### A. `04_handbook_rag_aws_workload/Dockerfile`

```dockerfile
# 1. Official lightweight Python 3.13 Linux base image
FROM python:3.13-slim

# 2. Container runtime environment defaults:
#    - PYTHONDONTWRITEBYTECODE=1: skip writing .pyc files inside container
#    - PYTHONUNBUFFERED=1: flush stdout/stderr immediately to CloudWatch Logs
#    - APP_HOST=0.0.0.0: bind on all interfaces so Docker port mapping & ALB health checks reach Gradio
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_HOST=0.0.0.0 \
    APP_PORT=7860

# 3. Set working directory inside the container
WORKDIR /app

# 4. Install dependencies first so Docker layer caching reuses `pip install` across code-only edits
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# 5. Copy application source package (`.dockerignore` keeps `.env`, `.venv`, and `.git` out)
COPY app/ ./app/

# 6. Security best practice: run as a non-root user rather than root
RUN useradd --create-home --shell /bin/bash appuser && \
    chown -R appuser:appuser /app
USER appuser

# 7. Expose Gradio port and start the application
EXPOSE 7860
CMD ["python", "-m", "app.ui"]
```

### B. `04_handbook_rag_aws_workload/.dockerignore`

```dockerignore
# Python virtual environments & caches
.venv/
venv/
__pycache__/
*.py[cod]
.pytest_cache/

# Local environment secrets & AWS credentials
.env
.env.*

# Git, IDE & local documentation/Terraform state
.git/
.gitignore
.idea/
document/
infra/
tests/
*.md
```

### Why Layer Ordering Matters (`COPY requirements.txt` Before `COPY app/`)

Docker caches each instruction in a `Dockerfile` as a separate filesystem layer:
* Because `requirements.txt` changes infrequently, Docker reuses the cached `pip install` layer whenever you edit Python files under `app/`.
* Rebuilds take **seconds** instead of re-downloading `boto3` and `gradio` every time.

---

## 3. End-to-End Docker Lifecycle (Local Windows $\rightarrow$ Amazon ECR $\rightarrow$ ECS Fargate)

```text
[1. Build Image Locally on Windows (x86_64)]
   docker build --platform linux/amd64 -t northstar-handbook-04:latest .
          │
          ▼
[2. Smoke-Test Container Locally]
   docker run --rm -p 7860:7860 --env-file .env northstar-handbook-04:latest
   (Verify http://127.0.0.1:7860 works identically inside Docker!)
          │
          ▼
[3. Authenticate & Push Image to Amazon ECR (via `admin` profile)]
   aws ecr get-login-password --region us-east-1 --profile admin \
     | docker login --username AWS --password-stdin <AWS_ACCOUNT_ID>.dkr.ecr.us-east-1.amazonaws.com
   docker tag northstar-handbook-04:latest <ECR_REPO_URL>:latest
   docker push <ECR_REPO_URL>:latest
          │
          ▼
[4. ECS Fargate Task Launches Container]
   • Task Execution Role pulls `<ECR_REPO_URL>:latest` from ECR
   • ECS injects `AWS_REGION`, `BEDROCK_KB_ID`, `BEDROCK_MODEL_ID`, `APP_HOST=0.0.0.0`
   • Workload Task Role (`northstar-handbook-04-workload-role`) supplies temporary STS credentials
   • ALB health-checks port `7860` and routes user traffic to the container
```

---

## 4. Essential Docker CLI Commands Cheatsheet

Run these commands from `04_handbook_rag_aws_workload/` (with **Docker Desktop** running):

| Task | Command |
| :--- | :--- |
| **Build image for Fargate (`linux/amd64`)** | `docker build --platform linux/amd64 -t northstar-handbook-04:latest .` |
| **List local Docker images** | `docker images` |
| **Run container locally (foreground, auto-cleanup on stop)** | `docker run --rm -p 7860:7860 --env-file .env northstar-handbook-04:latest` |
| **Run container locally in background (detached)** | `docker run -d --name northstar-rag -p 7860:7860 --env-file .env northstar-handbook-04:latest` |
| **View running containers** | `docker ps` |
| **Stream container logs** | `docker logs -f northstar-rag` |
| **Open an interactive shell inside running container** | `docker exec -it northstar-rag /bin/bash` |
| **Stop and remove a detached container** | `docker stop northstar-rag && docker rm northstar-rag` |
| **Clean up unused local images/cache** | `docker system prune` |

---

## 5. Key Security & Operational Guardrails

1. **Never Bake `.env` or `~/.aws` Credentials into an Image:**
   * Always keep `.env` in `.dockerignore`. Pass `.env` only at runtime during local testing (`--env-file .env`), and rely on ECS Task Definition environment variables + the **Workload Task Role** in AWS.
2. **Match CPU Architecture (`linux/amd64`):**
   * Always pass `--platform linux/amd64` on `docker build` so the image matches our `X86_64` ECS Fargate Task Definition.
3. **Bind to `0.0.0.0` Inside Containers:**
   * Binding to `127.0.0.1` inside a container blocks Docker port forwarding (`-p 7860:7860`) and causes ALB health checks to fail (`502 Bad Gateway` / unhealthy target).
4. **Run as Non-Root User (`appuser`):**
   * Running the Python process as a non-root user inside the container limits blast radius and satisfies financial/enterprise container security standards.
5. **Verify No Secrets Exist in Built Image:**
   * You can inspect image contents anytime with `docker run --rm northstar-handbook-04:latest ls -la /app` to confirm `.env` and `.venv` were excluded.