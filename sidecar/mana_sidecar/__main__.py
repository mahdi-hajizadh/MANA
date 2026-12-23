"""CLI entry point for the Mana v1.0 stdio JSON-RPC sidecar."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any

from .server import SidecarServer


def _load_config(path: str | None) -> dict[str, Any]:
    if not path:
        return {}
    cfg_path = Path(path)
    if not cfg_path.is_file():
        logging.warning("Config file not found: %s", cfg_path)
        return {}
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        logging.exception("Failed to read config file: %s", cfg_path)
        return {}


def _ensure_utf8_stdio() -> None:
    """Force UTF-8 stdio so Persian JSON-RPC never hits Windows cp1252."""
    for stream, err_mode in (
        (sys.stdin, "strict"),
        (sys.stdout, "strict"),
        (sys.stderr, "replace"),
    ):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors=err_mode)
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    # Configure logging strictly to stderr BEFORE importing/running anything else
    # so stdout remains 100% pure NDJSON JSON-RPC frames.
    parser = argparse.ArgumentParser(description="Mana v1.0 AI & speech sidecar")
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Run with deterministic mock STT/TTS/LLM providers (no GPU/network required)",
    )
    parser.add_argument(
        "--config",
        type=str,
        default=None,
        help="Optional path to a JSON configuration file",
    )
    parser.add_argument(
        "--log-level",
        type=str,
        default="INFO",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        help="Diagnostic log level written to stderr",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        stream=sys.stderr,
        level=getattr(logging, args.log_level),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        force=True,
    )

    config = _load_config(args.config)
    server = SidecarServer(mock=args.mock, config=config)
    return server.serve_forever()


if __name__ == "__main__":
    raise SystemExit(main())
