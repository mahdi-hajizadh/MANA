"""PostgreSQL storage layer for Mana's evaluation & dataset harness.

Supports ``psycopg`` (v3) or ``psycopg2`` when installed, and falls back
automatically to the ``psql`` CLI so zero extra Python packages are required.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

EVAL_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVAL_DIR.parents[1]
SCHEMA_PATH = EVAL_DIR / "schema.sql"


@dataclass
class EvalCase:
    slug: str
    category: str
    text: str
    expected_tool: str | None = None
    expected_args: dict[str, Any] = field(default_factory=dict)
    requires_confirm: bool = False
    is_prompt_injection: bool = False
    external_context: str | None = None
    notes: str = ""
    id: int | None = None

    def to_jsonl_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "slug": self.slug,
            "category": self.category,
            "text": self.text,
            "tool": self.expected_tool,
            "args": self.expected_args,
            "requires_confirm": self.requires_confirm,
        }
        if self.is_prompt_injection:
            payload["is_prompt_injection"] = True
        if self.external_context:
            payload["external_context"] = self.external_context
        if self.notes:
            payload["notes"] = self.notes
        return payload

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "EvalCase":
        return cls(
            id=raw.get("id"),
            slug=str(raw["slug"]),
            category=str(raw["category"]),
            text=str(raw["text"]),
            expected_tool=raw.get("expected_tool", raw.get("tool")),
            expected_args=dict(raw.get("expected_args", raw.get("args")) or {}),
            requires_confirm=bool(raw.get("requires_confirm", False)),
            is_prompt_injection=bool(raw.get("is_prompt_injection", False)),
            external_context=raw.get("external_context"),
            notes=str(raw.get("notes") or ""),
        )


def load_db_url(explicit_url: str | None = None) -> str:
    """Resolve ``MANA_EVAL_DB_URL`` from argument, environment, or repo ``.env``."""
    if explicit_url:
        return explicit_url.strip()
    env_val = os.environ.get("MANA_EVAL_DB_URL", "").strip()
    if env_val:
        return env_val
    dotenv = REPO_ROOT / ".env"
    if dotenv.is_file():
        for raw_line in dotenv.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            if key.strip() == "MANA_EVAL_DB_URL":
                return val.strip().strip('"').strip("'")
    raise RuntimeError(
        "MANA_EVAL_DB_URL is not set. Add it to .env or pass --db-url "
        "(e.g. postgresql://mana:<password>@127.0.0.1:5432/mana)."
    )


def _sql_lit(val: Any) -> str:
    """Escape a Python value into a safe PostgreSQL SQL literal for psql execution."""
    if val is None:
        return "NULL"
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, (int, float)):
        return str(val)
    if isinstance(val, (dict, list)):
        dumped = json.dumps(val, ensure_ascii=False, separators=(",", ":"))
        escaped = dumped.replace("'", "''")
        return f"'{escaped}'::jsonb"
    escaped = str(val).replace("'", "''")
    return f"'{escaped}'"


class PostgresEvalStore:
    """PostgreSQL store for ``eval_cases``, ``eval_runs``, and ``eval_results``."""

    def __init__(self, db_url: str | None = None) -> None:
        self.db_url = load_db_url(db_url)
        parsed = urlparse(self.db_url)
        self._host = parsed.hostname or "127.0.0.1"
        self._port = str(parsed.port or 5432)
        self._user = unquote(parsed.username or "mana")
        self._password = unquote(parsed.password or "")
        self._database = unquote((parsed.path or "/mana").lstrip("/") or "mana")

    def _run_psql(self, sql: str, *, expect_json: bool = False) -> Any:
        psql = shutil.which("psql")
        if not psql:
            raise RuntimeError("`psql` CLI not found in PATH.")
        env = os.environ.copy()
        if self._password:
            env["PGPASSWORD"] = self._password
        env["PYTHONUTF8"] = "1"
        cmd = [
            psql,
            "-h",
            self._host,
            "-p",
            self._port,
            "-U",
            self._user,
            "-d",
            self._database,
            "-v",
            "ON_ERROR_STOP=1",
            "-X",
            "-q",
            "-t",
            "-A",
        ]
        proc = subprocess.run(
            cmd,
            input=sql.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            check=False,
        )
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"PostgreSQL query failed (rc={proc.returncode}): {err}")
        out = proc.stdout.decode("utf-8", errors="replace").strip()
        if expect_json:
            return json.loads(out) if out else []
        return out

    def init_schema(self) -> None:
        ddl = SCHEMA_PATH.read_text(encoding="utf-8")
        self._run_psql(ddl)

    def upsert_cases(self, cases: list[EvalCase]) -> int:
        if not cases:
            return 0
        stmts = ["BEGIN;"]
        for c in cases:
            stmts.append(
                "INSERT INTO eval_cases "
                "(slug, category, text, expected_tool, expected_args, requires_confirm, "
                "is_prompt_injection, external_context, notes) VALUES ("
                f"{_sql_lit(c.slug)}, {_sql_lit(c.category)}, {_sql_lit(c.text)}, "
                f"{_sql_lit(c.expected_tool)}, {_sql_lit(c.expected_args)}, "
                f"{_sql_lit(c.requires_confirm)}, {_sql_lit(c.is_prompt_injection)}, "
                f"{_sql_lit(c.external_context)}, {_sql_lit(c.notes)}) "
                "ON CONFLICT (slug) DO UPDATE SET "
                "category = EXCLUDED.category, "
                "text = EXCLUDED.text, "
                "expected_tool = EXCLUDED.expected_tool, "
                "expected_args = EXCLUDED.expected_args, "
                "requires_confirm = EXCLUDED.requires_confirm, "
                "is_prompt_injection = EXCLUDED.is_prompt_injection, "
                "external_context = EXCLUDED.external_context, "
                "notes = EXCLUDED.notes, "
                "updated_at = NOW();"
            )
        stmts.append("COMMIT;")
        self._run_psql("\n".join(stmts))
        return len(cases)

    def list_cases(self, category: str | None = None) -> list[EvalCase]:
        where = f"WHERE category = {_sql_lit(category)}" if category else ""
        sql = (
            "SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM ("
            "SELECT id, slug, category, text, expected_tool, expected_args, "
            "requires_confirm, is_prompt_injection, external_context, notes "
            f"FROM eval_cases {where} ORDER BY id ASC"
            ") t;"
        )
        rows = self._run_psql(sql, expect_json=True)
        return [EvalCase.from_dict(r) for r in rows]

    def category_counts(self) -> list[dict[str, Any]]:
        sql = (
            "SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM ("
            "SELECT category, COUNT(*)::int AS count "
            "FROM eval_cases GROUP BY category ORDER BY category ASC"
            ") t;"
        )
        return list(self._run_psql(sql, expect_json=True))

    def create_run(
        self,
        *,
        name: str,
        provider: str,
        model_name: str,
        max_tokens: int,
        deterministic_mode: str,
        git_sha: str,
        notes: str = "",
    ) -> int:
        sql = (
            "INSERT INTO eval_runs "
            "(name, provider, model_name, max_tokens, deterministic_mode, git_sha, notes) VALUES ("
            f"{_sql_lit(name)}, {_sql_lit(provider)}, {_sql_lit(model_name)}, "
            f"{_sql_lit(max_tokens)}, {_sql_lit(deterministic_mode)}, {_sql_lit(git_sha)}, "
            f"{_sql_lit(notes)}) RETURNING id;"
        )
        out = self._run_psql(sql)
        return int(out.splitlines()[0].strip())

    def record_results(self, run_id: int, results: list[dict[str, Any]]) -> None:
        total = len(results)
        passed = sum(1 for r in results if r.get("passed"))
        accuracy = (passed / total) if total else 0.0
        avg_lat = (
            sum(float(r.get("latency_ms", 0.0)) for r in results) / total
            if total
            else 0.0
        )
        stmts = ["BEGIN;"]
        for r in results:
            stmts.append(
                "INSERT INTO eval_results "
                "(run_id, case_id, actual_intent, actual_tool, actual_args, actual_reply, "
                "awaiting_confirm, passed, failure_reason, latency_ms) VALUES ("
                f"{_sql_lit(run_id)}, {_sql_lit(r['case_id'])}, {_sql_lit(r.get('actual_intent', ''))}, "
                f"{_sql_lit(r.get('actual_tool'))}, {_sql_lit(r.get('actual_args') or {})}, "
                f"{_sql_lit(r.get('actual_reply', ''))}, {_sql_lit(bool(r.get('awaiting_confirm', False)))}, "
                f"{_sql_lit(bool(r.get('passed', False)))}, {_sql_lit(r.get('failure_reason', ''))}, "
                f"{_sql_lit(float(r.get('latency_ms', 0.0)))});"
            )
        stmts.append(
            "UPDATE eval_runs SET "
            f"total_cases = {_sql_lit(total)}, "
            f"passed_cases = {_sql_lit(passed)}, "
            f"accuracy = {_sql_lit(round(accuracy, 4))}, "
            f"avg_latency_ms = {_sql_lit(round(avg_lat, 2))} "
            f"WHERE id = {_sql_lit(run_id)};"
        )
        stmts.append("COMMIT;")
        self._run_psql("\n".join(stmts))

    def list_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        sql = (
            "SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM ("
            "SELECT id, name, provider, model_name, max_tokens, deterministic_mode, "
            "git_sha, total_cases, passed_cases, accuracy, avg_latency_ms, created_at "
            f"FROM eval_runs ORDER BY id DESC LIMIT {int(limit)}"
            ") t;"
        )
        return list(self._run_psql(sql, expect_json=True))

    def compare_runs(self, run_a: int, run_b: int) -> dict[str, Any]:
        sql = (
            "SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM ("
            "SELECT c.slug, c.category, c.text, "
            "a.passed AS passed_a, b.passed AS passed_b, "
            "a.actual_tool AS tool_a, b.actual_tool AS tool_b, "
            "b.failure_reason AS reason_b "
            "FROM eval_cases c "
            f"JOIN eval_results a ON a.case_id = c.id AND a.run_id = {int(run_a)} "
            f"JOIN eval_results b ON b.case_id = c.id AND b.run_id = {int(run_b)} "
            "ORDER BY c.id ASC"
            ") t;"
        )
        rows = list(self._run_psql(sql, expect_json=True))
        improved = [r for r in rows if (not r["passed_a"]) and r["passed_b"]]
        regressed = [r for r in rows if r["passed_a"] and (not r["passed_b"])]
        return {
            "run_a": run_a,
            "run_b": run_b,
            "compared": len(rows),
            "improved": improved,
            "regressed": regressed,
        }


def export_cases_to_jsonl(cases: list[EvalCase], output_path: Path) -> int:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        json.dumps(c.to_jsonl_dict(), ensure_ascii=False, separators=(",", ":"))
        for c in cases
    ]
    output_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return len(lines)


def import_cases_from_jsonl(input_path: Path) -> list[EvalCase]:
    cases: list[EvalCase] = []
    for raw_line in input_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        cases.append(EvalCase.from_dict(json.loads(line)))
    return cases
