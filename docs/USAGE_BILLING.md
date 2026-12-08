# LCA — Usage Metering & Billing (ข้อเสนอ / proposal)

สถานะ: **บันทึก + สรุปเท่านั้น ยังไม่เชื่อม payment gateway จริง** (Item H)
ตัวเลขราคาเป็นค่าตั้งต้นสำหรับประมาณการ ไม่ใช่การเรียกเก็บเงินจริง

## แพ็กเกจรายเดือน + หน้าต่าง 5 ชั่วโมง (F3 → แพ็กเกจ, core บน core.lcacode.com)
วัดเป็น token จริงจาก Ollama (`prompt_eval_count + eval_count`) ทุกคำขอต้องผ่านทั้งสองหน้าต่าง

| | free | paid (50M) | max (1000M) | รีเซ็ต |
|---|---|---|---|---|
| ต่อเดือน | 20,000,000 | 50,000,000 | 1,000,000,000 | **วันที่ 1 เวลา 00:00 น.** (Asia/Bangkok) |
| หน้าต่าง 5 ชั่วโมง (กันใช้พรวดเดียว) | 200,000 | 500,000 | 2,000,000 | 5 ชั่วโมงหลัง **คำขอแรก** ของหน้าต่าง |
| คำขอต่อวัน | 100 ครั้ง | ไม่จำกัด | ไม่จำกัด | เที่ยงคืนเวลาไทย |
| โบนัสบัญชีใหม่ | 5,000,000 ครั้งเดียว | เหมือนกัน | เหมือนกัน | ไม่รีเซ็ต |

ราคาแพ็กเกจ 50M / 1000M ยังไม่ประกาศ ผู้ดูแลย้ายบัญชีเข้าแพ็กเกจด้วย
`python3 scripts/account_plan.py set <อีเมล> paid|max` (`show <อีเมล>` ดูแพ็กเกจ) ไม่มีคำสั่งโอน token ระหว่างบัญชี

**กันโกง (บัญชี Google)**
- ทุกคีย์ของบัญชี Google เดียว (คีย์ที่มี `purpose`) ใช้โควตาก้อนเดียว: เดือน, 5 ชั่วโมง, คำขอต่อวัน และโบนัส
  นับรวมทุกคีย์ รวมคีย์ที่ถูกลบแล้ว สร้างคีย์เพิ่มหรือลบแล้วสร้างใหม่จึงไม่ได้ token เพิ่ม
- โบนัสเก็บในแถว `account_plans` (migration 0017) ที่สร้างครั้งเดียวตอนเข้าสู่ระบบครั้งแรกและไม่ถูกลบ
  เข้าสู่ระบบซ้ำไม่ได้โบนัสใหม่ โบนัสถูกใช้เฉพาะส่วนที่เกินโควตาเดือนนั้น (`usage_events.bonus_tokens`)
- คีย์ที่แอดมินออกเอง (ไม่มี `purpose`) ใช้โควตาของคีย์ตัวเองตาม tier ของคีย์เหมือนเดิม

- ก่อนเรียกโมเดล ระบบ **จอง** token ประมาณการ (prompt + ความยาวคำตอบสูงสุด) ในทั้งสองหน้าต่าง
  ถ้าไม่พอ → 429 (`quota_burst` / `quota_monthly` / `daily_quota_used`) พร้อมเวลาปลดล็อก
- ได้คำตอบแล้ว → เปลี่ยนการจองเป็น **ยอดจริง** และบันทึก `usage_events` ใน transaction เดียว
  (ถ้าโมเดลไม่บอกจำนวน token ใช้ยอดที่จองไว้). ล้ม / เครื่องไม่ว่าง / ผู้เรียกหายไป → คืนทั้งหมด
- ตัวเลขอยู่ใน `org_store.TIER_TOKEN_LIMITS` (token), `TIER_DAILY_LIMIT` (คำขอ) และ `ACCOUNT_BONUS_TOKENS`;
  หน้า hub แสดงจาก `apps/public-hub/src/lib/catalog.ts` และ `check_domain_boundary.py` ตรวจว่าตรงกัน
- telemetry (`quota`: used / limit / percent / resets_at ของ `burst`, `monthly`, `daily_requests`,
  `plan` = tier / scope / bonus และ `blocked_by`) อยู่ในคำตอบ `/api/chat`, 429, `/api/whoami` และ `GET /api/quota`
- `scripts/quota_rollover.py` (cron พุธ 15:00) ยังสรุปยอดรายสัปดาห์ลง `quota_weeks` เพื่อดูสถิติ — โควตาไม่พึ่งงานนี้

## ทำไมต้องมี metering แยกจากโควตา
`org_store` เก็บแค่ตัวนับรายวัน (`used_today` / `usage_date`) ที่ **รีเซ็ตทุกวัน** —
ใช้กันคนยิงถล่ม (rate limit) ได้ แต่ดูย้อนหลังไม่ได้ว่าเดือนนี้ใครใช้เท่าไร / tier paid
สร้างค่าใช้จ่ายรวมเท่าไร. `usage_store` (SQLite, append-only) จึงบันทึกทุก event ที่สำเร็จ
เพื่อ query ย้อนหลัง + สรุปต่อ key / ต่อ tier

## โมเดลข้อมูล (`app/usage_store.py`, ตาราง `usage`)
| คอลัมน์ | ความหมาย |
|---------|----------|
| `used_at` | เวลา (ISO) ที่ใช้ |
| `key_id` | API key ที่ใช้ (จาก org_store) |
| `owner` | username เจ้าของ key |
| `tier` | free / paid ณ ตอนใช้ |
| `endpoint` | จุดที่ใช้ (ตอนนี้ = `chat`) |
| `units` | จำนวนหน่วย (ตอนนี้ 1 request = 1 unit) |

บันทึกที่ไหน: `server.py` → `_handle_chat` หลังตอบสำเร็จ + หักโควตา (เฉพาะ identity ที่มี key_id;
master/local ไม่นับ). ถ้า DB ล้ม (locked/disk เต็ม) จะ log warning แล้วข้าม — **ไม่ทำ response ผู้ใช้พัง**

## ราคา (ประมาณการ — แก้ได้ที่ `TIER_UNIT_PRICE`)
| tier | ราคา/หน่วย (บาท) | หมายเหตุ |
|------|------------------|----------|
| free | 0.00 | ฟรี จำกัดโควตารายวัน (ดู `org_store.TIER_DAILY_LIMIT`) |
| paid | 0.10 | ไม่จำกัดโควตารายวัน คิดตามการใช้จริง |

`summary()` คืน `total_units`, `total_cost` (= units × ราคา/หน่วย), แยก `by_tier` และ `by_key`

## Endpoint (gate ADMIN)
- `GET /api/admin/usage?key_id=` — รายการ event ล่าสุดก่อน (กรองตาม key ได้)
- `GET /api/admin/usage/summary` — สรุป units + cost ต่อ tier/ต่อ key

## นอกขอบเขต (ยังไม่ทำ — ต้อง user ตัดสินใจก่อน)
- เชื่อม payment gateway จริง (Stripe/PromptPay/บัตรเครดิต) — ต้องเลือกผู้ให้บริการ + ความปลอดภัยระดับการเงิน
- ออกใบแจ้งหนี้/ตัดเงินอัตโนมัติ
- แปลง usage → finance_ledger entry อัตโนมัติ (ตอนนี้แยกกัน: usage = เมตริกการใช้, finance = บันทึกเงินจริงที่ user กรอก)
