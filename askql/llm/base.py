from __future__ import annotations

import json
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from ..errors import LLMError
from ..schema import Schema


@dataclass
class Prompt:
    system: str
    messages: list[dict]  # [{"role": "user"|"assistant", "content": str}]
    question: str = ""
    schema: Schema | None = None  # used by the offline provider only


class BaseLLM(ABC):
    name = "llm"

    @abstractmethod
    def generate(self, prompt: Prompt) -> str:
        """Return the raw model text (containing a fenced query block)."""


def post_json(url: str, headers: dict, payload: dict, timeout: int = 60) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        raise LLMError(f"LLM API returned HTTP {e.code}: {detail}") from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise LLMError(f"Could not reach the LLM API: {e}") from e
