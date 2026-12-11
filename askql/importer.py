"""Load a CSV (or Excel, if pandas+openpyxl are installed) file into SQLite so it
can be queried offline."""
from __future__ import annotations

import csv
import re
import sqlite3
from pathlib import Path


def _slug(name: str, fallback: str) -> str:
    s = re.sub(r"[^0-9a-zA-Z]+", "_", name.strip()).strip("_").lower()
    if not s:
        s = fallback
    if s[0].isdigit():
        s = f"_{s}"
    return s


def _unique(names: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for i, n in enumerate(names):
        base = _slug(n, f"col{i + 1}")
        seen[base] = seen.get(base, 0) + 1
        out.append(base if seen[base] == 1 else f"{base}_{seen[base]}")
    return out


def _infer(values: list[str]) -> str:
    vals = [v for v in values if v not in ("", None)]
    if not vals:
        return "TEXT"
    for typ, conv in (("INTEGER", int), ("REAL", float)):
        try:
            for v in vals:
                conv(v.replace(",", "") if typ == "REAL" else v)
            return typ
        except ValueError:
            continue
    return "TEXT"


def _convert(v, typ: str):
    if v in ("", None):
        return None
    if typ == "INTEGER":
        return int(v)
    if typ == "REAL":
        return float(v.replace(",", ""))
    return v


def _read_rows(path: Path) -> tuple[list[str], list[list[str]]]:
    if path.suffix.lower() in {".xlsx", ".xls"}:
        try:
            import pandas as pd

            df = pd.read_excel(path, dtype=str).fillna("")
        except ImportError as e:  # pragma: no cover
            raise RuntimeError("Excel import needs pandas and openpyxl. Or export the sheet to CSV.") from e
        return [str(c) for c in df.columns], df.values.tolist()
    with open(path, newline="", encoding="utf-8-sig") as f:
        sample = f.read(4096)
        f.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        reader = csv.reader(f, dialect)
        header = next(reader, None)
        if not header:
            raise ValueError("File is empty.")
        return header, [r for r in reader if any(c.strip() for c in r)]


def import_file(path: str, db_path: str, table: str | None = None, replace: bool = False) -> tuple[str, int]:
    """Import into SQLite. Returns (table_name, row_count)."""
    src = Path(path)
    if not src.exists():
        raise FileNotFoundError(path)
    header, rows = _read_rows(src)
    cols = _unique(header)
    width = len(cols)
    rows = [(r + [""] * width)[:width] for r in rows]  # tolerate ragged rows
    types = [_infer([r[i] for r in rows]) for i in range(width)]
    table = _slug(table or src.stem, "data")

    conn = sqlite3.connect(db_path)
    try:
        exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        if exists and not replace:
            raise FileExistsError(f"Table {table!r} already exists (use --replace).")
        if exists:
            conn.execute(f'DROP TABLE "{table}"')
        ddl = ", ".join(f'"{c}" {t}' for c, t in zip(cols, types))
        conn.execute(f'CREATE TABLE "{table}" ({ddl})')
        conn.executemany(
            f'INSERT INTO "{table}" VALUES ({",".join("?" * width)})',
            ([_convert(v, t) for v, t in zip(r, types)] for r in rows),
        )
        conn.commit()
    finally:
        conn.close()
    return table, len(rows)
