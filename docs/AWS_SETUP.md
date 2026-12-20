# AWS Setup Guide — Amazon S3 Storage (Task 05)

> **Project context:** Part of Andaaz Se, developed for **AWS Winter Hacks 2026**. AWS is the
> planned cloud path (Amazon S3, Amazon Transcribe, Amazon Bedrock, Strands Agents SDK). The app
> runs local-first and offline by default.

> **Integration status:** AWS adapters (S3, Amazon Transcribe, Amazon Bedrock) exist in the codebase
> and are covered by local mocked tests, but **live authenticated AWS integration has not been
> verified yet**. AWS customer verification and authentication are still pending. Nothing in this
> guide has been executed against a live AWS account.
>
> This guide is documentation only. **No AWS resources were created and no account permissions
> were modified** while implementing Task 05. Run the steps below yourself, in your own AWS
> account, when you are ready. The application works fully offline with the local providers
> (`STORAGE_BACKEND=local`, `TRANSCRIPTION_PROVIDER=local_whisper`,
> `VISUAL_ANALYSIS_PROVIDER=ollama`, `RECIPE_GENERATION_PROVIDER=ollama`, or `mock`).
>
> **Region:** `ap-south-1` is only an example value. Always use the project's assigned Region
> (confirm it in AWS Settings -> View all projects -> Overview -> Additional Info -> Region).
> See `docs/AWS_HANDOVER.md` for the current Region decision.

## 1. Required AWS services

| Service | Needed now? | Purpose |
|---|---|---|
| Amazon S3 | **Yes (Task 05)** | Private storage for videos, frames, audio, transcripts, manifests |
| AWS IAM | **Yes** | Least-privilege access for the API and worker |
| AWS KMS | Optional | Only if you choose SSE-KMS instead of SSE-S3 |
| Amazon Transcribe | **Yes (Task 07, when `TRANSCRIPTION_PROVIDER=aws_transcribe`)** | Batch Hindi/Hinglish (`hi-IN`) speech-to-text from private S3 FLAC audio |
| Amazon Bedrock | **Yes (Task 08, when `VISUAL_ANALYSIS_PROVIDER=aws_bedrock`)** | Multimodal Converse API visual analysis of extracted cooking frames (model selection pending `D-008`) |

## 2. Recommended region

`ap-south-1` (Asia Pacific – Mumbai) is the default (`AWS_REGION`). It is close to Indian users and
supports S3. Before the Transcribe/Bedrock tasks, confirm that region also offers the Bedrock model
and Hindi Transcribe you plan to use (see decision `D-008`); keep the bucket in the same region as the
compute that reads it to avoid cross-region transfer charges.

## 3. S3 bucket configuration

Create **one private bucket** (names are globally unique, lowercase, 3-63 chars), e.g.
`andaaz-se-media-<your-account-id>-ap-south-1`.

- **Object Ownership:** *Bucket owner enforced* (ACLs disabled).
- **Block Public Access:** all four settings **ON** (see §4).
- **Versioning:** optional (off is fine for development; on helps recover accidental deletes but
  increases cost).
- **Bucket policy:** none required. Do **not** add any `Principal: "*"` statement.
- The application never creates, configures or opens up a bucket, and does not call
  `CreateBucket` / `PutBucketPolicy` / `PutBucketAcl`.

Object key layout used by the application (internal only, never returned in API responses):

```
videos/{video_id}/original/{filename}
videos/{video_id}/frames/{frame_id}.jpg
videos/{video_id}/audio/audio.flac
videos/{video_id}/transcript.json
```

### Optional lifecycle rules (cost control)

- Abort incomplete multipart uploads after 1 day.
- Expire `videos/*/frames/*` and `videos/*/audio/*` after e.g. 30 days if you can regenerate them.

## 4. Block Public Access (all four ON)

```
BlockPublicAcls        = true
IgnorePublicAcls       = true
BlockPublicPolicy      = true
RestrictPublicBuckets  = true
```

Console: *S3 → bucket → Permissions → Block public access → Edit → enable all*. CLI (run by you):

```powershell
aws s3api put-public-access-block --bucket YOUR_BUCKET `
  --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
```

Browsers/clients access media only through **short-lived presigned GET URLs** produced by the API at
request time (default 900 s, max 3600 s via `PRESIGNED_URL_EXPIRES_SECONDS`). URLs are never stored in
SQLite and never logged.

## 5. Encryption

Default (recommended to start): **SSE-S3 (AES-256)** — free and used by the application when
`S3_SSE=AES256`. Also enable *Default encryption → SSE-S3* on the bucket so objects uploaded by
other tools are encrypted too.

SSE-KMS (optional): set `S3_SSE=aws:kms` and optionally `S3_KMS_KEY_ID=<key arn or id>`; the IAM
policy then additionally needs `kms:GenerateDataKey` and `kms:Decrypt` on that key (see §6). KMS adds
per-request charges.

To enforce encryption in transit, add a bucket policy that **denies** (never allows) insecure
transport:

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Sid": "DenyInsecureTransport",
    "Effect": "Deny",
    "Principal": "*",
    "Action": "s3:*",
    "Resource": ["arn:aws:s3:::YOUR_BUCKET", "arn:aws:s3:::YOUR_BUCKET/*"],
    "Condition": {"Bool": {"aws:SecureTransport": "false"}}
  }]
}
```

(`Principal: "*"` with `Effect: Deny` does not make anything public.)

## 6. IAM permissions (least privilege)

Attach this policy to the **IAM role** (deployed API + worker) or to a dedicated IAM user/role used for
local development. Replace `YOUR_BUCKET`. It is scoped to the `videos/` prefix only and has no
bucket-management, delete-bucket, ACL or policy permissions.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ObjectReadWriteDeleteUnderVideosPrefix",
      "Effect": "Allow",
      "Action": [
        "s3:PutObject",
        "s3:GetObject",
        "s3:DeleteObject",
        "s3:AbortMultipartUpload"
      ],
      "Resource": "arn:aws:s3:::YOUR_BUCKET/videos/*"
    },
    {
      "Sid": "ListOnlyVideosPrefix",
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::YOUR_BUCKET",
      "Condition": {"StringLike": {"s3:prefix": ["videos/*"]}}
    }
  ]
}
```

Notes:

- `s3:GetObject` also covers `HeadObject` and is what makes presigned GET URLs work (a presigned URL
  carries the signer's permissions, so the signing role must be allowed to read the object).
- `s3:ListBucket` is what makes a missing key return *404* instead of *403* on `HeadObject`. The
  application itself does not list objects.
- Only if you use SSE-KMS, add:

  ```json
  {
    "Sid": "KmsForS3Objects",
    "Effect": "Allow",
    "Action": ["kms:GenerateDataKey", "kms:Decrypt"],
    "Resource": "arn:aws:kms:ap-south-1:ACCOUNT_ID:key/KEY_ID"
  }
  ```
- Presigned URLs signed with temporary role credentials stop working when those credentials expire,
  even if `PRESIGNED_URL_EXPIRES_SECONDS` is longer.
- Do not use root credentials, and do not attach `AdministratorAccess` or `AmazonS3FullAccess`.

## 7. Configuring local AWS credentials safely

The application uses boto3's **default credential chain** only: it never reads keys from `.env`
settings or code, and nothing credential-related is logged.

Preferred options, best first:

1. **AWS IAM Identity Center (SSO):** `aws configure sso`, then `aws sso login --profile andaaz-dev`
   and set `AWS_PROFILE=andaaz-dev` in your shell (short-lived credentials, no long-lived keys).
2. **Named profile** in `~/.aws/credentials` (kept outside the repo) for a dedicated, least-privilege IAM
   user — rotate keys regularly.
3. **Environment variables** (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`) for a
   single shell session only.
4. **Deployed environments:** attach an **IAM role** to the compute (EC2 instance profile, ECS task role,
   etc.). No keys at all.

Rules: never put keys in `backend/.env`, `.env.example`, source code, tests, or commit them; `.env` is
already git-ignored. Installing the AWS CLI is optional and manual — the application does not need it.

## 8. Switching from local to S3 storage

1. Create the private bucket, Block Public Access, encryption and IAM policy (§3–§6).
2. Make credentials available to **both** the API and the worker processes (§7).
3. In `backend/.env`:

   ```env
   STORAGE_BACKEND=s3
   S3_BUCKET=your-bucket-name
   AWS_REGION=ap-south-1
   S3_SSE=AES256
   PRESIGNED_URL_EXPIRES_SECONDS=900
   # WORKER_TEMP_DIR=D:\andaaz-tmp   # optional; where uploads/downloads are staged
   ```
4. Restart the API (`uvicorn app.main:app ...`) **and** the worker (`python -m app.worker.main`). Both
   must use the same `STORAGE_BACKEND`, bucket and `DATABASE_URL`.
5. Upload a video; confirm it appears under `videos/{video_id}/original/` in the bucket and that
   `GET /api/v1/recipes/{recipe_id}` returns a temporary `video_url` once the job completes.

Important behaviors:

- Each video row records its `storage_backend`. Videos uploaded while `local` was active are **not**
  migrated to S3: the S3 worker fails such jobs with `STORAGE_BACKEND_MISMATCH` and recipe URLs for them
  are `null`. Re-upload them, or copy files manually and update the rows deliberately.
- Switching back to `local` is always possible; no AWS credentials are required.
- The application never auto-creates the bucket. A missing bucket yields a safe
  `STORAGE_CONFIGURATION_ERROR` (HTTP 500) to the client; details appear only in server logs as an AWS
  error *code*.

## 9. Estimating storage and request costs

Prices vary by region and change over time — always check the
[S3 pricing page](https://aws.amazon.com/s3/pricing/) and the
[AWS Pricing Calculator](https://calculator.aws/). Estimate with this formula:

```
monthly_cost ≈ storage_GB × price_per_GB_month            (S3 Standard, ap-south-1)
             + PUT_requests/1000  × price_per_1000_PUT     (uploads: video + frames + audio + transcript)
             + GET_requests/1000  × price_per_1000_GET     (worker downloads + viewer playback via presigned URLs)
             + data_transfer_out_GB × price_per_GB_out     (first 100 GB/month to internet is often free; verify)
```

Worked sizing example (replace the unit prices with the current ones):

| Input | Value |
|---|---|
| Videos per month | 200 |
| Average video size | 80 MB (limit is `MAX_VIDEO_MB`, default 200) |
| Frames per video | 20 × ~150 KB = 3 MB |
| Audio + transcript | ~5 MB |
| Stored per video | ≈ 88 MB → ≈ 17.6 GB/month added |
| PUT requests per video | ≈ 25 (video may use multipart: +1 per 8 MB part) |
| GET requests per video | ≈ 1 worker download + ~50 viewer requests |

Cost control tips: use lifecycle rules (§3), keep `MAX_VIDEO_MB`/`MAX_VIDEO_SECONDS` low, keep the
bucket and worker in the same region (same-region S3→compute transfer is free), and set an AWS Budget
alert. Transcribe and Bedrock costs (later tasks) are expected to dominate S3 costs.

## 10. Cleaning up test resources

When you finish experimenting, remove what you created (S3 bucket deletion is irreversible — double
check the name first):

```powershell
# 1. Empty the bucket (add --recursive prefix filters if you want to keep other data)
aws s3 rm s3://YOUR_BUCKET --recursive
# 2. If versioning was enabled, also delete versions/delete markers (console "Empty bucket" does this)
# 3. Delete the bucket
aws s3api delete-bucket --bucket YOUR_BUCKET --region ap-south-1
```

Then delete the IAM policy/role/user/access keys you created, any KMS key (schedule deletion, minimum 7
days), local profiles in `~/.aws`, and verify the *Billing → Cost Explorer* shows no remaining S3
charges. For local development data: delete `backend/media/` and `backend/andaaz_se.db*`.

## 11. Automated tests do not use AWS

`pytest -q` uses **Moto** (`moto[s3]`) to emulate S3 in-process with fake credentials; it never contacts
AWS and needs no account. The test suite also clears ambient AWS credentials/profiles for every test.


---

## 12. Amazon Transcribe setup (Task 07)

Amazon Transcribe batch transcription is opt-in via `TRANSCRIPTION_PROVIDER=aws_transcribe` (requires
`STORAGE_BACKEND=s3` and a private `S3_BUCKET` in the **same `AWS_REGION`** as Transcribe).

### Required IAM permissions (least privilege)

Add this statement to the worker's IAM role/policy alongside the `videos/*` S3 statement from §6:

```json
{
  "Sid": "AmazonTranscribeBatchJobs",
  "Effect": "Allow",
  "Action": [
    "transcribe:StartTranscriptionJob",
    "transcribe:GetTranscriptionJob"
  ],
  "Resource": "*"
}
```

- **Private S3 input & output:** `AWSTranscribeService` passes `MediaFileUri = s3://YOUR_BUCKET/videos/{video_id}/audio/audio.flac` (never a presigned URL) and writes raw output to `OutputBucketName = YOUR_BUCKET` under `videos/{video_id}/transcribe_raw/{job_name}.json` (covered by the existing `arn:aws:s3:::YOUR_BUCKET/videos/*` S3 policy). After normalizing to `videos/{video_id}/transcript.json`, the temporary raw file is deleted best-effort.
- **Bucket & region compatibility:** The S3 bucket **must** reside in the same AWS region (`AWS_REGION`, e.g. `ap-south-1`) as the Transcribe API calls. Keep Block Public Access ON — Transcribe accesses private S3 objects using the calling IAM principal's `s3:GetObject` / `s3:PutObject` permissions.
- **KMS note:** If SSE-KMS is enabled on the bucket, the IAM principal must also have `kms:GenerateDataKey` and `kms:Decrypt` on that key so Transcribe can read the audio and write the encrypted raw output.

### Configuration variables

```env
TRANSCRIPTION_PROVIDER=aws_transcribe   # default: mock (offline, no AWS credentials)
TRANSCRIBE_LANGUAGE_CODE=hi-IN
TRANSCRIBE_POLL_INTERVAL_SECONDS=5.0
TRANSCRIBE_MAX_WAIT_SECONDS=300
TRANSCRIBE_JOB_NAME_PREFIX=andaaz-se
TRANSCRIBE_MAX_RETRIES=3
```

### Hindi / Hinglish limitations & cost considerations

- **Code-switching & accents:** `hi-IN` preserves Hindi Devanagari and common Hinglish phrases without translating them, but heavy English-Hindi code-switching, background kitchen noise (pressure cookers, sizzling tadka), and regional accents can reduce word accuracy or yield lower/missing confidence scores. Do not assume transcripts are error-free; downstream alignment and recipe synthesis must treat transcript text as noisy evidence.
- **Cost:** Amazon Transcribe Standard Batch is billed per second of audio (minimum 15 seconds per job; check the [Amazon Transcribe pricing page](https://aws.amazon.com/transcribe/pricing/)). Keep `MAX_VIDEO_SECONDS` bounded (`300`s default) and rely on the worker's persisted `transcription_job_name` recovery so retries do not submit duplicate paid jobs.
- **Testing without AWS:** Keep `TRANSCRIPTION_PROVIDER=mock` locally. Automated tests (`pytest -q`) emulate S3 with Moto and mock the boto3 Transcribe client — no AWS account or paid Transcribe jobs are ever executed.


---

## 13. Amazon Bedrock visual analysis setup (Task 08)

Amazon Bedrock visual analysis is opt-in via `VISUAL_ANALYSIS_PROVIDER=aws_bedrock` and requires an
explicitly approved multimodal model ID in `BEDROCK_MODEL_ID` (never hardcoded; see `D-008`, which
remains **Proposed** awaiting owner selection).

### Required IAM permissions (least privilege)

Scope `bedrock:InvokeModel` to the specific approved foundation model (or inference profile) ARN in
your target `AWS_REGION`:

```json
{
  "Sid": "AmazonBedrockConverseVisualAnalysis",
  "Effect": "Allow",
  "Action": [
    "bedrock:InvokeModel"
  ],
  "Resource": "arn:aws:bedrock:ap-south-1::foundation-model/YOUR_APPROVED_MODEL_ID"
}
```

### Model access prerequisites & region considerations

- **Model enablement:** Confirm the chosen vision-capable model (supporting Bedrock Runtime `Converse` with JPEG image content blocks) is available and enabled in your AWS account and target `AWS_REGION`.
- **Region alignment:** Prefer running S3, Transcribe, and Bedrock in the same region when available; if the chosen Bedrock model is only offered in another region or via a cross-region inference profile, update `AWS_REGION` and the IAM resource ARN accordingly.
- **Configuration variables:**
  ```env
  VISUAL_ANALYSIS_PROVIDER=aws_bedrock   # default: mock (offline, no AWS credentials)
  BEDROCK_MODEL_ID=your-approved-multimodal-model-id
  BEDROCK_MAX_FRAMES_PER_REQUEST=8
  BEDROCK_MAX_IMAGE_BYTES=3500000
  BEDROCK_MAX_RETRIES=3
  BEDROCK_TIMEOUT_SECONDS=60
  ```

### Cost drivers & controls

- Multimodal inference cost is driven by **total extracted frames** (`FRAME_SAMPLE_INTERVAL_SECONDS=2.0`, capped by `MAX_EXTRACTED_FRAMES=60`), **image resolution** (`FRAME_MAX_DIMENSION=1280`), **batch count** (`BEDROCK_MAX_FRAMES_PER_REQUEST=8`, sequential bounded batching), and **output token cap** (`maxTokens=2048`).
- Check the [Amazon Bedrock pricing page](https://aws.amazon.com/bedrock/pricing/) for current per-token and image-input rates for your chosen model.
- Worker restarts automatically reuse an existing validated `videos/{video_id}/visual_analysis.json` artifact to avoid duplicate paid inference calls.
- Automated tests (`pytest -q`) run exclusively against `MockVisualAnalysisService` and mocked Bedrock Runtime clients — **no live AWS Bedrock calls or paid requests are ever executed**.


---

## 14. Amazon Bedrock evidence-grounded recipe generation & controlled live test guide (Task 10)

Evidence-grounded recipe generation is opt-in via `RECIPE_GENERATION_PROVIDER=aws_bedrock` (default `mock`).
It reuses the Bedrock Runtime `Converse` API and requires an owner-approved model ID in `BEDROCK_RECIPE_MODEL_ID`
(or `BEDROCK_MODEL_ID`; never hardcoded — `D-008` remains **Proposed** until owner approval).

### Configuration variables

```env
RECIPE_GENERATION_PROVIDER=aws_bedrock   # default: mock (offline, no AWS credentials)
BEDROCK_RECIPE_MODEL_ID=your-approved-bedrock-model-id   # falls back to BEDROCK_MODEL_ID if empty
BEDROCK_RECIPE_USE_JSON_SCHEMA=false     # set true to try Converse outputConfig JSON Schema (auto-falls back if unsupported)
BEDROCK_RECIPE_MAX_OUTPUT_TOKENS=4096
BEDROCK_RECIPE_MAX_INPUT_CHARS=48000
```

### IAM permissions

Grant `bedrock:InvokeModel` on the approved recipe model ARN (same least-privilege pattern as §13; if
`BEDROCK_RECIPE_MODEL_ID` differs from `BEDROCK_MODEL_ID`, include both specific model ARNs in `Resource`).

### Steps for a controlled live integration test (owner-approved only)

1. Approve and enable model access in the target `AWS_REGION` (`D-008`) and authenticate with the official `aws login` flow or an approved named profile (`AWS_PROFILE`). Do not create long-lived access keys.
2. Configure `backend/.env` with `PIPELINE_MODE=standard`, `STORAGE_BACKEND=s3`, `S3_BUCKET=<private-bucket>`, `AWS_REGION=<approved-region>`, `TRANSCRIPTION_PROVIDER=aws_transcribe`, `VISUAL_ANALYSIS_PROVIDER=aws_bedrock`, `RECIPE_GENERATION_PROVIDER=aws_bedrock`, `BEDROCK_MODEL_ID=<approved-model-id>` (and optionally `BEDROCK_RECIPE_MODEL_ID`), **and set `CLOUD_AI_ENABLED=true` and `PAID_AI_ENABLED=true`**. The worker's `validate_ai_provider_policy` refuses to start with cloud providers while either flag is `false`. Keep `ALLOW_CLOUD_FALLBACK=false` (no automatic fallback exists).
3. Use a single short test clip (`10–20` seconds) to minimize Transcribe and Bedrock token/frame cost.
4. Start the API (`uvicorn app.main:app --port 8000`), upload the clip (`POST /api/v1/videos`), enqueue processing (`POST /api/v1/videos/{video_id}/process`), and run a single bounded worker pass (`python -m app.worker.main --once`).
5. Verify `GET /api/v1/jobs/{job_id}` reaches `status="completed"` with a non-null `recipe_id` and `GET /api/v1/recipes/{recipe_id}` returns grounded steps, `null` unquantified `"andaaz se"` amounts, `alignment_confidence: null`, and short-lived presigned `video_url` / `image_url` values.
6. Clean up test objects under `s3://<private-bucket>/videos/<video_id>/` afterwards and restore `backend/.env` to the offline local baseline: `STORAGE_BACKEND=local`, `TRANSCRIPTION_PROVIDER=local_whisper`, `VISUAL_ANALYSIS_PROVIDER=ollama`, `RECIPE_GENERATION_PROVIDER=ollama`, `CLOUD_AI_ENABLED=false`, `PAID_AI_ENABLED=false`, `ALLOW_CLOUD_FALLBACK=false`, `S3_BUCKET=`, `BEDROCK_MODEL_ID=`, `BEDROCK_RECIPE_MODEL_ID=` (or `mock` providers for the deterministic offline fixture).
