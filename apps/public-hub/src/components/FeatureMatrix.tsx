import { type Cell, FEATURES } from "../lib/catalog";

function CellValue({ value }: { value: Cell }) {
  if (value === true) return <span className="text-ok">Yes</span>;
  if (value === false) return <span className="text-muted">No</span>;
  return <span>{value}</span>;
}

export function FeatureMatrix() {
  return (
    <section id="features" className="mx-auto max-w-5xl px-4 py-12">
      <h2 className="text-2xl font-semibold">What each plan includes</h2>
      <div className="mt-6 overflow-x-auto rounded-md border border-line bg-surface">
        <table className="w-full min-w-[32rem] text-left text-sm">
          <thead className="bg-surface-2">
            <tr>
              <th scope="col" className="px-4 py-3 font-medium">
                Feature
              </th>
              <th scope="col" className="px-4 py-3 font-medium">
                Free
              </th>
              <th scope="col" className="px-4 py-3 font-medium">
                Paid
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
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
