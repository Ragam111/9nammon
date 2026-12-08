import { type ChangeEvent, type FormEvent, type KeyboardEvent, useId, useLayoutEffect, useRef, useState } from "react";
import { type Attachment, langFor, refuseFile, refuseText } from "../../lib/attach";
import type { ModelInfo } from "../../lib/coreApi";
import { modelOption } from "../../lib/workspaceView";
import { Button, cx } from "../../ui";
import { growHeight } from "../../ui/logic";

interface Props {
  draft: string;
  onDraft: (text: string) => void;
  files: Attachment[];
  onFiles: (files: Attachment[]) => void;
  /** Models the node accepts, first is its default. Empty: the picker is hidden. */
  models: string[];
  /** Labels from the node (may be empty: older gateway). */
  modelInfo?: Record<string, ModelInfo>;
  model: string | null;
  onModel: (m: string | null) => void;
  sending: boolean;
  onSend: () => void;
  big?: boolean;
  inputId: string;
}

export function Composer({ draft, onDraft, files, onFiles, models, modelInfo, model, onModel, sending, onSend, big, inputId }: Props) {
  const fileId = useId();
  const ref = useRef<HTMLTextAreaElement>(null);
  const [fileError, setFileError] = useState("");

  // biome-ignore lint/correctness/useExhaustiveDependencies: re-measure whenever the text changes
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${growHeight(el.scrollHeight, big ? 88 : 48, 256)}px`;
  }, [draft, big]);

  const canSend = !sending && (draft.trim() !== "" || files.length > 0);

  function submit(e?: FormEvent) {
    e?.preventDefault();
    if (canSend) onSend();
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  }

  async function pick(e: ChangeEvent<HTMLInputElement>) {
    const list = [...(e.target.files ?? [])];
    e.target.value = ""; // the same file can be picked again after removing it
    let next = files;
    for (const f of list) {
      const why = refuseFile(f.name, f.size, next);
      if (why) {
        setFileError(why);
        continue;
      }
      const text = await f.text();
      const bad = refuseText(f.name, text, next);
      if (bad) {
        setFileError(bad);
        continue;
      }
      next = [...next, { name: f.name, lang: langFor(f.name) ?? "", text }];
      setFileError("");
    }
    onFiles(next);
  }

  return (
    <form onSubmit={submit} className="w-full">
      <div className="rounded-lg border border-line bg-surface-raised p-2 shadow-1 focus-within:border-accent">
        {files.length > 0 && (
          <ul aria-label="ไฟล์แนบ" className="flex flex-wrap gap-2 px-1 pt-1 pb-2">
            {files.map((f) => (
              <li key={f.name} className="flex items-center gap-1 rounded-md border border-line bg-surface py-0.5 pl-2 text-sm">
                <span className="max-w-48 truncate font-mono">{f.name}</span>
                <button
                  type="button"
                  aria-label={`เอา ${f.name} ออก`}
                  onClick={() => onFiles(files.filter((x) => x.name !== f.name))}
                  className="grid size-8 place-items-center rounded-sm text-muted hover:text-fg"
                >
                  ✕
                </button>
              </li>
            ))}
          </ul>
        )}
        <label htmlFor={inputId} className="sr-only">
          ข้อความถึง LCA
        </label>
        <textarea
          ref={ref}
          id={inputId}
          value={draft}
          onChange={(e) => onDraft(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder="ถาม LCA… (Enter ส่ง, Shift+Enter ขึ้นบรรทัดใหม่)"
          className="block w-full resize-none bg-transparent px-2 py-1.5 outline-none placeholder:text-muted"
          maxLength={16000}
        />
        <div className="mt-1 flex items-center gap-2">
          <input id={fileId} type="file" multiple className="sr-only" onChange={pick} />
          <label
            htmlFor={fileId}
            title="แนบไฟล์โค้ดหรือข้อความ (อ่านในเบราว์เซอร์ ไม่อัปโหลดไปที่อื่น)"
            className="grid size-11 shrink-0 cursor-pointer place-items-center rounded-md text-xl text-muted hover:bg-surface hover:text-fg has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-focus"
          >
            <span aria-hidden="true">+</span>
            <span className="sr-only">แนบไฟล์</span>
          </label>
          {models.length > 1 && (
            <label className="flex min-w-0 items-center">
              <span className="sr-only">โมเดล</span>
              <select
                value={model ?? ""}
                onChange={(e) => onModel(e.target.value || null)}
                className="min-h-11 max-w-52 truncate rounded-md border border-line bg-surface-raised px-2 text-sm text-fg"
              >
                {models.map((m, i) => (
                  <option key={m} value={i === 0 ? "" : m}>
                    {modelOption(m, modelInfo, i === 0)}
                  </option>
                ))}
              </select>
            </label>
          )}
          <Button type="submit" disabled={!canSend} aria-label="ส่ง" className={cx("ml-auto size-11 px-0 text-lg")}>
            ↑
          </Button>
        </div>
      </div>
      {fileError && (
        <p className="mt-2 text-sm text-bad" role="alert">
          {fileError}
        </p>
      )}
    </form>
  );
}
