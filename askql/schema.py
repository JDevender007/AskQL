"""Database-agnostic schema model that is rendered into the LLM prompt."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field


@dataclass
class Column:
    name: str
    type: str = ""
    primary_key: bool = False
    references: str | None = None  # "table.column"


@dataclass
class Table:
    name: str
    columns: list[Column] = field(default_factory=list)
    sample_rows: list[dict] = field(default_factory=list)
    # Low-cardinality text values per column (populated only when sample
    # rows are enabled): hugely improves LLM literal matching, e.g. status.
    value_hints: dict[str, list] = field(default_factory=dict)

    def render(self) -> str:
        cols = []
        for c in self.columns:
            parts = [c.name, c.type or "?"]
            if c.primary_key:
                parts.append("PK")
            if c.references:
                parts.append(f"FK->{c.references}")
            hints = self.value_hints.get(c.name)
            if hints:
                parts.append("values: " + "|".join(str(v)[:40] for v in hints))
            cols.append(" ".join(parts))
        out = f"{self.name} ({', '.join(cols)})"
        for row in self.sample_rows:
            out += f"\n    e.g. {row}"
        return out


@dataclass
class Schema:
    kind: str  # "sql" or "document"
    dialect: str  # sqlite, postgresql, mysql, mongodb, ...
    tables: list[Table] = field(default_factory=list)

    def table_names(self) -> list[str]:
        return [t.name for t in self.tables]

    def to_dict(self) -> dict:
        """JSON-serialisable schema (for `askql schema --json` / /schema?format=json)."""
        return asdict(self)

    def get(self, name: str) -> Table | None:
        for t in self.tables:
            if t.name.lower() == name.lower():
                return t
        return None

    def view(self, allowed_tables: set[str] | None = None, hidden_columns: set[str] = frozenset()) -> "Schema":
        """A copy limited to allowed tables with hidden columns removed."""
        tables = []
        for t in self.tables:
            if allowed_tables is not None and t.name.lower() not in allowed_tables:
                continue
            cols = [c for c in t.columns if c.name.lower() not in hidden_columns]
            rows = [{k: v for k, v in r.items() if k.lower() not in hidden_columns} for r in t.sample_rows]
            visible = {c.name for c in cols}
            hints = {k: v for k, v in t.value_hints.items()
                     if k in visible and k.lower() not in hidden_columns}
            tables.append(Table(t.name, cols, rows, hints))
        return Schema(self.kind, self.dialect, tables)

    def to_prompt(self, question: str | None = None, max_tables: int = 40) -> str:
        """Render the schema; for very large schemas keep the tables most
        relevant to the question (keyword overlap) so the prompt stays small."""
        tables = self.tables
        if question and len(tables) > max_tables:
            from .ml import tfidf_scores

            words = set(re.findall(r"[a-z0-9]+", question.lower()))
            docs = [
                " ".join([t.name.replace("_", " ")]
                         + [c.name.replace("_", " ") for c in t.columns]
                         + [str(v) for vals in t.value_hints.values() for v in vals])
                for t in tables
            ]
            sims = tfidf_scores(question, docs)

            def score(idx: int) -> float:
                bag = set(re.findall(r"[a-z0-9]+", tables[idx].name.lower()))
                for c in tables[idx].columns:
                    bag |= set(re.findall(r"[a-z0-9]+", c.name.lower()))
                return len(words & bag) + 3.0 * sims[idx]

            order = sorted(range(len(tables)), key=score, reverse=True)[:max_tables]
            tables = [tables[i] for i in order]
        label = "COLLECTION" if self.kind == "document" else "TABLE"
        return "\n".join(f"{label} {t.render()}" for t in tables)
