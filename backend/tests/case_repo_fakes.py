"""Fakes for repository isolation/retention tests. Not a test module.

In-memory only: no Firestore, no Firebase credentials, no network.
"""
import copy
from datetime import datetime, timedelta, timezone

from app.cases.repository import record_to_document
from app.cases.schemas import (
    CaseLanguage, CaseRecord, EscalationTrigger, RetentionMetadata,
)
from app.cases.status import CaseStatus
from app.core.project_guard import ENV_ALLOWED_PROJECT, ENV_ENVIRONMENT

UTC = timezone.utc
NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
CREATED = NOW - timedelta(days=60)
OWNER = "owner-uid-AAA"
OTHER = "other-uid-BBB"
DEV = "dev-project-test"
PROD = "prod-project-SECRET"
GOOD_ENV = {ENV_ENVIRONMENT: "development", ENV_ALLOWED_PROJECT: DEV}


def make_record(char="a", expires=datetime(2099, 1, 1, 12, 0, tzinfo=UTC), owner=OWNER):
    if expires is None:
        retention = RetentionMetadata()
    else:
        retention = RetentionMetadata(
            policy_approved=True, policy_version="r-test", expires_at=expires
        )
    return CaseRecord(
        case_id=char * 32, owner_uid=owner, status=CaseStatus.SUBMITTED,
        emergency_flag=False, language=CaseLanguage.ENGLISH,
        trigger=EscalationTrigger.USER_REQUESTED, question_text="fake question",
        consent={"given": True, "version": "test-consent", "recorded_at": CREATED},
        retention=retention, created_at=CREATED, updated_at=CREATED,
    )


class Snap:
    def __init__(self, doc_id, data):
        self.id, self._data = doc_id, data

    @property
    def exists(self):
        return self._data is not None

    def to_dict(self):
        return None if self._data is None else copy.deepcopy(self._data)


class Doc:
    def __init__(self, client, collection_name, doc_id):
        self.c, self.collection_name, self.id = client, collection_name, doc_id

    @property
    def store(self):
        return self.c.collection_store(self.collection_name)

    def create(self, data):
        self.store[self.id] = copy.deepcopy(data)

    def get(self):
        return Snap(self.id, self.store.get(self.id))


class Coll:
    def __init__(self, client, collection_name, filters=(), max_items=None):
        self.c = client
        self.collection_name = collection_name
        self.filters, self.max = filters, max_items

    def document(self, doc_id):
        return Doc(self.c, self.collection_name, doc_id)

    def where(self, field, op, value):
        return Coll(self.c, self.collection_name, self.filters + ((field, value),), self.max)

    def limit(self, n):
        return Coll(self.c, self.collection_name, self.filters, n)

    def stream(self):
        rows = [
            Snap(i, d) for i, d in self.c.collection_store(self.collection_name).items()
            if all(d.get(f) == v for f, v in self.filters)
        ]
        return iter(rows[:self.max] if self.max is not None else rows)


class FakeBatch:
    def __init__(self, client):
        self._client = client
        self._writes = []

    def create(self, reference, data):
        self._writes.append((reference, copy.deepcopy(data)))

    def commit(self):
        store = self._client.store
        for reference, _ in self._writes:
            if reference.id in reference.store:
                raise AlreadyExists("exists")
        for reference, data in self._writes:
            reference.store[reference.id] = data

class Client:
    def __init__(self, project=DEV):
        self.project = project
        self.store = {}
        self.related = {}
        self.collection_calls = 0

    def collection_store(self, name):
        return self.store if name == "cases" else self.related.setdefault(name, {})

    def collection(self, name):
        self.collection_calls += 1
        return Coll(self, name)

    def put(self, record):
        self.store[record.case_id] = record_to_document(record)

    def batch(self):
        return FakeBatch(self)
