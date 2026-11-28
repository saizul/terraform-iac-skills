#!/usr/bin/env python3
"""Review a Terraform/OpenTofu plan JSON (`terraform show -json tfplan`) for risky changes.

Reports counts per action, destroys and replacements (with the attributes that force
them), destroys of stateful resources (databases, buckets, volumes, keys, DNS zones),
changes to sensitive attributes (values are never printed), security-relevant updates
(IAM, security groups, firewalls), disabled deletion protection, imports, moves and drift.

Exit codes: 0 = nothing at or above --fail-on, 1 = findings, 2 = error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys

SEVERITIES = ["info", "low", "medium", "high", "critical"]

STATEFUL_TYPES = re.compile(
    r"^(aws_(db_instance|rds_cluster|rds_cluster_instance|dynamodb_table|s3_bucket|efs_file_system|ebs_volume|"
    r"elasticache_\w+|redshift_cluster|docdb_cluster|neptune_cluster|opensearch_domain|elasticsearch_domain|"
    r"kms_key|route53_zone|secretsmanager_secret|backup_vault|ecr_repository|msk_cluster|fsx_\w+|"
    r"cognito_user_pool|kinesis_stream|sqs_queue)|"
    r"google_(sql_database_instance|sql_database|storage_bucket|bigquery_dataset|bigquery_table|"
    r"compute_disk|spanner_\w+|bigtable_instance|filestore_instance|kms_crypto_key|dns_managed_zone|"
    r"redis_instance|secret_manager_secret)|"
    r"azurerm_(\w*database\w*|\w*sql_server|storage_account|storage_container|managed_disk|key_vault\w*|"
    r"cosmosdb_\w+|redis_cache|dns_zone|private_dns_zone|recovery_services_vault)|"
    r"kubernetes_(persistent_volume\w*|namespace\w*)|"
    r"digitalocean_(database_cluster|volume|spaces_bucket)|cloudflare_zone|tls_private_key|random_password)$"
)
SECURITY_TYPES = re.compile(
    r"^(aws_(iam_\w+|security_group\w*|vpc_security_group_\w+|network_acl\w*|kms_key_policy|s3_bucket_policy|"
    r"s3_bucket_public_access_block|s3_bucket_acl|lambda_permission|organizations_policy\w*)|"
    r"google_(\w+_iam_\w+|compute_firewall\w*)|azurerm_(role_assignment|role_definition|network_security_\w+|"
    r"key_vault_access_policy)|kubernetes_(cluster_)?role\w*)$"
)
PROTECTION_ATTRS = ("deletion_protection", "prevent_destroy", "termination_protection", "disable_api_termination")
REASONS = {
    "replace_because_tainted": "resource is tainted",
    "replace_because_cannot_update": "an attribute cannot be updated in place",
    "replace_by_request": "replacement requested (-replace)",
    "delete_because_no_resource_config": "removed from configuration",
    "delete_because_no_module": "its module call was removed",
    "delete_because_wrong_repetition": "count/for_each was added or removed",
    "delete_because_count_index": "count index no longer exists",
    "delete_because_each_key": "for_each key no longer exists",
}


def load_plan(path: str) -> dict:
    if path == "-":
        text = sys.stdin.read()
    else:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    data = json.loads(text)
    if not isinstance(data, dict) or ("resource_changes" not in data and "format_version" not in data):
        raise ValueError("not a plan JSON: run `terraform show -json tfplan > plan.json` first")
    if "values" in data and "resource_changes" not in data and "planned_values" not in data:
        raise ValueError("this is state JSON (terraform show -json without a plan file), not a plan")
    return data


def classify(actions: list[str]) -> str:
    a = list(actions or [])
    if a in (["delete", "create"], ["create", "delete"]):
        return "replace"
    if len(a) == 1:
        return a[0]
    return "+".join(a) or "no-op"


def _get(obj, parts):
    for p in parts:
        if isinstance(obj, dict):
            obj = obj.get(p)
        elif isinstance(obj, list) and isinstance(p, int) and p < len(obj):
            obj = obj[p]
        else:
            return None
    return obj


def is_marked(marks, parts) -> bool:
    """True when the sensitive/unknown mark structure flags this path or a parent."""
    cur = marks
    if cur is True:
        return True
    for p in parts:
        if isinstance(cur, dict):
            cur = cur.get(p)
        elif isinstance(cur, list) and isinstance(p, int) and p < len(cur):
            cur = cur[p]
        else:
            return False
        if cur is True:
            return True
    return False


def fmt_path(parts) -> str:
    out = ""
    for p in parts:
        out += f"[{p}]" if isinstance(p, int) else (f".{p}" if out else str(p))
    return out


def changed_paths(before, after, parts=(), limit=500):
    """Yield attribute paths (tuples) whose value differs between before and after."""
    found = []

    def walk(b, a, path):
        if len(found) >= limit:
            return
        if isinstance(b, dict) and isinstance(a, dict):
            for k in sorted(set(b) | set(a)):
                walk(b.get(k), a.get(k), (*path, k))
        elif isinstance(b, list) and isinstance(a, list) and len(b) == len(a):
            for i, (x, y) in enumerate(zip(b, a)):
                walk(x, y, (*path, i))
        elif b != a:
            found.append(path)

    walk(before, after, tuple(parts))
    return found


def add(findings, severity, check, address, message, **extra):
    findings.append({"severity": severity, "check": check, "address": address, "message": message, **extra})


def review(plan: dict, max_paths: int = 8) -> dict:
    counts: dict[str, int] = {}
    findings: list[dict] = []
    changes = []
    for rc in plan.get("resource_changes") or []:
        ch = rc.get("change") or {}
        kind = classify(ch.get("actions") or [])
        if rc.get("mode") == "data" and kind == "read":
            continue
        counts[kind] = counts.get(kind, 0) + 1
        addr = rc.get("address", "?")
        rtype = rc.get("type", "")
        before, after = ch.get("before"), ch.get("after")
        bs, as_, au = ch.get("before_sensitive"), ch.get("after_sensitive"), ch.get("after_unknown")
        paths = changed_paths(before, after) if kind in ("update", "replace") else []
        # Values that become "known after apply" show as null in after; mark them.
        rendered, sensitive_paths = [], []
        for p in paths:
            label = fmt_path(p)
            if is_marked(bs, p) or is_marked(as_, p):
                sensitive_paths.append(label)
                label += " (sensitive, value hidden)"
            elif is_marked(au, p):
                label += " (known after apply)"
            rendered.append(label)
        entry = {"address": addr, "action": kind, "type": rtype, "changed": rendered[: max_paths * 4]}
        if rc.get("previous_address"):
            entry["previous_address"] = rc["previous_address"]
        reason = rc.get("action_reason")
        if reason:
            entry["reason"] = REASONS.get(reason, reason)
        if ch.get("replace_paths"):
            entry["replace_paths"] = [fmt_path(p) for p in ch["replace_paths"]]
        if ch.get("importing"):
            entry["importing"] = True
        if kind != "no-op" or entry.get("previous_address") or entry.get("importing"):
            changes.append(entry)

        why = entry.get("reason", "")
        forced = ", ".join(entry.get("replace_paths", []))
        detail = "; ".join(x for x in (why, f"forced by: {forced}" if forced else "") if x)
        if kind in ("delete", "replace"):
            stateful = bool(STATEFUL_TYPES.match(rtype))
            verb = "destroyed" if kind == "delete" else "replaced (destroy and re-create)"
            sev = "critical" if stateful else "high"
            msg = f"will be {verb}" + (" - stateful resource, data loss possible" if stateful else "")
            add(findings, sev, f"plan.{kind}", addr, msg + (f" ({detail})" if detail else ""))
            if kind == "delete" and rc.get("action_reason") in (
                "delete_because_no_resource_config",
                "delete_because_count_index",
                "delete_because_each_key",
                "delete_because_wrong_repetition",
                "delete_because_no_module",
            ):
                add(
                    findings,
                    "medium",
                    "plan.maybe_moved",
                    addr,
                    "destroy caused by an address change? if the object was renamed or moved, add a moved block "
                    "(terraform-state-operations: state_moves.py) instead of destroying it",
                )
        if sensitive_paths and kind in ("update", "replace"):
            add(
                findings,
                "medium",
                "plan.sensitive_change",
                addr,
                f"sensitive attribute(s) change: {', '.join(sensitive_paths[:max_paths])} (values hidden)",
            )
        if kind in ("update", "replace", "create") and SECURITY_TYPES.match(rtype):
            add(findings, "medium", "plan.security_change", addr, f"security-relevant {kind}: review the policy/rule")
        if kind in ("update", "replace") and isinstance(before, dict) and isinstance(after, dict):
            for attr in PROTECTION_ATTRS:
                if before.get(attr) is True and after.get(attr) is False:
                    add(findings, "high", "plan.protection_disabled", addr, f"{attr} changes from true to false")
        if ch.get("importing"):
            add(findings, "info", "plan.import", addr, "imported into state by this plan")
        if rc.get("previous_address"):
            add(findings, "info", "plan.moved", addr, f"moved from {rc['previous_address']} (no destroy)")

    for name, oc in (plan.get("output_changes") or {}).items():
        kind = classify(oc.get("actions") or [])
        if kind == "no-op":
            continue
        if oc.get("before_sensitive") is True or oc.get("after_sensitive") is True:
            add(findings, "low", "plan.sensitive_output", f"output.{name}", f"sensitive output {kind} (value hidden)")
    drift = plan.get("resource_drift") or []
    if drift:
        add(
            findings,
            "medium",
            "plan.drift",
            "-",
            f"{len(drift)} resource(s) changed outside Terraform since the last apply; "
            "review with terraform-drift-cost-review before applying",
        )
    if plan.get("errored"):
        add(findings, "critical", "plan.errored", "-", "the plan errored; it is incomplete and must not be applied")
    elif plan.get("complete") is False:
        add(findings, "medium", "plan.incomplete", "-", "plan is incomplete (deferred changes); run plan again later")
    if plan.get("applyable") is False and not plan.get("errored"):
        add(findings, "info", "plan.not_applyable", "-", "nothing to apply")
    findings.sort(key=lambda f: (-SEVERITIES.index(f["severity"]), f["address"]))
    return {
        "terraform_version": plan.get("terraform_version"),
        "counts": counts,
        "changes": changes,
        "findings": findings,
    }


def summary_line(counts: dict) -> str:
    order = ["create", "update", "replace", "delete", "forget", "read", "no-op"]
    keys = order + sorted(k for k in counts if k not in order)
    return ", ".join(f"{counts[k]} {k}" for k in keys if counts.get(k))


def render_text(result: dict, show_changes: bool) -> str:
    lines = [f"Plan: {summary_line(result['counts']) or 'no changes'}"]
    for f in result["findings"]:
        lines.append(f"{f['severity'].upper():8} {f['address']}: {f['message']}  [{f['check']}]")
    if show_changes:
        lines.append("")
        for c in result["changes"]:
            extra = f" <- {c['previous_address']}" if c.get("previous_address") else ""
            lines.append(f"  {c['action']:8} {c['address']}{extra}")
            for p in c["changed"]:
                lines.append(f"             ~ {p}")
    return "\n".join(lines)


def render_markdown(result: dict) -> str:
    icon = {"critical": "CRITICAL", "high": "HIGH", "medium": "MEDIUM", "low": "LOW", "info": "INFO"}
    out = ["### Terraform plan review", "", f"**{summary_line(result['counts']) or 'No changes'}**", ""]
    if result["findings"]:
        out += ["| Severity | Address | Finding |", "| --- | --- | --- |"]
        for f in result["findings"]:
            msg = f["message"].replace("|", "\\|")
            out.append(f"| {icon[f['severity']]} | `{f['address']}` | {msg} |")
        out.append("")
    risky = [c for c in result["changes"] if c["action"] in ("delete", "replace")]
    if risky:
        out += ["<details><summary>Destroys and replacements</summary>", ""]
        for c in risky:
            out.append(f"- `{c['address']}` ({c['action']}): {', '.join(c.get('replace_paths', [])) or '-'}")
        out += ["", "</details>"]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("plan", help="plan JSON from `terraform show -json tfplan` (or - for stdin)")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("--markdown", action="store_true", help="print a Markdown summary for a PR comment")
    p.add_argument("--changes", action="store_true", help="also list every change with changed attribute paths")
    p.add_argument("--fail-on", choices=[*SEVERITIES, "none"], default="high", help="exit 1 at this severity")
    args = p.parse_args(argv)
    try:
        plan = load_plan(args.plan)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    result = review(plan)
    if args.json:
        print(json.dumps(result, indent=2))
    elif args.markdown:
        print(render_markdown(result))
    else:
        print(render_text(result, args.changes))
    if args.fail_on == "none":
        return 0
    limit = SEVERITIES.index(args.fail_on)
    return 1 if any(SEVERITIES.index(f["severity"]) >= limit for f in result["findings"]) else 0


if __name__ == "__main__":
    sys.exit(main())
