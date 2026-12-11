import json

import pytest

from askql import AskQLEngine
from askql.adapters.sqlite import SQLiteAdapter
from askql.auth import KeyStore, Principal
from askql.config import Settings
from askql.demo import create_demo_db
from askql.llm.base import BaseLLM, Prompt
from askql.llm.offline import OfflineLLM
from askql.policy import Policy
from askql.service import QueryService
from askql.store import Store


@pytest.fixture(scope="session")
def db_path(tmp_path_factory):
    return create_demo_db(str(tmp_path_factory.mktemp("db") / "demo.db"))


class ScriptedLLM(BaseLLM):
    name = "scripted"

    def __init__(self, replies):
        self.replies, self.prompts = list(replies), []

    def generate(self, prompt: Prompt) -> str:
        self.prompts.append(prompt)
        return self.replies.pop(0)


@pytest.fixture()
def make_service(db_path, tmp_path):
    def _make(llm=None, policy=None, **overrides):
        base = dict(database_url=f"sqlite:///{db_path}", audit_db=":memory:", auth_enabled=True,
                    keys_file=str(tmp_path / "keys.json"), policy_file=None, rate_limit_per_min=0)
        settings = Settings(**{**base, **overrides})
        engine = AskQLEngine(SQLiteAdapter(db_path), llm or OfflineLLM(), row_limit=settings.row_limit,
                                max_retries=settings.max_retries, query_timeout_s=settings.query_timeout_s)
        return QueryService(engine, settings, policy or Policy.default(), Store(":memory:"))
    return _make


def policy_from(tmp_path, data):
    p = tmp_path / "policy.json"
    p.write_text(json.dumps(data))
    return Policy.load(str(p))


ADMIN = Principal("root", "admin", "k0")
ANALYST = Principal("ann", "analyst", "k1")
VIEWER = Principal("vic", "viewer", "k2")
