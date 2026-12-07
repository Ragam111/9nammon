"""Fit a chat into the model's context before it reaches Ollama (gateway /api/chat).

Why: Ollama silently cuts the *front* of a prompt that is longer than ``num_ctx``. The front
is where the system prompt and the retrieved code are, so an over-long chat used to lose its
instructions and still be charged for every token sent. Here the gateway decides what goes:

1. Tidy: collapse runs of blank lines, drop a message repeated straight after itself (a resend
   after an error). Never changes code inside a message beyond blank-line runs.
2. Shorten long *older* assistant replies (head and tail kept, the middle marked as cut). The
   latest reply stays whole, because the next question is usually about it.
3. Keep every leading system message (instructions, retrieved code) and the newest user
   message. If the newest message alone is too long, its middle is cut, with a marker.
4. Keep older turns, newest first, while they fit. The first kept message is always a user
   message, and the cut point is chosen from the messages' content (an "anchor"), not their
   position, so it stays put for several turns. Ollama reuses the cached prompt prefix while
   it stays the same, which saves most of the prompt time on a CPU-only host.

Token counts are estimates (no tokenizer on the gateway): ASCII about 3.5 characters a token,
other text (Thai) about 2, plus 4 per message. Both over-count a little, so a fitted prompt
really fits. Pure functions, standard library only.
"""

from __future__ import annotations

import hashlib
import re

MESSAGE_OVERHEAD = 4          # role and separators per message
SAFETY_MARGIN = 64            # tokens left free besides the answer
OLD_REPLY_CHARS = 2400        # an older assistant reply longer than this is shortened
ANCHOR_EVERY = 3              # on average one user message in this many can start the kept history
MIN_KEEP_CHARS = 400          # the newest message is never cut below this
_BLANKS = re.compile(r"\n{3,}")


def estimate_tokens(text: str) -> int:
    """Upper-side estimate of the tokens in ``text``."""
    if not text:
        return 0
    ascii_chars = sum(1 for c in text if ord(c) < 128)
    other = len(text) - ascii_chars
    return -(-ascii_chars * 2 // 7) + -(-other // 2)


def message_tokens(messages: list) -> int:
    return sum(estimate_tokens(m.get("content") or "") + MESSAGE_OVERHEAD for m in messages)


def _cut_middle(text: str, keep_chars: int, label: str) -> str:
    if len(text) <= keep_chars:
        return text
    keep_chars = max(keep_chars, 2)
    head = keep_chars * 2 // 3
    tail = keep_chars - head
    cut = len(text) - head - tail
    return f"{text[:head]}\n…[{label} {cut:,} ตัวอักษร]…\n{text[-tail:]}"


def _tidy(messages: list) -> tuple[list, int]:
    out, merged = [], 0
    for m in messages:
        content = _BLANKS.sub("\n\n", m["content"]).rstrip()
        if not content:
            content = m["content"]
        if out and out[-1]["role"] == m["role"] and out[-1]["content"] == content:
            merged += 1
            continue
        out.append({"role": m["role"], "content": content})
    return out, merged


def _is_anchor(message: dict) -> bool:
    digest = hashlib.sha256(message["content"].encode("utf-8", "surrogatepass")).digest()
    return digest[0] % ANCHOR_EVERY == 0


def fit(messages: list, num_ctx: int, max_tokens: int, *, margin: int = SAFETY_MARGIN) -> tuple[list, dict]:
    """Return (messages that fit in ``num_ctx`` with room for ``max_tokens``, info).

    ``info``: ``prompt_tokens`` (estimate of what is sent), ``budget``, ``dropped`` (older
    messages left out), ``shortened`` (messages cut in the middle), ``merged`` (repeats removed).
    """
    budget = max(0, int(num_ctx) - int(max_tokens) - margin)
    head = []
    at = 0
    while at < len(messages) and messages[at].get("role") == "system":
        head.append(dict(messages[at]))
        at += 1
    chat, merged = _tidy(messages[at:])
    info = {"budget": budget, "dropped": 0, "shortened": 0, "merged": merged, "prompt_tokens": 0}
    if not chat:
        info["prompt_tokens"] = message_tokens(head)
        return head, info

    last_reply = max((i for i, m in enumerate(chat) if m["role"] == "assistant"), default=-1)
    for i, m in enumerate(chat):
        if m["role"] == "assistant" and i != last_reply and len(m["content"]) > OLD_REPLY_CHARS:
            m["content"] = _cut_middle(m["content"], OLD_REPLY_CHARS, "ตัดคำตอบเก่าตรงกลาง")
            info["shortened"] += 1

    # System messages after the first (retrieved code) give way before the conversation does.
    newest = chat[-1]
    room = budget - message_tokens([newest])
    while len(head) > 1 and message_tokens(head) > max(0, room) // 2:
        extra = head[-1]
        keep = max(0, len(extra["content"]) - 4 * (message_tokens(head) - max(0, room) // 2))
        if keep < MIN_KEEP_CHARS:
            head.pop()
        else:
            extra["content"] = _cut_middle(extra["content"], keep, "ตัดโค้ดอ้างอิงตรงกลาง")
            break

    room = budget - message_tokens(head)
    if message_tokens([newest]) > room:
        # rough characters-per-token for this message, then cut its middle to fit
        original = newest["content"]
        per = max(1.0, len(original) / max(1, estimate_tokens(original)))
        keep = max(MIN_KEEP_CHARS, int((room - MESSAGE_OVERHEAD - 32) * per))
        newest["content"] = _cut_middle(original, keep, "ตัดข้อความยาวตรงกลาง")
        # the marker has tokens too: trim a little more until it fits
        while keep > MIN_KEEP_CHARS and message_tokens([newest]) > room:
            keep = max(MIN_KEEP_CHARS, keep - int((message_tokens([newest]) - room + 8) * per))
            newest["content"] = _cut_middle(original, keep, "ตัดข้อความยาวตรงกลาง")
        info["shortened"] += 1

    # The smallest start index (a user message) whose tail fits, then the first anchor at or
    # after it, so the kept prefix only moves when the anchor itself has to go.
    sizes = [estimate_tokens(m["content"]) + MESSAGE_OVERHEAD for m in chat]
    total = sum(sizes)
    used = message_tokens(head)
    start = len(chat) - 1
    tail = sizes[-1]
    for i in range(len(chat) - 1, -1, -1):
        if i < len(chat) - 1:
            tail += sizes[i]
        if used + tail > budget:
            break
        if chat[i]["role"] == "user":
            start = i
    if start > 0 or used + total > budget:
        # never past the last full exchange (user, reply, newest user)
        for j in range(start, len(chat) - 3):
            if chat[j]["role"] == "user" and _is_anchor(chat[j]):
                start = j
                break
    kept = chat[start:]
    info["dropped"] = start
    out = head + kept
    info["prompt_tokens"] = message_tokens(out)
    return out, info
