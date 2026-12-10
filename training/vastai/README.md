# LCA model suite: QLoRA training on Vast.ai

Four specialized fine-tunes of `qwen2.5-coder:1.5b` (Hugging Face `Qwen/Qwen2.5-Coder-1.5B-Instruct`),
each exported as one Q4_K_M GGUF (about 1 GB) and released to the pod's Ollama under its own name:

| name | job | config |
| --- | --- | --- |
| `lca-tech` | technical Q&A: explain code, errors, logs, APIs | `configs/lca-tech.yml` |
| `lca-pro` | write and edit code (SEARCH/REPLACE or whole files) | `configs/lca-pro.yml` |
| `lca-core-reasoner` | plan and debug step by step | `configs/lca-core-reasoner.yml` |
| `lca-exec` | shell, git and tool commands, short and exact | `configs/lca-exec.yml` |

**Training never runs on the LCA host** (i3-6006U, 8 GB, no CUDA): `run.sh` refuses to start
without an NVIDIA GPU. Everything below marked *Vast.ai* runs on a rented GPU; the rest runs on
the operator's PC in WSL. No keys live in this folder: the Vast.ai CLI key is the operator's
`VAST_API_KEY` environment variable, entered by the operator only.

Host limits (CLAUDE.md) still hold for the result: base 1.5b (or 0.5b as a fallback) only, Q4,
at most 2 GiB. `scripts/model_refresh.py` refuses anything else, and the pod loads one model at a
time (`OLLAMA_MAX_LOADED_MODELS=1`, `LCA_CHAT_CONCURRENCY=1`), so four models cost disk, not RAM.

## 1. Rent a GPU (operator's PC, WSL)

One 16-24 GB GPU is plenty for a 1.5B QLoRA (a run is usually well under an hour).

```bash
python3 -m pip install --user vastai
vastai set api-key "$VAST_API_KEY"          # the key comes from your shell, never from a file in the repo
vastai search offers 'num_gpus=1 gpu_ram>=16 reliability>0.98 cuda_vers>=12.1 disk_space>=60 inet_down>=200' -o 'dph'
vastai create instance <OFFER_ID> --image axolotlai/axolotl:main-latest --disk 60 --ssh --direct
vastai show instances                        # wait for "running"
vastai ssh-url <INSTANCE_ID>                 # prints ssh://root@<HOST>:<PORT>
```

## 2. Prepare the data (operator's PC)

Export the consented, curated examples from the node (`docs/DATA_AND_TRAINING.md`), then split them
by job into one file per model. Each line is `{"messages": [{"role": "user", ...}, {"role": "assistant", ...}]}`.

```bash
mkdir -p ~/lca-train/data
curl -s "$LCA_URL/api/admin/dataset/export?fmt=messages&min_rating=4" -H "X-Auth-Token: $LCA_ADMIN_TOKEN" \
  -o ~/lca-train/lca_dataset.jsonl
# split by hand (or your own filter) into:
#   ~/lca-train/data/lca-tech.jsonl  lca-pro.jsonl  lca-core-reasoner.jsonl  lca-exec.jsonl
wc -l ~/lca-train/data/*.jsonl              # a few hundred good examples per model is a sensible start
```

The data is user chats: it stays out of Git (`.gitignore` here) and is deleted with the instance in step 6.

## 3. Copy configs and data to the instance (operator's PC)

```bash
HOST=<HOST>; PORT=<PORT>                     # from `vastai ssh-url`
scp -P "$PORT" -r ~/9nammon-git/training/vastai "root@$HOST:/workspace/"
scp -P "$PORT" ~/lca-train/data/*.jsonl "root@$HOST:/workspace/vastai/data/"
```

(`ssh -p "$PORT" "root@$HOST" mkdir -p /workspace/vastai/data` first if scp complains.)

## 4. Train and export (*Vast.ai*)

```bash
ssh -p "$PORT" "root@$HOST"
cd /workspace/vastai
bash run.sh lca-tech                         # then lca-pro, lca-core-reasoner, lca-exec
ls -l out/*-q4_k_m.gguf                      # one per model, about 1 GB each; run.sh printed the sha256
```

`run.sh` does: `axolotl preprocess` -> `axolotl train` (QLoRA, 4-bit base) -> `axolotl merge-lora` ->
llama.cpp `convert_hf_to_gguf.py` (f16) -> `llama-quantize ... Q4_K_M` -> checks GGUF magic and
the 2 GiB limit -> `sha256sum`.

Fallback base: to build a 0.5b variant, set `base_model: Qwen/Qwen2.5-Coder-0.5B-Instruct` in the
config and release it with `--base qwen2.5-coder:0.5b` in step 5. Never use 3B, 7B or larger.

## 5. Bring the GGUF home and release it (operator's PC, WSL)

One inbox folder per model, so the weekly job of one never picks up another's file:

```bash
mkdir -p ~/lca-models/{lca-tech,lca-pro,lca-core-reasoner,lca-exec}
for m in lca-tech lca-pro lca-core-reasoner lca-exec; do
  scp -P "$PORT" "root@$HOST:/workspace/vastai/out/$m-*-q4_k_m.gguf" ~/lca-models/$m/
done
sha256sum ~/lca-models/*/*.gguf               # must match what run.sh printed

cd ~/9nammon-git
python3 scripts/model_refresh.py check ~/lca-models/lca-tech/<FILE>.gguf --base qwen2.5-coder:1.5b
python3 scripts/model_refresh.py weekly --name lca-tech --inbox ~/lca-models/lca-tech --base qwen2.5-coder:1.5b          # dry run
python3 scripts/model_refresh.py weekly --name lca-tech --inbox ~/lca-models/lca-tech --base qwen2.5-coder:1.5b --apply  # release
```

Repeat with `--name lca-pro`, `lca-core-reasoner`, `lca-exec`. Each release imports the GGUF into
the pod's Ollama as `<name>:<date>-<sha8>`, smoke-tests it, points `<name>:latest` at it and adds
it to `deploy/core/data/data/models.json`; the gateway offers it on the next request, no restart.
Undo one model: `python3 scripts/model_refresh.py rollback --name lca-tech --apply`;
withdraw it: `python3 scripts/model_refresh.py off --name lca-tech --apply`.

Weekly cron (Wednesday 15:00 Asia/Bangkok), one line for all four:

```cron
0 15 * * 3 cd ~/9nammon-git && for m in lca-tech lca-pro lca-core-reasoner lca-exec; do python3 scripts/model_refresh.py weekly --name $m --inbox ~/lca-models/$m --base qwen2.5-coder:1.5b --apply; done >> ~/lca-model.log 2>&1
```

## 6. Stop paying (operator's PC)

```bash
vastai destroy instance <INSTANCE_ID>        # deletes the disk, including the copied data
vastai show instances                        # nothing left running
```

## How the gateway uses them

`/api/whoami` lists every released model with its label (LCA Tech, LCA Pro, ...). A chat asks for
one by name (`"model": "lca-tech"` or `"lca-tech:latest"`). A suite name that is not released yet,
a model that does not fit free RAM, or a fine-tune that fails at once is answered by the default
(or the small stock model when RAM is short) instead of an error. The reply always names the model
that answered (`model`) and, when it differs, `requested_model` and `model_fallback`
(`not_offered`, `low_ram`, `model_failed`); the hub shows that under the answer. Any other name
(`qwen2.5-coder:7b` and larger included) is still refused with 400 `model_not_allowed`.

## สรุปภาษาไทย

เทรนบน GPU ที่เช่าจาก Vast.ai เท่านั้น (เครื่อง LCA ไม่มี CUDA และ `run.sh` จะไม่ยอมรันถ้าไม่มี GPU)
1. เช่าเครื่อง: `vastai set api-key "$VAST_API_KEY"` แล้ว `vastai create instance ... --image axolotlai/axolotl:main-latest`
2. แยก dataset เป็นไฟล์ละโมเดล `data/<name>.jsonl` (ห้าม commit ข้อมูลผู้ใช้)
3. `scp` โฟลเดอร์นี้และข้อมูลขึ้นเครื่อง แล้ว `bash run.sh lca-tech` (ทำทีละโมเดล) ได้ GGUF แบบ Q4_K_M ประมาณ 1 GB
4. ดึงไฟล์กลับมาไว้ `~/lca-models/<name>/` แล้วปล่อยด้วย
   `python3 scripts/model_refresh.py weekly --name <name> --inbox ~/lca-models/<name> --base qwen2.5-coder:1.5b --apply`
5. `vastai destroy instance <INSTANCE_ID>` เพื่อหยุดค่าใช้จ่ายและลบข้อมูลบนเครื่องเช่า
