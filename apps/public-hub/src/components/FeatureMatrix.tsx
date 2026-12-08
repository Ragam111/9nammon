import { type Cell, FEATURES } from "../lib/catalog";
import { ScrollArea } from "../ui";

function CellValue({ value }: { value: Cell }) {
  if (value === true) return <span className="text-ok">✓ มี</span>;
  if (value === false) return <span className="text-muted">ไม่มี</span>;
  return <span>{value}</span>;
}

export function FeatureMatrix() {
  return (
    <section id="features" className="mx-auto max-w-5xl px-4 py-12">
      <h2 className="text-2xl">แต่ละแพ็กเกจได้อะไรบ้าง</h2>
      <ScrollArea label="ตารางเทียบแพ็กเกจ" className="mt-6 rounded-md border border-line bg-surface">
        <table className="w-full min-w-[32rem] text-left text-sm">
          <thead className="bg-surface-2">
            <tr>
              <th scope="col" className="px-4 py-3 font-medium">
                ความสามารถ
              </th>
              <th scope="col" className="px-4 py-3 font-medium">
                ฟรี
              </th>
              <th scope="col" className="px-4 py-3 font-medium">
                50M
              </th>
              <th scope="col" className="px-4 py-3 font-medium">
                1000M
              </th>
            </tr>
          </thead>
          <tbody>
            {FEATURES.map((row) => (
              <tr key={row.feature} className="border-t border-line">
                <th scope="row" className="px-4 py-3 font-normal">
                  {row.feature}
                </th>
                <td className="px-4 py-3">
                  <CellValue value={row.free} />
                </td>
                <td className="px-4 py-3">
                  <CellValue value={row.paid} />
                </td>
                <td className="px-4 py-3">
                  <CellValue value={row.max} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </ScrollArea>
    </section>
  );
}
