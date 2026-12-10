#!/usr/bin/env bash
# Train one LCA suite model with QLoRA and export it as a Q4_K_M GGUF.
# Runs ONLY on a rented Vast.ai GPU instance (see README.md), never on the LCA host:
# it refuses to start without an NVIDIA GPU.
#
#   cd /workspace/vastai && bash run.sh lca-tech
#
# Needs data/<name>.jsonl (chat "messages" lines). Writes out/<name>-<date>-q4_k_m.gguf and
# prints its sha256. No keys or tokens are read or written here.
set -euo pipefail

NAME="${1:-}"
case "$NAME" in
  lca-tech|lca-pro|lca-core-reasoner|lca-exec) ;;
  *) echo "usage: bash run.sh lca-tech|lca-pro|lca-core-reasoner|lca-exec" >&2; exit 2 ;;
esac
cd "$(dirname "$0")"

if ! command -v nvidia-smi >/dev/null 2>&1 || ! nvidia-smi -L 2>/dev/null | grep -q "GPU"; then
  echo "refusing: no NVIDIA GPU here. Train on the rented Vast.ai instance, never on the LCA host." >&2
  exit 3
fi
if [ ! -s "data/$NAME.jsonl" ]; then
  echo "missing data/$NAME.jsonl (see README.md, step 2)" >&2
  exit 2
fi

CFG="configs/$NAME.yml"
axolotl preprocess "$CFG"
axolotl train "$CFG"
axolotl merge-lora "$CFG" --lora-model-dir="out/$NAME"
MERGED="out/$NAME/merged"

# GGUF: llama.cpp's converter (only its gguf package, so the image's torch is left alone),
# then a CPU build of llama-quantize for Q4_K_M.
[ -d llama.cpp ] || git clone --depth 1 https://github.com/ggml-org/llama.cpp
python3 -m pip install -q ./llama.cpp/gguf-py sentencepiece protobuf
command -v cmake >/dev/null 2>&1 || python3 -m pip install -q cmake
if [ ! -x llama.cpp/build/bin/llama-quantize ]; then
  cmake -S llama.cpp -B llama.cpp/build -DGGML_CUDA=OFF -DLLAMA_CURL=OFF >/dev/null
  cmake --build llama.cpp/build --target llama-quantize -j "$(nproc)"
fi
python3 llama.cpp/convert_hf_to_gguf.py "$MERGED" --outtype f16 --outfile "out/$NAME-f16.gguf"
OUT="out/$NAME-$(date -u +%Y%m%d)-q4_k_m.gguf"
llama.cpp/build/bin/llama-quantize "out/$NAME-f16.gguf" "$OUT" Q4_K_M
rm -f "out/$NAME-f16.gguf"

# The same limits scripts/model_refresh.py checks on the PC: GGUF magic, at most 2 GiB.
SIZE=$(stat -c %s "$OUT")
if [ "$SIZE" -gt $((2 * 1024 * 1024 * 1024)) ] || [ "$(head -c 4 "$OUT")" != "GGUF" ]; then
  echo "refusing: $OUT is not a GGUF of at most 2 GiB ($SIZE bytes)" >&2
  exit 1
fi
sha256sum "$OUT"
echo "done: $OUT ($SIZE bytes). Copy it to ~/lca-models/$NAME/ on the operator's PC (README.md, step 5)."
