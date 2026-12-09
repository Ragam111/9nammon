import { useState } from "react";
import {
  Accordion,
  Badge,
  Button,
  ButtonLink,
  Card,
  Input,
  Modal,
  Segmented,
  Select,
  Tabs,
  Textarea,
  ToastProvider,
  useToast,
} from "../ui";

// #/ui: every component in src/ui/ on one page, light and dark side by side, for review by eye
// and for the screenshot checks. Not linked from the navigation.

export function UiShowcase() {
  return (
    <ToastProvider>
      <main className="mx-auto max-w-6xl px-4 py-10">
        <h1 className="text-3xl">ชุด component ของ LCA</h1>
        <p className="mt-2 max-w-prose text-muted">
          ทุกชิ้นใน <code className="mono">src/ui/</code> ใช้สีและระยะจาก token เท่านั้น ด้านซ้ายคือโหมดสว่าง ด้านขวาคือโหมดมืด
        </p>
        <div className="mt-8 grid gap-6 lg:grid-cols-2">
          <Panel theme="light" />
          <Panel theme="dark" />
        </div>
      </main>
    </ToastProvider>
  );
}

function Panel({ theme }: { theme: "light" | "dark" }) {
  const notify = useToast();
  const [open, setOpen] = useState(false);
  const [plan, setPlan] = useState<"month" | "year">("month");
  const [tab, setTab] = useState("keys");
  const [text, setText] = useState("");
  const label = theme === "light" ? "สว่าง" : "มืด";

  return (
    <section data-theme={theme} aria-label={`โหมด${label}`} className="grid gap-6 rounded-lg bg-bg p-5 text-fg ring-1 ring-line">
      <h2 className="text-xl">โหมด{label}</h2>

      <Group title="ปุ่ม">
        <div className="flex flex-wrap gap-2">
          <Button>ส่ง</Button>
          <Button variant="secondary">ยกเลิก</Button>
          <Button variant="ghost">ดูเพิ่ม</Button>
          <Button variant="danger">ลบคีย์</Button>
          <Button disabled>ปิดอยู่</Button>
          <ButtonLink href="#/download" variant="secondary" size="sm">
            ลิงก์แบบปุ่ม
          </ButtonLink>
        </div>
      </Group>

      <Group title="สถานะ">
        <div className="flex flex-wrap gap-2">
          <Badge tone="ok" dot>
            เครื่องออนไลน์
          </Badge>
          <Badge tone="warn" dot>
            โควตาใกล้หมด
          </Badge>
          <Badge tone="bad" dot>
            ออฟไลน์
          </Badge>
          <Badge tone="accent">ฟรี</Badge>
          <Badge>qwen2.5-coder 1.5b</Badge>
        </div>
      </Group>

      <Group title="ช่องกรอก">
        <div className="grid gap-4">
          <Input label="อีเมล" placeholder="name@example.com" hint="ตัวอย่างช่องกรอกพร้อมคำอธิบาย" autoComplete="off" />
          <Input label="ชื่อคีย์" defaultValue="" error="ต้องใส่ชื่อคีย์" />
          <Select label="โมเดล" defaultValue="1.5b">
            <option value="1.5b">qwen2.5-coder 1.5b</option>
            <option value="0.5b">qwen2.5-coder 0.5b</option>
          </Select>
          <Textarea
            label="ข้อความ"
            placeholder="พิมพ์หลายบรรทัดแล้วช่องจะสูงขึ้นเอง"
            value={text}
            onChange={(e) => setText(e.target.value)}
            maxRows={6}
          />
        </div>
      </Group>

      <Group title="ตัวเลือก">
        <Segmented
          label="รอบการชำระ"
          value={plan}
          onChange={setPlan}
          options={[
            { value: "month", label: "รายเดือน" },
            { value: "year", label: "รายปี" },
          ]}
        />
      </Group>

      <Group title="แท็บ">
        <Tabs
          label="ส่วนของ Console"
          active={tab}
          onChange={setTab}
          tabs={[
            { id: "keys", label: "API Keys", panel: <p className="text-muted">รายการคีย์อยู่ตรงนี้</p> },
            { id: "usage", label: "การใช้งาน", panel: <p className="text-muted">กราฟการใช้งานอยู่ตรงนี้</p> },
            { id: "billing", label: "เครดิต", panel: <p className="text-muted">ยอดคงเหลืออยู่ตรงนี้</p> },
          ]}
        />
      </Group>

      <Group title="คำถามที่พบบ่อย">
        <Accordion
          items={[
            { id: "a", title: "โค้ดของฉันออกจากเครื่องไหม", body: "ไม่ออก โมเดลรันบนเครื่องของคุณ" },
            { id: "b", title: "ต้องใช้การ์ดจอไหม", body: "ไม่จำเป็น โมเดลขนาดเล็กรันบน CPU ได้" },
          ]}
        />
      </Group>

      <Group title="การ์ด, หน้าต่าง และข้อความแจ้ง">
        <Card>
          <p className="font-semibold">การ์ด</p>
          <p className="text-sm text-muted">พื้นผิวยกขึ้นพร้อมเส้นขอบ</p>
          <div className="mt-4 flex flex-wrap gap-2">
            <Button variant="secondary" size="sm" onClick={() => setOpen(true)}>
              เปิดหน้าต่าง
            </Button>
            <Button variant="secondary" size="sm" onClick={() => notify("คัดลอกแล้ว", "ok")}>
              แจ้งสำเร็จ
            </Button>
            <Button variant="secondary" size="sm" onClick={() => notify("เชื่อมต่อไม่สำเร็จ", "bad")}>
              แจ้งข้อผิดพลาด
            </Button>
          </div>
        </Card>
        <Modal
          open={open}
          onClose={() => setOpen(false)}
          title="ติดตั้ง LCA บน Windows"
          footer={<Button onClick={() => setOpen(false)}>เข้าใจแล้ว</Button>}
        >
          <ol className="list-decimal space-y-1 pl-5 text-muted">
            <li>ดาวน์โหลดไฟล์ .exe</li>
            <li>ดับเบิลคลิกแล้วทำตามขั้นตอน</li>
            <li>เปิด LCA จากเมนู Start</li>
          </ol>
        </Modal>
      </Group>
    </section>
  );
}

function Group({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="grid gap-3">
      <h3 className="text-sm font-semibold text-muted">{title}</h3>
      {children}
    </div>
  );
}
