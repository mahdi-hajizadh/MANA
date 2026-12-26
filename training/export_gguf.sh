#!/usr/bin/env bash
# Convert a merged HuggingFace Mana Brain checkpoint to quantized Q4_K_M GGUF
# and optionally register it as `mana-brain` in Ollama.

set -euo pipefail

TRAIN_HOME="${MANA_TRAIN_HOME:-$HOME/.local/share/mana/training}"
MERGED_DIR="${1:-${TRAIN_HOME}/output/mana-brain-merged}"
OUT_GGUF="${2:-${TRAIN_HOME}/output/mana-brain-q4_k_m.gguf}"
QUANT="${MANA_GGUF_QUANT:-Q4_K_M}"
LLAMA_CPP_DIR="${TRAIN_HOME}/llama.cpp"
VENV_PY="${TRAIN_HOME}/.venv/bin/python"
FP16_GGUF="${TRAIN_HOME}/output/mana-brain-f16.gguf"

if [[ ! -d "${MERGED_DIR}" ]]; then
  echo "[ERROR] Merged model directory not found: ${MERGED_DIR}" >&2
  echo "Run train_qlora.py --merge first." >&2
  exit 1
fi

if [[ ! -x "${VENV_PY}" ]]; then
  VENV_PY="$(command -v python3)"
fi

if [[ ! -d "${LLAMA_CPP_DIR}" ]]; then
  echo "=== Cloning llama.cpp into ${LLAMA_CPP_DIR} ==="
  git clone --depth 1 https://github.com/ggml-org/llama.cpp.git "${LLAMA_CPP_DIR}"
fi

if [[ ! -x "${LLAMA_CPP_DIR}/build/bin/llama-quantize" ]]; then
  echo "=== Building llama-quantize ==="
  cmake -S "${LLAMA_CPP_DIR}" -B "${LLAMA_CPP_DIR}/build" -DGGML_CUDA=OFF
  cmake --build "${LLAMA_CPP_DIR}/build" --target llama-quantize -j "$(nproc)"
fi

echo "=== Converting HF weights -> FP16 GGUF ==="
"${VENV_PY}" "${LLAMA_CPP_DIR}/convert_hf_to_gguf.py" \
  "${MERGED_DIR}" \
  --outfile "${FP16_GGUF}" \
  --outtype f16

echo "=== Quantizing FP16 GGUF -> ${QUANT} ==="
"${LLAMA_CPP_DIR}/build/bin/llama-quantize" "${FP16_GGUF}" "${OUT_GGUF}" "${QUANT}"
rm -f "${FP16_GGUF}"

ls -lh "${OUT_GGUF}"
echo "[OK] Custom GGUF ready: ${OUT_GGUF}"

if command -v ollama >/dev/null 2>&1; then
  ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  echo "=== Registering Ollama model 'mana-brain' ==="
  TMP_MODELFILE="$(mktemp)"
  sed "s|^FROM .*|FROM ${OUT_GGUF}|" "${ROOT}/training/Modelfile.mana" > "${TMP_MODELFILE}"
  ollama create mana-brain -f "${TMP_MODELFILE}"
  rm -f "${TMP_MODELFILE}"
  echo "[OK] Registered in Ollama! Test with: ollama run mana-brain"
else
  echo "[INFO] Ollama not installed yet. Install Ollama then run:"
  echo "       ollama create mana-brain -f training/Modelfile.mana"
fi
