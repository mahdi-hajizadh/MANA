# Mana Brain — Custom Persian Tool-Calling LLM Pipeline (QLoRA -> GGUF)

This directory contains the end-to-end pipeline to build Mana's own offline Persian LLM (**`mana-brain`**) tuned specifically for Mana's 40 OS/Vision/MCP tools, colloquial Persian commands, Whisper ASR error resilience, multi-turn ReAct loops, and Prompt Injection defense.

> **Hardware target:** Tested for **NVIDIA RTX 4060 (8 GB VRAM)** + 32 GB RAM.
> All virtual environments, HuggingFace caches, checkpoints, and GGUF artifacts are stored under `~/.local/share/mana/training/` (not inside the Git repository).

---

## Step-by-Step Workflow

### 1. Build & Seed the Training Dataset in PostgreSQL (`mana`)
Generates ~1,200+ validated Persian training conversations, strictly checks **0% overlap (zero leakage)** against `eval_cases`, saves them into `mana.training_examples`, and exports `train.jsonl` / `val.jsonl`:

```bash
python3 training/dataset_builder.py build
python3 training/dataset_builder.py stats
```

### 2. Set Up the Isolated Python 3.12 CUDA Environment (one-time)
```bash
bash training/setup_env.sh
```

### 3. Dry-Run Validation (fast check, no GPU training)
```bash
~/.local/share/mana/training/.venv/bin/python training/train_qlora.py --dry-run
```

### 4. Fine-Tune `mana-brain` with QLoRA on RTX 4060 (8 GB VRAM)
Default base model is `Qwen/Qwen2.5-3B-Instruct` (~4.8 GB VRAM during 4-bit QLoRA training, ~2.0 GB final `Q4_K_M` GGUF):

```bash
~/.local/share/mana/training/.venv/bin/python training/train_qlora.py \
  --base-model Qwen/Qwen2.5-3B-Instruct \
  --epochs 3 \
  --merge
```

*(For a stronger 7B–8B model on a 16–24 GB cloud GPU, pass `--base-model Qwen/Qwen2.5-7B-Instruct` or `--base-model Qwen/Qwen3-8B`.)*

### 5. Export to GGUF & Register in Ollama
```bash
bash training/export_gguf.sh
```

### 6. Measure Against the Held-Out Evaluation Set in PostgreSQL (`mana`)
Compare your custom `mana-brain` directly against the untuned base model on the 100 held-out `eval_cases`:

```bash
# Baseline untuned model
python3 sidecar/eval/runner.py run --name base-qwen2.5-3b --provider ollama --model qwen2.5:3b

# Your custom fine-tuned Mana model
python3 sidecar/eval/runner.py run --name mana-brain-v1 --provider ollama --model mana-brain

# Side-by-side comparison from PostgreSQL
python3 sidecar/eval/runner.py compare <base_run_id> <mana_run_id>
```
