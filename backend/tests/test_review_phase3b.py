"""Phase 3B tests with an in-memory Firestore fake. No network."""

import copy
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from pydantic import ValidationError
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import reviewer as reviewer_auth
from app.cases import review_routes
from app.cases.repository import record_to_document
from app.cases.review import (
    ASSIGNMENTS, AUDIT, DECISIONS, FOLLOWUPS, RELATED_COLLECTIONS, WITHDRAWALS,
    DecisionRequest, PatientFollowupRequest, ReviewConflict, ReviewNotFound, ReviewStore,
)
from app.cases.review_retention import purge_expired
from app.cases.schemas import CaseRecord, ConsentRecord, RetentionMetadata
from app.cases.service import CaseServiceConfig

NOW = datetime.now(timezone.utc)
CASE = "a" * 32


class Snap:
    def __init__(self, ref):
        self.reference, self.id = ref, ref.id
        data = ref.store.get(ref.id)
        self.exists = data is not None
        self._data = copy.deepcopy(data)

    def to_dict(self):
        return self._data


class Ref:
    def __init__(self, store, doc_id):
        self.store, self.id = store, doc_id

    def get(self, transaction=None):
        return Snap(self)

    def delete(self):
        self.store.pop(self.id, None)


class Query:
    def __init__(self, store, filters=(), limit=None):
        self.store, self.filters, self.max = store, filters, limit

    def document(self, doc_id):
        return Ref(self.store, doc_id)

    def where(self, field, op, value):
        return Query(self.store, self.filters + ((field, op, value),), self.max)

    def limit(self, n):
        return Query(self.store, self.filters, n)

    def stream(self):
        ops = {"==": lambda a, b: a == b, "<=": lambda a, b: a is not None and a <= b}
        ids = [i for i, d in self.store.items()
               if all(ops[o](d.get(f), v) for f, o, v in self.filters)]
        return [Snap(Ref(self.store, i)) for i in ids[: self.max]]


class Client:
    def __init__(self):
        self.data = {}

    def collection(self, name):
        return Query(self.data.setdefault(name, {}))


class Txn:
    def __init__(self):
        self.writes = []

    def create(self, ref, data):
        assert ref.id not in ref.store
        self.writes.append(lambda: ref.store.__setitem__(ref.id, dict(data)))

    def update(self, ref, data):
        self.writes.append(lambda: ref.store[ref.id].update(data))


def run(client, work):
    txn = Txn()
    result = work(txn)
    for write in txn.writes:
        write()
    return result


def add_case(client, case_id=CASE, emergency=False, days=30):
    created = NOW - timedelta(days=1)
    record = CaseRecord(
        case_id=case_id, owner_uid="owner", status="submitted",
        emergency_flag=emergency, language="en", trigger="user_requested",
        question_text="private question",
        consent=ConsentRecord(given=True, version="v1", recorded_at=created),
        retention=RetentionMetadata(
            policy_approved=True, policy_version="r1", expires_at=NOW + timedelta(days=days)),
        created_at=created, updated_at=created,
    )
    client.data.setdefault("cases", {})[case_id] = record_to_document(record)


def make_setup():
    client = Client()
    add_case(client)
    return client, ReviewStore(lambda: client, lambda c: None, run)


def request(action="respond_and_close", status="under_review", text="Reviewed.", rid="r" * 32):
    return DecisionRequest(
        request_id=rid, action=action, expected_status=status,
        response_text=text, safety_attested=True,
    )


def api(store, verifier, config=None):
    app = FastAPI()
    for router in (review_routes.reviewer_router, review_routes.case_review_router, review_routes.consent_router):
        app.include_router(router)
    app.dependency_overrides[review_routes.get_review_store] = lambda: store
    from app.auth.tokens import AuthenticatedUser
    app.dependency_overrides[review_routes.require_verified_email] = lambda: AuthenticatedUser(
        uid="owner", is_anonymous=False, email_verified=True
    )
    app.dependency_overrides[review_routes.get_case_config] = lambda: config or CaseServiceConfig()
    app.dependency_overrides[reviewer_auth.get_revocation_verifier] = lambda: verifier
    return TestClient(app)


def claims(uid="rev", verified=True):
    return lambda token: {
        "uid": uid, "email_verified": verified, "firebase": {"sign_in_provider": "password"}}


AUTH = {"Authorization": "Bearer token"}


class ReviewPhase3BTests(unittest.TestCase):
    def setUp(self):
        self.client, self.store = make_setup()

    def test_assign_decide_audit_and_owner_view(self):
        self.assertEqual(self.store.assign(CASE, "rev")["status"], "under_review")
        self.store.assign(CASE, "rev")
        with self.assertRaises(ReviewConflict):
            self.store.assign(CASE, "other")
        self.assertEqual(self.store.decide(CASE, "rev", request())["status"], "closed")
        self.assertEqual(self.store.decide(CASE, "rev", request())["status"], "closed")
        self.assertEqual(len(self.client.data[DECISIONS]), 1)
        seen = self.store.followup(CASE, "owner")
        self.assertEqual(seen["responses"][0]["source"], "human_reviewer")
        self.assertNotIn("reviewer_uid", seen["responses"][0])
        self.assertEqual(
            [r["action"] for r in self.store.audit_history(CASE)],
            ["case_assigned", "respond_and_close"],
        )
        self.assertNotIn("private question", str(self.client.data[AUDIT]))

    def test_invalid_transitions(self):
        with self.assertRaises(ReviewConflict):
            self.store.decide(CASE, "rev", request(status="submitted"))
        self.store.assign(CASE, "rev")
        with self.assertRaises(ReviewConflict):
            self.store.decide(CASE, "rev", request(status="submitted"))
        self.store.decide(CASE, "rev", request())
        with self.assertRaises(ReviewConflict):
            self.store.decide(CASE, "rev", request(status="closed", rid="s" * 32))

    def test_owner_only(self):
        with self.assertRaises(ReviewNotFound):
            self.store.followup(CASE, "stranger")
        with self.assertRaises(ReviewNotFound):
            self.store.withdraw(CASE, "stranger")

    def test_withdrawal_blocks_processing(self):
        self.assertEqual(self.store.withdraw(CASE, "owner")["status"], "closed_no_review")
        self.store.withdraw(CASE, "owner")
        self.assertEqual(len(self.client.data[WITHDRAWALS]), 1)
        self.assertEqual(self.store.queue()["cases"], [])
        for call in (lambda: self.store.view(CASE, "rev"), lambda: self.store.assign(CASE, "rev")):
            with self.assertRaises(ReviewConflict):
                call()
        seen = self.store.followup(CASE, "owner")
        self.assertEqual(seen["consent_version"], "v1")
        self.assertTrue(seen["consent_withdrawn_at"])

    def test_emergency_first_and_flagged(self):
        add_case(self.client, "b" * 32, emergency=True)
        self.assertEqual(self.store.queue()["cases"][0]["case_id"], "b" * 32)
        self.assertTrue(self.store.followup("b" * 32, "owner")["emergency_flag"])

    def test_expired_hidden_and_purged(self):
        self.store.assign(CASE, "rev")
        later = NOW + timedelta(days=31)
        self.assertEqual(purge_expired(self.client, NOW, apply=True)[ASSIGNMENTS], 0)
        self.assertEqual(purge_expired(self.client, later)[ASSIGNMENTS], 1)
        self.assertTrue(self.client.data[ASSIGNMENTS])
        blocked = purge_expired(self.client, later, apply=True)
        self.assertEqual(blocked[ASSIGNMENTS], 0)
        self.assertTrue(blocked["more_may_remain"])
        self.assertTrue(self.client.data[ASSIGNMENTS])
        self.client.data["cases"].pop(CASE)
        purge_expired(self.client, later, apply=True)
        self.assertFalse(self.client.data[ASSIGNMENTS])
        self.assertFalse(self.client.data[AUDIT])
        add_case(self.client, "c" * 32, days=0)
        with self.assertRaises(ReviewNotFound):
            self.store.view("c" * 32, "rev")

    def test_bad_tokens(self):
        with patch.dict(os.environ, {"MCPA_REVIEWER_UID": "rev"}):
            for name in ("InvalidIdTokenError", "ExpiredIdTokenError", "RevokedIdTokenError"):
                with self.subTest(error=name):
                    def verifier(token, error_name=name):
                        raise type(error_name, (Exception,), {})()
                    self.assertEqual(
                        api(self.store, verifier).get("/api/v1/reviewer/cases", headers=AUTH).status_code,
                        401,
                    )

    def test_reviewer_gate(self):
        cases = [
            ("rev", "rev", True, 200),
            ("rev", "ordinary", True, 403),
            ("rev", "rev", False, 403),
            (None, "rev", True, 403),
            (" rev ", "rev", True, 403),
        ]
        for configured, uid, verified, expected in cases:
            with self.subTest(configured=configured, uid=uid, verified=verified):
                with patch.dict(os.environ, {}, clear=False):
                    if configured is None:
                        os.environ.pop("MCPA_REVIEWER_UID", None)
                    else:
                        os.environ["MCPA_REVIEWER_UID"] = configured
                    client = api(self.store, claims(uid, verified))
                    self.assertEqual(client.get("/api/v1/reviewer/cases").status_code, 401)
                    self.assertEqual(
                        client.get("/api/v1/reviewer/cases", headers=AUTH).status_code,
                        expected,
                    )

    def test_revocation_is_requested(self):
        from firebase_admin import auth
        seen = {}
        with patch("app.core.firebase.get_firebase_app", return_value=object()), patch.object(
            auth, "verify_id_token", side_effect=lambda token, **kw: seen.update(kw)
        ):
            reviewer_auth._verify_with_revocation("token")
        self.assertIs(seen["check_revoked"], True)

    def test_reviewer_http_assignment_and_decision_workflow(self):
        with patch.dict(os.environ, {"MCPA_REVIEWER_UID": "rev"}):
            http = api(self.store, claims())
            queue = http.get("/api/v1/reviewer/cases", headers=AUTH)
            self.assertEqual(queue.status_code, 200)
            assigned = http.post(f"/api/v1/reviewer/cases/{CASE}/assignment", headers=AUTH)
            self.assertEqual(assigned.status_code, 200)
            decision = http.post(
                f"/api/v1/reviewer/cases/{CASE}/decisions",
                headers=AUTH,
                json={
                    "request_id": "d" * 32,
                    "action": "request_information",
                    "expected_status": "under_review",
                    "response_text": "Please provide the test date.",
                    "safety_attested": True,
                },
            )
            self.assertEqual(decision.status_code, 200)
            self.assertEqual(decision.json()["status"], "awaiting_patient_info")
            detail = http.get(f"/api/v1/reviewer/cases/{CASE}", headers=AUTH)
            self.assertEqual(detail.status_code, 200)
            self.assertEqual(detail.json()["allowed_actions"], ["resume_review", "close"])
            audit = http.get(f"/api/v1/reviewer/cases/{CASE}/audit", headers=AUTH).json()
            self.assertTrue(any(
                event["action"] == "request_information" and event["safety_attested"] is True
                for event in audit
            ))

    def test_text_decisions_require_strict_safety_attestation(self):
        with self.assertRaises(ValidationError):
            DecisionRequest(
                request_id="v" * 32,
                action="request_information",
                expected_status="under_review",
                response_text="Please provide the date.",
            )
        with self.assertRaises(ValidationError):
            DecisionRequest(
                request_id="v" * 32,
                action="request_information",
                expected_status="under_review",
                response_text="Please provide the date.",
                safety_attested=1,
            )

    def test_patient_followup_closes_the_information_loop(self):
        self.store.assign(CASE, "rev")
        request_more = DecisionRequest(
            request_id="i" * 32,
            action="request_information",
            expected_status="under_review",
            response_text="Please provide the date of the test.",
            safety_attested=True,
        )
        self.assertEqual(self.store.decide(CASE, "rev", request_more)["status"], "awaiting_patient_info")
        patient_reply = PatientFollowupRequest(
            request_id="p" * 32,
            response_text="The test is scheduled for next Monday.",
        )
        self.assertEqual(self.store.submit_patient_followup(CASE, "owner", patient_reply)["status"], "under_review")
        self.assertEqual(self.store.submit_patient_followup(CASE, "owner", patient_reply)["status"], "under_review")
        self.assertEqual(len(self.client.data["case_patient_followups"]), 1)
        reviewer_view = self.store.view(CASE, "rev")
        self.assertTrue(any(
            row["source"] == "patient" and row["response_text"] == patient_reply.response_text
            for row in reviewer_view["responses"]
        ))
        self.assertIn(
            "patient_followup_submitted",
            [row["action"] for row in self.store.audit_history(CASE)],
        )

    def test_patient_followup_is_blocked_without_request_or_after_withdrawal(self):
        patient_reply = PatientFollowupRequest(request_id="p" * 32, response_text="More details.")
        with self.assertRaises(ReviewConflict):
            self.store.submit_patient_followup(CASE, "owner", patient_reply)
        self.store.assign(CASE, "rev")
        self.store.decide(CASE, "rev", DecisionRequest(
            request_id="i" * 32, action="request_information",
            expected_status="under_review", response_text="Please clarify.", safety_attested=True,
        ))
        self.store.withdraw(CASE, "owner")
        with self.assertRaises(ReviewConflict):
            self.store.submit_patient_followup(CASE, "owner", patient_reply)

    def test_patient_followup_http_route_owner_scope(self):
        self.store.assign(CASE, "rev")
        self.store.decide(CASE, "rev", DecisionRequest(
            request_id="i" * 32, action="request_information",
            expected_status="under_review", response_text="Please clarify.", safety_attested=True,
        ))
        http = api(self.store, claims())
        response = http.post(
            f"/api/v1/cases/{CASE}/followup",
            headers=AUTH,
            json={"request_id": "p" * 32, "response_text": "Here is the information."},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "under_review")
        self.assertEqual(self.store.followup(CASE, "owner")["responses"][-1]["source"], "patient")

    def test_retention_purges_every_phase3b_collection(self):
        self.store.assign(CASE, "rev")
        self.store.decide(CASE, "rev", DecisionRequest(
            request_id="i" * 32,
            action="request_information",
            expected_status="under_review",
            response_text="Please provide more information.",
            safety_attested=True,
        ))
        self.store.submit_patient_followup(
            CASE, "owner",
            PatientFollowupRequest(request_id="p" * 32, response_text="Here is the information."),
        )
        self.store.withdraw(CASE, "owner")
        self.client.data["cases"].pop(CASE)
        counts = purge_expired(self.client, NOW + timedelta(days=31), apply=True)
        self.assertEqual(set(counts), set(RELATED_COLLECTIONS) | {"more_may_remain"})
        self.assertFalse(counts["more_may_remain"])
        self.assertTrue(all(counts[name] > 0 for name in RELATED_COLLECTIONS))
        self.assertTrue(all(not self.client.data[name] for name in RELATED_COLLECTIONS))

    def test_consent_notice_closed_by_default(self):
        body = api(self.store, claims()).get("/api/v1/case-consent").json()
        self.assertEqual(
            body,
            {"accepting_cases": False, "version": None, "retention_days": None, "wording": None},
        )

    def test_consent_notice_rejects_a_configured_but_unmatched_copy_version(self):
        config = CaseServiceConfig(
            storage_enabled=True,
            consent_version="old-copy-version",
            retention_policy_version="retention-v1",
            consent_approved=True,
            retention_policy_approved=True,
            retention_days=45,
        )
        body = api(self.store, claims(), config=config).get("/api/v1/case-consent").json()
        self.assertEqual(
            body,
            {"accepting_cases": False, "version": None, "retention_days": None, "wording": None},
        )

    def test_consent_notice_discloses_exact_retention_period(self):
        config = CaseServiceConfig(
            storage_enabled=True,
            consent_version="mcpa-consent-v1",
            retention_policy_version="retention-v1",
            consent_approved=True,
            retention_policy_approved=True,
            retention_days=45,
        )
        body = api(self.store, claims(), config=config).get("/api/v1/case-consent").json()
        self.assertEqual(body["version"], "mcpa-consent-v1")
        self.assertEqual(body["retention_days"], 45)
        self.assertIn("45 days", body["wording"]["en"])
        self.assertIn("kwanaki 45", body["wording"]["ha"])


if __name__ == "__main__":
    unittest.main()
