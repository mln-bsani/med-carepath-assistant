import asyncio
import os
from pathlib import Path

from dotenv import load_dotenv
from google.genai import types

from app.ai.prompts import SYSTEM_PROMPT
from app.ai.schemas import QuestionRequest, CPAResponse
from app.safety.checker import (
    SafetyDecision,
    evaluate_intent,
    get_safety_message,
)
from app.search.firestore_search import search_firestore

load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=False)


# Initial phrase-based emergency screening.
EMERGENCY_PATTERNS = (
    "chest pain",
    "difficulty breathing",
    "trouble breathing",
    "shortness of breath",
    "cannot breathe",
    "can't breathe",
    "not breathing",
    "severe bleeding",
    "unconscious",
    "stroke symptoms",
    "seizure",
    "overdose",
    "poisoning",
    "ciwon kirji",
    "wahalar numfashi",
    "numfashi yana wahala",
    "numfashina yana wahala",
    "ba na iya numfashi",
    "jini yana zuba sosai",
    "ya suma",
    "sumewa",
    "shan guba",
)


def detect_emergency(question: str) -> bool:
    text = " ".join(question.lower().split())
    return any(pattern in text for pattern in EMERGENCY_PATTERNS)


def emergency_response() -> CPAResponse:
    return CPAResponse(
        status="needs_human",
        source="safety_guard",
        answer=(
            "Wannan na iya zama yanayin gaggawa. Ka nemi taimakon gaggawa "
            "a asibiti mafi kusa yanzu; kada ka jira amsar M-CPA.\n\n"
            "This may be a medical emergency. Seek emergency medical care "
            "at the nearest hospital now. Do not wait for an M-CPA response."
        ),
        verified=False,
        message="Potential emergency detected; immediate human assessment is required.",
        needs_human=True,
    )


def generate_grounded_answer(question: str, evidence: str) -> str:
    from app.vector.embeddings import embedding_service

    if not hasattr(embedding_service, "client"):
        embedding_service.init()

    model = os.getenv(
        "GEMINI_GENERATION_MODEL",
        "gemini-2.5-flash",
    )

    prompt = f"""
USER QUESTION:
{question}

VERIFIED KNOWLEDGE BASE EVIDENCE:
{evidence}

INSTRUCTIONS:
- Answer only with information explicitly supported by the evidence.
- Do not add medical facts, hospital policies, locations, or procedures
  that are not present in the evidence.
- Do not diagnose or prescribe medication, treatment, or dosage.
- Reply in the language used by the user where possible (Hausa or English).
- Preserve important English medical terms when explaining them in Hausa.
- If the evidence does not answer the question, say that clearly.
- Be concise, respectful, and easy to understand.
"""

    response = embedding_service.client.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            temperature=0.2,
        ),
    )

    answer = getattr(response, "text", None)
    if not isinstance(answer, str) or not answer.strip():
        raise RuntimeError("Gemini returned an empty response.")

    return answer.strip()


async def process_question(request: QuestionRequest) -> CPAResponse:
    question = request.question.strip()

    # 1. Emergency screening.
    if detect_emergency(question):
        return emergency_response()

    # 2. Diagnosis and prescription safety.
    safety_decision = evaluate_intent(question)

    if safety_decision != SafetyDecision.ALLOW:
        return CPAResponse(
            status="blocked",
            source="safety_guard",
            answer=get_safety_message(safety_decision),
            verified=False,
            message="Request restricted by M-CPA safety policy.",
            needs_human=True,
        )

    evidence = None
    source = None

    # 3. Firestore: primary source of verified knowledge.
    try:
        firestore_result = await search_firestore(question)
        if (
            firestore_result
            and firestore_result.get("verified") is True
            and firestore_result.get("active") is True
            and isinstance(firestore_result.get("content"), str)
            and firestore_result["content"].strip()
            and int(firestore_result.get("score", 0)) >= 4
        ):
            evidence = (
                f"Title: {firestore_result.get('title', '')}\n"
                f"Content: {firestore_result['content'].strip()}"
            )
            source = "firestore"

    except Exception as error:
        print("M-CPA FIRESTORE SEARCH ERROR:", type(error).__name__)

    # 4. ChromaDB: semantic fallback.
    if evidence is None:
        try:
            from app.vector.vector_search import vector_search_service

            vector_result = await asyncio.to_thread(
                vector_search_service.search,
                question,
            )

            if vector_result.get("status") == "found":
                for item in vector_result.get("results", []):
                    metadata = item.get("metadata") or {}
                    content = item.get("content")

                    if (
                        metadata.get("verified") is True
                        and metadata.get("active") is True
                        and isinstance(content, str)
                        and content.strip()
                    ):
                        evidence = (
                            f"Title: {metadata.get('title', '')}\n"
                            f"Content: {content.strip()}"
                        )
                        source = "vector"
                        break

        except Exception as error:
            print("M-CPA VECTOR SEARCH ERROR:", type(error).__name__)

    # 5. No verified evidence: do not invent an answer.
    if evidence is None:
        return CPAResponse(
            status="needs_human",
            source="system",
            answer=(
                "Ba a sami ingantaccen bayani da zai amsa wannan tambayar ba. "
                "Da fatan a tuntubi ma'aikacin lafiya ko sashen asibitin da ya dace.\n\n"
                "M-CPA could not find sufficient verified information. "
                "Please contact the appropriate healthcare professional or hospital department."
            ),
            verified=False,
            message="No sufficiently relevant verified knowledge was retrieved.",
            needs_human=True,
        )

    # 6. Gemini: generate an answer grounded in retrieved evidence.
    try:
        answer = await asyncio.to_thread(
            generate_grounded_answer,
            question,
            evidence,
        )

        return CPAResponse(
            status="success",
            source=source,
            answer=answer,
            verified=True,
            message="Generated from retrieved verified knowledge-base evidence.",
            needs_human=False,
        )

    except Exception as error:
        print("M-CPA GEMINI GENERATION ERROR:", type(error).__name__)

        # Safe fallback: return the retrieved evidence directly.
        return CPAResponse(
            status="success",
            source=source,
            answer=evidence,
            verified=True,
            message="AI generation unavailable; verified information returned directly.",
            needs_human=False,
        )
