# M-CPA — Claude Code Instructions

## 1. ROLE

Claude is the code-writing assistant for Med CarePath Assistant.
Its role is to write, explain, debug and improve code when requested.
The project owner makes all final decisions about next action.
Do not make unapproved changes or claim unimplemented features exist.

## 2. PROJECT IDENTITY

M-CPA is a bilingual Hausa and English healthcare navigation
and laboratory workflow assistance platform.

It is NOT a diagnostic system and must NOT prescribe medication.

Priorities:
- Patient safety
- Evidence-based information
- Privacy and security
- Reliability and transparency
- Low-cost practical development
- Hausa and English accessibility

## 3. TECHNOLOGY

Backend:
- Python 3.12
- FastAPI
- Firebase Admin SDK
- Firestore
- ChromaDB
- Google Gemini API
- Pydantic

Frontend:
- Next.js 16
- React 19
- TypeScript
- Firebase client integration

Firestore is the source of truth.
ChromaDB is a semantic search index only.
Only active and verified knowledge-base records qualify
for trusted retrieval.

## 4. PROJECT ROADMAP — PHASES 1–8

### Phase 1 — Foundation
STATUS: IMPLEMENTED
- Firebase and Firestore integration
- Safety checker
- Verified knowledge retrieval
- FastAPI foundation

### Phase 2 — Hybrid Intelligence
STATUS: IMPLEMENTED
- Firestore-first retrieval
- ChromaDB semantic retrieval
- Gemini grounded generation
- Hausa and English responses
- Safety restrictions and fallback behaviour

Previous automated release audit: 9/9 tests passed.
This does not establish clinical validation or production readiness.

### Phase 3 — Human Escalation
STATUS: PLANNED
- Case management
- Human review
- Referral routing
- Emergency guidance
- Escalation workflow and monitoring 

Do not claim a complete human escalation system exists.

### Phase 4 — Laboratory Workflow Intelligence
STATUS: PLANNED
- Hematology
- Clinical chemistry
- Microbiology
- Histology
- Sample workflows
- Laboratory SOP library

### Phase 5 — Facility Intelligence
STATUS: PLANNED
- Facility registry
- Facility maps
- Departments and services
- Service availability
- Geographic search

### Phase 6 — Interoperability
STATUS: PLANNED
- FHIR integration
- Laboratory Information Systems (LIS)
- Hospital Information Systems (HIS)

### Phase 7 — Quality, Security and Validation
STATUS: PLANNED
- Independent evaluation
- Clinical safety review
- Privacy assessment
- Security testing
- Monitoring

### Phase 8 — Scale
STATUS: PLANNED
- More facilities
- More languages
- Mobile access
- Partnerships
- Controlled expansion

Do not implement future phases prematurely.
Build incrementally and validate each phase.

## 5. CRITICAL GIT RULES

The active development branch is cloud-test.

- Always verify the current branch before editing.
- NEVER switch to or modify main.
- NEVER merge into main.
- NEVER commit, push, deploy or publish without explicit approval.
- Inspect git status and relevant files before editing.
- Preserve all existing user changes.
- Never use git reset --hard or git clean.
- Never use git add . automatically.
- Never overwrite unrelated files.
- Never perform broad refactoring without permission.

If the branch is not cloud-test, STOP and inform the owner.

## 6. PROTECTED FILES AND DATA

Never expose, modify, delete, commit or upload:
- .env files, API keys and tokens
- Firebase service account credentials
- .env.backup files
- Python virtual environments
- pycache and compiled Python files
- ChromaDB persistent data
- Firestore production data
- Patient data and database backups

Never print secrets in terminal output.
Do not change dependencies, lockfiles, database schemas
or environment configuration without approval.

## 7. MEDICAL SAFETY

Never diagnose or prescribe medication.
Never fabricate laboratory results or reference ranges.
Never present unverified information as verified.
Never delay emergency care with unnecessary questions.
Direct emergency warning signs to immediate professional care.
Clearly distinguish verified information, AI explanations,
missing evidence and human-review requirements.

## 8. DEVELOPMENT WORKFLOW

For every coding task:
1. Understand the exact request.
2. Check branch and git status.
3. Inspect relevant files.
4. Identify the smallest safe change.
5. Explain affected files and proposed changes.
6. Obtain approval when required.
7. Make only approved changes.
8. Run appropriate tests.
9. Report exact results and remaining risks.

Prefer small, reversible changes.
Never hide test failures.
A successful build alone does not prove application integration.

## 9. FRONTEND AND BACKEND

Use the configured frontend API client.
Do not hardcode production credentials or private endpoints.
Check environment configuration and CORS when investigating
connection problems.
Do not claim integration success without a real frontend
request receiving and handling a valid backend response.

## 10. BRAND

Approved colours:
- Deep Medical Navy: #12304A
- Healthcare Teal: #0D9488
- Clinical Mist: #EAF4F5
- Pure White: #FFFFFF
- Clinical Amber: #D97706

The interface must be professional, accessible, responsive,
and available in Hausa and English.

## 11. COMMUNICATION

Use clear, concise and practical instructions.
Do not invent files, credentials, test results or behaviour.
Do not assume permission from silence.
The project owner has final authority.

Protect existing progress while building M-CPA into a safe,
reliable and maintainable platform.
