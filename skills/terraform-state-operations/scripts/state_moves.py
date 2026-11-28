#!/usr/bin/env python3
"""Turn destroy/create pairs in a plan into `moved` blocks, and generate `import`/`removed` blocks.

Modes:
  plan.json                 pair every delete with a create of the same type (renames,
                            module extraction, count -> for_each) and print moved blocks
  --import-csv FILE         print import blocks from "address,id" lines
  --removed ADDRESS ...     print removed blocks that forget objects without destroying them

Nothing is changed: the output is HCL for the user to review and paste into the configuration.
Attribute values are used only to score matches and are never printed.

Exit codes: 0 = nothing to move (or blocks generated in import/removed mode),
1 = moves suggested or destroys left unmatched (review before applying), 2 = error.
"""

from __future__ import annotations

import argparse
import csv
import difflib
import json
import re
import sys

IGNORED_ATTRS = {"id", "arn", "tags_all", "owner_id", "self_link", "etag", "unique_id", "create_date"}
DELETE_REASONS = {
    None,
    "delete_because_no_resource_config",
    "delete_because_no_module",
    "delete_because_wrong_repetition",
    "delete_because_count_index",
    "delete_because_each_key",
}
ADDRESS_RE = re.compile(
    r"^(module\.[A-Za-z_][\w-]*(\[[^\]]+\])?\.)*(data\.)?[A-Za-z_][\w-]*\.[A-Za-z_][\w-]*(\[[^\]]+\])?$"
)


def load_plan(path: str) -> dict:
    if path == "-":
        text = sys.stdin.read()
    else:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    data = json.loads(text)
    if not isinstance(data, dict) or "resource_changes" not in data:
        raise ValueError("not a plan JSON: run `terraform show -json tfplan > plan.json` first")
    return data


def flatten(value, prefix="", out=None):
    out = {} if out is None else out
    if isinstance(value, dict):
        for k, v in value.items():
            flatten(v, f"{prefix}.{k}" if prefix else k, out)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            flatten(v, f"{prefix}[{i}]", out)
    else:
        out[prefix] = value
    return out


def similarity(before: dict, after: dict) -> float:
    """Share of comparable attributes with equal values (unknown/null/computed ids ignored)."""
    b = {k: v for k, v in flatten(before or {}).items() if k.split(".")[0].split("[")[0] not in IGNORED_ATTRS}
    a = {k: v for k, v in flatten(after or {}).items() if k.split(".")[0].split("[")[0] not in IGNORED_ATTRS}
    keys = [k for k in set(a) & set(b) if a[k] is not None and b[k] is not None]
    if not keys:
        return 0.0
    return sum(1 for k in keys if a[k] == b[k]) / len(keys)


def base_name(address: str) -> str:
    """Resource name without module path and index: module.x.aws_s3_bucket.logs[0] -> logs."""
    last = re.sub(r"\[[^\]]*\]$", "", address).split(".")[-1]
    return last


def index_key(address: str) -> str:
    m = re.search(r"\[([^\]]*)\]$", address)
    return m.group(1).strip('"') if m else ""


def suggest_moves(plan: dict, threshold: float = 0.6) -> dict:
    deletes, creates = [], []
    for rc in plan.get("resource_changes") or []:
        if rc.get("mode") == "data":
            continue
        actions = (rc.get("change") or {}).get("actions") or []
        if actions == ["delete"] and rc.get("action_reason") in DELETE_REASONS:
            deletes.append(rc)
        elif actions == ["create"]:
            creates.append(rc)
    candidates = []
    for d in deletes:
        for c in creates:
            if d.get("type") != c.get("type"):
                continue
            attr = similarity(d["change"].get("before"), c["change"].get("after"))
            name = difflib.SequenceMatcher(None, base_name(d["address"]), base_name(c["address"])).ratio()
            idx = 0.15 if index_key(d["address"]) and index_key(d["address"]) == index_key(c["address"]) else 0.0
            score = round(0.75 * attr + 0.25 * name + idx, 3)
            candidates.append((score, d["address"], c["address"], attr))
    candidates.sort(key=lambda t: (-t[0], t[1], t[2]))
    used_d, used_c, moves = set(), set(), []
    per_type_deletes: dict[str, int] = {}
    per_type_creates: dict[str, int] = {}
    for d in deletes:
        per_type_deletes[d["type"]] = per_type_deletes.get(d["type"], 0) + 1
    for c in creates:
        per_type_creates[c["type"]] = per_type_creates.get(c["type"], 0) + 1
    types = {d["address"]: d["type"] for d in deletes}
    for score, frm, to, attr in candidates:
        if frm in used_d or to in used_c:
            continue
        unique = per_type_deletes[types[frm]] == 1 and per_type_creates[types[frm]] == 1
        if score >= threshold or (unique and attr >= 0.3):
            confidence = "high" if score >= 0.85 else "medium"
        elif score >= 0.3:
            confidence = "low"
        else:
            continue
        used_d.add(frm)
        used_c.add(to)
        moves.append({"from": frm, "to": to, "score": score, "confidence": confidence})
    unmatched = [d["address"] for d in deletes if d["address"] not in used_d]
    return {"moves": moves, "unmatched_deletes": unmatched}


def moved_block(frm: str, to: str) -> str:
    return f"moved {{\n  from = {frm}\n  to   = {to}\n}}\n"


def import_blocks(path: str) -> list[str]:
    out = []
    with open(path, encoding="utf-8", newline="") as fh:
        for n, row in enumerate(csv.reader(fh), 1):
            if not row or row[0].strip().startswith("#") or row[0].strip() == "address":
                continue
            if len(row) < 2:
                raise ValueError(f"{path}:{n}: expected 'address,id'")
            addr, ident = row[0].strip(), ",".join(row[1:]).strip()
            if not ADDRESS_RE.match(addr):
                raise ValueError(f"{path}:{n}: invalid resource address {addr!r}")
            ident = ident.replace("\\", "\\\\").replace('"', '\\"')
            out.append(f'import {{\n  to = {addr}\n  id = "{ident}"\n}}\n')
    return out


def removed_block(addr: str) -> str:
    if not ADDRESS_RE.match(addr):
        raise ValueError(f"invalid resource address {addr!r}")
    target = re.sub(r"\[[^\]]*\]$", "", addr)
    return f"removed {{\n  from = {target}\n\n  lifecycle {{\n    destroy = false\n  }}\n}}\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("plan", nargs="?", help="plan JSON from `terraform show -json tfplan` (or - for stdin)")
    p.add_argument("--import-csv", metavar="FILE", help='generate import blocks from "address,id" lines')
    p.add_argument("--removed", nargs="+", metavar="ADDRESS", help="generate removed blocks (destroy = false)")
    p.add_argument("--threshold", type=float, default=0.6, help="score needed for a confident match (0-1)")
    p.add_argument("--cli", action="store_true", help="print `terraform state mv` commands instead of moved blocks")
    p.add_argument("--json", action="store_true", help="print JSON")
    args = p.parse_args(argv)
    try:
        if args.import_csv or args.removed:
            blocks = import_blocks(args.import_csv) if args.import_csv else []
            blocks += [removed_block(a) for a in args.removed or []]
            if args.json:
                print(json.dumps({"blocks": blocks}, indent=2))
            else:
                print("\n".join(blocks), end="")
            return 0
        if not args.plan:
            p.error("give a plan JSON, --import-csv or --removed")
        result = suggest_moves(load_plan(args.plan), args.threshold)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for m in result["moves"]:
            if args.cli:
                print(f"# confidence {m['confidence']} (score {m['score']})")
                print(f"terraform state mv '{m['from']}' '{m['to']}'")
            else:
                print(f"# confidence {m['confidence']} (score {m['score']})")
                print(moved_block(m["from"], m["to"]))
        for addr in result["unmatched_deletes"]:
            print(f"# UNMATCHED: {addr} will be destroyed; no create of the same type looks like it")
        if not result["moves"] and not result["unmatched_deletes"]:
            print("# no destroy/create pairs: nothing to move")
    return 1 if result["moves"] or result["unmatched_deletes"] else 0


if __name__ == "__main__":
    sys.exit(main())
