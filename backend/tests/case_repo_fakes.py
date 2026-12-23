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
    def __init__(self, client, doc_id):
        self.c, self.id = client, doc_id

    def create(self, data):
        self.c.store[self.id] = copy.deepcopy(data)

    def get(self):
        return Snap(self.id, self.c.store.get(self.id))


class Coll:
    def __init__(self, client, filters=(), max_items=None):
        self.c, self.filters, self.max = client, filters, max_items

    def document(self, doc_id):
        return Doc(self.c, doc_id)

    def where(self, field, op, value):
        return Coll(self.c, self.filters + ((field, value),), self.max)

    def limit(self, n):
        return Coll(self.c, self.filters, n)

    def stream(self):
        rows = [Snap(i, d) for i, d in self.c.store.items()
                if all(d.get(f) == v for f, v in self.filters)]
        return iter(rows[: self.max] if self.max is not None else rows)


class Client:
    def __init__(self, project=DEV):
        self.project = project
        self.store = {}
        self.collection_calls = 0

    def collection(self, name):
        self.collection_calls += 1
        return Coll(self)

    def put(self, record):
        self.store[record.case_id] = record_to_document(record)
