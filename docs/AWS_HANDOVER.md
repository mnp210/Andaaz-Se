# Andaaz Se — AWS Handover Guide

> **Project context:** Part of Andaaz Se, developed for **AWS Winter Hacks 2026**. This guide
> covers the planned AWS path; live authenticated AWS access is not yet verified.

**Prepared:** 2026-12-18  
**Scope:** Handover for the project owner's friend to complete AWS customer verification, authenticate with the official AWS CLI flow, verify read-only AWS access, and run the first controlled AWS integration test.

> **Boundaries honoured while preparing this handover:** no `aws login` retry, no customer-verification changes, no new AWS account, no long-lived access keys, no AWS resources created, no paid AWS/AI calls made, no cloud/paid flags enabled, no `backend/.env` changed, and no application source code changed.

> **Public-repository note:** account IDs, organization ID, project console URL, owner email and
> local user paths were replaced with placeholders such as `<PROJECT_ACCOUNT_ID>` and
> `%USERPROFILE%` before publishing this document. Fill in the real values from AWS Settings
> locally; do not commit them back to the repository.

**Status labels used in this document**

- **Verified locally** — checked against the local code, configuration, tests, or unsigned MCP handshake.
- **Verified from public documentation** — checked against AWS public documentation; not verified against the account.
- **Requires authenticated AWS verification** — cannot be confirmed until verification succeeds and authenticated AWS credentials are available.
- **Requires implementation** — not present in the current application; needs explicit work/approval if desired.

---

## 1. Known project and AWS identifiers

| Item | Value | Status |
|---|---|---|
| AWS project name | **New Project** | Verified from authenticated console session earlier (no API call) |
| Project console URL | `https://settings.aws.com/projects/ssoins-<project-id>/<PROJECT_ACCOUNT_ID>` | Observed in browser |
| Project / workload AWS account ID | **`<PROJECT_ACCOUNT_ID>`** | Observed in console; **Requires authenticated AWS verification** via STS |
| AWS Organizations management account ID | `<MANAGEMENT_ACCOUNT_ID>` | Observed in console; do **not** provision the app in this account |
| Organization ID | `<ORG_ID>` | Observed in console |
| AWS project / IAM Identity Center selected Region | **`ap-southeast-2`** (Sydney) | Observed in console; re-confirm in AWS Settings before provisioning |
| Plan shown in console | Free plan, $100 credits / 184 days, no balance due at observation | Observed in console only; not billing-API verified |
| Browser profile used earlier | Brave profile signed in as `<project-owner-email>` | Known handover context; no password/OTP/token is recorded here |

**Important:** The project account identity is currently known only from the console. `sts get-caller-identity` has not succeeded yet because no valid credentials exist. The first authenticated check must prove that the caller is account **`<PROJECT_ACCOUNT_ID>`**, not management account `<MANAGEMENT_ACCOUNT_ID>` or another account.

---

## 2. Project Region decision and current application-region mismatch

### Current state

| Component | Current value | Status |
|---|---|---|
| AWS project selected Region | `ap-southeast-2` | Observed in AWS Settings |
| IAM Identity Center / project Region | `ap-southeast-2` | Observed in AWS Settings |
| `backend/.env` `AWS_REGION` | `ap-south-1` | **Verified locally** (non-secret flag) |
| AWS CLI profile `andaaz-se-dev` region | `ap-south-1` | **Verified locally** from `%USERPROFILE%\.aws\config` |
| Application config default `AWS_REGION` | `ap-south-1` | **Verified locally** in `backend/app/config.py` |
| `docs/AWS_SETUP.md` examples/ARNs | Hard-coded to `ap-south-1` | **Verified locally**; must not be copied blindly for this project |

### Decision required from the friend before provisioning

The project rules require new Regional resources to be created in the project's assigned Region. On the evidence available, the project Region is **`ap-southeast-2`**, while the application and CLI profile still point to `ap-south-1`.

Before creating any bucket or other Regional resource, the friend must:

1. Confirm the project Region in **AWS Settings → View all projects → Overview → Additional Info → Region**. If it is not `ap-southeast-2`, use the confirmed Region consistently instead.
2. Explicitly update the application configuration for provisioning/testing:
   - In `backend/.env`, change `AWS_REGION=ap-south-1` to `AWS_REGION=ap-southeast-2` (or the confirmed project Region).
   - Create/use the S3 bucket, Transcribe, Bedrock, and CloudWatch resources in that same project Region.
   - Adapt any ARNs/examples from `docs/AWS_SETUP.md` from `ap-south-1` to `ap-southeast-2`.
3. Decide whether to also change the profile default Region. Passing `--region ap-southeast-2` explicitly to every command works without changing the profile. If desired, after confirming the Region:
   ```powershell
   $Aws = "%USERPROFILE%\AppData\Local\Programs\Amazon\AWSCLIV2\aws.exe"
   & $Aws configure set region ap-southeast-2 --profile andaaz-se-dev
   ```
   This is an explicit friend decision; the assistant did **not** modify `backend/.env` or the profile.

**Do not silently provision in `ap-south-1`.** The assistant left the existing application region untouched until this decision is made.

---

## 3. AWS CLI, Agent Toolkit, and Antigravity status

### AWS CLI

- **Installed:** AWS CLI v2.44.3 at `%USERPROFILE%\AppData\Local\Programs\Amazon\AWSCLIV2\aws.exe`.
- **PATH:** Not on the current PowerShell `PATH`; use the full path in `$Aws` below, or add the CLI install directory to `PATH`.
- **Profile:** `andaaz-se-dev` exists in `%USERPROFILE%\.aws\config` with `region = ap-south-1`, `output = json`.
- **Credentials:** No login cache/credentials currently available (`sts` returns `NoCredentials`); no access keys are stored in `backend/.env`.

### AWS Agent Toolkit and skills

- Previously installed; **not reinstalled** during this readiness pass.
- 28 AWS skills are present in:
  - `%USERPROFILE%\.claude\skills`
  - `%USERPROFILE%\.agents\skills`
  - `%USERPROFILE%\.gemini\config\skills`
- Antigravity shows 34 skills total (28 AWS skills plus 6 pre-existing skills). Existing skills were preserved.

### Antigravity MCP configuration

- File: `%USERPROFILE%\.gemini\config\mcp_config.json`
- Syntax validated as valid JSON.
- Configured servers: `rea`, `blender`, `omniroute`, `aws-mcp` (existing unrelated entries preserved).
- `aws-mcp` uses command `uvx` with the AWS MCP proxy arguments and environment variable `AWS_MCP_PROXY_PROFILES=andaaz-se-dev`.
- Unsigned MCP diagnostic was run with `%USERPROFILE%\.local\bin` on `PATH` and returned:
  - Server: `MCP Proxy for AWS` v2.0.1
  - Protocol: `2025-06-18`
  - 8 unsigned tools discovered: `aws___get_presigned_url`, `aws___get_tasks`, `aws___run_script`, `aws___get_regional_availability`, `aws___list_regions`, `aws___read_documentation`, `aws___retrieve_skill`, `aws___search_documentation`
- **This only proves unsigned server initialization/tool discovery.** Signed AWS MCP calls **require authenticated AWS verification** after `aws login`.

> **Antigravity restart notice:** Antigravity was not running during inspection. **You/friend must start or restart Antigravity (fully close and reopen it) to load the current MCP configuration.** The assistant did not restart any application. If `aws-mcp` fails to launch because `uvx` is not on Antigravity's PATH, ensure `%USERPROFILE%\.local\bin` is available to the launched app or point the config's `aws-mcp` command at `%USERPROFILE%\.local\bin\uvx.exe`.

---

## 4. Existing AWS profile

- Profile name: **`andaaz-se-dev`**
- Config file: `%USERPROFILE%\.aws\config`
- No static credentials were added. Do not put access keys in `backend/.env` or any repo file.
- Use this profile for the browser login and all PowerShell commands. For the API and worker processes, set `AWS_PROFILE` in the launching shell so boto3's default credential chain can use the authenticated profile:
  ```powershell
  $env:AWS_PROFILE = "andaaz-se-dev"
  ```
- Whether boto3 in `backend/.venv` successfully resolves credentials produced by `aws login` must be checked after login (see §8). If it does not, stop and resolve supported AWS CLI/SDK credential-provider setup; do not create long-lived access keys.

---

## 5. Customer verification blocker — DEFERRED TO FRIEND

**Status: Deferred to the friend. Do not retry, bypass, or work around as part of automated readiness work.**

Last console check in Brave showed:

- Overall: **Customer verification failed**
- Name: **Verification Failed**
- Address: **Verified**
- Last updated shown: Dec 18, 2026, 04:52 PM UTC+05:30
- The verification page was left open at `https://settings.aws.com/profile/verification`; nothing was submitted by the assistant.

The page indicated that the profile name (`M P`) must exactly match the Aadhaar document and that Aadhaar verification must be completed through the official DigiLocker flow (`Get Digi locker URL`, consent/authentication in DigiLocker, then Submit).

**Do not create another AWS account, use another person's identity, submit altered documents, or attempt to bypass verification.** The friend should complete verification using the official flow in §6. If legitimate verification still fails, contact AWS Support through official channels.

---

## 6. Exact official customer-verification steps (friend)

1. Sign in to the official AWS Settings site in the browser using the project owner account (the earlier Brave session was signed in as `<project-owner-email>`):
   - Profile: `https://settings.aws.com/profile`
   - Verification: `https://settings.aws.com/profile/verification`
2. Confirm you are working in project **New Project** / account **`<PROJECT_ACCOUNT_ID>`** and note the selected Region shown in AWS Settings.
3. Correct any legal-name field so the name **exactly matches the Aadhaar document** (the earlier page referenced `M P`). Do not submit a nickname, abbreviation mismatch, or altered spelling.
4. Complete the official Aadhaar verification flow from the page:
   - Select **Get Digi locker URL** (or the current equivalent button).
   - Complete authentication/consent directly on the official DigiLocker site.
   - Return to AWS Settings and select **Submit**.
5. Wait for the verification status to update. Do not repeatedly submit or create a new account while it is processing.
6. Confirm the page shows verification succeeded (including Name and Address) before attempting `aws login`.
7. If the official flow still reports failure, use **AWS Support** from the console/AWS Settings and explain the verification failure; keep any OTP, Aadhaar number, or identity documents out of this repository, chat, and `.env`.

---

## 7. Exact `aws login` command after verification succeeds

Run in PowerShell after §6 shows verification succeeded:

```powershell
$Aws = "%USERPROFILE%\AppData\Local\Programs\Amazon\AWSCLIV2\aws.exe"
$Profile = "andaaz-se-dev"
$Region = "ap-southeast-2"

& $Aws login --profile $Profile --region $Region
```

- Complete the browser sign-in/approval flow as the project owner.
- When prompted, select the project **New Project** (account **`<PROJECT_ACCOUNT_ID>`**), not the management account.
- Do not copy/paste any password, OTP, authorization code, or token into files, logs, or chat.
- The official `aws login` flow manages short-lived login credentials; do not run `aws configure` with access keys and do not use `aws configure sso` from the outdated `docs/AWS_SETUP.md` section.
- The profile's stored default region is still `ap-south-1` until the friend explicitly decides to change it; the commands in this guide pass `--region ap-southeast-2` explicitly.

---

## 8. STS identity verification (required before anything else)

Run after `aws login`:

```powershell
$Aws = "%USERPROFILE%\AppData\Local\Programs\Amazon\AWSCLIV2\aws.exe"
$Profile = "andaaz-se-dev"
$Region = "ap-southeast-2"

& $Aws sts get-caller-identity --profile $Profile --region $Region |
  ConvertFrom-Json |
  Select-Object Account, Arn, UserId
```

**Expected:** `Account` must be **`<PROJECT_ACCOUNT_ID>`**.

- If `Account` is `<MANAGEMENT_ACCOUNT_ID>` or anything else, **stop** and resolve the selected profile/account before provisioning or invoking paid services.
- Also confirm the backend's boto3 default credential chain can see the authenticated profile. From `%PROJECT_ROOT%\backend`:
  ```powershell
  $env:AWS_PROFILE = "andaaz-se-dev"
  & .\.venv\Scripts\python.exe -c "import boto3; c=boto3.Session(profile_name='andaaz-se-dev', region_name='ap-southeast-2').client('sts'); print(c.get_caller_identity()['Account'])"
  ```
  Expected output: `<PROJECT_ACCOUNT_ID>`. This prints only the account number, never secrets. If it fails with no credentials after CLI login succeeds, resolve official CLI/SDK credential-provider support before continuing; do not create access keys.

**Status:** Both checks are **Requires authenticated AWS verification**.

---

## 9. Read-only AWS checks after authentication

> Perform these **before creating resources or enabling paid providers**. They confirm identity, Region, existing state, and permissions. Some commands may return expected "not found/not configured" errors if the bucket/configuration/log group/budget does not exist yet; distinguish those from authentication/authorization errors. Do not create resources just to make a read-only check succeed.

Set shared variables in PowerShell:

```powershell
$Aws = "%USERPROFILE%\AppData\Local\Programs\Amazon\AWSCLIV2\aws.exe"
$Profile = "andaaz-se-dev"
$Region = "ap-southeast-2"
$AccountId = "<PROJECT_ACCOUNT_ID>"
```

### 9.1 S3 bucket listing and configuration

```powershell
# All buckets visible to the caller (does not modify anything)
& $Aws s3api list-buckets --profile $Profile --region $Region `
  --query "Buckets[].Name" --output table
```

After choosing/checking a bucket name, verify its configuration:

```powershell
$Bucket = "REPLACE_WITH_EXISTING_OR_APPROVED_BUCKET_NAME"

& $Aws s3api head-bucket --bucket $Bucket --profile $Profile --region $Region
& $Aws s3api get-bucket-location --bucket $Bucket --profile $Profile --region $Region
& $Aws s3api get-public-access-block --bucket $Bucket --profile $Profile --region $Region |
  ConvertFrom-Json | ConvertTo-Json -Depth 5
& $Aws s3api get-bucket-ownership-controls --bucket $Bucket --profile $Profile --region $Region |
  ConvertFrom-Json | ConvertTo-Json -Depth 5
& $Aws s3api get-bucket-encryption --bucket $Bucket --profile $Profile --region $Region |
  ConvertFrom-Json | ConvertTo-Json -Depth 5
& $Aws s3api get-bucket-versioning --bucket $Bucket --profile $Profile --region $Region
& $Aws s3api get-bucket-policy-status --bucket $Bucket --profile $Profile --region $Region |
  ConvertFrom-Json | ConvertTo-Json -Depth 5
& $Aws s3api get-bucket-cors --bucket $Bucket --profile $Profile --region $Region |
  ConvertFrom-Json | ConvertTo-Json -Depth 5
& $Aws s3api get-bucket-lifecycle-configuration --bucket $Bucket --profile $Profile --region $Region |
  ConvertFrom-Json | ConvertTo-Json -Depth 5
```

Expected for the app bucket (once configured): LocationConstraint `ap-southeast-2`; all four Block Public Access flags `true`; ownership `BucketOwnerEnforced`; default encryption `AES256` (or approved KMS); TLS-only policy. CORS is optional for native `<video>` playback and may return `NoSuchCORSConfiguration`.

**Status:** Read-only check command shape is **Verified locally**; actual account permissions/results are **Requires authenticated AWS verification**. Bucket security design is **Verified locally** from adapter/config inspection and **Verified from public documentation** for S3 settings.

### 9.2 Transcribe permissions and supported configuration

```powershell
# Read-only service reachability/visibility check; it does not start a paid job.
& $Aws transcribe list-transcription-jobs --profile $Profile --region $Region `
  --max-results 5 --output table
```

- This requires `transcribe:ListTranscriptionJobs` for the operator identity; the application runtime policy only needs `StartTranscriptionJob`/`GetTranscriptionJob`.
- Do **not** submit a dummy transcription job just to test permissions; `StartTranscriptionJob` can incur charges. Confirm runtime permissions via IAM policy review/simulation and then the single controlled test in §11.
- **Verified from public documentation:** `ap-southeast-2` supports Amazon Transcribe batch jobs; Hindi (India) `hi-IN` supports batch transcription. The adapter uses private S3 FLAC input and `LanguageCode=hi-IN`.
- **Requires authenticated AWS verification:** actual IAM permissions, S3/Transcribe Region compatibility, service quota/access, and a real transcription result.

### 9.3 Bedrock model and inference-profile availability

```powershell
& $Aws bedrock list-foundation-models --profile $Profile --region $Region `
  --by-provider amazon `
  --query "modelSummaries[?modelId=='amazon.nova-lite-v1:0'].[modelId,modelLifecycle.status]" `
  --output table

& $Aws bedrock list-inference-profiles --profile $Profile --region $Region `
  --query "inferenceProfileSummaries[?contains(inferenceProfileId, 'nova-lite')].[inferenceProfileId,inferenceProfileName,status]" `
  --output table
```

If the APAC profile is present, capture its exact ARN and destination model ARNs for IAM:

```powershell
& $Aws bedrock get-inference-profile --profile $Profile --region $Region `
  --inference-profile-identifier "apac.amazon.nova-lite-v1:0" `
  --query "[inferenceProfileArn, models[].modelArn]" --output json
```

- **Verified from public documentation:** Nova Lite (`amazon.nova-lite-v1:0`) supports text/image/video inputs and the Bedrock Runtime Converse API; it is available in-region in `ap-southeast-2`; the Geo APAC inference profile is `apac.amazon.nova-lite-v1:0`; Nova Lite does **not** support structured outputs, so keep `BEDROCK_RECIPE_USE_JSON_SCHEMA=false`.
- **Requires authenticated AWS verification:** account model access/entitlement in `ap-southeast-2`, profile visibility/usability, exact ARNs and destination Regions, and whether `bedrock:InvokeModel` is allowed on the profile plus all underlying foundation-model ARNs.
- **Do not call Converse during preflight.** Converse is a paid inference call; defer it to the one controlled test. Check model access in the Bedrock console for the selected Region as well; `list-foundation-models` alone does not prove entitlement.
- **Decision still needed:** `docs/DECISIONS.md` `D-008` (Bedrock model and Region) remains **Proposed**. The friend/owner must explicitly approve the model/inference-profile ID and set `BEDROCK_MODEL_ID` (and optionally `BEDROCK_RECIPE_MODEL_ID`) before testing.

### 9.4 CloudWatch Logs permissions

```powershell
& $Aws logs describe-log-groups --profile $Profile --region $Region `
  --max-items 20 --query "logGroups[].logGroupName" --output table
```

If a specific log group exists:

```powershell
$LogGroup = "REPLACE_WITH_LOG_GROUP_NAME"
& $Aws logs describe-log-streams --profile $Profile --region $Region `
  --log-group-name $LogGroup --order-by LastEventTime --descending `
  --max-items 5 --query "logStreams[].logStreamName" --output table
```

- **Requires implementation / deployment choice:** the current backend/worker configure standard Python logging to stdout/stderr; there is no direct CloudWatch Logs adapter in the application code. If deployed on a compute service, the platform's log driver/agent can ship logs.
- Direct `logs:CreateLogStream` / `logs:PutLogEvents` permissions are only needed if a compute runtime or future implementation writes to CloudWatch Logs directly; scope them to a specific log group/stream ARN. The commands above only check the operator's read visibility.

### 9.5 AWS Budgets configuration

AWS Budgets is a global billing feature and its CLI endpoint commonly requires `us-east-1`, even though the project's workload Region is `ap-southeast-2`. This is a billing/account-level read only; it does **not** authorize creating workload resources outside the project Region.

```powershell
& $Aws budgets describe-budgets --profile $Profile `
  --account-id $AccountId --region us-east-1 --output table
```

- Also check the spend limit and billing status directly in **AWS Settings → Billing** (only the project owner can change spend limits) and in the **AWS Billing and Cost Management console**.
- **Requires authenticated AWS verification:** budget existence/thresholds and whether the operator identity has `budgets:DescribeBudgets`. If that permission is absent or the CLI endpoint is unavailable, use the Billing console.
- Budgets do not cap spend by themselves unless configured with an action; use them as alerts and monitor billing after the test.

### 9.6 Frontend / CORS / playback notes

- **Verified locally:** frontend `Frontend/.env.local` uses `NEXT_PUBLIC_API_BASE_URL=http://localhost:8000` and `NEXT_PUBLIC_USE_MOCK_API=false`. API `CORS_ORIGINS` currently contains `http://localhost:3000`.
- **Verified locally:** recipe responses generate presigned S3 GET URLs at response time (default expiry `900` seconds, configurable 1–3600 via `PRESIGNED_URL_EXPIRES_SECONDS`). The frontend uses a native `<video src=...>` element with the URL directly; it does not refresh expired URLs. Reload/re-fetch the recipe to obtain new signed URLs after expiry.
- **Verified from public documentation / implementation review:** native `<video>` playback can use presigned S3 URLs and HTTP Range requests; S3 bucket CORS is not required for simple native playback, but is needed if the frontend later performs cross-origin `fetch`/canvas reads or credentialed requests. Verify `206 Partial Content`/seeking in the controlled test. Add the real production frontend origin to `CORS_ORIGINS` before any non-local deployment.
- **Never copy presigned URLs into tickets, chat, logs, docs, or commits** — they are temporary bearer-style access grants.

---

## 10. Required IAM permissions and security recommendations

> The assistant did not create or modify IAM policies. These are least-privilege recommendations for the friend/owner. Replace placeholders with the approved bucket, Region, account, model, and role ARNs. Use the policy on the workload IAM role/principal (and for local testing, on the authenticated project identity only as narrowly as practical). Never create static access keys.

### 10.1 Application workload policy (S3, Transcribe, Bedrock)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AppS3ListOnlyVideoPrefix",
      "Effect": "Allow",
      "Action": ["s3:ListBucket"],
      "Resource": "arn:aws:s3:::REPLACE_WITH_PRIVATE_BUCKET",
      "Condition": {
        "StringLike": {
          "s3:prefix": ["videos/*"]
        }
      }
    },
    {
      "Sid": "AppS3VideoObjects",
      "Effect": "Allow",
      "Action": [
        "s3:GetObject",
        "s3:PutObject",
        "s3:DeleteObject",
        "s3:AbortMultipartUpload"
      ],
      "Resource": "arn:aws:s3:::REPLACE_WITH_PRIVATE_BUCKET/videos/*"
    },
    {
      "Sid": "AppTranscribeBatch",
      "Effect": "Allow",
      "Action": [
        "transcribe:StartTranscriptionJob",
        "transcribe:GetTranscriptionJob"
      ],
      "Resource": "*"
    },
    {
      "Sid": "AppBedrockInvokeApprovedModel",
      "Effect": "Allow",
      "Action": ["bedrock:InvokeModel"],
      "Resource": [
        "REPLACE_WITH_EXACT_INFERENCE_PROFILE_ARN",
        "arn:aws:bedrock:ap-southeast-2::foundation-model/amazon.nova-lite-v1:0"
      ]
    }
  ]
}
```

**Notes on the policy**

- **S3:** The adapter reads/writes only the validated `videos/...` key layout. It uses SSE-S3 (`AES256`) by default; if you choose SSE-KMS (`S3_SSE=aws:kms` + `S3_KMS_KEY_ID`), also allow `kms:GenerateDataKey` and `kms:Decrypt` on the specific KMS key ARN and permit the principal in the KMS key policy. Don't add KMS permissions if using `AES256`.
- **Transcribe:** `StartTranscriptionJob`/`GetTranscriptionJob` are the runtime actions used; the resource is `*` because Transcribe job creation is not scoped to an existing resource ARN in the same way as S3 objects. The adapter does not call `ListTranscriptionJobs` or delete jobs.
- **Bedrock:** Use the exact ARNs returned by `get-inference-profile` in §9.3. `bedrock:InvokeModel` must be allowed on both the inference-profile ARN **and** the foundation-model ARNs in every Region associated with that profile. If you use in-region `amazon.nova-lite-v1:0` instead of the profile, include that model's in-region foundation-model ARN and remove the profile ARN. Do not grant `bedrock:CreateInferenceProfile` or `bedrock:InvokeModelWithResponseStream` unless a future feature actually needs them.
- **CloudWatch Logs (optional/future):** Only if you add direct logging or a runtime requires it, allow `logs:CreateLogStream` and `logs:PutLogEvents` on the specific log group/stream ARN, e.g. `arn:aws:logs:ap-southeast-2:<PROJECT_ACCOUNT_ID>:log-group:/andaaz-se/app:log-stream:*`. Do not grant `logs:CreateLogGroup` to the app runtime.
- **Operator read-only checks:** The friend's read-only CLI checks additionally need read actions such as `s3:ListAllMyBuckets`, `s3:GetBucketLocation`, `s3:GetBucketPublicAccessBlock`, `s3:GetBucketVersioning`, `s3:GetEncryptionConfiguration`, `s3:GetBucketOwnershipControls`, `s3:GetBucketPolicyStatus`, `s3:GetBucketCORS`, `s3:ListBucket`, `s3:ListBucketVersions`, `s3:GetLifecycleConfiguration`, `transcribe:ListTranscriptionJobs`, `bedrock:ListFoundationModels`, `bedrock:GetFoundationModel`, `bedrock:ListInferenceProfiles`, `bedrock:GetInferenceProfile`, `logs:DescribeLogGroups`, `logs:DescribeLogStreams`, and `budgets:DescribeBudgets`. Keep those separate from the app runtime policy.

### 10.2 Security recommendations

1. **No long-lived access keys.** Use the official `aws login` interactive flow for local development and IAM roles for deployed workloads. Never commit `.env` or AWS credentials.
2. **Use the project account `<PROJECT_ACCOUNT_ID>`, not management account `<MANAGEMENT_ACCOUNT_ID>`.** Verify STS before provisioning. Protect the management account with MFA and do not use it for application resources.
3. **Least privilege:** scope S3 to the exact bucket/prefix, Bedrock to the approved model/profile ARNs, KMS to the exact key when used, and logs to the exact log group. Avoid `*` actions or `AdministratorAccess` for the workload principal.
4. **Private bucket by default:** enable all four S3 Block Public Access settings, set Object Ownership to Bucket Owner Enforced (ACLs disabled), enable default encryption (`AES256` or KMS), and use a bucket policy that denies non-TLS requests. Keep bucket policy public access blocked.
5. **Presigned URL hygiene:** keep `PRESIGNED_URL_EXPIRES_SECONDS` short (default `900`, hard max `3600`). Never log, store, or share signed URLs. The API creates URLs per response; a reload/re-fetch gets fresh URLs.
6. **CORS:** keep `CORS_ORIGINS` to exact known frontend origins. Add the real HTTPS production origin later; do not use `*` in production. Add S3 bucket CORS only if you later use cross-origin fetch/canvas/credentialed media access.
7. **Model access:** enable only the approved Nova Lite model/profile in the approved Region; re-check entitlement and IAM after any model change. Keep `BEDROCK_RECIPE_USE_JSON_SCHEMA=false` for Nova Lite.
8. **Logging:** do not log credentials, presigned URLs, or full AWS error payloads. The adapters translate AWS errors to safe application errors; preserve that practice in future changes.
9. **Spend guardrails:** configure AWS Budget alerts and AWS Settings spend limits before enabling paid providers; tag resources (for example `Project=andaaz-se`, `Environment=dev`) and review cost after the test.

---

## 11. Controlled first-video integration test procedure (friend, after approval)

> **Do not run this until** customer verification is complete, `aws login` and STS account `<PROJECT_ACCOUNT_ID>` are verified, the Region decision in §2 is applied, bucket/IAM permissions are reviewed, and the owner has explicitly approved the paid test. This test will make paid Amazon Transcribe and Bedrock calls.

### 11.1 Preconditions

- [ ] Verification shown as successful in AWS Settings.
- [ ] `aws login --profile andaaz-se-dev --region ap-southeast-2` succeeded and `sts get-caller-identity` returns account `<PROJECT_ACCOUNT_ID>` (and boto3 check in §8 passes).
- [ ] Project Region confirmed; `backend/.env` `AWS_REGION` explicitly set to `ap-southeast-2` (or confirmed Region).
- [ ] S3 bucket exists in that Region, or create a **dedicated private test bucket** only after owner approval. After creation, apply Block Public Access, BucketOwnerEnforced, SSE-S3, and TLS-only policy, and verify with the §9.1 commands.
- [ ] IAM principal used by the API and worker has the runtime permissions in §10.1.
- [ ] Bedrock Nova Lite access/inference profile confirmed in `ap-southeast-2`; `D-008` model decision recorded/approved by owner.
- [ ] **FFmpeg and ffprobe installed and verified.** One option:
  ```powershell
  winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
  ```
  Open a new PowerShell window and verify:
  ```powershell
  ffmpeg -version
  ffprobe -version
  ```
  Alternatively extract a trusted FFmpeg Windows build and set `FFMPEG_PATH` and `FFPROBE_PATH` in `backend/.env`.
- [ ] A short, non-sensitive test cooking clip (ideally 10–30 seconds, well under 200 MB / 300 seconds) with audible Hindi/Hinglish speech and visible cooking actions is available locally.
- [ ] Cost controls in §12 are in place (Budget alert + spend limit review; single test job; optional `WORKER_MAX_ATTEMPTS=1`).

#### 11.1.1 Dedicated private test bucket provisioning (friend only, after explicit approval)

Only run this if no approved private bucket exists. This creates a billable AWS resource; it was **not** run by the assistant. Choose a globally unique bucket name; never use a shared/production bucket for this first test.

```powershell
$Aws = "%USERPROFILE%\AppData\Local\Programs\Amazon\AWSCLIV2\aws.exe"
$Profile = "andaaz-se-dev"
$Region = "ap-southeast-2"
$Bucket = "REPLACE_WITH_GLOBALLY_UNIQUE_BUCKET_NAME"

& $Aws s3api create-bucket --bucket $Bucket --region $Region `
  --create-bucket-configuration "LocationConstraint=$Region" --profile $Profile

& $Aws s3api put-public-access-block --bucket $Bucket --region $Region --profile $Profile `
  --public-access-block-configuration '{"BlockPublicAcls":true,"IgnorePublicAcls":true,"BlockPublicPolicy":true,"RestrictPublicBuckets":true}'

& $Aws s3api put-bucket-ownership-controls --bucket $Bucket --region $Region --profile $Profile `
  --ownership-controls '{"Rules":[{"ObjectOwnership":"BucketOwnerEnforced"}]}'

& $Aws s3api put-bucket-encryption --bucket $Bucket --region $Region --profile $Profile `
  --server-side-encryption-configuration '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'

$TlsPolicy = @{
  Version = "2012-10-17"
  Statement = @(@{
    Sid = "DenyInsecureTransport"
    Effect = "Deny"
    Principal = "*"
    Action = "s3:*"
    Resource = @("arn:aws:s3:::$Bucket", "arn:aws:s3:::$Bucket/*")
    Condition = @{ Bool = @{ "aws:SecureTransport" = "false" } }
  })
} | ConvertTo-Json -Depth 10 -Compress

& $Aws s3api put-bucket-policy --bucket $Bucket --region $Region --profile $Profile --policy $TlsPolicy
```

Then run the §9.1 read-only checks against `$Bucket` and confirm `LocationConstraint=ap-southeast-2`, all four Block Public Access flags `true`, `BucketOwnerEnforced`, `AES256`, and policy status not public. Keep versioning off for the first disposable test unless you have a cleanup plan.

### 11.2 Temporary test configuration

Edit `backend/.env` carefully; **preserve all unrelated secret/local-model values**. Change only the needed flags to:

```env
PIPELINE_MODE=standard
MEDIA_EXTRACTION_ENABLED=true
FFMPEG_PATH=ffmpeg
FFPROBE_PATH=ffprobe

STORAGE_BACKEND=s3
AWS_REGION=ap-southeast-2
S3_BUCKET=REPLACE_WITH_APPROVED_PRIVATE_BUCKET
S3_SSE=AES256
S3_KMS_KEY_ID=
PRESIGNED_URL_EXPIRES_SECONDS=900

ORCHESTRATION_PROVIDER=strands
TRANSCRIPTION_PROVIDER=aws_transcribe
VISUAL_ANALYSIS_PROVIDER=aws_bedrock
RECIPE_GENERATION_PROVIDER=aws_bedrock
BEDROCK_MODEL_ID=apac.amazon.nova-lite-v1:0
BEDROCK_RECIPE_MODEL_ID=apac.amazon.nova-lite-v1:0
BEDROCK_RECIPE_USE_JSON_SCHEMA=false
BEDROCK_RECIPE_MAX_OUTPUT_TOKENS=4096

CLOUD_AI_ENABLED=true
PAID_AI_ENABLED=true
ALLOW_CLOUD_FALLBACK=false
WORKER_MAX_ATTEMPTS=1
```

Notes:

- `WORKER_MAX_ATTEMPTS=1` is an optional first-test cost cap; record its prior value and restore it afterward. Do not leave a low value for normal production operation.
- `aws_transcribe` and `aws_bedrock` providers require **both** `CLOUD_AI_ENABLED=true` and `PAID_AI_ENABLED=true`; the worker's `validate_ai_provider_policy` rejects startup otherwise. `ALLOW_CLOUD_FALLBACK` must remain `false` (there is no automatic cloud-to-local fallback; failures surface as job errors).
- `ORCHESTRATION_PROVIDER=strands` is the default and runs the deterministic Strands model (`strands_deterministic`); it does **not** invoke Bedrock for orchestration. Bedrock is called only by the configured visual/recipe providers.
- If the APAC inference profile is unavailable/not approved, use an owner-approved in-region model ID instead and adjust the IAM policy ARNs. Do not leave placeholder IDs.

### 11.3 Start API, upload, enqueue, run one worker pass

In **PowerShell terminal 1** (API), from `%PROJECT_ROOT%\backend`:

```powershell
$env:AWS_PROFILE = "andaaz-se-dev"
& .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

In **PowerShell terminal 2** (client + one-pass worker), from `%PROJECT_ROOT%\backend`:

```powershell
$env:AWS_PROFILE = "andaaz-se-dev"
$Base = "http://127.0.0.1:8000"

Invoke-RestMethod "$Base/api/v1/health"

$TestVideo = "C:\path\to\short-cooking-clip.mp4"
$Upload = (& curl.exe -sS -X POST -F "file=@$TestVideo;type=video/mp4" "$Base/api/v1/videos") | ConvertFrom-Json
$Upload | ConvertTo-Json -Depth 5
$VideoId = $Upload.video_id

$Process = Invoke-RestMethod -Method Post -Uri "$Base/api/v1/videos/$VideoId/process"
$Process | ConvertTo-Json -Depth 5
$JobId = $Process.job_id

# Run one controlled worker pass (processes at most one queued job).
& .\.venv\Scripts\python.exe -m app.worker.main --once
```

Then poll the job status from terminal 2 (read-only):

```powershell
do {
  Start-Sleep -Seconds 5
  $Job = Invoke-RestMethod "$Base/api/v1/jobs/$JobId"
  "$($Job.status) | stage=$($Job.stage) | progress=$($Job.progress)%"
} while ($Job.status -in @("queued", "processing"))

$Job | ConvertTo-Json -Depth 5

if ($Job.status -eq "completed" -and $Job.recipe_id) {
  $Recipe = Invoke-RestMethod "$Base/api/v1/recipes/$($Job.recipe_id)"
  # Print only summary fields; avoid copying presigned URLs into shared channels.
  $Recipe | Select-Object recipe_id, title, language, summary, video_url, steps, ingredients |
    ConvertTo-Json -Depth 8
}
```

> The printed `video_url` and `image_url` values are temporary signed URLs. Do not paste them into chat, logs, issues, or docs.

### 11.4 What to verify (read-only)

- **API/storage:** upload returns `201` with `video_id`; object appears under `s3://$Bucket/videos/$VideoId/original/...` and bucket remains private. Check artifacts (without exposing signed URLs):
  ```powershell
  & $Aws s3api list-objects-v2 --bucket $Bucket --profile $Profile --region $Region `
    --prefix "videos/$VideoId/" --query "Contents[].Key" --output table
  ```
  Expected key families: original video, `frames/*.jpg`, `audio/audio.flac`, `manifest.json`, `transcript.json`, `visual_analysis.json`, `alignment.json`; temporary `transcribe_raw/*.json` should be removed best-effort after normalization.
- **Transcribe:** job moves through stages and completes; transcript contains Hindi/Hinglish text as supported by `hi-IN`. If transcription fails, check job `error` and worker logs for the safe error code; don't retry repeatedly.
- **Visual analysis:** `visual_analysis.json` is produced from extracted frames; evidence references match manifest frame keys/timestamps. No hallucinated frame references accepted by validation.
- **Recipe:** job reaches `status="completed"` with non-null `recipe_id`; `GET /api/v1/recipes/{id}` returns schema-valid JSON with grounded steps/evidence and usable URLs. Confirm no ungrounded/invented quantities are claimed.
- **Optional frontend/UI check:** in another terminal (with API/worker running):
  ```powershell
  Set-Location "%PROJECT_ROOT%\Frontend"
  npm run dev
  ```
  Open `http://localhost:3000` (frontend `.env.local` already points at `http://localhost:8000`, mock API disabled; backend CORS allows `http://localhost:3000`). Check video playback/seeking and evidence-frame display in browser devtools without copying signed URLs. Reload the recipe after URL expiry (900 seconds) to obtain fresh signed URLs.
- **Antigravity MCP check (optional after login):** restart Antigravity to load MCP config, then perform a simple authenticated signed check (for example list Regions/STS through the AWS MCP session). Treat any failure as a credential/provider setup issue, not a reason to create access keys; `Requires authenticated AWS verification`.

---

## 12. Rollback and cost-control precautions

### Before the test

- Confirm **AWS Settings → Billing** spend limit (owner-only) and create a low-threshold AWS Budget alert (for example, a small monthly or one-time test budget) in Billing and Cost Management console/CLI; check the notification email.
- Use a **short** clip (10–30 seconds), one upload, one processing job, and optionally `WORKER_MAX_ATTEMPTS=1`; do not batch multiple videos before reviewing the first result and bill.
- Prefer SSE-S3 `AES256` initially; a KMS customer-managed key adds monthly key cost and extra IAM/key-policy complexity.
- Do not enable versioning on a disposable first-test bucket unless you have a lifecycle cleanup plan; versioned objects continue to incur storage charges after deletion.
- Do not enable paid streaming/structured-output features or extra models; keep `BEDROCK_RECIPE_USE_JSON_SCHEMA=false`.
- Run `python -m app.worker.main --once` for a bounded single job rather than leaving a continuous worker polling during setup.

### If something fails

1. Stop the worker/API immediately (Ctrl+C in their terminals, or `.\STOP-ANDAAZ-SE.bat` if using the launcher).
2. Revert the `.env` flags in the table below so no further cloud calls occur.
3. Record the `video_id`, `job_id`, safe job error code/message, and UTC timestamp. Do **not** record presigned URLs, credentials, or full sensitive video/transcript content in tickets.
4. Fix the cause before retrying; each retry of Transcribe/Bedrock can incur charges. Do not loop manual retries.

### Restore offline/local defaults after the test

Edit `backend/.env` carefully, preserving unrelated secrets/local-model settings and restoring the pre-test `WORKER_MAX_ATTEMPTS` value:

```env
STORAGE_BACKEND=local
TRANSCRIPTION_PROVIDER=local_whisper
VISUAL_ANALYSIS_PROVIDER=ollama
RECIPE_GENERATION_PROVIDER=ollama
CLOUD_AI_ENABLED=false
PAID_AI_ENABLED=false
ALLOW_CLOUD_FALLBACK=false
S3_BUCKET=
BEDROCK_MODEL_ID=
BEDROCK_RECIPE_MODEL_ID=
```

- Keep `PIPELINE_MODE=standard` if continuing local Stage 2 (`local_whisper`/Ollama) work; keep `MEDIA_EXTRACTION_ENABLED=false` as originally set (with FFmpeg installed and configured), or restore whichever pre-test values you recorded.
- `AWS_REGION`: restore the original `ap-south-1` if you require exact pre-test rollback, or keep `ap-southeast-2` if that is now the intentional project Region (do not leave it ambiguous; document the choice).
- Confirm the non-secret flags are back to offline mode:
  ```powershell
  Select-String -Path "%PROJECT_ROOT%\backend\.env" -Pattern '^(CLOUD_AI_ENABLED|PAID_AI_ENABLED|ALLOW_CLOUD_FALLBACK|STORAGE_BACKEND|TRANSCRIPTION_PROVIDER|VISUAL_ANALYSIS_PROVIDER|RECIPE_GENERATION_PROVIDER)=' |
    ForEach-Object { $_.Line }
  ```

### Clean up test data and resources

```powershell
$Aws = "%USERPROFILE%\AppData\Local\Programs\Amazon\AWSCLIV2\aws.exe"
$Profile = "andaaz-se-dev"
$Region = "ap-southeast-2"
$Bucket = "REPLACE_WITH_TEST_BUCKET"
$VideoId = "REPLACE_WITH_TEST_VIDEO_ID"

# Remove only the verified test video's objects.
& $Aws s3 rm "s3://$Bucket/videos/$VideoId/" --recursive --profile $Profile --region $Region
```

- If the bucket had versioning enabled, also remove object versions/markers or configure lifecycle expiration for noncurrent versions; otherwise storage costs continue.
- Only if this is a **dedicated disposable test bucket** (never a shared/production bucket), empty and delete it after confirming the name:
  ```powershell
  & $Aws s3 rm "s3://$Bucket" --recursive --profile $Profile --region $Region
  & $Aws s3api delete-bucket --bucket $Bucket --profile $Profile --region $Region
  ```
- Test jobs/recipes remain in local SQLite (`backend/andaaz_se.db`) unless removed intentionally. Back up/avoid deleting production/local data blindly; remove test records only with owner awareness.
- If any CloudWatch log group was created for the test, delete it explicitly in the console/CLI only after confirming it is test-only.
- Keep or review AWS Budgets alerts/cost after the test; delete temporary budgets only intentionally. Check Billing and Cost Management the next day for S3/Transcribe/Bedrock/Logs charges.

---

## 13. Completed work vs outstanding work

### 13.1 Completed and locally verified

| Area | Result | Status |
|---|---|---|
| Backend static inspection | Reviewed `config.py`, all provider factories/adapters, `storage_keys.py`, Strands orchestrator/runner/pipeline, worker main, FastAPI main, recipe service, FFmpeg service, DB init, docs, and non-secret `.env` flags | **Verified locally** |
| Backend tests | `backend/.venv` Python 3.11.9; `python -m pytest -q` → **144 passed, 1 skipped**, exit 0. Skip is the real FFmpeg binary integration test because FFmpeg/ffprobe are not installed | **Verified locally** |
| Backend runtime smoke | Health endpoint `GET /api/v1/health` → 200 `{"status":"ok"}`; SQLite initializes `jobs`, `recipes`, `videos`; worker runner builds; accidental boto3 client construction blocked and none occurred in local/mock mode | **Verified locally** |
| Strands offline path | `ORCHESTRATION_PROVIDER` defaults to `strands`; runner constructs deterministic model (`DeterministicPipelineModel` / `strands_deterministic`) with Bedrock model disabled | **Verified locally** |
| Frontend checks | `npm run typecheck` (exit 0), `npm run lint` (exit 0), `npm test` → **9 files / 99 tests passed** (exit 0), `npm run build` succeeded Next.js 16.5.3 (exit 0) | **Verified locally** |
| Config guardrails | `backend/.env` currently has `CLOUD_AI_ENABLED=false`, `PAID_AI_ENABLED=false`, `ALLOW_CLOUD_FALLBACK=false`, `STORAGE_BACKEND=local`, offline providers (`local_whisper`, `ollama`), empty bucket/model IDs | **Verified locally** |
| AWS adapters (code) | S3 storage, AWS Transcribe, Bedrock visual, Bedrock recipe, presigned URLs, validation/error mapping implemented and exercised with mocks/Moto-style tests in backend suite | **Verified locally** |
| Antigravity MCP config | JSON valid; existing `rea`, `blender`, `omniroute` preserved; `aws-mcp` configured with `AWS_MCP_PROXY_PROFILES=andaaz-se-dev` | **Verified locally** |
| AWS MCP unsigned handshake | `MCP Proxy for AWS` v2.0.1 initialized and listed 8 unsigned tools | **Verified locally** |
| AWS public docs | Nova Lite modalities/APIs/Region/inference profile/structured-output limitation; Transcribe `hi-IN` batch and Region support; inference-profile IAM prerequisites | **Verified from public documentation** |
| Handover doc | `docs/AWS_HANDOVER.md` created | Completed |

### 13.2 Provider behavior summary (current default vs current `.env`)

| Provider | Current default | Current `backend/.env` | Required configuration | Credentials required? | Implementation | Expected AWS permissions | Failure/fallback behaviour | Safe without AWS credentials? |
|---|---|---|---|---|---|---|---|---|
| Storage `local` | `local` | `local` | `MEDIA_DIR` | No | Real local streaming disk storage | None | Storage errors mapped to app errors | Yes (current mode) |
| Storage `s3` | Off unless `STORAGE_BACKEND=s3` | Not active | `S3_BUCKET`, `AWS_REGION`, optional `S3_SSE=AES256|aws:kms`, `S3_KMS_KEY_ID`, `PRESIGNED_URL_EXPIRES_SECONDS` | Yes (boto3 default chain) | Real boto3 adapter; mocked tests | `s3:PutObject/GetObject/DeleteObject/AbortMultipartUpload` on `videos/*`, `s3:ListBucket` prefix condition; KMS actions only if selected | AWS errors mapped to safe `StorageError`; retryable vs permanent classification; no fallback | No (actual calls fail without creds) |
| Transcription `mock` | `mock` | Not active | None | No | Deterministic fixture | None | Local deterministic failure behavior | Yes |
| Transcription `local_whisper` | Off unless selected | `local_whisper` | `LOCAL_WHISPER_MODEL`, `LOCAL_WHISPER_DEVICE`, `LOCAL_WHISPER_COMPUTE_TYPE`, etc. | No | Real local faster-whisper | None | Local error; no cloud fallback | Yes, if model/runtime available locally |
| Transcription `aws_transcribe` | Off unless selected | Not active | `TRANSCRIPTION_PROVIDER=aws_transcribe`, `STORAGE_BACKEND=s3`, `S3_BUCKET`, `AWS_REGION`, `TRANSCRIBE_*`; worker requires both cloud/paid flags true | Yes | Real boto3 Transcribe + private S3 | `transcribe:StartTranscriptionJob`, `transcribe:GetTranscriptionJob`; S3 read/write | Structured retryable/permanent error; no fallback to mock | No |
| Visual analysis `mock` | `mock` | Not active | None | No | Deterministic fixture | None | Deterministic output/error | Yes |
| Visual analysis `ollama` | Off unless selected | `ollama` | `OLLAMA_BASE_URL`, `OLLAMA_VISION_MODEL`, etc. | No | Real local HTTP Ollama | None | Local HTTP/validation errors; no fallback | Yes, if Ollama/model running |
| Visual analysis `aws_bedrock` | Off unless selected | Not active | `VISUAL_ANALYSIS_PROVIDER=aws_bedrock`, `BEDROCK_MODEL_ID`, batch/timeout/size settings; worker requires both cloud/paid flags true | Yes | Real Bedrock Runtime Converse adapter | `bedrock:InvokeModel` on approved model/profile and underlying foundation models | Validates response against frame manifest; structured errors; no fallback | No |
| Recipe generation `mock` | `mock` | Not active | None | No | Deterministic fixture | None | Deterministic output/error | Yes |
| Recipe generation `ollama` | Off unless selected | `ollama` | `OLLAMA_BASE_URL`, `OLLAMA_TEXT_MODEL`, etc. | No | Real local HTTP Ollama | None | Local HTTP/validation errors; no fallback | Yes, if Ollama/model running |
| Recipe generation `aws_bedrock` | Off unless selected | Not active | `RECIPE_GENERATION_PROVIDER=aws_bedrock`, `BEDROCK_RECIPE_MODEL_ID` or `BEDROCK_MODEL_ID`, `BEDROCK_RECIPE_USE_JSON_SCHEMA=false`, max tokens/input limits; worker requires both cloud/paid flags true | Yes | Real Bedrock Runtime Converse + strict validation | `bedrock:InvokeModel` on approved model/profile and underlying foundation models | Strict evidence validation; structured error; no fallback | No |
| Alignment | Deterministic in-worker | Active | Optional `ALIGNMENT_*` tuning | No | Real deterministic Python | None | Domain validation errors | Yes |
| Strands orchestration | `strands` | Key unset (defaults to `strands`) | `ORCHESTRATION_PROVIDER` | No in default runner | Deterministic Strands model; optional Bedrock orchestrator path exists but is not enabled by `build_worker_runner` | None in deterministic mode | Deterministic orchestration; verification/validation errors | Yes |

**Worker policy verified locally:** `validate_ai_provider_policy` is invoked in `backend/app/worker/main.py`, not in the API app. It requires `CLOUD_AI_ENABLED=true` and `PAID_AI_ENABLED=true` for `aws_transcribe`/`aws_bedrock`, and rejects `ALLOW_CLOUD_FALLBACK=true` while cloud is disabled. No automatic cloud→local fallback implementation exists; cloud failures become retryable/permanent job errors.

### 13.3 Requires authenticated AWS verification (friend)

- Complete customer verification and retry `aws login` (deferred blocker).
- Confirm `sts get-caller-identity` account `<PROJECT_ACCOUNT_ID>`.
- Confirm boto3 can use the authenticated profile from `backend/.venv`.
- Run read-only S3, Transcribe, Bedrock, CloudWatch Logs, and Budgets checks in §9.
- Confirm project Region and update `backend/.env` `AWS_REGION` (and optionally profile region) before provisioning.
- Confirm Bedrock model access/inference profile in account/Region; resolve `D-008` model/Region approval.
- Verify IAM least-privilege permissions against the actual identity/role.
- Verify authenticated Antigravity `aws-mcp` signed tools after restart.
- Provision the private S3 bucket (if not existing) only with owner approval, then run the single controlled paid test in §11 and review costs/evidence.

### 13.4 Requires implementation / cleanup (not blocking auth handover)

> **Update (publication pass, 2026-12-20):** this list is a snapshot from the earlier read-only
> audit. Since then: FFmpeg/ffprobe 9.1 are installed on the dev machine (backend suite runs with
> 145 passed, 0 skipped); `docs/AWS_SETUP.md` now has a status banner and corrected §14 flags and
> rollback values; the duplicate `ORCHESTRATION_PROVIDER` line in `backend/.env.example` is removed;
> the root `README.md` is rewritten and documents Python 3.11+. AWS integration itself is still
> unverified live, and `D-008` is still Proposed.

- **FFmpeg/ffprobe missing on this host:** real media extraction / `PIPELINE_MODE=standard` fails until installed/configured. Backend test suite has 1 skip because of this.
- **Documentation/config inconsistencies found (not modified during read-only readiness pass):**
  - `docs/AWS_SETUP.md` hard-codes `ap-south-1`, uses old `aws configure sso`/`aws sso login --profile andaaz-dev`, and should not be followed verbatim for this project.
  - `docs/AWS_SETUP.md` §14 controlled-test steps omit required `CLOUD_AI_ENABLED=true` and `PAID_AI_ENABLED=true`; following them verbatim causes worker policy validation failure.
  - `docs/AWS_SETUP.md` §14 says revert to `mock` providers; the current offline baseline is Stage 2 `local_whisper` + `ollama`.
  - `backend/.env.example` duplicates `ORCHESTRATION_PROVIDER=strands` (lines 6 and 31); `.env` omits the key and relies on config default `strands`.
  - README/backend README and `DECISIONS.md` D-010 state Python 3.12+ / 3.12.10, while current `.venv` is Python 3.11.9. `pyproject.toml` allows `>=3.11`; tests pass on 3.11.9. If launcher recreates the venv, install Python 3.12 or reconcile docs; preserve existing working `.venv` meanwhile.
  - `docs/AWS_MIGRATION_PLAN.md` references `AWS_SETUP.md` §6 and §11–14 as IAM templates; §11 is actually "Automated tests do not use AWS". Relevant existing template sections are §6, §12, §13, §14. `D-008` remains Proposed.
  - API process does not call `validate_ai_provider_policy`; only worker startup enforces both cloud/paid flags. Consider adding equivalent startup validation to the API if desired, but note API can run S3 storage without enabling paid AI, so design carefully.
  - No automatic cloud↔local fallback exists despite the `ALLOW_CLOUD_FALLBACK` flag; document/keep false to avoid expecting nonexistent behavior.
  - No direct CloudWatch Logs adapter exists in the app; logs go to stdout/stderr. Add structured shipping/CloudWatch integration only if required.

### 13.5 No changes/actions made in this pass

- No AWS resources created or modified (no buckets, IAM policies, logs, budgets, Transcribe jobs, Bedrock invocations, KMS keys).
- No paid AWS/AI calls made; no authenticated AWS CLI/MCP calls claimed as successful.
- `backend/.env` not modified; `CLOUD_AI_ENABLED=false`, `PAID_AI_ENABLED=false`, `ALLOW_CLOUD_FALLBACK=false` remain in place.
- Application source code not modified.
- No credentials, secrets, tokens, or private signed URLs were copied into this document.

---

## Files touched for this handover

- **Created:** `docs/AWS_HANDOVER.md` (this document)
- **Created earlier during AWS setup/readiness work:** root `AGENTS.md` (official new-AWS-experience guidance; no application source/config content changed by this readiness pass)
- **External configuration previously set up:** `%USERPROFILE%\.gemini\config\mcp_config.json` supplemented with `aws-mcp` while preserving `rea`, `blender`, `omniroute`; AWS Toolkit skills installed in `%USERPROFILE%\.claude\skills`, `%USERPROFILE%\.agents\skills`, and `%USERPROFILE%\.gemini\config\skills`; AWS CLI profile `andaaz-se-dev` in `%USERPROFILE%\.aws\config`. None of these were changed during this final readiness pass.
