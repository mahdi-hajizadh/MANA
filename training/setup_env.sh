#!/usr/bin/env bash
# Set up an isolated Python 3.12 CUDA QLoRA training environment for Mana Brain
# under ~/.local/share/mana/training/ (keeps the repo partition clean).

set -euo pipefail

TRAIN_HOME="${MANA_TRAIN_HOME:-$HOME/.local/share/mana/training}"
VENV_DIR="${TRAIN_HOME}/.venv"
HF_CACHE="${TRAIN_HOME}/hf_cache"

mkdir -p "${TRAIN_HOME}" "${HF_CACHE}" "${TRAIN_HOME}/data" "${TRAIN_HOME}/output"

if ! command -v uv >/dev/null 2>&1; then
  echo "[ERROR] uv not found in PATH. Install uv from https://docs.astral.sh/uv/" >&2
  exit 1
fi

echo "=== Setting up Mana QLoRA training venv (Python 3.12) in ${VENV_DIR} ==="
uv venv --clear --python 3.12 "${VENV_DIR}"

echo "=== Installing PyTorch (CUDA 12.x) + QLoRA stack ==="
uv pip install --python "${VENV_DIR}/bin/python" \
  "torch==2.6.0" "torchvision==0.21.0" \
  --index-url https://download.pytorch.org/whl/cu124

# Keep pinned CUDA 12.4 torch intact (do NOT --upgrade torch to PyPI cu13 wheels!)
uv pip install --python "${VENV_DIR}/bin/python" \
  --index-strategy unsafe-best-match \
  --extra-index-url https://download.pytorch.org/whl/cu124 \
  "torch==2.6.0+cu124" \
  "transformers>=4.48,<5.0" \
  "peft>=0.14" \
  "trl>=0.13,<0.16" \
  "bitsandbytes>=0.45" \
  "datasets>=3.0,<5.0" \
  "accelerate>=1.2" \
  "sentencepiece" \
  "protobuf" \
  "safetensors"

echo "=== Verifying CUDA visibility ==="
"${VENV_DIR}/bin/python" -c "
import torch, bitsandbytes, peft, trl, transformers
print('PyTorch:', torch.__version__, 'CUDA available:', torch.cuda.is_available())
if torch.cuda.is_available():
    print('GPU:', torch.cuda.get_device_name(0), f'{torch.cuda.get_device_properties(0).total_memory / 1e9:.2f} GB')
print('transformers:', transformers.__version__, 'peft:', peft.__version__, 'trl:', trl.__version__)
"

echo ""
echo "[OK] Training environment ready at ${VENV_DIR}"
echo "     HF cache dir: ${HF_CACHE}"
