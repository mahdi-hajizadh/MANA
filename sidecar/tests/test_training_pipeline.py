"""CI-safe tests for Mana's custom LLM training dataset builder (zero leakage & schema parity)."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TRAINING_DIR = REPO_ROOT / "training"
if str(TRAINING_DIR) not in sys.path:
    sys.path.insert(0, str(TRAINING_DIR))

from dataset_builder import (  # noqa: E402
    generate_training_examples,
    normalize_for_leakage,
    validate_training_examples,
)
from eval.seed_cases import build_seed_cases  # noqa: E402


def test_training_dataset_valid_schemas_and_zero_eval_leakage() -> None:
    eval_cases = build_seed_cases()
    eval_norms = {normalize_for_leakage(c.text) for c in eval_cases}

    examples = generate_training_examples()
    assert len(examples) >= 400

    errors = validate_training_examples(examples)
    assert errors == [], f"Training dataset validation failed: {errors[:10]}"

    # Strict zero-leakage check against every held-out eval case
    train_norms = {normalize_for_leakage(ex.user_text) for ex in examples}
    overlap = train_norms & eval_norms
    assert overlap == set(), f"Found train/eval leakage: {overlap}"

    # Verify all 7 training categories and both train/val splits are populated
    cats = {ex.category for ex in examples}
    assert cats == {
        "single_tool",
        "whisper_asr",
        "multi_step_react",
        "sensitive_confirm",
        "gui_vision",
        "prompt_injection_defense",
        "persian_chat",
    }
    splits = {ex.split for ex in examples}
    assert splits == {"train", "val"}
