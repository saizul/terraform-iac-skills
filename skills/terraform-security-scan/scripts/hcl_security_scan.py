#!/usr/bin/env python3
"""Scan Terraform/OpenTofu HCL for common misconfigurations, offline and without terraform init.

Checks AWS, Google Cloud and Azure resources for: security groups and firewalls open to
the internet (SSH/RDP/database ports, all ports), public S3/GCS buckets and ACLs, disabled
public access blocks, unencrypted RDS/EBS/EFS storage, public databases, wildcard IAM
policies and trust policies, IMDSv1, hard-coded secrets (values never printed), KMS key
rotation, public EKS endpoints and weak Azure storage settings.

It reads the HCL text with a small built-in parser: literal values and simple `var.x`
defaults are evaluated, other expressions are not. Treat it as a fast first pass next to
tools such as Checkov, Trivy or tflint, not a replacement.

Suppress a finding with a comment inside the block or on the line above it:
    # tfscan:ignore=SG001 reason why this is acceptable

Exit codes: 0 = nothing at or above --fail-on, 1 = findings, 2 = error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


# --- hcl-parser start (identical in every script that reads .tf files; tests enforce it) ---
class Expr(str):
    """An HCL expression that is not a plain literal (reference, function call, template)."""


class Attr:
    def __init__(self, name, value, raw, line, file=""):
        self.name, self.value, self.raw, self.line, self.file = name, value, raw, line, file


class Block:
    def __init__(self, btype, labels, body, line, end_line, file=""):
        self.type, self.labels, self.body = btype, labels, body
        self.line, self.end_line, self.file = line, end_line, file

    def attrs(self):
        return {i.name: i for i in self.body if isinstance(i, Attr)}

    def get(self, name, default=None):
        a = self.attrs().get(name)
        return a.value if a else default

    def raw(self, name, default=""):
        a = self.attrs().get(name)
        return a.raw if a else default

    def blocks(self, btype=None):
        return [i for i in self.body if isinstance(i, Block) and (btype is None or i.type == btype)]

    @property
    def address(self):
        return ".".join([*([] if self.type == "resource" else [self.type]), *self.labels])


class HCLError(ValueError):
    pass


class _Parser:
    def __init__(self, text, file=""):
        self.s, self.i, self.n, self.file = text, 0, len(text), file

    def line(self, pos=None):
        return self.s.count("\n", 0, self.i if pos is None else pos) + 1

    def err(self, msg):
        raise HCLError(f"{self.file or '<input>'}:{self.line()}: {msg}")

    def skip_ws(self, newlines=True):
        s = self.s
        while self.i < self.n:
            c = s[self.i]
            if c in " \t\r" or (newlines and c == "\n"):
                self.i += 1
            elif c == "#" or s.startswith("//", self.i):
                while self.i < self.n and s[self.i] != "\n":
                    self.i += 1
            elif s.startswith("/*", self.i):
                end = s.find("*/", self.i + 2)
                self.i = self.n if end == -1 else end + 2
            else:
                break

    def ident(self):
        start = self.i
        while self.i < self.n and (self.s[self.i].isalnum() or self.s[self.i] in "_-"):
            self.i += 1
        return self.s[start : self.i]

    def skip_string(self):
        """At an opening quote; move past the closing quote (handles ${ } and %{ })."""
        s = self.s
        self.i += 1
        while self.i < self.n:
            c = s[self.i]
            if c == "\\":
                self.i += 2
            elif c == '"':
                self.i += 1
                return
            elif c in "$%" and s.startswith("{", self.i + 1):
                self.i += 2
                self.skip_until_close("}")
            elif c == "\n":
                self.err("unterminated string")
            else:
                self.i += 1
        self.err("unterminated string")

    def skip_heredoc(self):
        m = re.compile(r"<<-?([A-Za-z_][A-Za-z0-9_]*)[ \t]*\r?\n").match(self.s, self.i)
        if not m:
            return False
        end = re.compile(r"^[ \t]*" + re.escape(m.group(1)) + r"[ \t]*$", re.M).search(self.s, m.end())
        if not end:
            self.err("unterminated heredoc")
        self.i = end.end()
        return True

    def skip_until_close(self, close):
        """Inside a bracket/interpolation: move past the matching close character."""
        pairs = {"(": ")", "[": "]", "{": "}"}
        stack = [close]
        s = self.s
        while self.i < self.n:
            c = s[self.i]
            if c == '"':
                self.skip_string()
            elif c == "<" and s.startswith("<<", self.i) and self.skip_heredoc():
                pass
            elif c == "#" or s.startswith("//", self.i) or s.startswith("/*", self.i):
                self.skip_ws(newlines=False)
            elif c in pairs:
                stack.append(pairs[c])
                self.i += 1
            elif c in ")]}":
                if c != stack[-1]:
                    self.err(f"unexpected '{c}'")
                stack.pop()
                self.i += 1
                if not stack:
                    return
            else:
                self.i += 1
        self.err(f"missing '{close}'")

    def expression(self):
        """Read an attribute expression up to the end of line (or an unmatched '}')."""
        s = self.s
        start = self.i
        while self.i < self.n:
            c = s[self.i]
            if c in {"\n", "}"}:
                break
            if c == '"':
                self.skip_string()
            elif c == "<" and s.startswith("<<", self.i) and self.skip_heredoc():
                pass
            elif c == "#" or s.startswith("//", self.i):
                break
            elif s.startswith("/*", self.i):
                self.skip_ws(newlines=False)
            elif c in "([{":
                self.i += 1
                self.skip_until_close({"(": ")", "[": "]", "{": "}"}[c])
            else:
                self.i += 1
        raw = s[start : self.i].strip()
        # Expressions may continue on the next line after a binary operator or "?"/":".
        if raw and raw[-1] in "?:+-*/&|=<>," and self.i < self.n and s[self.i] == "\n":
            self.i += 1
            rest = self.expression()
            raw = f"{raw} {rest}"
        return raw

    def body(self, closing):
        items = []
        while True:
            self.skip_ws()
            if self.i >= self.n:
                if closing:
                    self.err("missing '}'")
                return items
            if self.s[self.i] == "}":
                if not closing:
                    self.err("unexpected '}'")
                self.i += 1
                return items
            start = self.i
            name = self.ident()
            if not name:
                self.err(f"unexpected character {self.s[self.i]!r}")
            self.skip_ws(newlines=False)
            if self.s.startswith("=", self.i) and not self.s.startswith("==", self.i):
                self.i += 1
                self.skip_ws(newlines=False)
                line = self.line(start)
                raw = self.expression()
                items.append(Attr(name, parse_value(raw), raw, line, self.file))
                continue
            labels = []
            while self.i < self.n and self.s[self.i] != "{":
                if self.s[self.i] == '"':
                    p = self.i
                    self.skip_string()
                    labels.append(self.s[p + 1 : self.i - 1])
                else:
                    lab = self.ident()
                    if not lab:
                        self.err(f"expected '{{' after block type '{name}'")
                    labels.append(lab)
                self.skip_ws(newlines=False)
            if self.i >= self.n:
                self.err(f"expected '{{' after block type '{name}'")
            line = self.line(start)
            self.i += 1
            inner = self.body(True)
            items.append(Block(name, labels, inner, line, self.line(self.i - 1), self.file))


def _split_top(text, seps):
    parts, depth, cur, i = [], 0, [], 0
    while i < len(text):
        c = text[i]
        if c == '"':
            j = i + 1
            while j < len(text) and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            cur.append(text[i : j + 1])
            i = j + 1
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if depth == 0 and c in seps:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    parts.append("".join(cur))
    return [p.strip() for p in parts if p.strip()]


def _strip_comments(text):
    return re.sub(r'("(?:\\.|[^"\\])*")|#[^\n]*|//[^\n]*|/\*.*?\*/', lambda m: m.group(1) or "", text, flags=re.S)


def parse_value(raw):
    """Turn a literal expression into Python values; anything else becomes Expr(raw)."""
    t = raw.strip()
    if re.fullmatch(r'"(?:\\.|[^"\\])*"', t, re.S):
        inner = t[1:-1]
        if "${" in inner or "%{" in inner:
            return Expr(t)
        return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), inner)
    m = re.fullmatch(r"<<(-?)([A-Za-z_]\w*)[ \t]*\r?\n(.*?)^[ \t]*\2[ \t]*", t, re.S | re.M)
    if m:
        return m.group(3) if "${" not in m.group(3) else Expr(t)
    if t in ("true", "false"):
        return t == "true"
    if t == "null":
        return None
    if re.fullmatch(r"-?\d+(\.\d+)?([eE][+-]?\d+)?", t):
        return float(t) if any(ch in t for ch in ".eE") else int(t)
    if t.startswith("[") and t.endswith("]") and _balanced(t):
        return [parse_value(p) for p in _split_top(_strip_comments(t[1:-1]), ",")]
    if t.startswith("{") and t.endswith("}") and _balanced(t):
        out = {}
        for part in _split_top(_strip_comments(t[1:-1]), ",\n"):
            kv = re.match(r'^("(?:\\.|[^"\\])*"|[A-Za-z_][\w-]*)\s*[=:]\s*(.+)$', part, re.S)
            if not kv:
                return Expr(t)
            key = kv.group(1).strip('"')
            out[key] = parse_value(kv.group(2))
        return out
    return Expr(t)


def _balanced(t):
    depth = 0
    in_str = False
    i = 0
    while i < len(t):
        c = t[i]
        if in_str:
            if c == "\\":
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0 and i != len(t) - 1:
                return False
        i += 1
    return depth == 0


def parse_hcl(text, file=""):
    """Parse HCL native syntax into a list of Attr and Block items."""
    return _Parser(text.replace("\r\n", "\n"), file).body(False)


def load_tf_dir(path, recursive=False):
    """Return (blocks, errors) for every *.tf / *.tofu file in a directory (or one file)."""
    path = Path(path)
    if path.is_file():
        files = [path]
    else:
        pattern = "**/*" if recursive else "*"
        files = sorted(
            p
            for p in path.glob(pattern)
            if p.suffix in (".tf", ".tofu") and p.is_file() and ".terraform" not in p.parts
        )
    blocks, errors = [], []
    for f in files:
        try:
            items = parse_hcl(f.read_text(encoding="utf-8"), str(f))
        except (HCLError, UnicodeDecodeError) as exc:
            errors.append(str(exc))
            continue
        blocks.extend(i for i in items if isinstance(i, Block))
    return blocks, errors


# --- hcl-parser end ---

SEVERITIES = ["info", "low", "medium", "high", "critical"]
OPEN_CIDRS = {"0.0.0.0/0", "::/0", "*", "internet", "any"}
ADMIN_PORTS = {22: "SSH", 3389: "RDP", 5985: "WinRM", 5986: "WinRM"}
DATA_PORTS = {
    3306: "MySQL",
    5432: "PostgreSQL",
    1433: "SQL Server",
    1521: "Oracle",
    6379: "Redis",
    27017: "MongoDB",
    9200: "Elasticsearch",
    11211: "Memcached",
    2375: "Docker API",
    6443: "Kubernetes API",
}
WEB_PORTS = {80, 443}
SECRET_NAME = re.compile(
    r"(^|_)(password|passwd|secret|secret_key|access_key|api_key|apikey|token|auth_token|private_key|"
    r"client_secret|master_password|admin_password|connection_string)$",
    re.I,
)
NOT_SECRET_NAME = re.compile(
    r"(_arn|_id|_ids|_name|_length|_version|_path|_type|_wo_version|_enabled)$|"
    r"^(creation_token|client_token|idempotency_token|token_type|key_name)$",
    re.I,
)
IAM_POLICY_TYPES = {
    "aws_iam_policy": "policy",
    "aws_iam_role_policy": "policy",
    "aws_iam_user_policy": "policy",
    "aws_iam_group_policy": "policy",
}

RULES = {
    "SG001": "Ingress open to the internet on an admin port (SSH/RDP/WinRM)",
    "SG002": "Ingress open to the internet on a database/cache/control-plane port",
    "SG003": "Ingress open to the internet on all ports or protocols",
    "SG004": "Ingress open to the internet on a non-web port",
    "S3001": "S3 bucket ACL grants public access",
    "S3002": "S3 public access block disables a protection",
    "S3003": "S3 bucket without a public access block in this configuration",
    "S3004": "S3 bucket policy allows Principal * without a condition",
    "GCS001": "GCS bucket IAM grants allUsers / allAuthenticatedUsers",
    "GCS002": "GCS bucket without uniform bucket-level access",
    "ENC001": "RDS storage not encrypted",
    "ENC002": "EBS volume not encrypted",
    "ENC003": "EFS file system not encrypted",
    "ENC004": "Instance block device explicitly unencrypted",
    "DB001": "Database publicly accessible",
    "DB002": "Cloud SQL authorized network open to the internet",
    "IAM001": "IAM policy allows all actions",
    "IAM002": "IAM policy allows a service-wide wildcard action",
    "IAM003": "IAM trust policy allows any principal",
    "IAM004": "Long-lived IAM access key managed in Terraform",
    "SEC001": "Hard-coded secret in configuration",
    "EC2001": "Instance metadata service allows IMDSv1",
    "KMS001": "KMS key rotation not enabled",
    "EKS001": "EKS API endpoint public to the whole internet",
    "AZ001": "Azure storage account allows public blob access",
    "AZ002": "Azure storage account allows plain HTTP",
    "AZ003": "Azure storage account allows TLS below 1.2",
}


class Scanner:
    def __init__(self, blocks):
        self.blocks = blocks
        self.findings = []
        self.var_defaults = {}
        for b in blocks:
            if b.type == "variable" and b.labels and "default" in b.attrs():
                self.var_defaults[b.labels[0]] = b.get("default")

    # -- helpers -------------------------------------------------------------
    def resolve(self, value):
        if isinstance(value, Expr):
            m = re.fullmatch(r"var\.([A-Za-z_][\w-]*)", value.strip())
            if m and m.group(1) in self.var_defaults:
                return self.var_defaults[m.group(1)]
        if isinstance(value, list):
            return [self.resolve(v) for v in value]
        return value

    def val(self, block, name, default=None):
        a = block.attrs().get(name)
        return self.resolve(a.value) if a else default

    def add(self, rule, severity, block, message, fix, line=None):
        self.findings.append(
            {
                "rule": rule,
                "severity": severity,
                "title": RULES[rule],
                "file": block.file,
                "line": line or block.line,
                "end_line": block.end_line,
                "address": block.address,
                "message": message,
                "fix": fix,
            }
        )

    def resources(self, *types):
        for b in self.blocks:
            if b.type == "resource" and len(b.labels) == 2 and b.labels[0] in types:
                yield b

    @staticmethod
    def as_list(v):
        if v is None:
            return []
        return v if isinstance(v, list) else [v]

    def is_open(self, cidrs) -> bool:
        return any(isinstance(c, str) and c.strip().lower() in OPEN_CIDRS for c in self.as_list(self.resolve(cidrs)))

    @staticmethod
    def _int(v, default=None):
        try:
            return int(v)
        except (TypeError, ValueError):
            return default

    def port_rule(self, block, from_port, to_port, protocol, where, line=None):
        proto = str(protocol if protocol is not None else "tcp").lower()
        if proto in ("-1", "all"):
            self.add("SG003", "critical", block, f"{where}: all protocols and ports open to the internet", FIX_SG, line)
            return
        if proto in ("icmp", "icmpv6", "1", "58"):
            return
        fp, tp = self._int(from_port, None), self._int(to_port, None)
        if fp is None or tp is None:
            return
        if fp <= 1 and tp >= 65535:
            self.add("SG003", "critical", block, f"{where}: all ports open to the internet", FIX_SG, line)
            return
        hits_admin = [f"{p} ({n})" for p, n in ADMIN_PORTS.items() if fp <= p <= tp]
        hits_data = [f"{p} ({n})" for p, n in DATA_PORTS.items() if fp <= p <= tp]
        if hits_admin:
            self.add("SG001", "critical", block, f"{where}: {', '.join(hits_admin)} open to the internet", FIX_SG, line)
        elif hits_data:
            self.add("SG002", "critical", block, f"{where}: {', '.join(hits_data)} open to the internet", FIX_SG, line)
        elif not (fp in WEB_PORTS and tp in WEB_PORTS):
            self.add("SG004", "high", block, f"{where}: ports {fp}-{tp} open to the internet", FIX_SG, line)

    # -- checks --------------------------------------------------------------
    def check_network(self):
        for b in self.resources("aws_security_group"):
            for ing in b.blocks("ingress"):
                if self.is_open(self.val(ing, "cidr_blocks")) or self.is_open(self.val(ing, "ipv6_cidr_blocks")):
                    self.port_rule(
                        b,
                        self.val(ing, "from_port"),
                        self.val(ing, "to_port"),
                        self.val(ing, "protocol"),
                        "ingress",
                        ing.line,
                    )
            for dyn in b.blocks("dynamic"):
                if dyn.labels == ["ingress"]:
                    for content in dyn.blocks("content"):
                        if self.is_open(self.val(content, "cidr_blocks")):
                            self.port_rule(
                                b,
                                self.val(content, "from_port"),
                                self.val(content, "to_port"),
                                self.val(content, "protocol"),
                                "dynamic ingress",
                                content.line,
                            )
        for b in self.resources("aws_security_group_rule"):
            if str(self.val(b, "type", "")).lower() == "ingress" and (
                self.is_open(self.val(b, "cidr_blocks")) or self.is_open(self.val(b, "ipv6_cidr_blocks"))
            ):
                self.port_rule(b, self.val(b, "from_port"), self.val(b, "to_port"), self.val(b, "protocol"), "rule")
        for b in self.resources("aws_vpc_security_group_ingress_rule"):
            if self.is_open(self.val(b, "cidr_ipv4")) or self.is_open(self.val(b, "cidr_ipv6")):
                proto = self.val(b, "ip_protocol")
                self.port_rule(b, self.val(b, "from_port"), self.val(b, "to_port"), proto, "rule")
        for b in self.resources("google_compute_firewall"):
            direction = str(self.val(b, "direction", "INGRESS")).upper()
            if direction != "INGRESS" or not self.is_open(self.val(b, "source_ranges")):
                continue
            for allow in b.blocks("allow"):
                proto = str(self.val(allow, "protocol", "all"))
                ports = self.as_list(self.val(allow, "ports"))
                if not ports:
                    self.port_rule(b, 0, 65535, "all" if proto == "all" else proto, "allow", allow.line)
                for port in ports:
                    lo, _, hi = str(port).partition("-")
                    self.port_rule(b, lo, hi or lo, proto, "allow", allow.line)
        nsg_rules = list(self.resources("azurerm_network_security_rule"))
        for nsg in self.resources("azurerm_network_security_group"):
            nsg_rules += nsg.blocks("security_rule")
        for r in nsg_rules:
            if (
                str(self.val(r, "direction", "")).lower() != "inbound"
                or str(self.val(r, "access", "")).lower() != "allow"
            ):
                continue
            src = self.as_list(self.val(r, "source_address_prefix")) + self.as_list(
                self.val(r, "source_address_prefixes")
            )
            if not self.is_open(src):
                continue
            owner = r if r.type == "resource" else self._owner(r)
            ports = self.as_list(self.val(r, "destination_port_range")) + self.as_list(
                self.val(r, "destination_port_ranges")
            )
            for port in ports:
                port = str(port)
                if port == "*":
                    self.port_rule(owner, 0, 65535, "tcp", "security rule", r.line)
                else:
                    lo, _, hi = port.partition("-")
                    proto = str(self.val(r, "protocol", "tcp")).lower()
                    proto = "tcp" if proto in ("*", "any") else proto
                    self.port_rule(owner, lo, hi or lo, proto, "security rule", r.line)

    def _owner(self, inner):
        for b in self.blocks:
            if b.file == inner.file and b.line <= inner.line <= b.end_line:
                return b
        return inner

    def check_storage(self):
        pab_targets = set()
        for b in self.resources("aws_s3_bucket_public_access_block"):
            pab_targets.add(b.raw("bucket"))
            off = [
                k
                for k in ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets")
                if self.val(b, k) is False
            ]
            missing = [
                k
                for k in ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets")
                if k not in b.attrs()
            ]
            if off or missing:
                self.add(
                    "S3002",
                    "high",
                    b,
                    "public access protections off or unset (default false): " + ", ".join(off + missing),
                    "set all four block/ignore/restrict arguments to true unless the bucket must be public",
                )
        for b in self.resources("aws_s3_bucket"):
            acl = self.val(b, "acl")
            if isinstance(acl, str) and acl.startswith("public-"):
                self.add("S3001", "critical", b, f"acl = {acl}", FIX_S3_ACL)
            name = b.labels[1]
            if not any(re.search(rf"aws_s3_bucket\.{re.escape(name)}\b", t) for t in pab_targets):
                self.add(
                    "S3003",
                    "medium",
                    b,
                    "no aws_s3_bucket_public_access_block for this bucket in the scanned files",
                    "add aws_s3_bucket_public_access_block (or confirm the account-level block is on)",
                )
        for b in self.resources("aws_s3_bucket_acl"):
            acl = self.val(b, "acl")
            if isinstance(acl, str) and acl.startswith("public-"):
                self.add("S3001", "critical", b, f"acl = {acl}", FIX_S3_ACL)
        for b in self.resources("aws_s3_bucket_policy"):
            text = b.raw("policy")
            if _principal_star(text) and not re.search(r"\bCondition\b", text):
                self.add(
                    "S3004",
                    "high",
                    b,
                    "policy grants Principal * without a Condition",
                    "restrict the principal or add conditions (aws:SourceVpce, aws:PrincipalOrgID, ...)",
                )
        for b in self.resources(
            "google_storage_bucket_iam_member", "google_storage_bucket_iam_binding", "google_storage_bucket_acl"
        ):
            members = self.as_list(self.val(b, "member")) + self.as_list(self.val(b, "members"))
            members += self.as_list(self.val(b, "role_entity"))
            if any(isinstance(m, str) and re.search(r"allUsers|allAuthenticatedUsers", m) for m in members):
                self.add(
                    "GCS001",
                    "critical",
                    b,
                    "bucket is readable by allUsers/allAuthenticatedUsers",
                    "remove public members; serve public content through a CDN with signed URLs if needed",
                )
        for b in self.resources("google_storage_bucket"):
            if self.val(b, "uniform_bucket_level_access") is not True:
                self.add(
                    "GCS002",
                    "low",
                    b,
                    "uniform_bucket_level_access is not true",
                    'set uniform_bucket_level_access = true and public_access_prevention = "enforced"',
                )
        for b in self.resources("azurerm_storage_account"):
            if (
                self.val(b, "allow_nested_items_to_be_public") is True
                or self.val(b, "allow_blob_public_access") is True
            ):
                self.add(
                    "AZ001",
                    "high",
                    b,
                    "public blob access allowed",
                    "set allow_nested_items_to_be_public = false",
                )
            if self.val(b, "https_traffic_only_enabled") is False or self.val(b, "enable_https_traffic_only") is False:
                self.add("AZ002", "high", b, "HTTP traffic allowed", "set https_traffic_only_enabled = true")
            tls = self.val(b, "min_tls_version")
            if isinstance(tls, str) and tls in ("TLS1_0", "TLS1_1"):
                self.add("AZ003", "medium", b, f"min_tls_version = {tls}", 'set min_tls_version = "TLS1_2"')

    def check_encryption(self):
        for b in self.resources("aws_db_instance", "aws_rds_cluster"):
            if self.val(b, "storage_encrypted") is not True and not b.attrs().get("replicate_source_db"):
                self.add(
                    "ENC001",
                    "high",
                    b,
                    "storage_encrypted is not true",
                    "set storage_encrypted = true (and kms_key_id); existing instances need a snapshot restore",
                )
            if self.val(b, "publicly_accessible") is True:
                self.add(
                    "DB001",
                    "high",
                    b,
                    "publicly_accessible = true",
                    "set publicly_accessible = false; reach it through a bastion, VPN or private link",
                )
        for b in self.resources("aws_ebs_volume"):
            if self.val(b, "encrypted") is not True:
                self.add(
                    "ENC002",
                    "medium",
                    b,
                    "encrypted is not true (fine only if EBS encryption by default is on for the account)",
                    "set encrypted = true or enable aws_ebs_encryption_by_default",
                )
        for b in self.resources("aws_efs_file_system"):
            if self.val(b, "encrypted") is not True:
                self.add("ENC003", "medium", b, "encrypted is not true", "set encrypted = true")
        for b in self.resources("aws_instance", "aws_launch_template"):
            for dev in b.blocks("root_block_device") + b.blocks("ebs_block_device"):
                if self.val(dev, "encrypted") is False:
                    self.add("ENC004", "medium", b, f"{dev.type} encrypted = false", "set encrypted = true", dev.line)
            meta = b.blocks("metadata_options")
            tokens = self.val(meta[0], "http_tokens") if meta else None
            endpoint = self.val(meta[0], "http_endpoint") if meta else None
            if endpoint != "disabled" and tokens != "required":
                self.add(
                    "EC2001",
                    "medium",
                    b,
                    'metadata_options.http_tokens is not "required" (IMDSv1 allowed)',
                    'add metadata_options { http_tokens = "required" }',
                )
        for b in self.resources("google_sql_database_instance"):
            for s in b.blocks("settings"):
                for ipc in s.blocks("ip_configuration"):
                    for net in ipc.blocks("authorized_networks"):
                        if self.is_open(self.val(net, "value")):
                            self.add(
                                "DB002",
                                "critical",
                                b,
                                "authorized_networks contains 0.0.0.0/0",
                                "use private IP or the Cloud SQL Auth Proxy; list only known CIDRs",
                                net.line,
                            )
        for b in self.resources("aws_kms_key"):
            spec = self.val(b, "customer_master_key_spec", "SYMMETRIC_DEFAULT")
            if spec == "SYMMETRIC_DEFAULT" and self.val(b, "enable_key_rotation") is not True:
                self.add("KMS001", "low", b, "enable_key_rotation is not true", "set enable_key_rotation = true")
        for b in self.resources("aws_eks_cluster"):
            for vpc in b.blocks("vpc_config"):
                public = self.val(vpc, "endpoint_public_access", True)
                cidrs = self.val(vpc, "public_access_cidrs")
                if public is not False and (cidrs is None or self.is_open(cidrs)):
                    self.add(
                        "EKS001",
                        "medium",
                        b,
                        "API endpoint is public and not restricted by public_access_cidrs",
                        "set endpoint_public_access = false or restrict public_access_cidrs",
                        vpc.line,
                    )

    def check_iam(self):
        docs = []
        for b in self.blocks:
            if b.type == "resource" and len(b.labels) == 2 and b.labels[0] in IAM_POLICY_TYPES:
                docs.append((b, b.raw(IAM_POLICY_TYPES[b.labels[0]])))
        for b in self.blocks:
            if b.type == "data" and b.labels[:1] == ["aws_iam_policy_document"]:
                for st in b.blocks("statement"):
                    if str(self.val(st, "effect", "Allow")) != "Allow":
                        continue
                    actions = [a for a in self.as_list(self.val(st, "actions")) if isinstance(a, str)]
                    resources = [r for r in self.as_list(self.val(st, "resources")) if isinstance(r, str)]
                    self._iam_actions(b, actions, resources, st.line)
                    for pr in st.blocks("principals"):
                        if self.val(pr, "type") in ("AWS", "*") and "*" in self.as_list(self.val(pr, "identifiers")):
                            if not st.blocks("condition"):
                                self.add(
                                    "IAM003",
                                    "critical",
                                    b,
                                    "statement allows principal * without a condition",
                                    "name the principals (account, role ARN) or add conditions",
                                    st.line,
                                )
        for b, text in docs:
            for stmt in _statements(text):
                if stmt["effect"] != "Allow":
                    continue
                self._iam_actions(b, stmt["actions"], stmt["resources"], b.line)
        for b in self.resources("aws_iam_role"):
            text = b.raw("assume_role_policy")
            if _principal_star(text) and not re.search(r"\bCondition\b", text):
                self.add(
                    "IAM003",
                    "critical",
                    b,
                    "trust policy lets any AWS principal assume the role",
                    "restrict Principal to specific accounts/roles or an OIDC provider with conditions",
                )
        for b in self.resources("aws_iam_access_key"):
            self.add(
                "IAM004",
                "low",
                b,
                "long-lived access key; its secret ends up in the state file",
                "prefer IAM roles / OIDC federation; if required, use pgp_key and rotate",
            )

    def _iam_actions(self, block, actions, resources, line):
        if "*" in actions:
            sev = "critical" if (not resources or "*" in resources) else "high"
            self.add(
                "IAM001", sev, block, 'Allow statement with Action "*"', "grant only the actions the role needs", line
            )
            return
        wild = sorted({a for a in actions if re.fullmatch(r"[a-z0-9-]+:\*", a)})
        if wild:
            self.add(
                "IAM002",
                "medium",
                block,
                f"service-wide wildcard actions: {', '.join(wild)}",
                "list specific actions (use IAM Access Analyzer policy generation)",
                line,
            )

    def check_secrets(self):
        for b in self.blocks:
            if b.type in ("variable", "output", "locals", "terraform", "moved", "import", "check"):
                continue
            stack = [b]
            while stack:
                cur = stack.pop()
                for item in cur.body:
                    if isinstance(item, Block):
                        stack.append(item)
                        continue
                    if not SECRET_NAME.search(item.name) or NOT_SECRET_NAME.search(item.name):
                        continue
                    if isinstance(item.value, str) and not isinstance(item.value, Expr) and len(item.value) >= 4:
                        sev = "critical" if b.type == "provider" else "high"
                        self.add(
                            "SEC001",
                            sev,
                            b,
                            f"{item.name} is a literal string (value hidden)",
                            "rotate it, then pass it via a sensitive variable, a secrets manager data source, "
                            "or a write-only argument; never commit it",
                            item.line,
                        )
        for b in self.blocks:
            if b.type == "variable" and b.labels and SECRET_NAME.search(b.labels[0]):
                d = b.get("default")
                if isinstance(d, str) and not isinstance(d, Expr) and len(d) >= 4:
                    self.add(
                        "SEC001",
                        "high",
                        b,
                        f"variable {b.labels[0]} has a literal default (value hidden)",
                        "remove the default and supply it from a secret store or TF_VAR_ environment variable",
                    )

    def run(self):
        self.check_network()
        self.check_storage()
        self.check_encryption()
        self.check_iam()
        self.check_secrets()
        return self.findings


FIX_SG = "restrict the CIDR to known ranges, use a load balancer, SSM Session Manager or a VPN for admin access"
FIX_S3_ACL = "remove the public ACL, set object_ownership = BucketOwnerEnforced and use a public access block"


def _principal_star(text: str) -> bool:
    return bool(
        re.search(r'"?Principal"?\s*[:=]\s*"\*"', text)
        or re.search(r'"?Principal"?\s*[:=]\s*\{[^}]*"?AWS"?\s*[:=]\s*(\[\s*)?"\*"', text, re.S)
    )


def _statements(text: str) -> list[dict]:
    """Extract Effect/Action/Resource from JSON or jsonencode() policy text (best effort)."""
    out = []
    chunks = re.split(r'(?="?Effect"?\s*[:=])', text)
    for chunk in chunks[1:]:
        em = re.match(r'"?Effect"?\s*[:=]\s*"(\w+)"', chunk)
        if not em:
            continue

        def grab(key, chunk=chunk):
            m = re.search(rf'"?{key}"?\s*[:=]\s*(\[[^\]]*\]|"[^"]*")', chunk)
            if not m:
                return []
            return re.findall(r'"([^"]*)"', m.group(1))

        out.append({"effect": em.group(1), "actions": grab("Action"), "resources": grab("Resource")})
    return out


def apply_ignores(findings):
    cache: dict[str, list[str]] = {}
    kept = []
    for f in findings:
        lines = cache.setdefault(f["file"], _read_lines(f["file"]))
        lo = max(f["line"] - 2, 0)
        hi = min(f.get("end_line") or f["line"], len(lines))
        window = "\n".join(lines[lo:hi])
        ignored = set()
        for m in re.finditer(r"tfscan:ignore=([A-Z0-9,]+)", window):
            ignored.update(m.group(1).split(","))
        if f["rule"] not in ignored and "ALL" not in ignored:
            kept.append(f)
    return kept


def _read_lines(path):
    try:
        return Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []


def scan(paths, recursive=True):
    blocks, errors = [], []
    for p in paths:
        b, e = load_tf_dir(p, recursive=recursive)
        blocks += b
        errors += e
    findings = apply_ignores(Scanner(blocks).run())
    findings.sort(key=lambda f: (-SEVERITIES.index(f["severity"]), f["file"], f["line"], f["rule"]))
    return findings, errors, len(blocks)


def to_sarif(findings):
    level = {"critical": "error", "high": "error", "medium": "warning", "low": "note", "info": "note"}
    rules = [{"id": k, "shortDescription": {"text": v}} for k, v in RULES.items()]
    results = [
        {
            "ruleId": f["rule"],
            "level": level[f["severity"]],
            "message": {"text": f"{f['address']}: {f['message']}. Fix: {f['fix']}"},
            "locations": [
                {"physicalLocation": {"artifactLocation": {"uri": f["file"]}, "region": {"startLine": f["line"]}}}
            ],
        }
        for f in findings
    ]
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{"tool": {"driver": {"name": "hcl_security_scan", "rules": rules}}, "results": results}],
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__.splitlines()[0], epilog="Rules: " + ", ".join(f"{k} {v}" for k, v in RULES.items())
    )
    p.add_argument("paths", nargs="+", help=".tf files or directories (scanned recursively)")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("--sarif", action="store_true", help="print SARIF 2.1.0 (GitHub code scanning)")
    p.add_argument("--no-recursive", action="store_true", help="only scan the top directory")
    p.add_argument("--fail-on", choices=[*SEVERITIES, "none"], default="high", help="exit 1 at this severity")
    p.add_argument("--skip", default="", help="comma-separated rule ids to skip, e.g. S3003,KMS001")
    args = p.parse_args(argv)
    for path in args.paths:
        if not Path(path).exists():
            print(f"error: {path} does not exist", file=sys.stderr)
            return 2
    findings, errors, n_blocks = scan(args.paths, recursive=not args.no_recursive)
    skip = {s.strip() for s in args.skip.split(",") if s.strip()}
    findings = [f for f in findings if f["rule"] not in skip]
    if args.sarif:
        print(json.dumps(to_sarif(findings), indent=2))
    elif args.json:
        print(json.dumps({"findings": findings, "parse_errors": errors, "blocks": n_blocks}, indent=2))
    else:
        for e in errors:
            print(f"PARSE    {e}")
        for f in findings:
            print(f"{f['severity'].upper():8} {f['rule']} {f['file']}:{f['line']} {f['address']}: {f['message']}")
            print(f"         fix: {f['fix']}")
        counts = {s: sum(1 for f in findings if f["severity"] == s) for s in reversed(SEVERITIES)}
        parts = ", ".join(f"{v} {k}" for k, v in counts.items() if v)
        print(f"\n{len(findings)} finding(s)" + (f": {parts}" if parts else ""))
    if errors and not n_blocks:
        return 2
    if args.fail_on == "none":
        return 0
    limit = SEVERITIES.index(args.fail_on)
    return 1 if any(SEVERITIES.index(f["severity"]) >= limit for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
