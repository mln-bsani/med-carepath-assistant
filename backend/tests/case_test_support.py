"""Shared fakes for the Stage 4.2 tests. Not a test module.

In-memory only: no Firestore, no Firebase credentials, no network.
All identifiers and text are fake.
"""

import copy
from datetime import datetime, timezone

from app.auth.tokens import AuthenticatedUser
from app.cases.repository import FirestoreCaseRepository
from app.cases.schemas import CaseCreateRequest
from app.cases.service import CaseServiceConfig

UTC = timezone.utc
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

READY_CONFIG = CaseServiceConfig(
    storage_enabled=True,
    consent_version="mcpa-consent-v1",
    retention_policy_version="test-retention-v1",
    consent_approved=True,
    retention_policy_approved=True,
    retention_days=30,
)
EMERGENCY_MARKER = "EMERGENCY-PHRASE-XYZ"
SECRET = "SECRET-FIRESTORE-DETAIL projects/x/databases/y"
QUESTION = "Fake question about preparing for a blood test."

USER_A = AuthenticatedUser(uid="uid-A-111", is_anonymous=False, email_verified=True)
USER_B = AuthenticatedUser(uid="uid-B-222", is_anonymous=False, email_verified=True)
USER_UNVERIFIED = AuthenticatedUser(uid="uid-U-333", is_anonymous=False, email_verified=False)
USER_ANON = AuthenticatedUser(uid="uid-N-444", is_anonymous=True, email_verified=False)
USER_ANON_VERIFIED = AuthenticatedUser(uid="uid-V-555", is_anonymous=True, email_verified=True)
TOKENS = {
    "tok-a": USER_A,
    "tok-b": USER_B,
    "tok-unverified": USER_UNVERIFIED,
    "tok-anon": USER_ANON,
    "tok-anon-verified": USER_ANON_VERIFIED,
}


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def fake_detector(text):
    return EMERGENCY_MARKER in text


def create_request(**overrides):
    data = {
        "question": QUESTION,
        "language": "en",
        "trigger": "user_requested",
        "consent": True,
        "consent_version": "mcpa-consent-v1",
    }
    data.update(overrides)
    return CaseCreateRequest(**data)


class AlreadyExists(Exception):
    """Named like google.api_core.exceptions.AlreadyExists on purpose."""


class FakeSnapshot:
    def __init__(self, doc_id, data):
        self.id = doc_id
        self._data = data

    @property
    def exists(self):
        return self._data is not None

    def to_dict(self):
        return None if self._data is None else copy.deepcopy(self._data)


class FakeDocument:
    def __init__(self, client, collection_name, doc_id):
        self._client = client
        self._collection_name = collection_name
        self._id = doc_id

    @property
    def store(self):
        return self._client.collection_store(self._collection_name)

    def create(self, data):
        self._client.touch()
        if self._id in self.store:
            raise AlreadyExists("exists")
        self.store[self._id] = copy.deepcopy(data)

    def get(self):
        self._client.touch()
        return FakeSnapshot(self._id, self.store.get(self._id))


class FakeBatch:
    def __init__(self, client):
        self._client = client
        self._writes = []

    def create(self, reference, data):
        self._writes.append((reference, copy.deepcopy(data)))

    def commit(self):
        self._client.touch()
        for reference, _ in self._writes:
            if reference._id in reference.store:
                raise AlreadyExists("exists")
        for reference, data in self._writes:
            reference.store[reference._id] = data


class FakeQuery:
    def __init__(self, client, collection_name, filters=(), max_items=None):
        self._client = client
        self._collection_name = collection_name
        self._filters = filters
        self._max = max_items

    def where(self, field, op, value):
        return FakeQuery(self._client, self._collection_name, self._filters + ((field, value),), self._max)

    def limit(self, count):
        return FakeQuery(self._client, self._collection_name, self._filters, count)

    def stream(self):
        self._client.touch()
        rows = [
            FakeSnapshot(doc_id, data)
            for doc_id, data in self._client.collection_store(self._collection_name).items()
            if all(data.get(f) == v for f, v in self._filters)
        ]
        return iter(rows[: self._max] if self._max is not None else rows)


class FakeCollection(FakeQuery):
    def document(self, doc_id):
        return FakeDocument(self._client, self._collection_name, doc_id)


class FakeClient:
    def __init__(self, fail_with=None):
        self.store = {}
        self.related = {}
        self.fail_with = fail_with
        self.calls = 0

    def collection_store(self, name):
        return self.store if name == "cases" else self.related.setdefault(name, {})

    def touch(self):
        self.calls += 1
        if self.fail_with is not None:
            raise self.fail_with

    def collection(self, name):
        self.touch()
        return FakeCollection(self, name)

    def batch(self):
        return FakeBatch(self)


def make_repository(client):
    return FirestoreCaseRepository.for_tests(client_factory=lambda: client)
