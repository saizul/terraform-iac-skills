#!/usr/bin/env python3
"""Audit the structure and interface of a reusable Terraform/OpenTofu module.

Checks: standard files (main.tf, variables.tf, outputs.tf, versions.tf), README that
documents every input and output, CHANGELOG, examples/ and tests/*.tftest.hcl, provider
or backend blocks inside a reusable module, hard-coded names that collide when the module
is used twice, hard-coded regions, availability zones and account IDs, `[0]` indexes on
count resources in outputs, prevent_destroy that callers cannot override, tfvars files
that callers never read, and modules without outputs or with very large interfaces.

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
NAME_ATTRS = {"name", "bucket", "identifier", "cluster_name", "function_name", "role_name", "table_name", "repository"}
REGION_RE = re.compile(r"^(us|eu|ap|sa|ca|me|af|il|mx)-(north|south|east|west|central|northeast|southeast)-\d[a-z]?$")
ACCOUNT_RE = re.compile(r"(?<!\d)\d{12}(?!\d)")
INDEX_ZERO = re.compile(r"\b([a-z][a-z0-9]*_[a-z0-9_]+)\.([A-Za-z_][\w-]*)\[0\]")


def add(findings, severity, check, file, line, message):
    findings.append({"severity": severity, "check": check, "file": file, "line": line, "message": message})


def audit(directory: Path, kind: str = "module"):
    findings: list[dict] = []
    blocks, errors = load_tf_dir(directory)
    if not blocks:
        return findings, errors
    module = kind == "module"
    d = str(directory)
    files = {p.name for p in directory.iterdir() if p.is_file()}
    expected = ["main.tf", "variables.tf", "outputs.tf"]
    for name in expected:
        if name not in files:
            add(findings, "low", "layout.file", d, 0, f"no {name}: keep the standard file layout")
    if not ({"versions.tf", "terraform.tf", "providers.tf"} & files):
        add(findings, "low", "layout.versions", d, 0, "no versions.tf (terraform block with required_providers)")

    variables = [b for b in blocks if b.type == "variable" and b.labels]
    outputs = [b for b in blocks if b.type == "output" and b.labels]
    resources = [b for b in blocks if b.type == "resource" and len(b.labels) == 2]

    if module:
        readme = next((directory / n for n in ("README.md", "readme.md", "README") if (directory / n).exists()), None)
        if readme is None:
            add(
                findings,
                "medium",
                "docs.readme",
                d,
                0,
                "no README.md: document purpose, usage example, inputs and outputs (terraform-docs can generate them)",
            )  # noqa: E501
        else:
            text = readme.read_text(encoding="utf-8", errors="replace")
            missing_in = [b.labels[0] for b in variables if b.labels[0] not in text]
            missing_out = [b.labels[0] for b in outputs if b.labels[0] not in text]
            if missing_in:
                add(
                    findings,
                    "low",
                    "docs.inputs",
                    str(readme),
                    0,
                    f"README does not mention input(s): {', '.join(missing_in[:10])}",
                )
            if missing_out:
                add(
                    findings,
                    "low",
                    "docs.outputs",
                    str(readme),
                    0,
                    f"README does not mention output(s): {', '.join(missing_out[:10])}",
                )
        if not ({"CHANGELOG.md", "CHANGELOG"} & files):
            add(
                findings,
                "low",
                "docs.changelog",
                d,
                0,
                "no CHANGELOG.md: callers need to see breaking changes before bumping the version",
            )
        examples = directory / "examples"
        if not examples.is_dir():
            add(findings, "low", "layout.examples", d, 0, "no examples/ directory with a runnable example")
        elif not any(examples.rglob("*.tf")):
            add(findings, "low", "layout.examples", str(examples), 0, "examples/ contains no .tf files")
        if not any(directory.glob("tests/*.tftest.hcl")) and not any(directory.glob("*.tftest.hcl")):
            add(
                findings,
                "info",
                "tests.missing",
                d,
                0,
                "no tests/*.tftest.hcl: add `terraform test` cases (plan-only runs are cheap)",
            )
        for b in blocks:
            if b.type == "provider":
                add(
                    findings,
                    "high",
                    "module.provider_block",
                    b.file,
                    b.line,
                    f'provider "{b.labels[0] if b.labels else "?"}" configured inside a reusable module: callers '
                    "cannot use count/for_each/depends_on on it and cannot remove it cleanly; declare "
                    "configuration_aliases in required_providers and let the root module pass providers",
                )
            if b.type == "terraform" and (b.blocks("backend") or b.blocks("cloud")):
                add(
                    findings,
                    "high",
                    "module.backend",
                    b.file,
                    b.line,
                    "backend/cloud block in a reusable module: only root modules configure state",
                )
        for tv in sorted(directory.glob("*.tfvars")):
            add(
                findings,
                "low",
                "module.tfvars",
                str(tv),
                0,
                "tfvars file in a reusable module: callers never read it; put defaults in variables",
            )
        for r in resources:
            for a in r.body:
                if isinstance(a, Attr) and a.name in NAME_ATTRS:
                    if isinstance(a.value, str) and not isinstance(a.value, Expr) and a.value:
                        add(
                            findings,
                            "medium",
                            "module.hardcoded_name",
                            a.file,
                            a.line,
                            f"{r.labels[0]}.{r.labels[1]}: {a.name} is a literal; two instances of the module "
                            'will collide. Derive it from a variable (e.g. "${var.name}-...")',
                        )
            for lc in r.blocks("lifecycle"):
                if lc.get("prevent_destroy") is True:
                    add(
                        findings,
                        "info",
                        "module.prevent_destroy",
                        lc.file,
                        lc.line,
                        f"{r.labels[0]}.{r.labels[1]}: prevent_destroy cannot be overridden by callers "
                        "(lifecycle arguments must be literals)",
                    )
        if not outputs:
            add(findings, "low", "interface.no_outputs", d, 0, "no outputs: expose ids/ARNs callers need")
        if len(variables) > 40:
            add(
                findings,
                "info",
                "interface.large",
                d,
                0,
                f"{len(variables)} input variables: consider object-typed variables or splitting the module",
            )

    # hard-coded environment details (root and module)
    stack = list(resources) + [b for b in blocks if b.type in ("data", "module", "locals")]
    while stack:
        b = stack.pop()
        for item in b.body:
            if isinstance(item, Block):
                stack.append(item)
                continue
            vals = item.value if isinstance(item.value, list) else [item.value]
            for v in vals:
                if not isinstance(v, str) or isinstance(v, Expr):
                    continue
                if item.name in ("region", "availability_zone", "availability_zones", "location") and (
                    REGION_RE.match(v) or REGION_RE.match(v[:-1])
                ):
                    if module:
                        add(
                            findings,
                            "medium",
                            "module.hardcoded_region",
                            item.file,
                            item.line,
                            f'{item.name} = "{v}" is hard-coded: take it from a variable or the provider',
                        )
                    break
                if ACCOUNT_RE.search(v) and ("arn:" in v or item.name.endswith(("account_id", "owner"))):
                    add(
                        findings,
                        "medium",
                        "hardcoded_account_id",
                        item.file,
                        item.line,
                        f"{item.name}: hard-coded AWS account id; use data.aws_caller_identity or a variable",
                    )
                    break

    counted = {(r.labels[0], r.labels[1]) for r in resources if "count" in r.attrs()}
    for o in outputs:
        for rtype, rname in INDEX_ZERO.findall(o.raw("value")):
            if (rtype, rname) in counted and "try(" not in o.raw("value"):
                add(
                    findings,
                    "medium",
                    "output.count_index",
                    o.file,
                    o.line,
                    f"output {o.labels[0]} uses {rtype}.{rname}[0], which fails when count = 0; "
                    f"use one({rtype}.{rname}[*].<attr>) or try()",
                )
    findings.sort(key=lambda x: (-SEVERITIES.index(x["severity"]), x["file"], x["line"]))
    return findings, errors


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("path", help="module directory")
    p.add_argument(
        "--kind",
        choices=["module", "root"],
        default="module",
        help="root relaxes the reusable-module rules (default: module)",
    )
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("--fail-on", choices=[*SEVERITIES, "none"], default="medium", help="exit 1 at this severity")
    args = p.parse_args(argv)
    directory = Path(args.path)
    if not directory.is_dir():
        print(f"error: {directory} is not a directory", file=sys.stderr)
        return 2
    findings, errors = audit(directory, args.kind)
    if not findings and not errors and not list(directory.glob("*.tf")) and not list(directory.glob("*.tofu")):
        print(f"error: no .tf files in {directory}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"findings": findings, "parse_errors": errors}, indent=2))
    else:
        for e in errors:
            print(f"PARSE    {e}")
        for f in findings:
            loc = f"{f['file']}:{f['line']}" if f["line"] else f["file"]
            print(f"{f['severity'].upper():8} {loc}: {f['message']}  [{f['check']}]")
        print(f"\n{len(findings)} finding(s)")
    if args.fail_on == "none":
        return 0
    limit = SEVERITIES.index(args.fail_on)
    return 1 if any(SEVERITIES.index(f["severity"]) >= limit for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
