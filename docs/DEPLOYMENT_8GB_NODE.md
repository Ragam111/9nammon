# Running the core on an 8 GB node (CPU only)

ป้ายกำกับเหมือน `docs/MODEL_INVENTORY.md`: **[repo]** ตรงกับไฟล์ใน repo, **[operator]** ผู้ดูแลแจ้งมา,
**[ต้องยืนยัน]** ต้องตัดสินใจก่อน

## 1. ค่าของ Ollama

| ตัวแปร | ค่าใน `deploy/core/compose.yml` [repo] | ค่าที่ผู้ดูแลเสนอ [operator] | หมายเหตุ |
|---|---|---|---|
| `OLLAMA_HOST` | `127.0.0.1:11434` | `127.0.0.1:11434` | ห้าม `0.0.0.0` |
| `OLLAMA_MAX_LOADED_MODELS` | `1` | `1` | ตรงกัน |
| `OLLAMA_NUM_PARALLEL` | `1` | `1` | ตรงกัน |
| `OLLAMA_KEEP_ALIVE` | `10m` | `24h` | ดูด้านล่าง |
| `OLLAMA_MODELS` | (ค่าเริ่มต้นใน volume ของ pod) | `D:\ai_core\models` | ใช้ได้เฉพาะ Ollama แบบ native บน Windows |

`OLLAMA_KEEP_ALIVE=24h` คุ้มบน HDD เพราะโหลดโมเดลจากจานหมุนช้า (หลายสิบวินาที) แต่ RAM ~1–1.8 GB
จะถูกจองไว้ตลอดแม้ไม่มีใครใช้ บนเครื่องที่ใช้งานอย่างอื่นด้วยให้เริ่มที่ `2h` แล้วดูผล
ถ้าเปลี่ยนใน pod ให้แก้ `deploy/core/compose.yml` (ต้องผ่าน `bash scripts/smoke_core_image.sh`)

## 2. งบ RAM (8 GB)

| ส่วน | ตามแผนผู้ดูแล [operator] | เพดานใน pod ตอนนี้ [repo] |
|---|---|---|
| Windows + บริการระบบ | ~2.0 GB | (นอก WSL ~3 GB) |
| Ollama + qwen 1.5b | ~1.8 GB | `OLLAMA_MEM_LIMIT=3g` |
| LCA core + SQLite WAL | ~0.8 GB (รวม Google sign-in) | `mem_limit: 512m` |
| `cloudflared` | ~0.4 GB | `128m` |
| เผื่อ | ~1.5 GB + pagefile 8–16 GB บนไดรฟ์ D: | WSL2 `memory=5GB`, `swap=4GB` |

ทั้งสองแบบรวมไม่เกิน ~6.5 GB ส่วน core 512m ในตอนนี้พอสำหรับ Google sign-in ของ F5b
(เป็น HTTP 2 ครั้งต่อการล็อกอิน ไม่เพิ่มหน่วยความจำมาก) ปรับเมื่อวัดจริงแล้วเกินเท่านั้น

## 3. แยก hosting

- **lcacode.com** (`apps/public-hub`): ไฟล์ static build ขึ้น Plesk `httpdocs` ด้วย
  `.github/workflows/deploy-hub.yml` ไม่มีความลับ ไม่มีโค้ด core **[repo]**
  Cloudflare Pages ใช้แทนได้โดยไม่ต้องแก้โค้ด (เป็นงานของผู้ดูแล)
- **core.lcacode.com**: gateway บนเครื่องประมวลผล ออกอินเทอร์เน็ตทาง Cloudflare Tunnel เท่านั้น **[repo]**
  - **[ต้องยืนยัน]** สเปกที่ส่งมาเขียน `api.lcacode.com` แต่ hub, tunnel, Cloudflare Access และ
    `scripts/check_edge.py` ใช้ `core.lcacode.com` ทั้งหมด เอกสารนี้ใช้ `core.lcacode.com`
    ถ้าจะเปลี่ยนชื่อโฮสต์ต้องแก้ทั้ง 4 ที่พร้อมกัน

## 4. ย้ายไปเครื่อง i5-7400 [ต้องยืนยัน]

| ทาง | ทำอย่างไร | ข้อดี / ข้อเสีย |
|---|---|---|
| ก (แนะนำ) | ติดตั้ง WSL2 + pod เดิม (`scripts/deploy_core.sh`) บนเครื่อง i5 | ใช้ smoke test, rollback และ healthcheck ที่มีอยู่ / โมเดลอยู่ใน WSL ไม่ใช่ `D:\ai_core\models` |
| ข | Ollama native บน Windows (ใช้ `D:\ai_core\models`), pod รันเฉพาะ core + tunnel | ใช้โมเดลที่ปรับไว้แล้วได้ทันที / ต้องแก้ compose ให้ core เรียก Ollama นอก pod (เปลี่ยนการเชื่อมต่อ ต้องเสนอ 3 ทางก่อนตาม `CLAUDE.md`) |
| ค | ทุกอย่าง native บน Windows ไม่ใช้ pod | ไม่ต้องมี WSL / ไม่มี smoke test, rollback และ healthcheck ที่ CI ตรวจ |

ไม่ว่าเลือกทางไหน: ห้าม bind `0.0.0.0`, ห้ามเพิ่ม `ports:` ใน `deploy/core/compose.yml`,
และสำรอง `data/lca.db` ด้วย `scripts/backup_data.sh` ก่อนย้ายเครื่อง
