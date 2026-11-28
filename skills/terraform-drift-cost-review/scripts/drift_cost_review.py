#!/usr/bin/env python3
"""Review drift and cost-relevant changes in a Terraform/OpenTofu plan JSON.

Drift: every `resource_drift` entry (changes made outside Terraform, found during refresh),
classified as deleted outside Terraform, security-relevant (IAM, security groups,
firewalls, policies), tags-only or other, and whether the plan will revert it.

Cost signals (no prices, no network): new billable resource types (NAT gateways, load
balancers, databases, clusters, instances, elastic IPs...), size changes such as
instance_type / instance_class / sku / machine_type (up or down), storage, IOPS and
throughput changes, scaling changes (desired/min/max size, node counts, replicas),
multi-AZ, many new resources of one type, and log retention set to never expire.
For dollar estimates run a cost tool such as Infracost on the same plan.

Exit codes: 0 = nothing at or above --fail-on, 1 = findings, 2 = error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys

SEVERITIES = ["info", "low", "medium", "high", "critical"]
BILLABLE = re.compile(
    r"^(aws_(nat_gateway|lb|alb|elb|eip|db_instance|rds_cluster|rds_cluster_instance|elasticache_cluster|"
    r"elasticache_replication_group|eks_cluster|eks_node_group|instance|autoscaling_group|opensearch_domain|"
    r"elasticsearch_domain|redshift_cluster|msk_cluster|kinesis_stream|vpc_endpoint|ec2_transit_gateway\w*|"
    r"networkfirewall_firewall|globalaccelerator_accelerator|fsx_\w+|mq_broker|docdb_cluster_instance|"
    r"neptune_cluster_instance|sagemaker_endpoint|sagemaker_notebook_instance|ecs_service|"
    r"dx_connection|vpn_connection|cloudhsm_v2_hsm|wafv2_web_acl|shield_protection)|"
    r"google_(container_cluster|container_node_pool|compute_instance|compute_instance_group_manager|"
    r"sql_database_instance|redis_instance|compute_router_nat|compute_address|compute_forwarding_rule|"
    r"alloydb_\w+|spanner_instance|bigtable_instance|filestore_instance|dataproc_cluster|composer_environment)|"
    r"azurerm_(kubernetes_cluster\w*|linux_virtual_machine\w*|windows_virtual_machine\w*|virtual_machine\w*|"
    r"mssql_database|mssql_server|postgresql_flexible_server|mysql_flexible_server|redis_cache|firewall|"
    r"application_gateway|nat_gateway|public_ip|lb|cosmosdb_account|app_service_plan|service_plan|"
    r"virtual_network_gateway|api_management|container_app_environment)|"
    r"digitalocean_(droplet|kubernetes_cluster|database_cluster|loadbalancer))$"
)
SIZE_KEYS = {
    "instance_type",
    "instance_class",
    "node_type",
    "machine_type",
    "tier",
    "sku",
    "sku_name",
    "size",
    "vm_size",
    "instance_types",
    "instance_size",
    "node_size",
    "storage_type",
    "volume_type",
    "billing_mode",
    "engine_mode",
}
AMOUNT_KEYS = {
    "allocated_storage",
    "max_allocated_storage",
    "storage_size",
    "disk_size_gb",
    "disk_size",
    "volume_size",
    "size_gb",
    "storage_gb",
    "iops",
    "throughput",
    "provisioned_iops",
    "read_capacity",
    "write_capacity",
    "desired_size",
    "max_size",
    "min_size",
    "desired_capacity",
    "desired_count",
    "node_count",
    "min_node_count",
    "max_node_count",
    "initial_node_count",
    "num_cache_nodes",
    "num_cache_clusters",
    "replicas_per_node_group",
    "number_of_nodes",
    "instance_count",
    "shard_count",
    "memory_size",
    "provisioned_concurrent_executions",
    "reserved_concurrent_executions",
    "capacity",
}
SECURITY_TYPES = re.compile(
    r"^(aws_(iam_\w+|security_group\w*|vpc_security_group_\w+|network_acl\w*|s3_bucket_policy|"
    r"s3_bucket_public_access_block|s3_bucket_acl|kms_key\w*|lambda_permission)|google_(\w+_iam_\w+|compute_firewall)|"
    r"azurerm_(role_assignment|network_security_\w+|key_vault_access_policy))$"
)
SIZE_LADDER = [
    "nano",
    "micro",
    "small",
    "medium",
    "large",
    "xlarge",
    "2xlarge",
    "3xlarge",
    "4xlarge",
    "6xlarge",
    "8xlarge",
    "9xlarge",
    "10xlarge",
    "12xlarge",
    "16xlarge",
    "18xlarge",
    "24xlarge",
    "32xlarge",
    "48xlarge",
    "metal",
]


def load_plan(path: str) -> dict:
    if path == "-":
        text = sys.stdin.read()
    else:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    data = json.loads(text)
    if not isinstance(data, dict) or "format_version" not in data:
        raise ValueError("not a plan JSON: run `terraform show -json tfplan > plan.json` first")
    return data


def classify(actions) -> str:
    a = list(actions or [])
    if a in (["delete", "create"], ["create", "delete"]):
        return "replace"
    return a[0] if len(a) == 1 else "+".join(a)


def flatten(value, prefix="", out=None):
    out = {} if out is None else out
    if isinstance(value, dict):
        for k, v in value.items():
            flatten(v, f"{prefix}.{k}" if prefix else k, out)
    elif isinstance(value, list) and value and all(isinstance(v, (dict, list)) for v in value):
        for i, v in enumerate(value):
            flatten(v, f"{prefix}[{i}]", out)
    else:
        out[prefix] = value
    return out


def leaf(path: str) -> str:
    return re.sub(r"\[\d+\]", "", path.rsplit(".", 1)[-1])


def marked(marks, path: str) -> bool:
    cur = marks
    for part in re.findall(r"[^.\[\]]+", path):
        if cur is True:
            return True
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return False
    return cur is True


def size_rank(value):
    if not isinstance(value, str):
        return None
    suffix = value.rsplit(".", 1)[-1].lower()
    if suffix in SIZE_LADDER:
        return SIZE_LADDER.index(suffix)
    m = re.search(r"-(\d+)$", value)  # e.g. n2-standard-8, db-custom-4-15360 -> last number
    return int(m.group(1)) if m else None


def direction(before, after):
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after) == 1:
        before, after = before[0], after[0]
    if isinstance(before, (int, float)) and isinstance(after, (int, float)) and not isinstance(before, bool):
        return "up" if after > before else "down" if after < before else "same"
    rb, ra = size_rank(before), size_rank(after)
    if rb is not None and ra is not None and str(before).rsplit(".", 1)[0] == str(after).rsplit(".", 1)[0]:
        return "up" if ra > rb else "down" if ra < rb else "same"
    if rb is not None and ra is not None and re.sub(r"\d+$", "", str(before)) == re.sub(r"\d+$", "", str(after)):
        return "up" if ra > rb else "down" if ra < rb else "same"
    if rb is not None and ra is not None and ra != rb and all(isinstance(v, str) and "." in v for v in (before, after)):
        # Different families (t3.medium -> m5.2xlarge): the size step still dominates the price.
        return "up" if ra > rb else "down"
    return "changed"


def add(findings, severity, check, address, message, **extra):
    findings.append({"severity": severity, "check": check, "address": address, "message": message, **extra})


def review(plan: dict, many: int = 5) -> dict:
    findings: list[dict] = []
    planned = {rc.get("address"): rc for rc in plan.get("resource_changes") or []}
    relevant = {r.get("resource") for r in plan.get("relevant_attributes") or []}

    drift = []
    for rc in plan.get("resource_drift") or []:
        addr = rc.get("address", "?")
        ch = rc.get("change") or {}
        kind = classify(ch.get("actions"))
        b, a = flatten(ch.get("before") or {}), flatten(ch.get("after") or {})
        bs, as_ = ch.get("before_sensitive"), ch.get("after_sensitive")
        paths = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
        shown = [p + (" (sensitive)" if marked(bs, p) or marked(as_, p) else "") for p in paths]
        pc = planned.get(addr)
        reverts = bool(pc) and classify((pc.get("change") or {}).get("actions")) in ("update", "replace", "create")
        entry = {"address": addr, "action": kind, "changed": shown[:20], "plan_reverts": reverts}
        drift.append(entry)
        if kind == "delete":
            add(
                findings,
                "high",
                "drift.deleted",
                addr,
                "deleted outside Terraform; the plan will re-create it" if reverts else "deleted outside Terraform",
            )  # noqa: E501
        elif SECURITY_TYPES.match(rc.get("type", "")):
            add(
                findings,
                "high",
                "drift.security",
                addr,
                f"security-relevant change made outside Terraform: {', '.join(shown[:6])} - find out who changed "
                "it and why before the plan reverts it",
            )
        elif paths and all(p.startswith(("tags", "tags_all", "labels")) for p in paths):
            add(findings, "low", "drift.tags", addr, f"tags changed outside Terraform: {', '.join(shown[:6])}")
        else:
            rel = " (affects this plan)" if addr in relevant else ""
            add(
                findings,
                "medium",
                "drift.changed",
                addr,
                f"changed outside Terraform{rel}: {', '.join(shown[:6]) or 'attributes'}",
            )

    creates_by_type: dict[str, list[str]] = {}
    cost = []
    for rc in plan.get("resource_changes") or []:
        if rc.get("mode") == "data":
            continue
        addr = rc.get("address", "?")
        rtype = rc.get("type", "")
        ch = rc.get("change") or {}
        kind = classify(ch.get("actions"))
        if kind == "create":
            creates_by_type.setdefault(rtype, []).append(addr)
            if BILLABLE.match(rtype):
                cost.append({"address": addr, "signal": "new billable resource", "type": rtype})
        if kind not in ("update", "replace"):
            continue
        before, after = ch.get("before") or {}, ch.get("after") or {}
        bflat, aflat = flatten(before), flatten(after)
        sens = (ch.get("before_sensitive"), ch.get("after_sensitive"))
        for path in sorted(set(bflat) | set(aflat)):
            key = leaf(path)
            bv, av = bflat.get(path), aflat.get(path)
            if bv == av or marked(sens[0], path) or marked(sens[1], path):
                continue
            if key in SIZE_KEYS or key in AMOUNT_KEYS:
                d = direction(bv, av)
                sev = "medium" if d in ("up", "changed") else "info"
                verb = {"up": "increases", "down": "decreases", "changed": "changes", "same": "changes"}[d]
                add(
                    findings,
                    sev,
                    f"cost.{'size' if key in SIZE_KEYS else 'amount'}",
                    addr,
                    f"{path} {verb}: {json.dumps(bv)} -> {json.dumps(av)}",
                )
                cost.append({"address": addr, "signal": f"{path} {verb}", "before": bv, "after": av})
            elif key == "multi_az" and av is True:
                add(findings, "medium", "cost.multi_az", addr, "multi_az enabled: roughly doubles instance cost")
                cost.append({"address": addr, "signal": "multi_az enabled"})
            elif key == "retention_in_days" and av == 0:
                add(
                    findings,
                    "low",
                    "cost.log_retention",
                    addr,
                    "retention_in_days = 0 keeps logs forever; storage cost grows without bound",
                )
    for rtype, addrs in sorted(creates_by_type.items()):
        if BILLABLE.match(rtype):
            add(
                findings,
                "medium" if len(addrs) < many else "high",
                "cost.new_billable",
                addrs[0],
                f"creates {len(addrs)} x {rtype}" + (f" ({', '.join(addrs[:4])}...)" if len(addrs) > 4 else ""),
            )
        elif len(addrs) >= many:
            add(findings, "low", "cost.many", addrs[0], f"creates {len(addrs)} x {rtype}: check count/for_each")
    findings.sort(key=lambda f: (-SEVERITIES.index(f["severity"]), f["address"]))
    return {"drift": drift, "cost_signals": cost, "findings": findings}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("plan", help="plan JSON (`terraform plan -out tfplan` or `-refresh-only`, then show -json)")
    p.add_argument("--many", type=int, default=5, help="flag this many new resources of one type (default 5)")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("--fail-on", choices=[*SEVERITIES, "none"], default="high", help="exit 1 at this severity")
    args = p.parse_args(argv)
    try:
        result = review(load_plan(args.plan), args.many)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"Drift: {len(result['drift'])} resource(s) changed outside Terraform")
        print(f"Cost signals: {len(result['cost_signals'])}")
        for f in result["findings"]:
            print(f"{f['severity'].upper():8} {f['address']}: {f['message']}  [{f['check']}]")
    if args.fail_on == "none":
        return 0
    limit = SEVERITIES.index(args.fail_on)
    return 1 if any(SEVERITIES.index(f["severity"]) >= limit for f in result["findings"]) else 0


if __name__ == "__main__":
    sys.exit(main())
