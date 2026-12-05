# Terraform Setup, Formatting (`fmt`) & Validation (`validate`) Guide

> **Project Context:** `04_handbook_rag_aws_workload` (`infra/` directory)
>
> **Purpose:** A complete, step-by-step checklist to verify whether **Terraform** is installed on your Windows 11 laptop (PowerShell, Cygwin, or PyCharm Terminal), install it from official HashiCorp sources if missing, format and validate your `.tf` files inside `infra/`, provision resources safely using a non-root admin profile, and tear down resources cleanly.

---

## 1. Check If Terraform Is Already Installed

Open **PowerShell** (or PyCharm's built-in **Terminal**) and run:

```powershell
terraform -version
```

* **If installed:** You will see output similar to `Terraform v1.x.x on windows_amd64`. You can jump straight to **Section 3**.
* **If not installed:** PowerShell will report `'terraform' is not recognized as the name of a cmdlet, function, script file, or operable program`. Follow **Section 2** below.

*(Tip: If you also use **Cygwin64**, run `which terraform && terraform -version` in Cygwin to verify your Windows `terraform.exe` is visible on Cygwin's `PATH`.)*

---

## 2. How to Install Terraform on Windows 11 (If Missing)

### Option A: Fastest Way via Windows Package Manager (`winget`)
1. Open **PowerShell** and run:
   ```powershell
   winget install -e --id HashiCorp.Terraform
   ```
2. **Close and reopen PowerShell / PyCharm** so the updated system `PATH` takes effect.
3. Verify installation:
   ```powershell
   terraform -version
   where.exe terraform
   ```

### Option B: Manual Binary Download from Official HashiCorp Releases
1. Go to the official HashiCorp Terraform download page:
   * **URL:** `https://developer.hashicorp.com/terraform/install` (or `https://releases.hashicorp.com/terraform/`)
2. Download the **Windows AMD64** (64-bit) `.zip` archive (e.g., `terraform_1.x.x_windows_amd64.zip`).
3. Extract `terraform.exe` into a dedicated tools folder on your drive, such as:
   ```text
   C:\Apps\Terraform\terraform.exe
   ```
4. Add `C:\Apps\Terraform` to your Windows **PATH**:
   * Press **Win + S** $\rightarrow$ search **Edit the system environment variables** $\rightarrow$ click **Environment Variables...**
   * Under **User variables** (or **System variables**), select **Path** $\rightarrow$ **Edit** $\rightarrow$ **New** $\rightarrow$ paste `C:\Apps\Terraform` $\rightarrow$ click **OK** on all dialogs.
5. Open a **new PowerShell / PyCharm Terminal** window and verify:
   ```powershell
   terraform -version
   ```

---

## 3. How and Where to Run `terraform fmt` and `terraform validate`

Always run Terraform commands **inside your `infra/` directory** (where your `.tf` files live), not from the parent workspace root.

### Step 1: Navigate to `infra/`
* **In PowerShell / PyCharm Terminal:**
  ```powershell
  Set-Location "C:\AppsData\PhythonWorkspace\genai-projects\04_handbook_rag_aws_workload\infra"
  ```
* **In Cygwin64 Terminal:**
  ```bash
  cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/04_handbook_rag_aws_workload/infra
  ```

### Step 2: Format All `.tf` Files (`terraform fmt`)
`terraform fmt` automatically fixes indentation, spacing, and `=` alignment across all `.tf` files in the folder:

```bash
# Preview formatting changes first (optional)
terraform fmt -check -diff

# Apply standard HashiCorp formatting to all .tf files
terraform fmt
```

### Step 3: Initialize Providers (`terraform init`)
Before running `terraform validate` for the first time in `infra/`, initialize the working directory so Terraform downloads the `hashicorp/aws` provider schema into `.terraform/`:

```bash
terraform init
```

### Step 4: Validate Syntax & Configuration (`terraform validate`)
Run `terraform validate` to verify HCL syntax, resource block structure, variable types, and cross-file references locally (without calling live AWS APIs):

```bash
terraform validate
```

* **Expected Output:**
  ```text
  Success! The configuration is valid.
  ```

---

## 4. Usage (with Non-Root Admin Provisioning Profile)

Before provisioning resources in `us-east-1`, prepare `terraform.tfvars` from `terraform.tfvars.example`, replace `<AWS_ACCOUNT_ID>`, `<YOUR_PUBLIC_IP>/32`, and `workload_assume_role_principals` (e.g., `arn:aws:iam::<AWS_ACCOUNT_ID>:user/genai-local-dev`), and confirm `aws sts get-caller-identity` resolves to a **non-root** IAM identity (such as `admin1`, never `:root`):

```bash
cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/04_handbook_rag_aws_workload/infra
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars with your account ID, public IP CIDR (<YOUR_PUBLIC_IP>/32), and principal ARNs

export AWS_PROFILE=admin
aws sts get-caller-identity

terraform init
terraform fmt
terraform validate
terraform plan -var-file="terraform.tfvars"
terraform apply -var-file="terraform.tfvars"
```

---

## 5. Zero-Cost Teardown

When you finish testing and want to stop ongoing charges from storage, NAT Gateway, ALB, or compute resources in your account, destroy the Terraform-managed stack using your non-root admin profile:

```bash
cd /cygdrive/c/AppsData/PhythonWorkspace/genai-projects/04_handbook_rag_aws_workload/infra
export AWS_PROFILE=admin
terraform destroy -var-file="terraform.tfvars"
```

---

## 6. Quick Command Cheatsheet (`infra/` Directory)

| Command | What It Does | Requires AWS Credentials? |
| :--- | :--- | :--- |
| `terraform -version` | Confirms Terraform CLI version and OS architecture | No |
| `terraform fmt` | Auto-formats `.tf` indentation and alignment | No |
| `terraform init` | Downloads required provider plugins (`hashicorp/aws`) | No |
| `terraform validate` | Checks HCL syntax, attribute names, and variable references | No |
| `terraform plan -var-file="terraform.tfvars"` | Previews real AWS resources to create/update | **Yes** (non-root `admin` profile) |
| `terraform apply -var-file="terraform.tfvars"` | Provisions the AWS resources defined in `infra/` | **Yes** (non-root `admin` profile) |
| `terraform destroy -var-file="terraform.tfvars"` | Tears down managed AWS resources to prevent ongoing charges | **Yes** (non-root `admin` profile) |