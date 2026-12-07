# Model & module inventory (compute node)

สถานะของเอกสาร: แต่ละข้อมีป้ายกำกับ
- **[repo]** ตรงกับโค้ดหรือไฟล์ตั้งค่าใน repo นี้ ตรวจได้
- **[operator]** ผู้ดูแลแจ้งมา (2026-12-07) ยังไม่มีในโค้ดและยังไม่ได้ตรวจจากเครื่องจริง
- **[ต้องยืนยัน]** ขัดกับ repo ตอนนี้ ต้องตัดสินใจก่อนใช้งาน

## 1. เครื่องประมวลผล

| | เครื่องที่ deploy อยู่ใน repo ตอนนี้ [repo] | เครื่องหลักตามแผนของผู้ดูแล [operator] |
|---|---|---|
| รุ่น | HP 14-bs043tx | เดสก์ท็อป |
| CPU | Intel Core i3-6006U | Intel Core i5-7400 (4 คอร์ / 4 เธรด) |
| RAM | 8 GB | 8 GB DDR4-2400 |
| ดิสก์ | (ไม่ระบุ) | HDD 1 TB (ใช้ได้ 932 GB) |
| ระบบ | Windows 10 + WSL2, pod ใน `deploy/core/compose.yml` | Windows, Ollama แบบ native |
| อ้างอิง | `CLAUDE.md` ข้อ 3, `deploy/core/wslconfig.example` | `docker-compose.yml` (stack เก่า), `docs/LCA_CORE.md` |

**[ต้องยืนยัน]** ถ้าจะย้ายเครื่องที่ให้บริการ `core.lcacode.com` ไปเป็น i5-7400 ต้องอัปเดต
`CLAUDE.md` ข้อ 3 และเลือกว่าจะรัน pod เดิมใน WSL2 บนเครื่องนั้น หรือใช้ Ollama แบบ native บน Windows
(ดู `docs/DEPLOYMENT_8GB_NODE.md` ข้อ 4)

## 2. โมเดล

- เอนจิน: Ollama, `127.0.0.1:11434` เท่านั้น ไม่เปิดออกนอกเครื่อง **[repo]**
- โมเดลที่ gateway ยอมรับ (`CHAT_MODELS` ใน `deploy/gateway/app_server.example.py`) **[repo]**
  1. `qwen2.5-coder:1.5b` ค่าเริ่มต้น (`app/resource_budget.py` ประมาณ ~1.0 GB)
  2. `qwen2.5-coder:0.5b` สำรองเมื่อ RAM เหลือน้อย (~0.6 GB)
- ห้ามดึง `qwen2.5-coder:7b` หรือใหญ่กว่าบนเครื่อง 8 GB **[repo]**
- ที่เก็บโมเดล `D:\ai_core\models\` (`OLLAMA_MODELS=D:\ai_core\models`) และ Modelfile ที่ปรับเอง **[operator]**
- **[ต้องยืนยัน]** ผู้ดูแลแจ้งชื่อ `qwen2.5:1.5b` และ `qwen2.5:0.5b` (รุ่นทั่วไป ไม่ใช่ `-coder`)
  ถ้าเครื่องให้บริการรันชื่อนี้ gateway จะตอบ `model_unavailable` ทุกคำขอ ต้องเลือกอย่างใดอย่างหนึ่ง
  - ใช้ชื่อตามที่ `ollama list` แสดงจริง แล้วแก้ `CHAT_MODELS`, `resource_budget.py` และ catalog ของ hub ใน PR เดียวกัน
  - หรือสร้างโมเดลจาก Modelfile ด้วยชื่อ `qwen2.5-coder:1.5b` / `:0.5b` ให้ตรงกับที่ gateway ใช้

## 3. โมดูลใน `D:\workspace\jarvis3\` [operator]

| ไฟล์ | หน้าที่ตามที่แจ้ง |
|---|---|
| `core.py` | router แยกประเภทคำสั่ง, cache, `trim_from_budget` ตัดบริบทให้พอดี RAM |
| `main.py` | จุดเริ่มเซอร์วิสและคิวงาน |
| `features_light.py` | ฟีเจอร์เสริมแบบประหยัดทรัพยากร |

ไฟล์ชุดนี้ **ไม่อยู่ใน repo** จึงยังไม่มีส่วนใดของ LCA เรียกใช้ ส่วนที่ทำหน้าที่ใกล้กันใน repo ตอนนี้:
- เลือกโมเดลตาม RAM: `app/resource_budget.py` (ไม่ดึงโมเดลเอง)
- จำกัดบริบทและความยาวคำตอบ: `CHAT_NUM_CTX = 8192`, `CHAT_MAX_TOKENS = 600` ใน gateway
- คิวและทีละคำขอ: `LCA_CHAT_CONCURRENCY` (ค่าเริ่มต้น 1) และคิว round robin ของ F4 (`lca_core/middleware.py`)

ถ้าจะเชื่อม jarvis3 เข้ากับ gateway ต้องมีโค้ดใน repo (หรือ repo แยกที่ session เข้าถึงได้) ก่อน
แล้วเลือกว่าจะแทนส่วนไหนข้างบน เพื่อไม่ให้มีตัวตัดบริบทหรือคิวซ้อนกันสองชั้น
