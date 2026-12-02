# Northstar Cloud Handbook RAG Assistant (`03_handbook_rag_bedrock`)

A local **Retrieval-Augmented Generation (RAG)** application built with **Python**, **Gradio**, and **Amazon Bedrock** (`us-east-1`). It retrieves relevant sections from **Northstar Cloud** employee handbook Markdown documents stored in Amazon S3 using an Amazon Bedrock **Managed Knowledge Base**, and generates grounded answers with source citations via **Amazon Nova Micro 1.0**.

> **Companion Architecture & Beginner Guide:** See [`DESIGN.md`](./DESIGN.md) for High-Level Design (HLD), Low-Level Design (LLD), runtime/ingestion flow diagrams, and beginner-friendly notes on `iam:PassRole`, custom trust policies, and Managed Knowledge Base APIs.

---

## 1. Repository & Project Structure

```text
03_handbook_rag_bedrock/
├── app.py                 # Gradio RAG web app (Retrieved Chunks Only + Answer + Citations)
├── README.md              # Step-by-step setup guide (AWS Console + AWS CLI)
├── DESIGN.md              # HLD/LLD diagrams, flow diagrams, and beginner notes
├── export_docs_to_pdf.py  # Helper script to generate PDF versions of README.md & DESIGN.md
├── .env.example           # Environment template (safe to commit)
├── .env                   # Local environment values (NEVER commit to Git)
└── sample_docs/           # Northstar Cloud handbook Markdown files (.md)
```

---

## 2. Prerequisites & Placeholders

* **Python:** `3.11+` in a project virtual environment (`.venv`) with `boto3 >= 1.43.0`, `gradio`, and `python-dotenv`.
* **AWS Region:** `us-east-1`
* **Placeholders used throughout this guide (replace with your own values):**
  * `<AWS_ACCOUNT_ID>` — Your 12-digit AWS account ID
  * `<S3_BUCKET_NAME>` — Globally unique S3 bucket name (e.g., `northstar-handbook-kb-<AWS_ACCOUNT_ID>`)
  * `<KB_ID>` — Knowledge Base ID created in Amazon Bedrock
  * `<DATA_SOURCE_ID>` — Data Source ID created under your Knowledge Base

---

## 3. AWS Infrastructure Setup (Console & CLI)

Follow **Option A (AWS Console — Recommended & Verified)** or **Option B (AWS CLI)** for each component below.

### Step 3.1: Create Scoped Local Developer IAM User & Group (`genai-local-dev`)

Keep administrative setup separate from daily local development. `genai-local-dev` only receives permissions required for S3 handbook management, Knowledge Base retrieval, and Bedrock model invocation.

#### Option A: AWS Console
1. Open **IAM $\rightarrow$ Policies $\rightarrow$ Create policy $\rightarrow$ JSON**, paste the policy below, and save it as `northstar-handbook-local-dev-policy`:
   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Sid": "ListHandbookBucket",
         "Effect": "Allow",
         "Action": [
           "s3:ListBucket",
           "s3:GetBucketLocation"
         ],
         "Resource": "arn:aws:s3:::<S3_BUCKET_NAME>"
       },
       {
         "Sid": "ReadWriteHandbookPrefix",
         "Effect": "Allow",
         "Action": [
           "s3:GetObject",
           "s3:PutObject",
           "s3:DeleteObject"
         ],
         "Resource": "arn:aws:s3:::<S3_BUCKET_NAME>/handbook/*"
       },
       {
         "Sid": "BedrockKnowledgeBaseRetrieve",
         "Effect": "Allow",
         "Action": [
           "bedrock:Retrieve"
         ],
         "Resource": "arn:aws:bedrock:us-east-1:<AWS_ACCOUNT_ID>:knowledge-base/*"
       },
       {
         "Sid": "BedrockModelInvoke",
         "Effect": "Allow",
         "Action": [
           "bedrock:InvokeModel",
           "bedrock:InvokeModelWithResponseStream",
           "bedrock:GetInferenceProfile",
           "bedrock:ListInferenceProfiles"
         ],
         "Resource": "*"
       }
     ]
   }
   ```
2. Open **IAM $\rightarrow$ User groups $\rightarrow$ Create group**, name it `genai-local-dev-group`, and attach `northstar-handbook-local-dev-policy`.
3. Open **IAM $\rightarrow$ Users $\rightarrow$ Create user**, name it `genai-local-dev` (CLI/SDK access only; no console password required), add it to `genai-local-dev-group`, and create an **Access key** under **Security credentials $\rightarrow$ Access keys $\rightarrow$ Command Line Interface (CLI)**.
4. Configure a named AWS CLI profile locally:
   ```bash
   aws configure --profile genai-dev
   # Default region name: us-east-1
   # Default output format: json
   aws sts get-caller-identity --profile genai-dev
   ```

#### Option B: AWS CLI (Run with Admin Profile)
```bash
export AWS_ACCOUNT_ID="<AWS_ACCOUNT_ID>"
export S3_BUCKET_NAME="northstar-handbook-kb-${AWS_ACCOUNT_ID}"

cat <<EOF > /tmp/local-dev-policy.json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ListHandbookBucket",
      "Effect": "Allow",
      "Action": ["s3:ListBucket", "s3:GetBucketLocation"],
      "Resource": "arn:aws:s3:::${S3_BUCKET_NAME}"
    },
    {
      "Sid": "ReadWriteHandbookPrefix",
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
      "Resource": "arn:aws:s3:::${S3_BUCKET_NAME}/handbook/*"
    },
    {
      "Sid": "BedrockKnowledgeBaseRetrieve",
      "Effect": "Allow",
      "Action": ["bedrock:Retrieve"],
      "Resource": "arn:aws:bedrock:us-east-1:${AWS_ACCOUNT_ID}:knowledge-base/*"
    },
    {
      "Sid": "BedrockModelInvoke",
      "Effect": "Allow",
      "Action": [
        "bedrock:InvokeModel",
        "bedrock:InvokeModelWithResponseStream",
        "bedrock:GetInferenceProfile",
        "bedrock:ListInferenceProfiles"
      ],
      "Resource": "*"
    }
  ]
}
EOF

aws iam create-policy \
  --policy-name northstar-handbook-local-dev-policy \
  --policy-document file:///tmp/local-dev-policy.json

aws iam create-group --group-name genai-local-dev-group

aws iam attach-group-policy \
  --group-name genai-local-dev-group \
  --policy-arn "arn:aws:iam::${AWS_ACCOUNT_ID}:policy/northstar-handbook-local-dev-policy"

aws iam create-user --user-name genai-local-dev
aws iam add-user-to-group --group-name genai-local-dev-group --user-name genai-local-dev
aws iam create-access-key --user-name genai-local-dev
```

---

### Step 3.2: Create Amazon S3 Bucket & Upload Handbook Files (`us-east-1`)

#### Option A: AWS Console
1. Open **S3 $\rightarrow$ Create bucket** in **`us-east-1`**, enter `<S3_BUCKET_NAME>`, leave **Block all public access** checked, and create the bucket.
2. Create a folder named `handbook/` inside the bucket and upload your Northstar Cloud handbook `.md` files into `handbook/`.

#### Option B: AWS CLI
```bash
aws s3api create-bucket \
  --bucket "${S3_BUCKET_NAME}" \
  --region us-east-1 \
  --profile genai-dev

aws s3api put-public-access-block \
  --bucket "${S3_BUCKET_NAME}" \
  --public-access-block-configuration \
    "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true" \
  --profile genai-dev

aws s3 cp ./03_handbook_rag_bedrock/sample_docs/ "s3://${S3_BUCKET_NAME}/handbook/" \
  --recursive \
  --profile genai-dev
```

---

### Step 3.3: Create Bedrock Knowledge Base Service Role (`northstar-kb-service-role`)

Amazon Bedrock assumes this service role during data-source sync/ingestion to read handbook files from S3 and invoke the embedding model.

#### Option A: AWS Console
1. Open **IAM $\rightarrow$ Roles $\rightarrow$ Create role $\rightarrow$ Custom trust policy**, paste the trust policy below, and click **Next**:
   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Effect": "Allow",
         "Principal": {
           "Service": "bedrock.amazonaws.com"
         },
         "Action": "sts:AssumeRole"
       }
     ]
   }
   ```
2. Skip permissions on the initial screen, name the role `northstar-kb-service-role`, and click **Create role**.
3. Open `northstar-kb-service-role $\rightarrow$ Permissions $\rightarrow$ Add permissions $\rightarrow$ Create inline policy $\rightarrow$ JSON**, paste the permissions below, and save as `northstar-kb-s3-embeddings-policy`:
   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Sid": "InvokeEmbeddingModel",
         "Effect": "Allow",
         "Action": "bedrock:InvokeModel",
         "Resource": "*"
       },
       {
         "Sid": "ReadHandbookBucket",
         "Effect": "Allow",
         "Action": [
           "s3:GetObject",
           "s3:ListBucket"
         ],
         "Resource": [
           "arn:aws:s3:::<S3_BUCKET_NAME>/handbook/*",
           "arn:aws:s3:::<S3_BUCKET_NAME>"
         ]
       }
     ]
   }
   ```

#### Option B: AWS CLI (Run with Admin Profile)
```bash
cat <<EOF > /tmp/kb-trust-policy.json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {
        "Service": "bedrock.amazonaws.com"
      },
      "Action": "sts:AssumeRole"
    }
  ]
}
EOF

cat <<EOF > /tmp/kb-role-permissions.json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "InvokeEmbeddingModel",
      "Effect": "Allow",
      "Action": "bedrock:InvokeModel",
      "Resource": "*"
    },
    {
      "Sid": "ReadHandbookBucket",
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:ListBucket"],
      "Resource": [
        "arn:aws:s3:::${S3_BUCKET_NAME}/handbook/*",
        "arn:aws:s3:::${S3_BUCKET_NAME}"
      ]
    }
  ]
}
EOF

aws iam create-role \
  --role-name northstar-kb-service-role \
  --assume-role-policy-document file:///tmp/kb-trust-policy.json

aws iam put-role-policy \
  --role-name northstar-kb-service-role \
  --policy-name northstar-kb-s3-embeddings-policy \
  --policy-document file:///tmp/kb-role-permissions.json
```

---

### Step 3.4: Create & Sync Amazon Bedrock Managed Knowledge Base (`us-east-1`)

#### Option A: AWS Console (Admin Identity — Primary Verified Path)
1. Confirm the console Region is **`us-east-1`**, open **Amazon Bedrock** (or **Amazon Bedrock AgentCore $\rightarrow$ Built-in tools $\rightarrow$ Knowledge Base**), and click **Create Managed Knowledge Base**.
2. Enter the Knowledge Base configuration:
   * **KB name:** `northstar-handbook-kb`
   * **KB description:** `Northstar Cloud employee handbook RAG knowledge base`
   * **Embeddings model:** Bedrock embeddings model $\rightarrow$ **Titan Text Embeddings V2** (`arn:aws:bedrock:us-east-1::foundation-model/amazon.titan-embed-text-v2:0`)
   * **IAM Permissions:** **Use an existing service role** $\rightarrow$ `northstar-kb-service-role`
   * **User identity for retrieval:** `User ID from request`
3. Configure the S3 data source:
   * **Data source name:** `northstar-handbook-kb-data-source`
   * **S3 URI:** `s3://<S3_BUCKET_NAME>/handbook/`
4. Create the Knowledge Base, wait until the initial sync completes (`Sync completed for data source - 'northstar-handbook-kb-data-source'`), and copy the **Knowledge Base ID** (`<KB_ID>`).

#### Option B: AWS CLI (Run with Admin Profile)
> **Important Note for Managed Knowledge Bases:**
> 1. Managed Knowledge Base creation is asynchronous. Poll `get-knowledge-base` until its status is `ACTIVE` before attaching a data source.
> 2. Unlike customer-managed vector Knowledge Bases (which use `"type": "S3"` and `"s3Configuration"`), Managed Knowledge Bases use `"type": "MANAGED_KNOWLEDGE_BASE_CONNECTOR"` (`managedKnowledgeBaseConnectorConfiguration`). Check `aws bedrock-agent create-data-source help` in your installed AWS CLI build to verify the exact `connectorParameters` keys for S3 in your CLI version.

```bash
# 1. Create Managed Knowledge Base
aws bedrock-agent create-knowledge-base \
  --region us-east-1 \
  --name northstar-handbook-kb \
  --description "Northstar Cloud employee handbook RAG knowledge base" \
  --role-arn "arn:aws:iam::${AWS_ACCOUNT_ID}:role/northstar-kb-service-role" \
  --knowledge-base-configuration '{
    "type": "MANAGED",
    "managedKnowledgeBaseConfiguration": {
      "embeddingModelConfiguration": {
        "bedrockEmbeddingModelConfiguration": {
          "modelArn": "arn:aws:bedrock:us-east-1::foundation-model/amazon.titan-embed-text-v2:0"
        }
      }
    }
  }'

export KB_ID="<KB_ID>"

# 2. Wait until Knowledge Base status becomes ACTIVE
aws bedrock-agent get-knowledge-base \
  --region us-east-1 \
  --knowledge-base-id "${KB_ID}" \
  --query "knowledgeBase.status"

# 3. Create Managed KB S3 Connector Data Source
# (Verify exact connectorParameters structure with `aws bedrock-agent create-data-source help` for your AWS CLI version)
aws bedrock-agent create-data-source \
  --region us-east-1 \
  --knowledge-base-id "${KB_ID}" \
  --name northstar-handbook-kb-data-source \
  --data-source-configuration "{
    \"type\": \"MANAGED_KNOWLEDGE_BASE_CONNECTOR\",
    \"managedKnowledgeBaseConnectorConfiguration\": {
      \"connectorType\": \"S3\",
      \"connectorParameters\": {
        \"bucketName\": \"${S3_BUCKET_NAME}\",
        \"bucketOwnerAccountId\": \"${AWS_ACCOUNT_ID}\",
        \"inclusionPrefixes\": [\"handbook/\"]
      }
    }
  }"

export DATA_SOURCE_ID="<DATA_SOURCE_ID>"

# 4. Start Data Source Ingestion / Sync
aws bedrock-agent start-ingestion-job \
  --region us-east-1 \
  --knowledge-base-id "${KB_ID}" \
  --data-source-id "${DATA_SOURCE_ID}"
```

---

## 4. Configure `.env` & Run `app.py` Locally

1. Create `03_handbook_rag_bedrock/.env` (ensure `.env` is ignored by Git and contains no un-commented notes on line 1):
   ```dotenv
   AWS_REGION=us-east-1
   AWS_PROFILE=genai-dev
   BEDROCK_KB_ID=<KB_ID>
   BEDROCK_MODEL_ARN=arn:aws:bedrock:us-east-1::foundation-model/amazon.nova-micro-v1:0
   BEDROCK_NUM_RESULTS=5
   ```
2. Verify `boto3` is `1.43.0+` in your `.venv`:
   ```bash
   python -c "import boto3; print(boto3.__version__)"
   ```
3. Launch the Gradio app locally:
   ```bash
   python 03_handbook_rag_bedrock/app.py
   ```
4. Open `http://127.0.0.1:7860` in your browser.

---

## 5. Edge-Case Verification Checklist

Run these checks in the Gradio UI after launch:

| Test Case | UI Mode | Sample Prompt | Expected Result |
| :--- | :--- | :--- | :--- |
| **Chunk Retrieval Debug** | `Retrieved Chunks Only` | `"What is the PTO carryover policy?"` | Returns ranked chunks from `s3://<S3_BUCKET_NAME>/handbook/*.md` with scores. |
| **Grounded Answer + Citations** | `Answer + Citations` | `"What is the PTO carryover policy?"` | Returns an accurate answer with `[1]`, `[2]` citations and a `### Sources` list. |
| **Out-of-Scope Refusal** | `Answer + Citations` | `"Does Northstar Cloud provide pet insurance or a company car?"` | States clearly that the information is not found in the handbook without hallucinating. |
| **Empty / Whitespace Input** | Either | `"   "` | Displays a clean validation prompt (`Please enter a question first.`). |

---

## 6. Exporting Documentation to PDF

Because Markdown files are plain text, you can generate local `.pdf` copies of `DESIGN.md` and `DESIGN.md` using the included `export_docs_to_pdf.py` script (powered by `fpdf2`, installed via `pip install fpdf2`):

```bash
pip install fpdf2
python 03_handbook_rag_bedrock/export_docs_to_pdf.py
```

This creates `03_handbook_rag_bedrock/README.pdf` and `03_handbook_rag_bedrock/DESIGN.pdf` alongside the Markdown originals.