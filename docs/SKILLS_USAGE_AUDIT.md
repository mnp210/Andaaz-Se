# Andaaz Se — Installed Skills Discovery and Usage Audit

**Audit Date:** 2026-12-18  
**Audit Scope:** Read-only inspection of installed Antigravity skills, global rules, and execution transcripts (`%USERPROFILE%\.gemini\antigravity\brain\`). No application code, project configs, or installed skills were modified.

---

## 1. How Antigravity Discovers and Invokes Skills

Antigravity discovers skills from four filesystem roots:

1. **Global user skills:** `%USERPROFILE%\.gemini\config\skills\<skill>\SKILL.md`
2. **Installed plugins:** `%USERPROFILE%\.gemini\config\plugins\<plugin>\skills\<skill>\SKILL.md`
3. **Shared agent skills:** `%USERPROFILE%\.agents\skills\<skill>\SKILL.md`
4. **Built-in Antigravity skills:** `%USERPROFILE%\.gemini\antigravity\builtin\skills\<skill>\SKILL.md`

*(Workspace-local `.agents/`, `.gemini/`, `.claude/`, `AGENTS.md`, and `CLAUDE.md` do not exist in `d:\PROJECTS\Andaaz Se`.)*

**Discovery vs. Invocation:**
- **Discovery:** At session start, Antigravity injects each discovered skill's name, `SKILL.md` path, and description into the `<skills>` context block.
- **Invocation:** A skill is **not** loaded automatically into context just by being installed. It is only invoked when the agent explicitly reads its `SKILL.md` via `read_file` and executes its instructions.
- **Global Rules Exception:** Unlike skills, plugin rule files (`%USERPROFILE%\.gemini\config\plugins\ai-engineering-toolkit\rules\AGENTS.md`, `2,191 bytes`) **are** automatically injected into `<user_rules>` on every turn.

---

## 2. Installed & Discoverable Skills Audit (28 User-Listed Skills)

| # | Requested Skill Name | Actual Discoverable Name | Plugin / Source | `SKILL.md` Size | Discoverable? | Confirmed Invoked in Andaaz Se? |
|---|---|---|---|---:|---|---|
| 1 | `backend` | `backend` | Global (`config\skills`) | 8,235 B | **Yes** | **No** (Unverified) |
| 2 | `api-security-review` | `api-security-review` | `owasp-code-security-skills` | 3,059 B | **Yes** | **No** (Unverified) |
| 3 | `code-review-security` | `code-review-security` | `owasp-code-security-skills` | 2,256 B | **Yes** | **No** (Unverified) |
| 4 | `web-security-review` | `web-security-review` | `owasp-code-security-skills` | 2,736 B | **Yes** | **No** (Unverified) |
| 5 | `secrets-scan` | `secrets-scan` | `owasp-code-security-skills` | 2,172 B | **Yes** | **No** (Unverified) |
| 6 | `sca-audit` | `sca-audit` | `owasp-code-security-skills` | 2,019 B | **Yes** | **No** (Unverified) |
| 7 | `iac-security-review` | `iac-security-review` | `owasp-code-security-skills` | 2,853 B | **Yes** | **No** (Unverified) |
| 8 | `mobile-code-review` | `mobile-code-review` | `owasp-code-security-skills` | 2,528 B | **Yes** | **No** (Unverified) |
| 9 | `security-guidance` | `security-guidance` | `owasp-code-security-skills` | 33,240 B | **Yes** | **No** (Unverified) |
| 10 | `securability-engineering` | `securability-engineering` | `owasp-code-security-skills` | 23,818 B | **Yes** | **No** (Unverified) |
| 11 | `securability-engineering-review` | `securability-engineering-review` | `owasp-code-security-skills` | 18,940 B | **Yes** | **No** (Unverified) |
| 12 | `prd-securability-enhancement` | `prd-securability-enhancement` | `owasp-code-security-skills` | 18,834 B | **Yes** | **No** (Unverified) |
| 13 | `llm-risk-assess` | `llm-risk-assess` | `owasp-ai-security-skills` | 3,119 B | **Yes** | **No** (Unverified) |
| 14 | `prompt-injection-test` | `prompt-injection-test` | `owasp-ai-security-skills` | 3,097 B | **Yes** | **No** (Unverified) |
| 15 | `agent-security-audit` | `agent-security-audit` | `owasp-ai-security-skills` | 2,415 B | **Yes** | **No** (Unverified) |
| 16 | `agentic-ai-risk-assess` | `agentic-ai-risk-assess` | `owasp-ai-security-skills` | 2,460 B | **Yes** | **No** (Unverified) |
| 17 | `mcp-server-review` | `mcp-server-review` | `owasp-ai-security-skills` | 2,346 B | **Yes** | **No** (Unverified) |
| 18 | `ai-security-verification` | `ai-security-verification` | `owasp-ai-security-skills` | 3,595 B | **Yes** | **No** (Unverified) |
| 19 | `multi-agent-threat-model` | **`multi-agentic-threat-model`** *(name differs)* | `owasp-ai-security-skills` | 3,406 B | **Yes** *(under `multi-agentic-threat-model`)* | **No** (Unverified) |
| 20 | `engineering-workflow` | `engineering-workflow` | `ai-engineering-toolkit` | 2,999 B | **Yes** | **No** (Unverified) |
| 21 | `security-scanning` | `security-scanning` | `ai-engineering-toolkit` | 2,870 B | **Yes** | **No** (Unverified) |
| 22 | `testing-e2e-playwright` | `testing-e2e-playwright` | `ai-engineering-toolkit` | 1,708 B | **Yes** | **No** (Unverified) |
| 23 | `testing-pytest` | `testing-pytest` | `ai-engineering-toolkit` | 1,685 B | **Yes** | **No** (Unverified) |
| 24 | `code-quality` | `code-quality` | `ai-engineering-toolkit` | 1,841 B | **Yes** | **No** (Unverified) |
| 25 | `devops-docker` | `devops-docker` | `ai-engineering-toolkit` | 1,691 B | **Yes** | **No** (Unverified) |
| 26 | `design-taste-frontend` | `design-taste-frontend` | `.agents\skills` | 31,351 B | **Yes** | **No** (Unverified) |
| 27 | `gepeto` | `gepeto` | `.agents\skills` | 42,193 B | **Yes** | **No** (Unverified) |
| 28 | `pinokio` | `pinokio` | `.agents\skills` | 20,908 B | **Yes** | **No** (Unverified) |

**Additional Discoverable Skills Present in Environment (Not Listed Above):**
- `data-agent-kit-plugin`: 24 GCP/BigQuery/Spark/MLflow/Python skills (including `managing-python-dependencies`).
- Built-in Antigravity skills: `agy-customizations`, `antigravity-guide`, `automation`, `conversations`, `generative_ui`, `mcp-app-development`, `migrate-agent-settings`, `migrate-workflows`, `plugin`, `run-workflow`, `ui-plugin-navigation`, etc.

---

## 3. Confirmed Usage Evidence (Transcript Audit)

Inspected all **32** `transcript.jsonl` files under `%USERPROFILE%\.gemini\antigravity\brain\`, focusing on the Andaaz Se development conversation (`3bb528a0-d87e-4fd3-8b0d-fcce88e8a53f`):

### Confirmed Invoked Skills (Hard Evidence)
- **`managing-python-dependencies`** (`data-agent-kit-plugin`): **Confirmed invoked** via `read_file` at Step 1 (Line 2 of `transcript.jsonl`, `2026-12-17T09:35:33Z`) at the start of Task 03.

### Confirmed Passively Active Rules
- **`ai-engineering-toolkit/rules/AGENTS.md`**: **Confirmed active** in `<user_rules>` on every turn (enforcing secret hygiene, testing guardrails, and code quality standards).

### Unverified / Not Invoked in Andaaz Se
- **All 28 user-listed skills** have **zero** `read_file` invocations of their `SKILL.md` in the Andaaz Se conversation transcript (`3bb528a0-d87e-4fd3-8b0d-fcce88e8a53f`).
- **Why:** The 25 `ai-engineering-toolkit`, `owasp-*`, and `backend` skills were installed in a separate environment-setup conversation (`f3d8797f-36e2-4e18-829a-60709ee5ee07`), and subsequent Andaaz Se task prompts carried explicit, detailed specifications so the agent executed directly against the repo without reading those `SKILL.md` files.

---

## 4. Missing, Mismatched, Overlapping, or Out-of-Scope Skills

### Naming Mismatch
- `multi-agent-threat-model` → actual installed & discoverable name is **`multi-agentic-threat-model`**.

### Overlapping / Redundant Skill Pairs (Do Not Run Simultaneously)
1. **Secure Coding Guidance:** `security-guidance` (33 KB, OWASP ASVS) overlaps heavily with `securability-engineering` (23 KB, FIASSE SSEM). **Pick one** (`security-guidance` for day-to-day FastAPI/input/auth code; `securability-engineering` only for formal FIASSE compliance).
2. **Code & API Security Review:** `api-security-review`, `code-review-security`, `web-security-review`, and `securability-engineering-review` overlap substantially. **Pick `api-security-review` for FastAPI `/api/v1` endpoints** and `code-review-security` for general PRs; reserve `securability-engineering-review` for milestone pre-release audits.
3. **Secrets & Dependency Scanning:** `security-scanning` (automated CLI: Gitleaks, Semgrep, Bandit, pip-audit) overlaps with manual `secrets-scan` and `sca-audit`. **Prefer `security-scanning`** for executable scans; use `sca-audit` / `secrets-scan` only when CLI scanners aren't available.
4. **LLM / AI Security:** `llm-risk-assess` (OWASP LLM Top 10) overlaps with `ai-security-verification` (13-category AISVS) and `prompt-injection-test`. Use `llm-risk-assess` + `prompt-injection-test` for Ollama/Bedrock prompts; reserve `ai-security-verification` for full pre-production audits.
5. **Disk Duplication (Non-Breaking):** `data-agent-kit-plugin` contains both `skills/` and `skills.all/` on disk; Antigravity only loads `skills/`, so there is no runtime conflict.

### Out-of-Scope / Low-Relevance Skills for Andaaz Se
- `mobile-code-review` (no native iOS/Android codebase).
- `mcp-server-review` (Andaaz Se does not expose an MCP server).
- `agent-security-audit`, `agentic-ai-risk-assess`, `multi-agentic-threat-model` (Andaaz Se uses a deterministic Python worker pipeline, not autonomous tool-calling agents).
- `gepeto`, `pinokio` (Pinokio launcher framework; Andaaz Se already has native Windows `.bat`/PowerShell launchers).
- `data-agent-kit-plugin` GCP BigQuery/Spark/Dataflow/MLflow skills (unrelated to Andaaz Se's local SQLite / future AWS stack).

---

## 5. Recommended Skill-to-Task Mapping for Andaaz Se

| Andaaz Se Domain | Primary Skill(s) to Invoke | Optional / Milestone-Only | Avoid / Redundant |
|---|---|---|---|
| **Backend Development** (FastAPI, SQLite, worker, storage) | `backend`, `managing-python-dependencies` | `code-quality` (Ruff linting/formatting) | `securability-engineering` (unless formal FIASSE audit) |
| **Frontend Development** (Next.js UI, polish, components) | `design-taste-frontend` | — | `web-security-review` on routine styling edits |
| **AI & LLM Integration** (`faster-whisper`, Ollama, Bedrock prompts) | `llm-risk-assess`, `prompt-injection-test` | `ai-security-verification` (pre-launch) | `agent-security-audit`, `multi-agentic-threat-model` |
| **Testing & QA** (pytest, Playwright browser E2E) | `testing-pytest`, `testing-e2e-playwright` | — | — |
| **Security Reviews** (pre-merge / pre-release) | `api-security-review` (REST), `security-scanning` (Gitleaks/Bandit/pip-audit) | `code-review-security`, `securability-engineering-review` | Running all 4 OWASP review skills at once |
| **Local Deployment & Packaging** (Docker, compose, healthchecks) | `devops-docker` | — | `gepeto`, `pinokio` |
| **Future AWS Migration** (S3, ECS, RDS, IAM, Terraform/IaC) | `iac-security-review`, `security-guidance` | `devops-docker`, `secrets-scan` | `data-agent-kit-plugin` (GCP-specific) |
| **End-to-End Major Features** | `engineering-workflow` (orchestrates phases cleanly) | `prd-securability-enhancement` (new specs) | — |

---

## 6. Recommended Antigravity Workflow for Andaaz Se

Invoke **1–2 targeted skills per task** rather than loading overlapping checklists simultaneously:

1. **Feature / Bugfix Implementation:**
   - Backend change → invoke `backend` (and `testing-pytest` when adding test fixtures).
   - Frontend UI change → invoke `design-taste-frontend` (only when designing/remodeling UI; skip for small API-wiring bugfixes).
   - Prompt / Ollama / Bedrock change → invoke `prompt-injection-test` to validate untrusted audio/transcript inputs cannot bypass `validate_and_build_recipe_response()`.
2. **Pre-Merge Quality & Security Gate:**
   - Run `code-quality` (Ruff) + `security-scanning` (Gitleaks + Bandit + `pip-audit`) + `testing-pytest` / `testing-e2e-playwright`.
   - For API route or auth changes, add `api-security-review`.
3. **Stage 3 AWS Migration Gate (Before Provisioning):**
   - Run `devops-docker` (non-root container + FFmpeg + healthcheck) + `iac-security-review` (IAM least-privilege, S3 Block Public Access, RDS private subnet) + `llm-risk-assess` (Bedrock cost/DoS/prompt-injection guardrails).
4. **How to Ensure a Skill Is Actually Used:**
   - Mention the exact skill name in your prompt (e.g., *"Use the `api-security-review` and `security-scanning` skills to audit `backend/app/api/`"*), which guarantees Antigravity reads its `SKILL.md` before acting.
