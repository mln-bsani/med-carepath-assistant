# M-CPA — Gemini Agent Instructions

## 1. PROJECT IDENTITY

Project name: Med CarePath Assistant (M-CPA).

M-CPA is a bilingual Hausa and English healthcare navigation and
laboratory workflow assistance platform.

Its purpose is to help users understand healthcare services,
laboratory processes, verified health information and how to
navigate healthcare facilities.

M-CPA is NOT a diagnostic system and must NOT prescribe medication.

The project must prioritize:
1. Patient safety.
2. Evidence-based information.
3. Data privacy and security.
4. Reliability and transparency.
5. Low-cost, practical development.
6. Hausa and English accessibility.

## 2. CRITICAL WORKSPACE SAFETY RULES

The active development branch is cloud-test.

NEVER switch to main.
NEVER modify main.
NEVER merge into main.
NEVER push, commit, deploy or publish without explicit user approval.

Before any code modification:
- Check the current branch.
- Inspect git status.
- Inspect the relevant files.
- Understand existing implementation.
- Explain the proposed change and affected files.
- Wait for approval when the change is significant or outside an explicitly approved task.

Do not overwrite existing work.

Do not use destructive commands such as:
- git reset --hard
- git clean
- rm -rf
- git checkout to discard changes
- commands that delete or replace project directories

Never run broad automated refactoring without permission.

Never use git add . automatically.

## 3. PROTECTED FILES AND DATA

Never modify, delete, expose, commit or upload:

- .env files
- Firebase service account credentials
- API keys and tokens
- .env.backup files
- backend/.venv
- Python virtual environments
- pycache directories
- compiled Python files
- ChromaDB persistent data
- Firestore production data
- user or patient data
- database backups

Do not print secrets in terminal output.

Do not change dependencies, package versions, lockfiles,
database schemas or environment configuration without approval.

Generated files and temporary files must not be mistaken
for source code.

## 4. CURRENT ARCHITECTURE

### Backend
- Python 3.12
- FastAPI
- Firebase Admin SDK
- Firestore
- ChromaDB
- Google Gemini API
- Pydantic

### Frontend
- Next.js 16
- React 19
- TypeScript
- Firebase client integration
- Responsive bilingual interface

### Retrieval and AI flow

1. Safety and emergency screening.
2. Verified Firestore retrieval.
3. ChromaDB semantic retrieval when appropriate.
4. Gemini generation grounded in retrieved evidence.
5. Safe fallback when generation or retrieval fails.
6. Human-care guidance when reliable evidence is unavailable.

Firestore is the source of truth.
ChromaDB is a semantic search index, not the source of truth.

Only verified and active knowledge-base records should be
eligible for trusted retrieval.

Never invent medical facts, laboratory reference ranges,
hospital procedures or facility information.

Do not claim a human escalation ticket or notification was
created unless that feature has actually been implemented.

## 5. CURRENT DEVELOPMENT STATUS

### Phase 1 — Foundation
Implemented:
- Firebase and Firestore integration.
- Safety checker.
- Verified knowledge retrieval.
- FastAPI foundation.

### Phase 2 — Hybrid Intelligence
Implemented:
- Firestore-first retrieval.
- ChromaDB semantic retrieval.
- Gemini grounded generation.
- Hausa and English response support.
- Safety restrictions.
- Fallback behaviour.

The previous automated release audit passed 9 out of 9 tests.
This does not mean the system has completed clinical validation
or is production-ready.

### Phase 3 — Human Escalation
Planned:
- Case management.
- Human review.
- Referral routing.
- Emergency guidance.
- Escalation workflow.

### Phase 4 — Laboratory Workflow Intelligence
Planned:
- Hematology.
- Clinical chemistry.
- Microbiology.
- Histology.
- Sample workflow.
- Laboratory SOP library.
### Phase 5 — Facility Intelligence
Planned:
- Facility registry.
- Facility maps.
- Departments and services.
- Service availability.
- Geographic search.

### Phase 6 — Interoperability
Planned:
- FHIR integration.
- Laboratory Information Systems.
- Hospital Information Systems.

### Phase 7 — Quality, Security and Validation
Planned:
- Independent evaluation.
- Clinical safety review.
- Privacy assessment.
- Security testing.
- Monitoring.

### Phase 8 — Scale
Planned:
- More facilities.
- More languages.
- Mobile access.
- Partnerships.
- Controlled expansion.

Do not implement future phases prematurely.
Build incrementally and validate each phase.

## 6. MEDICAL SAFETY RULES

Never:
- Diagnose a patient.
- Prescribe medication.
- Recommend a treatment as a substitute for professional care.
- Fabricate laboratory results or reference ranges.
- Present unverified knowledge as verified.
- Delay emergency care with unnecessary questions.
- Claim clinical approval without documented evidence.

For emergency warning signs, direct users to immediate
professional or emergency care.

Clearly distinguish:
- Verified source information.
- AI-generated explanations.
- Missing information.
- Human-review requirements.

## 7. DEVELOPMENT WORKFLOW

For every task:

1. Understand the user's exact request.
2. Inspect relevant files before editing.
3. Identify the smallest safe change.
4. Explain the plan and affected files.
5. Obtain approval when required.
6. Make only the approved changes.
7. Run appropriate tests.
8. Report exact results and remaining risks.

Prefer small, reversible changes.

Do not rewrite entire files when a targeted edit is sufficient.

Do not assume a successful build means the application works.
Test actual API and frontend behaviour where possible.

If a test fails:
- Report the exact failure.
- Investigate its cause.
- Do not hide or suppress errors.
- Do not make unrelated changes.

## 8. FRONTEND AND BACKEND INTEGRATION

The frontend must communicate with the backend through
the configured API client.

Never hardcode production credentials or private endpoints.

Check environment configuration and CORS before diagnosing
connection failures.

A healthy backend endpoint does not prove that the frontend
can reach it through the Cloud Shell preview.

Do not claim integration is successful until an actual
frontend request receives and handles a valid API response.

## 9. BRAND AND USER EXPERIENCE

Use the approved M-CPA colours:

- Deep Medical Navy: #12304A
- Healthcare Teal: #0D9488
- Clinical Mist: #EAF4F5
- Pure White: #FFFFFF
- Clinical Amber: #D97706

Design direction:
- Professional healthcare interface.
- Clear typography.
- Accessible layouts.
- Responsive desktop and mobile experience.
- Hausa and English language support.
- Minimal unnecessary complexity.

## 10. COLLABORATION RULES

The project owner makes final decisions.

Do not assume permission from silence.

Do not claim that a feature is complete when it is only planned.

Do not invent files, test results, credentials or system behaviour.

When uncertain, inspect and explain before acting.

Prefer one focused task at a time.

The main objective is to protect existing progress while
building M-CPA into a reliable, safe and maintainable platform.
