# F5b: Google sign-in, account switching, API keys and credit

สถานะ: **PR 1 ทำแล้ว (รอ merge)** ผู้ดูแลยืนยันแนวทางเมื่อ 2026-12-07: core เป็นคนทำ OAuth (ทาง 1)
งานนี้แตะ Access Key auth และ Cloudflare Access จึงทำเป็น PR แยก และ merge เมื่อผู้ดูแลสั่งเท่านั้น

- **PR 1 (ทำแล้ว):** เข้าสู่ระบบด้วย Google (`/auth/google/start` → `/auth/google/callback` →
  `#/signin` พร้อมหน้า "โปรดรอสักครู่..."), สลับได้สูงสุด 5 บัญชีในเบราว์เซอร์เดียว,
  คีย์ต่อบัญชีสูงสุด 10 คีย์ (Web Chat / Terminal / Agent) สร้างและเพิกถอนเองได้ใน Console,
  migration `0015_accounts`, compose ส่ง `GOOGLE_*` เข้า core (ทาง A), bypass ใน `ZERO_TRUST.md`
- **PR 2 (ยังไม่ทำ):** wallet + ledger หักเครดิตตาม token, แพ็กเกจและประวัติการใช้ต่อคีย์,
  timeout + streaming ใน Web Chat
- **PR แยก (ยังไม่ทำ):** แยกฐานข้อมูลและการยืนยันตัวตนของผู้ดูแล (รหัส 6 หลักเลื่อนไปก่อน)

## 1. ของที่มีอยู่แล้ว

- `/auth/google` ใน gateway: แลก code กับ Google, เช็ค `email_verified`, ออก session ใหม่ทุกครั้ง
  แต่ redirect URI อนุญาตแค่ `localhost:8421` / `127.0.0.1:8421` จึงใช้ได้บนเครื่องเท่านั้น
- `app/google_auth.py` และ `org_store.create_or_update_google_user()` (คอลัมน์ `google_email`,
  migration 0012) มีแล้ว แต่ยังไม่มีใครเรียกใช้
- hub: ปุ่ม "เข้าสู่ระบบ" อ่านวิธีล็อกอินจาก `apps/public-hub/src/lib/signIn.ts`
  มีรายการ Google อยู่แล้วแต่ตั้ง `ready: false`

## 2. การล็อกอิน (ทาง 1)

1. hub เปิด `https://core.lcacode.com/auth/google/start` (ผ่าน `coreApi.ts`)
2. Google ส่งกลับมาที่ `https://core.lcacode.com/auth/google/callback`
3. core สร้างหรืออัปเดตบัญชีด้วย `create_or_update_google_user()` แล้ว redirect ไป
   `https://lcacode.com/#/signin?code=…` พร้อม**รหัสใช้ครั้งเดียว** (อายุ 60 วินาที)
4. hub แลกรหัสเป็น session token ด้วย `POST /api/account/session`
   token เก็บเป็น hash ใน DB มีวันหมดอายุ ส่งใน header `Authorization` เหมือน Access Key ไม่ใช้ cookie
5. ไม่มี client secret ใน hub; `GOOGLE_CLIENT_SECRET` อยู่ใน `.env` ของ core อ้างแค่ชื่อตัวแปร

## 3. สลับบัญชี

- hub เก็บ session ได้หลายบัญชีในเบราว์เซอร์ (เมนูบัญชี: เพิ่ม / สลับ / ออก) สลับแล้วหน้าไม่โหลดใหม่
- **โควตาและเครดิตเป็นของแต่ละบัญชี** การสลับบัญชีใช้โควตาของบัญชีที่สลับไป ไม่ได้รวมกัน
- ไม่สลับให้อัตโนมัติเมื่อโควตาหมด ข้อเสนอในสเปกต้นฉบับ ("สลับเมื่อบัญชีหลักติดโควตา") ทำให้คนเดียว
  เปิดหลายบัญชีฟรีแล้วใช้เกินโควตา free ได้ จึงให้ผู้ใช้เลือกเอง และหน้า 429 บอกเวลาปลดล็อกเหมือนเดิม
- กันการเปิดบัญชีฟรีจำนวนมาก: จำกัดการสร้างบัญชีต่อ IP ต่อวันใน gateway (ใช้ rate limiter เดิม)

## 4. API Key และเครดิต

- คีย์สำหรับ Terminal / แอปภายนอกคือ **Access Key `lca_f_` / `lca_p_`** แบบเดิม สร้างจากหน้า Console
  และผูกกับบัญชี Google (`lca_dev_` เป็น session ของการล็อกอินผู้พัฒนาด้วยกุญแจ F5 ไม่ใช่ API key)
- คีย์แสดงเต็มครั้งเดียวตอนสร้าง เก็บเป็น hash, ตั้งชื่อและวันหมดอายุได้, ยกเลิกได้ทันที
- เครดิต: 2 ตารางใหม่
  - `wallets(account_id, balance_satang INTEGER)` ยอดเป็นสตางค์ ไม่ใช้ทศนิยม
  - `ledger(id, account_id, delta_satang, reason, ref, idempotency_key UNIQUE, created_at)` เพิ่มได้อย่างเดียว
- หักเครดิตตอน **settle** ใน flow โควตา F3 ที่มีอยู่ (จองก่อนเรียกโมเดล, หักตามจำนวน token จริงใน
  transaction เดียวกับ `usage_events`, คืนเมื่อโมเดลล้ม) ใช้ได้ทั้งจาก Workspace และ Terminal
- เติมเครดิตช่วงแรกด้วย CLI ที่ผู้ดูแลรันเอง ระบบรับชำระเงินจริงเป็นงานถัดไป
- หน้า Console อ่านยอดคงเหลือและประวัติจาก `GET /api/account/wallet` (ผ่าน `coreApi.ts`)

## 5. งานของผู้ดูแล (ทำเองใน console ของบริการ)

1. Google Cloud Console: สร้าง OAuth client, เพิ่ม redirect URI `https://core.lcacode.com/auth/google/callback`
2. ใส่ `GOOGLE_CLIENT_SECRET` ใน `deploy/core/.env` (ไม่ส่งค่าในแชต)
3. Cloudflare Access: bypass `/auth/google/*` และ `/api/account/*` บน `core.lcacode.com`
4. หลัง deploy: `python3 scripts/check_edge.py` ต้องผ่านทุกข้อ

## 6. เกณฑ์เสร็จ

- unit test ของ store (wallet, ledger, idempotency, หักซ้ำไม่ได้, คืนเมื่อโมเดลล้ม)
- E2E ของ hub: ล็อกอิน (Google จำลอง), สลับบัญชี, สร้าง / ยกเลิกคีย์, ยอดเครดิตลดหลังแชต
- `check_domain_boundary.py`, `scan_secrets.py`, `smoke_core_image.sh` ผ่าน
