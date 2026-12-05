#!/usr/bin/env python3
"""F228: present read-only status/history data as text or JSON."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "i18n"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "results"))
from translate import tr  # noqa: E402
from formatting import format_duration  # noqa: E402
from records import clean  # noqa: E402, os_label
from history_data import RUN_ID, available_runs, read_run  # noqa: E402

def duration_text(seconds):
    if seconds is None:
        return tr("history.unknown")
    return format_duration(seconds)


def show_detail(run):
    print(tr("history.title"))
    for name, value in (
        (tr("history.run"), run["run_id"]), (tr("history.started"), run["started_at"]),
        (tr("history.finished"), run["finished_at"]),
        (tr("history.duration"), duration_text(run["duration_seconds"])),
        (tr("history.command"), run["command"]),
        (tr("history.result"), run["status"]), (tr("history.exit"), run["exit_code"]),
    ):
        print(f"  {name}: {clean(value) if value is not None else tr('history.unknown')}")
    if not run["complete"]:
        print(tr("history.execution_incomplete"))
    totals = run["totals"]
    if totals:
        print(
            f"  {tr('history.targets')}: {totals['targets']} | OK: {totals['succeeded']} | "
            f"ERROR: {totals['failed']} | SKIPPED: {totals['skipped']} | "
            f"NOT_RUN: {totals['not_run']}"
        )
    else:
        print(tr("history.totals_unknown"))
    for target in run["targets"]:
        print(f"  {target['vmid']} ({target['name']}): {target['status']}")
        print(f"    {tr('history.detail')}: {target['result_detail']}")
        if target["attempted"]:
            print(f"    {tr('history.duration')}: {duration_text(target['duration_seconds'])}")
            for stage in target["stages"]:
                print(f"    {tr('history.stage')} {stage['name']}: "
                      f"{duration_text(stage['duration_seconds'])} ({stage['status']})")
            print(f"    {tr('history.apt')}: {target['apt_upgraded'] if target['apt_upgraded'] is not None else tr('history.unknown')}")
            before, after = target["app_before"], target["app_after"]
            if before or after:
                print(f"    {tr('history.application')}: {before or tr('history.unknown')} -> {after or tr('history.unknown')}")
            if target["os_target"]:
                print("    " + tr("table.os_migration",
                                  before=os_label(target["os_before"]),
                                  after=os_label(target["os_after"]),
                                  target=os_label(target["os_target"])))
            print(f"    {tr('history.reboot')}: {target['reboot_required'] or tr('history.unknown')}")
            if target["failed_stage"]:
                print(f"    {tr('history.failed_stage')}: {target['failed_stage']}")
            if target["recovery"]:
                print(f"    {tr('history.recovery')}: {target['recovery']}")
            if target["backup"]:
                print(f"    {tr('history.backup')}: {target['backup']}")
    if not run["targets"]:
        print(tr("history.no_targets"))
    print(f"  {tr('history.log')}: {run['log_path']}")


def show_history(runs):
    if not runs:
        print(tr("history.no_runs"))
        return
    print(tr("history.list"))
    for run in runs:
        totals = run["totals"]
        counts = (
            f"OK={totals['succeeded']} ERROR={totals['failed']} "
            f"SKIPPED={totals['skipped']} NOT_RUN={totals['not_run']}"
            if totals else tr("history.totals_unknown_short")
        )
        completion = "" if run["complete"] else " [INCOMPLETE]"
        print(f"  {run['run_id']}  {run['status']}{completion}  "
              f"duration={duration_text(run['duration_seconds'])}  {counts}")


def main():
    parser = argparse.ArgumentParser(description="Read retained Forge update logs")
    parser.add_argument("action", choices=("status", "history"))
    parser.add_argument("log_dir")
    parser.add_argument("fqdn")
    parser.add_argument("run_id", nargs="?")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.action == "status" and args.run_id:
        parser.error("status accepts no run ID")
    if args.run_id and not RUN_ID.fullmatch(args.run_id):
        parser.error("invalid run ID")
    paths = available_runs(Path(args.log_dir), args.fqdn)
    if args.run_id:
        paths = [p for p in paths if p.stem == args.run_id]
        if not paths:
            raise ValueError(f"run ID is not retained: {args.run_id}")
    if args.action == "status":
        result = read_run(paths[0]) if paths else None
    elif args.run_id:
        result = read_run(paths[0])
    else:
        result = [read_run(path) for path in paths]
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif result is None:
        print(tr("history.no_runs"))
    elif isinstance(result, list):
        show_history(result)
    else:
        show_detail(result)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        print(f"ERROR: cannot read Forge history: {exc}", file=sys.stderr)
        sys.exit(2)
