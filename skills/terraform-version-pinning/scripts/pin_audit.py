#!/usr/bin/env python3
"""Audit Terraform/OpenTofu version pinning: required_version, required_providers, the
dependency lock file (.terraform.lock.hcl) and module sources.

Root modules (they own the state) should pin tightly and commit the lock file; reusable
modules should declare minimum versions only. The kind is detected (lock file, backend or
provider blocks = root) or set with --kind.

Checks: missing or unbounded required_version, providers without version or source,
providers used but not declared, legacy `version` in provider blocks, exact pins in
reusable modules, missing lock file, providers missing from the lock file, locked versions
that violate the constraint, lock files with hashes for one platform only, git module
sources without ?ref= or pinned to a branch, registry modules without a version.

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
BUILTIN_PREFIXES = {"terraform"}
BRANCH_REFS = {"main", "master", "develop", "dev", "trunk", "head", "latest", "release"}
REGISTRY_SOURCE = re.compile(r"^([a-z0-9.-]+\.[a-z]{2,}/)?[A-Za-z0-9_-]+/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+(//.*)?$")
GIT_SOURCE = re.compile(r"^(git::|git@|github\.com/|bitbucket\.org/|gitlab\.com/|hg::)")


# -- version constraints ------------------------------------------------------
def parse_version(text):
    m = re.match(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?", text.strip())
    if not m:
        return None, 0
    parts = [int(g) for g in m.groups() if g is not None]
    n = len(parts)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts), n


def parse_constraints(text):
    out = []
    for part in str(text or "").split(","):
        part = part.strip()
        if not part:
            continue
        m = re.match(r"^(~>|>=|<=|!=|=|>|<)?\s*(.+)$", part)
        op = m.group(1) or "="
        ver, n = parse_version(m.group(2))
        if ver is None:
            raise ValueError(f"cannot parse version constraint {part!r}")
        out.append((op, ver, n))
    return out


def satisfies(version: str, constraints) -> bool:
    v, _ = parse_version(version)
    if v is None:
        return False
    for op, c, n in constraints:
        if op == "=" and v != c:
            return False
        if op == "!=" and v == c:
            return False
        if op == ">" and not v > c:
            return False
        if op == ">=" and not v >= c:
            return False
        if op == "<" and not v < c:
            return False
        if op == "<=" and not v <= c:
            return False
        if op == "~>":
            upper = (c[0] + 1, 0, 0) if n <= 2 else (c[0], c[1] + 1, 0)
            if v < c or not v < upper:
                return False
    return True


def has_upper_bound(constraints) -> bool:
    return any(op in ("~>", "<", "<=", "=") for op, _, _ in constraints)


def is_exact(constraints) -> bool:
    return any(op == "=" for op, _, _ in constraints)


# -- audit --------------------------------------------------------------------
def add(findings, severity, check, file, line, subject, message):
    findings.append(
        {"severity": severity, "check": check, "file": file, "line": line, "subject": subject, "message": message}
    )


def parse_lock(path: Path):
    """Return {"namespace/name": {"version", "constraints", "h1", "zh", "line", "address"}}."""
    items = parse_hcl(path.read_text(encoding="utf-8"), str(path))
    out = {}
    for b in items:
        if isinstance(b, Block) and b.type == "provider" and b.labels:
            addr = b.labels[0]
            short = "/".join(addr.split("/")[-2:]).lower()
            hashes = b.get("hashes") or []
            hashes = hashes if isinstance(hashes, list) else []
            out[short] = {
                "address": addr,
                "version": b.get("version"),
                "constraints": b.get("constraints"),
                "h1": sum(1 for h in hashes if isinstance(h, str) and h.startswith("h1:")),
                "zh": sum(1 for h in hashes if isinstance(h, str) and h.startswith("zh:")),
                "line": b.line,
            }
    return out


def detect_kind(directory: Path, blocks) -> str:
    if (directory / ".terraform.lock.hcl").exists():
        return "root"
    for b in blocks:
        if b.type == "terraform" and (b.blocks("backend") or b.blocks("cloud")):
            return "root"
        if b.type == "provider" and any(isinstance(i, Attr) and i.name != "alias" for i in b.body):
            return "root"
    return "module"


def audit_dir(directory: Path, kind: str = "auto"):
    blocks, errors = load_tf_dir(directory)
    findings: list[dict] = []
    if not blocks and not errors:
        return findings, errors, kind
    kind = detect_kind(directory, blocks) if kind == "auto" else kind
    root = kind == "root"
    tf_blocks = [b for b in blocks if b.type == "terraform"]
    anchor = tf_blocks[0] if tf_blocks else blocks[0] if blocks else None
    afile = anchor.file if anchor else str(directory)

    # required_version
    rv = next((b for b in tf_blocks if "required_version" in b.attrs()), None)
    if rv is None:
        add(
            findings,
            "medium",
            "pin.required_version",
            afile,
            anchor.line if anchor else 0,
            "terraform",
            'no required_version: add e.g. required_version = "~> 1.9" (root) or ">= 1.5" (module)',
        )
    else:
        try:
            cons = parse_constraints(rv.get("required_version"))
            if root and not has_upper_bound(cons):
                add(
                    findings,
                    "low",
                    "pin.required_version_unbounded",
                    rv.file,
                    rv.line,
                    "terraform",
                    f"required_version {rv.get('required_version')!r} has no upper bound; a new major/minor "
                    "CLI version can change behaviour",
                )
        except ValueError as exc:
            add(findings, "medium", "pin.invalid_constraint", rv.file, rv.line, "terraform", str(exc))

    # required_providers
    declared = {}
    for tb in tf_blocks:
        for rp in tb.blocks("required_providers"):
            for a in rp.body:
                if not isinstance(a, Attr):
                    continue
                spec = a.value
                if isinstance(spec, str) and not isinstance(spec, Expr):
                    spec = {"version": spec}
                if not isinstance(spec, dict):
                    spec = {}
                declared[a.name] = (spec, a)
    lock_path = directory / ".terraform.lock.hcl"
    lock = {}
    if lock_path.exists():
        try:
            lock = parse_lock(lock_path)
        except (HCLError, UnicodeDecodeError) as exc:
            errors.append(str(exc))
        if not root:
            add(
                findings,
                "info",
                "lock.in_module",
                str(lock_path),
                1,
                ".terraform.lock.hcl",
                "lock file in a reusable module: callers ignore it (only the root module's lock file counts)",
            )
    elif root:
        add(
            findings,
            "high",
            "lock.missing",
            afile,
            0,
            ".terraform.lock.hcl",
            "root module without a committed dependency lock file: run terraform init and commit "
            ".terraform.lock.hcl so every run uses the same provider builds",
        )

    for name, (spec, a) in sorted(declared.items()):
        source = str(spec.get("source") or "")
        version = spec.get("version")
        if not source:
            add(
                findings,
                "low",
                "pin.provider_source",
                a.file,
                a.line,
                name,
                f'no source: add source = "hashicorp/{name}" (or the right namespace)',
            )
        if not version:
            add(
                findings,
                "high" if root else "medium",
                "pin.provider_version",
                a.file,
                a.line,
                name,
                "no version constraint: any provider version, including new majors, can be installed",
            )
            cons = []
        else:
            try:
                cons = parse_constraints(version)
            except ValueError as exc:
                add(findings, "medium", "pin.invalid_constraint", a.file, a.line, name, str(exc))
                cons = []
            if cons and root and not has_upper_bound(cons):
                add(
                    findings,
                    "low" if lock else "medium",
                    "pin.provider_unbounded",
                    a.file,
                    a.line,
                    name,
                    f"version {version!r} has no upper bound; `terraform init -upgrade` may install a new "
                    f'major version (use "~> X.Y")',
                )
            if cons and not root and is_exact(cons):
                add(
                    findings,
                    "medium",
                    "pin.module_exact",
                    a.file,
                    a.line,
                    name,
                    f"reusable module pins {version!r} exactly: callers cannot pick another version; "
                    'declare a minimum (">= X.Y") instead',
                )
        if lock_path.exists() and root:
            short = (source or f"hashicorp/{name}").lower()
            short = "/".join(short.split("/")[-2:])
            entry = lock.get(short)
            if entry is None:
                add(
                    findings,
                    "high",
                    "lock.provider_missing",
                    str(lock_path),
                    0,
                    name,
                    f"{short} is required but not in the lock file: run terraform init and commit the lock file",
                )
            else:
                if cons and entry.get("version") and not satisfies(entry["version"], cons):
                    add(
                        findings,
                        "high",
                        "lock.version_mismatch",
                        str(lock_path),
                        entry["line"],
                        name,
                        f"locked version {entry['version']} does not satisfy {version!r}: run terraform init -upgrade",
                    )
                if entry["h1"] <= 1:
                    add(
                        findings,
                        "low",
                        "lock.single_platform",
                        str(lock_path),
                        entry["line"],
                        name,
                        "lock file has h1 hashes for one platform only; CI on another OS/arch or a provider "
                        "mirror may fail: terraform providers lock -platform=linux_amd64 -platform=darwin_arm64 ...",
                    )

    # providers used but not declared, legacy version argument
    used = set()
    for b in blocks:
        if b.type in ("resource", "data") and b.labels:
            prefix = b.labels[0].split("_")[0]
            if prefix not in BUILTIN_PREFIXES:
                used.add(prefix)
        if b.type == "provider" and b.labels:
            used.add(b.labels[0])
            if "version" in b.attrs():
                add(
                    findings,
                    "medium",
                    "pin.provider_block_version",
                    b.file,
                    b.attrs()["version"].line,
                    b.labels[0],
                    "version inside a provider block is deprecated: move it to required_providers",
                )
    for name in sorted(used - set(declared)):
        add(
            findings,
            "medium",
            "pin.provider_undeclared",
            afile,
            0,
            name,
            f"provider {name} is used but not in required_providers (implicitly hashicorp/{name}, any version)",
        )

    # module sources
    for b in blocks:
        if b.type != "module" or not b.labels:
            continue
        src = b.get("source")
        if not isinstance(src, str) or isinstance(src, Expr):
            continue
        subject = f"module.{b.labels[0]}"
        line = b.attrs()["source"].line
        if src.startswith(("./", "../")):
            continue
        if GIT_SOURCE.match(src):
            m = re.search(r"[?&]ref=([^&]+)", src)
            if not m:
                add(
                    findings,
                    "high",
                    "module.git_unpinned",
                    b.file,
                    line,
                    subject,
                    "git source without ?ref=: every init can pull a different commit; pin a tag or commit SHA",
                )
            elif m.group(1).lower() in BRANCH_REFS:
                add(
                    findings,
                    "medium",
                    "module.git_branch",
                    b.file,
                    line,
                    subject,
                    f"ref={m.group(1)} is a branch and moves; pin a release tag or commit SHA",
                )
        elif REGISTRY_SOURCE.match(src):
            ver = b.get("version")
            if not ver:
                add(
                    findings,
                    "high",
                    "module.registry_unpinned",
                    b.file,
                    line,
                    subject,
                    "registry module without version: the latest release (including new majors) is used",
                )
            else:
                try:
                    if not has_upper_bound(parse_constraints(ver)):
                        add(
                            findings,
                            "low",
                            "module.registry_unbounded",
                            b.file,
                            line,
                            subject,
                            f"version {ver!r} has no upper bound",
                        )
                except ValueError as exc:
                    add(findings, "medium", "pin.invalid_constraint", b.file, line, subject, str(exc))
        elif src.startswith(("http://", "https://")) and "archive=" not in src and not src.endswith((".zip", ".tgz")):
            add(
                findings,
                "low",
                "module.http_source",
                b.file,
                line,
                subject,
                "HTTP source: make sure it serves an immutable, versioned archive",
            )
    findings.sort(key=lambda x: (-SEVERITIES.index(x["severity"]), x["file"], x["line"]))
    return findings, errors, kind


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("paths", nargs="+", help="module directories")
    p.add_argument("-r", "--recursive", action="store_true", help="audit every directory with .tf files below PATH")
    p.add_argument("--kind", choices=["auto", "root", "module"], default="auto", help="root or reusable module")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("--fail-on", choices=[*SEVERITIES, "none"], default="medium", help="exit 1 at this severity")
    args = p.parse_args(argv)
    dirs = []
    for path in args.paths:
        pth = Path(path)
        if not pth.exists():
            print(f"error: {path} does not exist", file=sys.stderr)
            return 2
        if args.recursive:
            dirs += sorted({f.parent for f in pth.rglob("*.tf") if ".terraform" not in f.parts})
        else:
            dirs.append(pth if pth.is_dir() else pth.parent)
    results, all_findings, all_errors = [], [], []
    for d in dirs:
        f, e, kind = audit_dir(d, args.kind)
        results.append({"directory": str(d), "kind": kind, "findings": f})
        all_findings += f
        all_errors += e
    if args.json:
        print(json.dumps({"modules": results, "parse_errors": all_errors}, indent=2))
    else:
        for e in all_errors:
            print(f"PARSE    {e}")
        for r in results:
            print(f"== {r['directory']} ({'root' if r['kind'] == 'root' else 'reusable'} module)")
            for f in r["findings"]:
                print(
                    f"{f['severity'].upper():8} {f['subject']}: {f['message']}  [{f['check']}] {f['file']}:{f['line']}"
                )
        print(f"\n{len(all_findings)} finding(s)")
    if args.fail_on == "none":
        return 0
    limit = SEVERITIES.index(args.fail_on)
    return 1 if any(SEVERITIES.index(f["severity"]) >= limit for f in all_findings) else 0


if __name__ == "__main__":
    sys.exit(main())
