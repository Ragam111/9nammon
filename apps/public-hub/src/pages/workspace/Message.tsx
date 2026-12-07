import { CodeBlock } from "../../components/CodeBlock";
import type { ChatMessage } from "../../lib/coreApi";
import { parseBlocks, splitInline } from "../../lib/markdown";
import { BrandMark } from "../../ui";

function Inline({ text }: { text: string }) {
  return (
    <>
      {splitInline(text).map((run, i) =>
        i % 2 === 1 ? (
          // biome-ignore lint/suspicious/noArrayIndexKey: runs of one immutable string
          <code key={i} className="rounded-sm bg-surface-2 px-1 py-0.5 font-mono text-[0.9em]">
            {run}
          </code>
        ) : (
          run
        ),
      )}
    </>
  );
}

/** Text only, never HTML: fences become code blocks with a Copy button. */
export function MessageBody({ text }: { text: string }) {
  return (
    <>
      {parseBlocks(text).map((b, i) =>
        b.kind === "code" ? (
          // biome-ignore lint/suspicious/noArrayIndexKey: blocks of one immutable string
          <CodeBlock key={i} code={b.code} label={b.lang || "code"} />
        ) : (
          // biome-ignore lint/suspicious/noArrayIndexKey: blocks of one immutable string
          <p key={i} className="my-2 whitespace-pre-wrap">
            <Inline text={b.text} />
          </p>
        ),
      )}
    </>
  );
}

export function Message({ message }: { message: ChatMessage }) {
  if (message.role === "user") {
    return (
      <article aria-label="คุณ" className="ml-auto max-w-[85%] rounded-lg bg-surface-2 px-4 py-2">
        <MessageBody text={message.content} />
      </article>
    );
  }
  return (
    <article aria-label="LCA" className="flex max-w-full gap-3 leading-relaxed">
      <span className="mt-2.5 shrink-0">
        <BrandMark />
      </span>
      <div className="min-w-0 flex-1">
        <MessageBody text={message.content} />
      </div>
    </article>
  );
}
