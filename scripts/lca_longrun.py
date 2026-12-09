#!/usr/bin/env python3
"""Run one long coding task over a very large folder or corpus with the local model.

    # see the plan first: chunks, model calls, rough time (no model call)
    python3 scripts/lca_longrun.py run --input ~/proj --task "find bugs" --job-dir ~/lr/bugs --dry-run

    # run it; Ctrl-C any time, then run the SAME command again to continue
    python3 scripts/lca_longrun.py run --input ~/proj --task "find bugs" --job-dir ~/lr/bugs --nice

    # progress, ETA and failures (works while the job runs, from another terminal)
    python3 scripts/lca_longrun.py status --job-dir ~/lr/bugs

Results: <job-dir>/report.md, report.json, levels/level_N.md, longrun.log.
Engine: app/longrun.py. Ollama on 127.0.0.1 only. Exit codes: 0 finished (failed chunks are
listed in the report), 2 bad arguments, 3 stopped because Ollama stayed down, the model is not in
Ollama (HTTP 404), or many calls in a row failed (resumable), 4 no final answer yet (a merge
failed, or every part failed; re-run), 130 interrupted.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import longrun  # noqa: E402


# Settings outside the job fingerprint: (argument, JobConfig field, default). They may change
# between runs; on a bare resume (no --input/--task) only the ones given on the command line do.
TUNABLES = (
    ("timeout", "timeout_s", 600.0),
    ("max_attempts", "max_attempts", 3),
    ("ram_threshold", "ram_threshold", 85.0),
    ("max_down_wait", "down_max_wait_s", 3600.0),
    ("max_consecutive_failures", "max_consecutive_failures", longrun.MAX_CONSECUTIVE_FAILURES),
    ("model", "model", longrun.DEFAULT_MODEL),
    ("port", "port", longrun.DEFAULT_PORT),
)


def _given_tunables(args) -> dict:
    out = {field: getattr(args, arg) for arg, field, _ in TUNABLES
           if getattr(args, arg) is not None}
    if args.allow_fallback:
        out["allow_fallback"] = True
    return out


def _config(args) -> longrun.JobConfig:
    settings = {field: default for _, field, default in TUNABLES}
    settings.update(_given_tunables(args))
    return longrun.JobConfig(inputs=args.input, task=args.task, num_ctx=args.num_ctx,
                             answer_tokens=args.answer_tokens, **settings)


def cmd_run(args) -> int:
    has_job = (Path(args.job_dir).expanduser() / longrun.STATE_DB).exists() if args.job_dir else False
    if args.dry_run:
        if not args.input or not args.task:
            print("--dry-run needs --input and --task", file=sys.stderr)
            return 2
        cfg = _config(args)
        cfg.validate()
        conn = longrun.open_db(":memory:")
        summary = longrun.plan(conn, cfg, exclude=Path(args.job_dir).expanduser()
                               if args.job_dir else None, log=lambda m: print(m, file=sys.stderr))
        est = longrun.estimate_plan(cfg, summary)
        conn.close()
        print(f"Plan for: {cfg.task}")
        print(f"  files: {summary['files']} (skipped {summary['skipped_files']} empty/binary/"
              f"unreadable)")
        print(f"  input: ~{summary['est_tokens']:,} tokens (estimate) in {summary['chunks']:,} "
              f"chunks at num_ctx {cfg.num_ctx}, answers up to {cfg.answer_tokens} tokens")
        print(f"  model calls: {est['map_calls']:,} map + ~{est['reduce_calls']:,} merge "
              f"(one at a time)")
        print(f"  rough time with {cfg.model}: {longrun.fmt_duration(est['est_seconds'])} "
              f"(assumes prefill {est['prefill_tps']:g} tok/s, generation {est['decode_tps']:g} "
              f"tok/s on CPU; `status` shows the measured speed once calls finish)")
        print("  no model was called")
        return 0
    if not args.job_dir:
        print("give --job-dir (the folder that holds the job's state and reports)", file=sys.stderr)
        return 2
    cfg = None
    if args.input or args.task:
        if not (args.input and args.task):
            print("give both --input and --task (or neither, to resume a job)", file=sys.stderr)
            return 2
        cfg = _config(args)
    elif not has_job:
        print("no job in --job-dir yet: give --input and --task", file=sys.stderr)
        return 2
    if args.nice:
        print(f"[nice] {longrun.set_low_priority()}", file=sys.stderr)
    runner = longrun.Runner(args.job_dir, cfg, retry_failed=args.retry_failed,
                            overrides=_given_tunables(args) if cfg is None else None)
    try:
        report = runner.run()
    except KeyboardInterrupt:
        print("\nstopped; run the same command again to continue", file=sys.stderr)
        return 130
    except (longrun.OllamaUnavailable, longrun.CircuitOpen) as e:
        print(f"{e}. Fix that (is Ollama running, is the model pulled?), then run the same "
              "command again.", file=sys.stderr)
        return 3
    finally:
        runner.close()
    if not report["complete"]:
        print(f"not finished: {report['stop_note']}", file=sys.stderr)
        return 4
    print(f"done: {Path(args.job_dir).expanduser() / longrun.REPORT_MD}")
    if report["failures"]:
        print(f"{len(report['failures'])} part(s) failed; listed in the report")
    return 0


def cmd_status(args) -> int:
    s = longrun.read_status(args.job_dir)
    if args.json:
        print(json.dumps(s, ensure_ascii=False, indent=2))
        return 0
    cfg = s.get("config") or {}
    print(f"Task: {cfg.get('task')}")
    print(f"Runner: {'running' if s['runner_active'] else 'not running'}; "
          f"{'finished' if s['final_done'] else 'not finished'}")
    plan_ = s.get("plan")
    if plan_:
        print(f"Plan: {plan_['files']} files, {plan_['chunks']:,} chunks, "
              f"~{plan_['est_tokens']:,} tokens")
    for lv in s["levels"]:
        name = "map" if lv["level"] == 0 else f"merge L{lv['level']}"
        print(f"  {name}: {lv['done']}/{lv['total']} done, {lv['failed']} failed, "
              f"{lv['pending'] + lv['running']} to go")
    if s["avg_call_seconds"]:
        print(f"Speed: {s['avg_call_seconds']} s per call (last 50); "
              f"~{s['remaining_calls_est']:,} calls left")
    if s["eta_seconds"] is not None and not s["final_done"]:
        print(f"ETA: {longrun.fmt_duration(s['eta_seconds'])}")
    for fl in s["failures"]:
        where = fl["rel"] or f"merge L{fl['level']}"
        print(f"  failed: {where} part {fl['seq'] + 1}: {fl['error']}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="plan, then run or resume a job")
    run.add_argument("--input", action="append", help="folder or file (repeat for more)")
    run.add_argument("--task", help='what to do, e.g. "find bugs"')
    run.add_argument("--job-dir", help="state, log and reports go here")
    run.add_argument("--num-ctx", type=int, default=4096, help="model context (default 4096)")
    run.add_argument("--answer-tokens", type=int, default=0,
                     help="max answer per call (default min(512, num_ctx/6))")
    run.add_argument("--model", default=None, help=f"default {longrun.DEFAULT_MODEL}")
    run.add_argument("--allow-fallback", action="store_true",
                     help=f"use {longrun.FALLBACK_MODEL} when RAM is short")
    run.add_argument("--timeout", type=float, default=None,
                     help="hard limit per call, seconds (default 600)")
    run.add_argument("--max-attempts", type=int, default=None, help="default 3")
    run.add_argument("--ram-threshold", type=float, default=None,
                     help="pause while RAM use is at or above this percent")
    run.add_argument("--max-down-wait", type=float, default=None,
                     help="stop (resumable) after Ollama is down this many seconds")
    run.add_argument("--max-consecutive-failures", type=int, default=None,
                     help="stop (resumable) after this many failed calls in a row; 0 = never")
    run.add_argument("--retry-failed", action="store_true",
                     help="put failed parts back in the queue (merges above them are redone)")
    run.add_argument("--port", type=int, default=None,
                     help="Ollama port on 127.0.0.1 (1-65535)")
    run.add_argument("--nice", action="store_true", help="run this process at low priority")
    run.add_argument("--dry-run", action="store_true", help="show the plan; call no model")
    st = sub.add_parser("status", help="progress, ETA and failures of a job")
    st.add_argument("--job-dir", required=True)
    st.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        return cmd_run(args) if args.cmd == "run" else cmd_status(args)
    except (ValueError, longrun.JobBusy, sqlite3.Error) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
