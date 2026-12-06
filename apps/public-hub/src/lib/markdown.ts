// Tiny, text-only reading of a model reply: ``` fences become code blocks, `x` becomes inline
// code. Nothing is ever turned into HTML, so a reply cannot inject markup.

export type Block = { kind: "text"; text: string } | { kind: "code"; lang: string; code: string };

export function parseBlocks(src: string): Block[] {
  const out: Block[] = [];
  const parts = src.split("```");
  parts.forEach((part, i) => {
    if (i % 2 === 1) {
      const m = /^([\w+#.-]*)\n/.exec(part);
      const code = (m ? part.slice(m[0].length) : part).replace(/\n$/, "");
      out.push({ kind: "code", lang: m?.[1] ?? "", code });
    } else if (part.trim()) {
      out.push({ kind: "text", text: part.trim() });
    }
  });
  return out;
}

/** Split a text block into plain runs and `inline code` runs (odd indexes are code). */
export function splitInline(text: string): string[] {
  return text.split(/`([^`\n]+)`/);
}
