import { TIERS, type TierId } from "../lib/catalog";

export function Pricing({ onChoose }: { onChoose: (tier: TierId) => void }) {
  return (
    <section id="pricing" className="mx-auto max-w-5xl px-4 py-12">
      <h2 className="text-2xl font-semibold">Pricing</h2>
      <ul className="mt-6 grid gap-4 sm:grid-cols-2">
        {TIERS.map((t) => (
          <li key={t.id} className="flex flex-col rounded-md border border-line bg-surface p-6 shadow-1">
            <h3 className="text-lg font-semibold">{t.name}</h3>
            <p className="mt-2">
              <span className="text-3xl font-semibold">{t.price}</span>{" "}
              <span className="text-sm text-muted">{t.priceNote}</span>
            </p>
            <p className="mt-3 text-sm text-muted">{t.summary}</p>
            <p className="mt-3 text-sm">
              {t.dailyLimit > 0 ? `${t.dailyLimit} requests a day` : "No daily cap"}
            </p>
            <button
              type="button"
              onClick={() => {
                onChoose(t.id);
                document.getElementById("get-access")?.scrollIntoView({ behavior: "smooth" });
              }}
              className="mt-6 rounded-sm bg-accent px-4 py-2 text-center font-medium text-accent-fg"
            >
              {t.cta}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
