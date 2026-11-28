import json
import shutil

import pytest

from conftest import TF, checks, load_script, run_script, write_tf

SKILL, SCRIPT = "terraform-version-pinning", "pin_audit.py"
pa = load_script(SKILL, SCRIPT)


@pytest.fixture(scope="module")
def root_bad():
    findings, errors, kind = pa.audit_dir(TF / "pin-root-bad")
    assert errors == [] and kind == "root"
    return findings


def find(findings, check, subject=None):
    return [f for f in findings if f["check"] == check and (subject is None or f["subject"] == subject)]


@pytest.mark.parametrize(
    "check,subject,severity",
    [
        ("pin.required_version", "terraform", "medium"),
        ("pin.provider_version", "random", "high"),
        ("pin.provider_unbounded", "aws", "low"),
        ("pin.provider_block_version", "aws", "medium"),
        ("pin.provider_undeclared", "tls", "medium"),
        ("lock.provider_missing", "random", "high"),
        ("lock.version_mismatch", "cloudflare", "high"),
        ("lock.single_platform", "aws", "low"),
        ("module.registry_unpinned", "module.vpc", "high"),
        ("module.git_unpinned", "module.network", "high"),
        ("module.git_branch", "module.dns", "medium"),
    ],
)
def test_root_bad(root_bad, check, subject, severity):
    hits = find(root_bad, check, subject)
    assert hits and hits[0]["severity"] == severity, root_bad


def test_root_bad_no_false_positives(root_bad):
    subjects = {f["subject"] for f in root_bad}
    assert "module.local" not in subjects  # local path
    assert "terraform" in subjects and not find(root_bad, "pin.provider_undeclared", "terraform")
    assert not find(root_bad, "lock.single_platform", "cloudflare")  # two h1 hashes


def test_root_good_clean_and_opentofu_lock():
    findings, errors, kind = pa.audit_dir(TF / "pin-root-good")
    assert (findings, errors, kind) == ([], [], "root")


def test_module_exact_pin():
    findings, _, kind = pa.audit_dir(TF / "pin-module")
    assert kind == "module"
    assert checks(findings) == {"pin.module_exact"}


def test_module_without_lock_is_fine_and_lock_in_module_info(tmp_path):
    d = tmp_path / "m"
    shutil.copytree(TF / "pin-module", d)
    (d / ".terraform.lock.hcl").write_text(
        'provider "registry.terraform.io/hashicorp/aws" {\n  version = "5.80.0"\n}\n'
    )
    findings, _, kind = pa.audit_dir(d, "module")
    assert kind == "module" and "lock.in_module" in checks(findings)


def test_root_without_lock(tmp_path):
    write_tf(
        tmp_path,
        {
            "main.tf": 'terraform {\n  required_version = "~> 1.9"\n  required_providers {\n'
            '    aws = { source = "hashicorp/aws", version = "~> 5.0" }\n  }\n'
            '  backend "s3" {}\n}\n'
        },
    )
    findings, _, kind = pa.audit_dir(tmp_path)
    assert kind == "root" and checks(findings) == {"lock.missing"}


def test_unbounded_root_without_lock_is_medium(tmp_path):
    write_tf(
        tmp_path,
        {
            "main.tf": 'terraform {\n  required_version = ">= 1.5"\n  required_providers {\n'
            '    aws = { source = "hashicorp/aws", version = ">= 5.0" }\n  }\n}\n'
        },
    )
    findings, _, _ = pa.audit_dir(tmp_path, "root")
    assert find(findings, "pin.provider_unbounded")[0]["severity"] == "medium"
    assert find(findings, "pin.required_version_unbounded")


def test_legacy_string_constraint_and_missing_source(tmp_path):
    write_tf(
        tmp_path,
        {"main.tf": 'terraform {\n  required_version = ">= 1.5"\n  required_providers {\n    aws = ">= 4.0"\n  }\n}\n'},
    )
    findings, _, _ = pa.audit_dir(tmp_path, "module")
    assert checks(findings) == {"pin.provider_source"}


def test_invalid_constraint(tmp_path):
    write_tf(tmp_path, {"main.tf": 'terraform {\n  required_version = "latest"\n}\n'})
    findings, _, _ = pa.audit_dir(tmp_path, "module")
    assert "pin.invalid_constraint" in checks(findings)


def test_git_sha_and_tag_refs_ok(tmp_path):
    write_tf(
        tmp_path,
        {
            "main.tf": 'terraform {\n  required_version = ">= 1.5"\n}\n'
            'module "a" {\n  source = "git::https://example.com/a.git?ref=0123456789abcdef0123456789abcdef01234567"\n}\n'
            'module "b" {\n  source = "github.com/example-org/b?ref=v2.0.1"\n}\n'
            'module "c" {\n  source = "app.terraform.io/example-org/vpc/aws"\n  version = ">= 1.0"\n}\n'
            'module "d" {\n  source = "https://example.com/module"\n}\n'
        },
    )
    findings, _, _ = pa.audit_dir(tmp_path, "module")
    assert {(f["check"], f["subject"]) for f in findings} == {
        ("module.registry_unbounded", "module.c"),
        ("module.http_source", "module.d"),
    }


@pytest.mark.parametrize(
    "version,constraint,ok",
    [
        ("5.80.0", "~> 5.80", True),
        ("5.99.1", "~> 5.80", True),
        ("6.0.0", "~> 5.80", False),
        ("5.80.9", "~> 5.80.0", True),
        ("5.81.0", "~> 5.80.0", False),
        ("1.9.0", "~> 1", True),
        ("2.0.0", "~> 1", False),
        ("4.0.0", ">= 4.0", True),
        ("3.9.9", ">= 4.0", False),
        ("5.1.0", ">= 5.0, < 6.0, != 5.1.0", False),
        ("5.2.0", ">= 5.0, < 6.0, != 5.1.0", True),
        ("5.80.0", "5.80.0", True),
        ("5.80.1", "= 5.80.0", False),
        ("5.80.1", "> 5.80.0", True),
        ("5.80.0", "<= 5.80.0", True),
        ("v1.2.3", "~> 1.2", True),
        ("garbage", ">= 1.0", False),
    ],
)
def test_satisfies(version, constraint, ok):
    assert pa.satisfies(version, pa.parse_constraints(constraint)) is ok


def test_constraint_helpers():
    assert pa.has_upper_bound(pa.parse_constraints("~> 5.0"))
    assert not pa.has_upper_bound(pa.parse_constraints(">= 5.0"))
    assert pa.is_exact(pa.parse_constraints("5.0.0"))
    with pytest.raises(ValueError):
        pa.parse_constraints(">= banana")


def test_parse_lock():
    lock = pa.parse_lock(TF / "pin-root-bad" / ".terraform.lock.hcl")
    assert lock["hashicorp/aws"]["version"] == "5.80.0" and lock["hashicorp/aws"]["h1"] == 1
    assert lock["hashicorp/aws"]["zh"] == 2 and lock["cloudflare/cloudflare"]["h1"] == 2


def test_cli():
    r = run_script(SKILL, SCRIPT, str(TF / "pin-root-bad"))
    assert r.returncode == 1 and "(root module)" in r.stdout
    assert run_script(SKILL, SCRIPT, str(TF / "pin-root-good")).returncode == 0
    m = run_script(SKILL, SCRIPT, str(TF / "pin-module"))
    assert m.returncode == 1 and "(reusable module)" in m.stdout
    assert run_script(SKILL, SCRIPT, str(TF / "pin-module"), "--fail-on", "high").returncode == 0
    j = json.loads(run_script(SKILL, SCRIPT, str(TF / "pin-root-bad"), "--json").stdout)
    assert j["modules"][0]["kind"] == "root"
    assert run_script(SKILL, SCRIPT, str(TF / "nope")).returncode == 2


def test_cli_recursive_and_kind_override():
    r = run_script(SKILL, SCRIPT, str(TF), "-r", "--json", "--fail-on", "none")
    assert r.returncode == 0
    dirs = {m["directory"].rsplit("/", 1)[-1] for m in json.loads(r.stdout)["modules"]}
    assert {"pin-root-bad", "pin-root-good", "pin-module"} <= dirs
    forced = json.loads(run_script(SKILL, SCRIPT, str(TF / "pin-module"), "--kind", "root", "--json").stdout)
    assert "lock.missing" in {f["check"] for f in forced["modules"][0]["findings"]}
