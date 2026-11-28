#!/usr/bin/env python3
"""Lint Terraform/OpenTofu variables, outputs, locals and tfvars files in a module directory.

Checks: variables without description or type, `type = any`, secret-looking variables not
marked sensitive or with a literal default, unused and undeclared variables, unused
locals, non-snake_case names, enum-like variables without validation, outputs without
description, outputs that expose secrets without `sensitive = true`, outputs that return
a whole resource object, tfvars keys that no variable declares and literal secrets in
committed tfvars files. Secret values are never printed.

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
SECRET_NAME = re.compile(
    r"(^|_)(password|passwd|secret|secrets|token|api_key|apikey|private_key|client_secret|access_key|"
    r"secret_key|credentials?|connection_string|auth_key|ssh_key|kubeconfig)($|_)",
    re.I,
)
NOT_SECRET_NAME = re.compile(
    r"(_arn|_id|_ids|_name|_names|_length|_version|_path|_paths|_type|_enabled|_rotation_days|_ttl|_file|_count)$",
    re.I,
)
SECRET_ATTR = re.compile(
    r"\.(password|master_password|admin_password|secret|client_secret|private_key_pem|private_key_openssh|"
    r"private_key|token|access_key|secret_access_key|primary_access_key|secondary_access_key|"
    r"primary_connection_string|connection_string|kube_config_raw|kube_admin_config_raw|ses_smtp_password_v4|"
    r"bearer_token)\b|\brandom_password\.[\w-]+\.result\b"
)
ENUM_NAME = re.compile(r"^(env|environment|stage|tier|log_level|sku|plan)$")
SNAKE = re.compile(r"^[a-z][a-z0-9_]*$")
REF_VAR = re.compile(r"\bvar\.([A-Za-z_][\w-]*)")
REF_LOCAL = re.compile(r"\blocal\.([A-Za-z_][\w-]*)")
RESOURCE_REF = re.compile(r"^(module\.[A-Za-z_][\w-]*|[a-z][a-z0-9]*_[a-z0-9_]+\.[A-Za-z_][\w-]*)(\[[^\]]*\])?$")


def is_secret_name(name: str) -> bool:
    return bool(SECRET_NAME.search(name)) and not NOT_SECRET_NAME.search(name)


def all_raws(block):
    """Every attribute expression in a block, recursively (plus dynamic/for_each labels)."""
    out = []
    for item in block.body:
        if isinstance(item, Attr):
            out.append(item.raw)
        else:
            out.extend(all_raws(item))
    return out


def add(findings, severity, check, file, line, subject, message):
    findings.append(
        {"severity": severity, "check": check, "file": file, "line": line, "subject": subject, "message": message}
    )


def lint_module(directory: Path, extra_tfvars=()) -> tuple[list[dict], list[str]]:
    blocks, errors = load_tf_dir(directory)
    findings: list[dict] = []
    variables = {b.labels[0]: b for b in blocks if b.type == "variable" and b.labels}
    outputs = [b for b in blocks if b.type == "output" and b.labels]
    local_defs = {}
    for b in blocks:
        if b.type == "locals":
            for a in b.body:
                if isinstance(a, Attr):
                    local_defs[a.name] = a
    used_vars, used_locals = set(), set()
    for b in blocks:
        if b.type == "variable":
            continue
        for raw in all_raws(b):
            used_vars.update(REF_VAR.findall(raw))
            used_locals.update(REF_LOCAL.findall(raw))

    for name, b in sorted(variables.items()):
        attrs = b.attrs()
        f = b.file
        if not SNAKE.match(name):
            add(findings, "low", "variable.naming", f, b.line, f"var.{name}", "use snake_case names")
        if not str(b.get("description", "") or "").strip():
            add(findings, "low", "variable.description", f, b.line, f"var.{name}", "no description")
        if "type" not in attrs:
            add(findings, "medium", "variable.type", f, b.line, f"var.{name}", "no type constraint")
        elif b.raw("type").strip() == "any":
            add(findings, "low", "variable.type_any", f, b.line, f"var.{name}", "type = any: use a precise type")
        sensitive = b.get("sensitive") is True
        if is_secret_name(name):
            if not sensitive:
                add(
                    findings,
                    "high",
                    "variable.not_sensitive",
                    f,
                    b.line,
                    f"var.{name}",
                    "looks like a secret but is not marked sensitive = true",
                )
            d = b.get("default")
            if isinstance(d, str) and not isinstance(d, Expr) and d:
                add(
                    findings,
                    "high",
                    "variable.secret_default",
                    f,
                    b.line,
                    f"var.{name}",
                    "secret has a literal default (value hidden): remove it and pass the value at runtime",
                )
        if name not in used_vars:
            add(findings, "medium", "variable.unused", f, b.line, f"var.{name}", "declared but never referenced")
        if ENUM_NAME.match(name) and not b.blocks("validation") and b.raw("type").strip() in ("string", ""):
            add(
                findings,
                "info",
                "variable.validation",
                f,
                b.line,
                f"var.{name}",
                "enum-like variable without a validation block (e.g. contains([...], var.x))",
            )
    for name in sorted(used_vars - set(variables)):
        add(findings, "high", "variable.undeclared", str(directory), 0, f"var.{name}", "referenced but not declared")

    for b in outputs:
        name = b.labels[0]
        f = b.file
        value = b.raw("value")
        if not SNAKE.match(name):
            add(findings, "low", "output.naming", f, b.line, f"output.{name}", "use snake_case names")
        if not str(b.get("description", "") or "").strip():
            add(findings, "low", "output.description", f, b.line, f"output.{name}", "no description")
        if b.get("sensitive") is not True:
            secret_vars = [
                v
                for v in REF_VAR.findall(value)
                if v in variables and (variables[v].get("sensitive") is True or is_secret_name(v))
            ]
            if secret_vars or SECRET_ATTR.search(value) or is_secret_name(name):
                add(
                    findings,
                    "high",
                    "output.not_sensitive",
                    f,
                    b.line,
                    f"output.{name}",
                    "exposes a secret-looking value without sensitive = true",
                )
        if RESOURCE_REF.match(value.strip()):
            add(
                findings,
                "low",
                "output.whole_object",
                f,
                b.line,
                f"output.{name}",
                f"returns the whole object {value.strip()}: output the attributes callers need",
            )

    for name, a in sorted(local_defs.items()):
        if name not in used_locals:
            add(findings, "low", "local.unused", a.file, a.line, f"local.{name}", "defined but never referenced")

    tfvars = sorted(p for p in directory.glob("*.tfvars") if p.is_file()) + [Path(p) for p in extra_tfvars]
    for tv in tfvars:
        try:
            items = parse_hcl(tv.read_text(encoding="utf-8"), str(tv))
        except (HCLError, OSError, UnicodeDecodeError) as exc:
            errors.append(str(exc))
            continue
        committed = tv.name == "terraform.tfvars" or tv.name.endswith(".auto.tfvars")
        for a in items:
            if not isinstance(a, Attr):
                continue
            if a.name not in variables:
                add(
                    findings,
                    "medium",
                    "tfvars.undeclared",
                    str(tv),
                    a.line,
                    a.name,
                    "set in tfvars but no variable declares it (typo or removed variable)",
                )
            if is_secret_name(a.name) and isinstance(a.value, str) and not isinstance(a.value, Expr) and a.value:
                sev = "high" if committed else "medium"
                add(
                    findings,
                    sev,
                    "tfvars.secret",
                    str(tv),
                    a.line,
                    a.name,
                    "literal secret in a tfvars file (value hidden): use TF_VAR_ env vars or a secret store; "
                    "keep the file out of git",
                )
    findings.sort(key=lambda x: (-SEVERITIES.index(x["severity"]), x["file"], x["line"]))
    return findings, errors


def module_dirs(paths, recursive):
    dirs = []
    for p in paths:
        p = Path(p)
        if p.is_file():
            p = p.parent
        if recursive:
            found = {f.parent for f in p.rglob("*.tf") if ".terraform" not in f.parts}
            dirs.extend(sorted(found))
        else:
            dirs.append(p)
    return dirs


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("paths", nargs="+", help="module directories")
    p.add_argument("-r", "--recursive", action="store_true", help="lint every directory with .tf files below PATH")
    p.add_argument("--var-file", action="append", default=[], help="extra .tfvars file to check (repeatable)")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("--fail-on", choices=[*SEVERITIES, "none"], default="medium", help="exit 1 at this severity")
    args = p.parse_args(argv)
    for path in args.paths:
        if not Path(path).exists():
            print(f"error: {path} does not exist", file=sys.stderr)
            return 2
    all_findings, all_errors = [], []
    for d in module_dirs(args.paths, args.recursive):
        f, e = lint_module(d, args.var_file)
        all_findings += f
        all_errors += e
    if args.json:
        print(json.dumps({"findings": all_findings, "parse_errors": all_errors}, indent=2))
    else:
        for e in all_errors:
            print(f"PARSE    {e}")
        for f in all_findings:
            print(f"{f['severity'].upper():8} {f['file']}:{f['line']} {f['subject']}: {f['message']}  [{f['check']}]")
        print(f"\n{len(all_findings)} finding(s)")
    if args.fail_on == "none":
        return 0
    limit = SEVERITIES.index(args.fail_on)
    return 1 if any(SEVERITIES.index(f["severity"]) >= limit for f in all_findings) else 0


if __name__ == "__main__":
    sys.exit(main())
