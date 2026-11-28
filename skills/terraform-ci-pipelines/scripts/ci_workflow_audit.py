#!/usr/bin/env python3
"""Audit GitHub Actions workflows that run Terraform/OpenTofu, and AWS OIDC trust policies.

Workflow checks (text based, no YAML library needed): long-lived cloud keys instead of
OIDC (values never printed), OIDC login without `id-token: write`, no `permissions:`,
apply on pull_request events, `pull_request_target` that checks out PR code, apply
without a saved plan file, apply jobs without an `environment:` approval gate or a
`concurrency:` group, `-lock=false`, missing `-input=false`, TF_LOG debug output, actions
pinned to a branch, and plan files uploaded as artifacts without a short retention.

Trust policy checks (--trust-policy, IAM role trust JSON): GitHub OIDC federation without
a `sub` condition, wildcard repositories or branches in `sub`, missing `aud`, and
wildcards used with StringEquals.

Exit codes: 0 = nothing at or above --fail-on, 1 = findings, 2 = error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SEVERITIES = ["info", "low", "medium", "high", "critical"]
TF = r"\b(?:terraform|tofu)"
APPLY_RE = re.compile(TF + r"\s+apply\b([^\n]*)")
PLAN_RE = re.compile(TF + r"\s+plan\b([^\n]*)")
STATIC_KEY_RE = re.compile(
    r"^\s*(AWS_SECRET_ACCESS_KEY|AWS_ACCESS_KEY_ID|AWS_SESSION_TOKEN|ARM_CLIENT_SECRET|ARM_ACCESS_KEY|"
    r"GOOGLE_CREDENTIALS|GOOGLE_APPLICATION_CREDENTIALS_JSON|aws-secret-access-key|aws-access-key-id|"
    r"credentials_json|DIGITALOCEAN_TOKEN|CLOUDFLARE_API_TOKEN)\s*:\s*(.+?)\s*$",
    re.M,
)
OIDC_RE = re.compile(r"^\s*(role-to-assume|workload_identity_provider|workload-identity-provider)\s*:", re.M)
AZURE_LOGIN_RE = re.compile(r"uses:\s*azure/login@")
MUTABLE_USES = re.compile(r"^\s*-?\s*uses:\s*([\w.-]+/[\w./-]+)@(main|master|HEAD|latest|develop|dev)\s*$", re.M)
UNVERSIONED_USES = re.compile(r"^\s*-?\s*uses:\s*([\w.-]+/[\w.-]+(?:/[\w./-]+)?)\s*$", re.M)


def add(findings, severity, check, file, line, message):
    findings.append({"severity": severity, "check": check, "file": file, "line": line, "message": message})


def line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def top_level_section(text: str, key: str) -> str:
    m = re.search(rf"^['\"]?{key}['\"]?\s*:(.*)$", text, re.M)
    if not m:
        return ""
    rest = text[m.end() :]
    end = re.search(r"^\S", rest, re.M)
    return m.group(1) + "\n" + (rest[: end.start()] if end else rest)


def triggers(text: str) -> set[str]:
    section = top_level_section(text, "on") or top_level_section(text, "true")
    names = set(
        re.findall(r"\b(pull_request_target|pull_request|push|workflow_dispatch|schedule|merge_group)\b", section)
    )
    return names


def jobs(text: str) -> list[tuple[str, int, str]]:
    m = re.search(r"^jobs\s*:\s*$", text, re.M)
    if not m:
        return []
    body_start = m.end()
    rest = text[body_start:]
    end = re.search(r"^\S", rest, re.M)
    body = rest[: end.start()] if end else rest
    out = []
    heads = list(re.finditer(r"^( {2}|\t)([A-Za-z_][\w-]*)\s*:\s*$", body, re.M))
    for i, h in enumerate(heads):
        stop = heads[i + 1].start() if i + 1 < len(heads) else len(body)
        out.append((h.group(2), line_of(text, body_start + h.start()) + 0, body[h.start() : stop]))
    return out


def audit_workflow(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8")
    f = str(path)
    findings: list[dict] = []
    if not re.search(TF + r"\s+(init|plan|apply|validate|fmt)\b", text) and "setup-terraform" not in text:
        if "setup-opentofu" not in text:
            return findings
    events = triggers(text)
    has_permissions = bool(re.search(r"^\s*permissions\s*:", text, re.M))
    id_token = bool(re.search(r"id-token\s*:\s*write", text)) or bool(
        re.search(r"^\s*permissions\s*:\s*write-all", text, re.M)
    )
    if not has_permissions:
        add(
            findings,
            "medium",
            "ci.permissions",
            f,
            1,
            "no permissions: block; the GITHUB_TOKEN gets the repository default. Set least privilege, e.g. "
            "contents: read, pull-requests: write, id-token: write",
        )  # noqa: E501
    for m in STATIC_KEY_RE.finditer(text):
        key, value = m.group(1), m.group(2)
        if "${{" in value:
            add(
                findings,
                "medium",
                "ci.static_credentials",
                f,
                line_of(text, m.start()),
                f"{key} comes from a long-lived secret: switch to OIDC federation (no stored cloud keys)",
            )
        elif value.strip("'\"") and not value.startswith("#"):
            add(
                findings,
                "critical",
                "ci.literal_credentials",
                f,
                line_of(text, m.start()),
                f"{key} has a literal value in the workflow (value hidden): rotate it now and use OIDC",
            )
    uses_oidc = bool(OIDC_RE.search(text)) or (
        bool(AZURE_LOGIN_RE.search(text)) and "client-secret" not in text and "creds:" not in text
    )
    if uses_oidc and not id_token:
        m = OIDC_RE.search(text) or AZURE_LOGIN_RE.search(text)
        add(
            findings,
            "high",
            "ci.oidc_permission",
            f,
            line_of(text, m.start()),
            "OIDC login without `permissions: id-token: write`: the job cannot request a token",
        )
    for m in MUTABLE_USES.finditer(text):
        add(
            findings,
            "medium",
            "ci.mutable_action",
            f,
            line_of(text, m.start()),
            f"{m.group(1)}@{m.group(2)} follows a branch; pin a release tag or a full commit SHA",
        )
    for m in UNVERSIONED_USES.finditer(text):
        if not m.group(1).startswith(("./", "docker://")):
            add(
                findings,
                "medium",
                "ci.mutable_action",
                f,
                line_of(text, m.start()),
                f"{m.group(1)} has no version; pin a release tag or a full commit SHA",
            )
    if "pull_request_target" in events and re.search(r"github\.event\.pull_request\.head\.(sha|ref)", text):
        add(
            findings,
            "critical",
            "ci.pr_target_checkout",
            f,
            1,
            "pull_request_target checks out PR code: untrusted code runs with secrets and cloud credentials",
        )
    for m in re.finditer(r"-lock=false", text):
        add(
            findings,
            "high",
            "ci.lock_disabled",
            f,
            line_of(text, m.start()),
            "-lock=false lets two runs write the same state at once",
        )
    for m in re.finditer(r"TF_LOG\s*:\s*['\"]?(TRACE|DEBUG)", text, re.I):
        add(
            findings,
            "medium",
            "ci.tf_log",
            f,
            line_of(text, m.start()),
            "TF_LOG debug/trace output can print secrets and request bodies into the job log",
        )
    tf_input_off = bool(re.search(r"TF_INPUT\s*:\s*['\"]?(false|0)", text, re.I))
    for rx in (PLAN_RE, APPLY_RE):
        for m in rx.finditer(text):
            if "-input=false" not in m.group(1) and not tf_input_off:
                add(
                    findings,
                    "low",
                    "ci.input",
                    f,
                    line_of(text, m.start()),
                    "add -input=false (or TF_INPUT: false) so a missing variable fails instead of hanging",
                )
    if re.search(r"actions/upload-artifact@", text) and re.search(r"tfplan|\.tfplan|plan\.out|plan\.bin", text):
        if "retention-days" not in text:
            add(
                findings,
                "low",
                "ci.plan_artifact",
                f,
                1,
                "plan file uploaded as an artifact: it contains sensitive values in plain text; set a short "
                "retention-days and restrict who can download it",
            )
    workflow_has_concurrency = bool(re.search(r"^concurrency\s*:", text, re.M))
    for name, jline, jtext in jobs(text):
        applies = list(APPLY_RE.finditer(jtext))
        if not applies:
            continue
        cond = re.search(r"^\s{4}if\s*:\s*(.+)$", jtext, re.M)
        guarded = bool(cond and re.search(r"push|refs/heads/|event_name\s*!=\s*'pull_request'|workflow_dispatch",
                                          cond.group(1)))  # fmt: skip
        if events & {"pull_request", "pull_request_target"} and not guarded:
            add(
                findings,
                "high",
                "ci.apply_on_pr",
                f,
                jline,
                f"job {name} runs apply on pull_request events: unreviewed, unmerged code changes infrastructure "
                "(guard it with if: github.event_name == 'push' && github.ref == 'refs/heads/main')",
            )
        if not re.search(r"^\s{4}environment\s*:", jtext, re.M):
            add(
                findings,
                "medium",
                "ci.no_environment",
                f,
                jline,
                f"job {name} applies without an environment: add one with required reviewers as the approval gate",
            )
        if not workflow_has_concurrency and not re.search(r"^\s{4}concurrency\s*:", jtext, re.M):
            add(
                findings,
                "medium",
                "ci.no_concurrency",
                f,
                jline,
                f"job {name} applies without a concurrency group: parallel runs queue on the state lock or fail",
            )
        for m in applies:
            args = [a for a in m.group(1).split() if a not in ("\\", "|")]
            saved = [a for a in args if not a.startswith("-") and not a.startswith("#")]
            if not saved:
                add(
                    findings,
                    "medium",
                    "ci.apply_without_plan",
                    f,
                    jline + jtext.count("\n", 0, m.start()),
                    f"job {name}: apply without a saved plan file applies changes nobody reviewed; use "
                    "`plan -out=tfplan` and `apply tfplan`",
                )
    findings.sort(key=lambda x: (-SEVERITIES.index(x["severity"]), x["file"], x["line"]))
    return findings


def _as_list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def audit_trust_policy(path: Path) -> list[dict]:
    f = str(path)
    findings: list[dict] = []
    doc = json.loads(path.read_text(encoding="utf-8"))
    for i, st in enumerate(_as_list(doc.get("Statement"))):
        principal = st.get("Principal") or {}
        fed = _as_list(principal.get("Federated")) if isinstance(principal, dict) else []
        if not any("token.actions.githubusercontent.com" in str(x) for x in fed):
            continue
        if st.get("Effect", "Allow") != "Allow":
            continue
        cond = st.get("Condition") or {}
        subs, auds = [], []
        for op, kv in cond.items():
            if not isinstance(kv, dict):
                continue
            for key, val in kv.items():
                values = [str(v) for v in _as_list(val)]
                if key.endswith(":sub"):
                    subs += [(op, v) for v in values]
                elif key.endswith(":aud"):
                    auds += values
                if "StringEquals" in op and any("*" in v for v in values):
                    add(
                        findings,
                        "low",
                        "trust.wildcard_equals",
                        f,
                        0,
                        f"Statement[{i}]: {key} uses wildcards with {op}: they match literally; use StringLike",
                    )
        where = f"Statement[{i}]"
        if not subs:
            add(
                findings,
                "critical",
                "trust.no_sub",
                f,
                0,
                f"{where}: GitHub OIDC without a token.actions.githubusercontent.com:sub condition: any "
                "repository on GitHub can assume this role",
            )
        for _op, v in subs:
            m = re.match(r"^repo:([^/:]+)/([^:]*)(?::(.*))?$", v)
            if v in ("*", "repo:*") or (m is None and "*" in v) or (m and "*" in m.group(1)):
                add(findings, "critical", "trust.sub_wildcard", f, 0, f"{where}: sub {v!r} matches any repository")
            elif m and "*" in m.group(2):
                add(
                    findings,
                    "high",
                    "trust.sub_repo_wildcard",
                    f,
                    0,
                    f"{where}: sub {v!r} lets every matching repository assume the role; name one repository",
                )
            elif m and (m.group(3) or "") == "*":
                add(
                    findings,
                    "medium",
                    "trust.sub_any_ref",
                    f,
                    0,
                    f"{where}: sub {v!r} allows every branch, tag and pull request; restrict to "
                    "ref:refs/heads/main or environment:<name> for apply roles",
                )
        if not auds:
            add(
                findings,
                "medium",
                "trust.no_aud",
                f,
                0,
                f'{where}: no :aud condition; add "token.actions.githubusercontent.com:aud": "sts.amazonaws.com"',
            )
    return findings


def collect(paths):
    files = []
    for p in paths:
        p = Path(p)
        if p.is_dir():
            files += sorted(x for x in p.rglob("*") if x.suffix in (".yml", ".yaml") and x.is_file())
        else:
            files.append(p)
    return files


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("paths", nargs="*", default=[".github/workflows"], help="workflow files or directories")
    p.add_argument("--trust-policy", action="append", default=[], help="IAM trust policy JSON to check (repeatable)")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("--fail-on", choices=[*SEVERITIES, "none"], default="high", help="exit 1 at this severity")
    args = p.parse_args(argv)
    findings = []
    try:
        for path in [] if (args.trust_policy and args.paths == [".github/workflows"]) else collect(args.paths):
            if not path.exists():
                raise OSError(f"{path} does not exist")
            findings += audit_workflow(path)
        for tp in args.trust_policy:
            findings += audit_trust_policy(Path(tp))
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"findings": findings}, indent=2))
    else:
        for x in findings:
            print(f"{x['severity'].upper():8} {x['file']}:{x['line']} {x['message']}  [{x['check']}]")
        print(f"\n{len(findings)} finding(s)")
    if args.fail_on == "none":
        return 0
    limit = SEVERITIES.index(args.fail_on)
    return 1 if any(SEVERITIES.index(x["severity"]) >= limit for x in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
