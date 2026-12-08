// Site navigation as plain data, so tests can check every link points at a real route.
import type { Route } from "./router";

/** Main navigation. Plain links (hash routes), so it works without script state. */
export const NAV: readonly { route: Route; label: string }[] = [
  { route: "new", label: "Workspace" },
  { route: "docs", label: "Docs" },
  { route: "packages", label: "Packages" },
  { route: "download", label: "Download" },
  { route: "status", label: "Status" },
];

export type NavLink = { label: string } & ({ route: Route } | { url: string });

export const FOOTER_COLUMNS: readonly { title: string; links: readonly NavLink[] }[] = [
  {
    title: "ผลิตภัณฑ์",
    links: [
      { label: "Workspace", route: "new" },
      { label: "ดาวน์โหลด LCA", route: "download" },
      { label: "แพ็กเกจ", route: "packages" },
    ],
  },
  {
    title: "นักพัฒนา",
    links: [
      { label: "Console", route: "platform" },
      { label: "API Keys", route: "platform/keys" },
      { label: "การใช้งานและเครดิต", route: "platform/usage" },
      { label: "LCA AI / Chat ecosystem", route: "platform/ecosystem" },
      { label: "เข้าสู่ระบบผู้พัฒนา (กุญแจ)", route: "dev" },
      { label: "คู่มือ (Docs)", route: "docs" },
    ],
  },
  {
    title: "ช่วยเหลือ",
    links: [
      { label: "สถานะระบบ", route: "status" },
      { label: "เชื่อมต่อด้วย Access Key", route: "access" },
      { label: "แจ้งปัญหาบน GitHub", url: "https://github.com/Ragam111/9nammon/issues" },
    ],
  },
  {
    title: "โครงการ",
    links: [
      { label: "ซอร์สโค้ดบน GitHub", url: "https://github.com/Ragam111/9nammon" },
      { label: "Releases", url: "https://github.com/Ragam111/9nammon/releases" },
    ],
  },
];
