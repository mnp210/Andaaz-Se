# Andaaz Se — Stage 3 AWS Migration Plan

> **Project context:** Part of Andaaz Se, developed for **AWS Winter Hacks 2026**. This plan
> describes the target AWS architecture (Amazon S3, Amazon Transcribe, Amazon Bedrock, Strands
> Agents SDK). No live AWS deployment has been verified.

**Date:** 2026-12-18  
**Status:** Architecture & Migration Plan Only — **no AWS resources created, no live AWS calls made, and `D-008` remains `Proposed`** awaiting explicit owner approval.  
**Reference:** Builds directly on [docs/AWS_SETUP.md](AWS_SETUP.md) and the already-implemented AWS adapters in `backend/app/services/`.

---

## 1. Component-to-AWS Mapping

| Current Local Component (Stage 1) | Already Implemented in Code? | Stage 3 Target AWS Service | Migration Impact |
|---|---|---|---|
| `LocalVideoStorage` (`backend/media/`) | **Yes** (`S3VideoStorage` in `s3_storage.py`, Moto-tested) | **Amazon S3** (Private bucket, Block Public Access ON, SSE-S3/KMS, 900s presigned GET URLs) | Config toggle (`STORAGE_BACKEND=s3`, `S3_BUCKET`, `AWS_REGION`) |
| `MockTranscriptionService` | **Yes** (`AWSTranscribeService` in `transcription.py`, mocked tests) | **Amazon Transcribe** (Batch `hi-IN`, FLAC input from private S3, output to private S3) | Config toggle (`TRANSCRIPTION_PROVIDER=aws_transcribe`) |
| `MockVisualAnalysisService` | **Yes** (`AWSBedrockVisualAnalysisService` in `visual_analysis.py`, mocked tests) | **Amazon Bedrock Runtime** (`Converse` API, JPEG batches, model pending `D-008`) | Config toggle (`VISUAL_ANALYSIS_PROVIDER=aws_bedrock`, `BEDROCK_MODEL_ID`) |
| `DeterministicAlignmentService` | **Yes** (runs in worker, zero external calls) | **In-worker Python** (no AWS AI service needed) | Zero change |
| `MockRecipeGenerationService` | **Yes** (`BedrockRecipeGenerationService` in `recipe_generation.py`, mocked tests) | **Amazon Bedrock Runtime** (`Converse` API + strict Pydantic validation, model pending `D-008`) | Config toggle (`RECIPE_GENERATION_PROVIDER=aws_bedrock`, `BEDROCK_RECIPE_MODEL_ID`) |
| SQLite (`backend/andaaz_se.db`) | SQLite repository layer (`repositories/`) | **Amazon RDS for PostgreSQL** (Multi-AZ for prod; single-AZ `db.t4g.micro` for pilot) — or SQLite on single-instance EBS for low-cost hackathon demo | Repository adapter swap (PostgreSQL `FOR UPDATE SKIP LOCKED` replaces SQLite `BEGIN IMMEDIATE`) |
| Independent Python Worker (`app.worker.main`) | **Yes** (`worker/runner.py`, `worker/pipeline.py`) | **Amazon ECS on Fargate** (dedicated worker task with FFmpeg in container + ephemeral storage) + **Amazon SQS** (optional when scaling beyond 1–2 workers) | Containerize `backend/` with FFmpeg; scale worker service independently from API |
| FastAPI Server (`app.main:app`) | **Yes** | **Amazon ECS on Fargate** behind **Application Load Balancer (ALB)** with ACM TLS (`https://api.<domain>`) | Set `CORS_ORIGINS` to production frontend HTTPS origin |
| Next.js Frontend (`frontend/`) | **Yes** | **AWS Amplify Hosting** (or ECS Fargate / CloudFront) with `NEXT_PUBLIC_API_BASE_URL=https://api.<domain>` & `NEXT_PUBLIC_USE_MOCK_API=false` | Environment config only |
| Local `.env` files | **Yes** (git-ignored) | **AWS Secrets Manager** / **SSM Parameter Store** + **ECS Task IAM Roles** (zero static AWS keys) | Inject non-secret config via ECS task env; IAM role supplies AWS creds automatically |
| Local `.andaaz-se/logs/*.log` | **Yes** | **Amazon CloudWatch Logs** + **CloudWatch Alarms** (5xx rate, worker crash/retry spikes, Bedrock throttling) | Standard stdout/stderr JSON logging from containers |

---

## 2. Target Production Deployment Architecture

```text
[User Browser]
   │
   ├── HTTPS ──► [AWS Amplify / CloudFront] (Next.js Frontend)
   │
   ├── HTTPS ──► [ALB (TLS 1.3)] ──► [ECS Fargate: FastAPI API Tasks (Private Subnet)]
   │                                       │
   │                                       ├──► [RDS PostgreSQL (Private Subnet)]
   │                                       └──► [Private Amazon S3 Bucket] (Upload + Presigned GET URLs)
   │
   └── Direct Presigned GET (900s TLS) ──► [Private Amazon S3 Bucket] (Video playback & Evidence frames)

[ECS Fargate: Independent Worker Tasks (Private Subnet, FFmpeg installed)]
   ├── Claims jobs from RDS (or SQS)
   ├── Streams video from Private S3 → ephemeral scratch dir → FFmpeg FLAC & JPEG frames → Private S3
   ├── Submits & polls Amazon Transcribe (hi-IN, S3-to-S3)
   ├── Calls Amazon Bedrock Converse (Visual Analysis + Recipe Generation via VPC Endpoint / PrivateLink)
   └── Persists validated recipe to RDS & marks job completed (D-023)
```

---

## 3. Required AWS Account Permissions, IAM Policies & Credentials

- **Credential Strategy (`D-009`, `D-017`):**
  - **Deployed environments:** Attach dedicated **ECS Task Execution Role** (pull ECR images, write CloudWatch logs, read Secrets Manager) and **ECS Task Role** (application runtime permissions). **Never** store `AWS_ACCESS_KEY_ID` or `AWS_SECRET_ACCESS_KEY` in `.env`, container images, or Secrets Manager.
  - **Controlled local AWS testing:** Use short-lived SSO / STS credentials (`aws sso login` + `AWS_PROFILE=...`) via boto3's default credential chain.
- **Least-Privilege Application IAM Policy Scopes (full JSON templates in [docs/AWS_SETUP.md](AWS_SETUP.md) §6, §11–14):**
  - **S3:** `s3:PutObject`, `s3:GetObject`, `s3:DeleteObject`, `s3:AbortMultipartUpload` strictly on `arn:aws:s3:::YOUR_BUCKET/videos/*`, plus `s3:ListBucket` scoped to `videos/*` prefix. No `CreateBucket`, `PutBucketPolicy`, or public ACL permissions.
  - **Transcribe:** `transcribe:StartTranscriptionJob`, `transcribe:GetTranscriptionJob` in `AWS_REGION` (`ap-south-1` or approved `D-008` region).
  - **Bedrock:** `bedrock:InvokeModel` strictly scoped to the approved `D-008` model ARN(s) (never `Resource: "*"` in production).
  - **CloudWatch Logs:** `logs:CreateLogStream`, `logs:PutLogEvents` scoped to `/ecs/andaaz-se-*`.
  - **KMS (only if using SSE-KMS):** `kms:GenerateDataKey`, `kms:Decrypt` scoped to the dedicated CMK ARN.

---

## 4. Estimated Monthly Costs & Usage Assumptions

### Per-Video Processing Cost Estimate (3-minute cooking video, 60 frames, `ap-south-1` / US pricing approximation)

| AWS Service | Usage per 3-min Video | Estimated Cost / Video |
|---|---|---|
| **Amazon S3** | ~60 MB original + ~10 MB frames/FLAC/JSON (~70 MB stored + ~70 PUT/GET requests) | ~\$0.002 storage/mo + ~\$0.0004 requests |
| **Amazon Transcribe (Standard Batch)** | 3 minutes @ \$0.024/min | **\$0.072** |
| **Amazon Bedrock (Visual Analysis + Recipe Gen)** | ~60 frames (8-frame batches) + 1 recipe synthesis call (Nova Pro / Claude Sonnet class) | **\$0.04 – \$0.15** *(depends on `D-008` model choice)* |
| **Total AI + Storage Variable Cost** | Per 3-min video | **~\$0.11 – \$0.22 / video** |

### Monthly Baseline Infrastructure Estimates

| Environment Profile | Monthly Volume | Compute + DB + Networking | AI + Storage | Estimated Total / Month |
|---|---|---|---|---|
| **Hackathon / Pilot Demo** (single small EC2/Fargate + SQLite/EBS or `db.t4g.micro` + Amplify) | 50 videos/mo | \$25 – \$45 | \$6 – \$11 | **~\$35 – \$55 / mo** |
| **Production Small Team** (ECS Fargate API + Worker, ALB, RDS `db.t4g.small`, CloudWatch, NAT/VPC endpoints) | 500 videos/mo | \$90 – \$160 | \$55 – \$110 | **~\$150 – \$270 / mo** |

*(Set an **AWS Budgets** alert at \$10 / \$25 / \$50 before enabling live Bedrock or Transcribe.)*

---

## 5. Security Risks & Mitigations

| Risk | Mitigation |
|---|---|
| **Accidental public S3 bucket exposure** | Enforce all 4 S3 Block Public Access flags ON, Bucket Owner Enforced (ACLs disabled), `DenyInsecureTransport` bucket policy, and 900s presigned GET URLs (`D-017`, `D-018`). |
| **Runaway Bedrock / Transcribe bills** | Enforce `MAX_VIDEO_MB=200`, `MAX_VIDEO_SECONDS=300`, `MAX_EXTRACTED_FRAMES=60`, `BEDROCK_MAX_FRAMES_PER_REQUEST=8`, `BEDROCK_RECIPE_MAX_INPUT_CHARS=48000`, `WORKER_MAX_ATTEMPTS=3`, artifact reuse on restart, and AWS Budgets alarms. |
| **Credential leakage** | Zero static keys in code/repo; IAM task roles in ECS; `.env` git-ignored; log translators strip raw AWS error bodies and never log presigned URLs. |
| **Prompt injection via video audio/text** | Strict Pydantic schema validation + `validate_and_build_recipe_response()` rejects fabricated timestamps, unknown frame keys, invented quantities, and unsupported ingredients without silent repair. |
| **Region mismatch (`D-008`)** | Verify that the chosen AWS region supports **S3 + Amazon Transcribe (`hi-IN`) + chosen Amazon Bedrock vision model** in the same region to avoid cross-region S3 transfer fees and Transcribe bucket-region errors. |

---

## 6. Phased Migration Order

1. **Phase 0 — Owner Approvals & Account Guardrails:**
   - Approve `D-008` (Bedrock model ID & AWS region).
   - Enable AWS Budgets alert + IAM least-privilege role/profile.
2. **Phase 1 — Private S3 Storage Cutover (Lowest Risk):**
   - Provision private S3 bucket (Block Public Access ON, SSE-S3, lifecycle rule aborting incomplete multipart uploads after 1 day).
   - Switch `STORAGE_BACKEND=s3`, `S3_BUCKET=<bucket>`, `AWS_REGION=<region>`.
   - Verify upload, FFmpeg extraction, and live 900s presigned `video_url` + `evidence_frames[].image_url` rendering in the Next.js UI.
3. **Phase 2 — Amazon Transcribe Cutover:**
   - Switch `TRANSCRIPTION_PROVIDER=aws_transcribe` (`PIPELINE_MODE=standard`).
   - Run controlled 1-video Hindi/Hinglish test and verify `transcript.json` timestamps, restart recovery, and zero duplicate Transcribe jobs.
4. **Phase 3 — Amazon Bedrock Cutover (Visual Analysis → Recipe Generation):**
   - Enable approved `D-008` model in Bedrock Model Access.
   - Enable `VISUAL_ANALYSIS_PROVIDER=aws_bedrock` first, verify `visual_analysis.json`, then enable `RECIPE_GENERATION_PROVIDER=aws_bedrock` and verify strict anti-fabrication validation.
5. **Phase 4 — Containerized Deployment & Database Upgrade:**
   - Containerize `backend/` (Python 3.12 + FFmpeg + non-root user + `/api/v1/health` healthcheck).
   - Deploy API + Worker on ECS Fargate, migrate SQLite → RDS PostgreSQL when multi-worker concurrency is needed, deploy `frontend/` on Amplify, and attach CloudWatch alarms.

---

## 7. Rollback Strategy

- **Provider-Level Instant Rollback (Zero Downtime):** Because every external AWS adapter sits behind an environment-controlled factory (`STORAGE_BACKEND`, `TRANSCRIPTION_PROVIDER`, `VISUAL_ANALYSIS_PROVIDER`, `RECIPE_GENERATION_PROVIDER`), any stage can be rolled back immediately by reverting its environment variable to `local` / `mock` (or a Stage 2 non-AWS provider) and restarting the worker — with zero code or API contract changes.
- **Artifact-Level Recovery:** Completed upstream artifacts (`manifest.json`, `transcript.json`, `visual_analysis.json`, `alignment.json`) remain persisted in `VideoStorage`; fixing a downstream Bedrock or Transcribe issue resumes from the last completed artifact without re-uploading or re-running earlier paid stages.
- **Database Rollback:** Maintain automated daily RDS snapshots and pre-migration SQLite backups before cutover.
- **Resource Teardown:** Follow [docs/AWS_SETUP.md](AWS_SETUP.md) §10 to empty and delete the test S3 bucket, revoke temporary IAM credentials, and terminate ECS/RDS resources cleanly.

---

## 8. Unresolved Decision (`D-008`)

`D-008` (**Bedrock model & region**) remains **Proposed** in [docs/DECISIONS.md](DECISIONS.md). No AWS resources have been provisioned and no live AWS calls have been executed.
