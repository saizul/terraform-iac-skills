import json

import pytest

from conftest import TF, checks, load_script, run_script, write_tf

SKILL, SCRIPT = "terraform-module-design", "module_audit.py"
ma = load_script(SKILL, SCRIPT)


@pytest.fixture(scope="module")
def bad():
    findings, errors = ma.audit(TF / "module-bad")
    assert errors == []
    return findings


@pytest.mark.parametrize(
    "check,severity",
    [
        ("module.backend", "high"),
        ("module.provider_block", "high"),
        ("docs.readme", "medium"),
        ("module.hardcoded_name", "medium"),
        ("module.hardcoded_region", "medium"),
        ("hardcoded_account_id", "medium"),
        ("output.count_index", "medium"),
        ("layout.file", "low"),
        ("layout.versions", "low"),
        ("docs.changelog", "low"),
        ("layout.examples", "low"),
        ("module.tfvars", "low"),
        ("tests.missing", "info"),
        ("module.prevent_destroy", "info"),
    ],
)
def test_bad_module(bad, check, severity):
    hits = [f for f in bad if f["check"] == check]
    assert hits and hits[0]["severity"] == severity


def test_layout_file_names(bad):
    msgs = " ".join(f["message"] for f in bad if f["check"] == "layout.file")
    assert "variables.tf" in msgs and "outputs.tf" in msgs and "main.tf" not in msgs


def test_good_module_clean():
    findings, errors = ma.audit(TF / "module-good")
    assert findings == [] and errors == []


def test_readme_missing_inputs_and_outputs(tmp_path):
    write_tf(
        tmp_path,
        {
            "main.tf": 'variable "name" {}\nvariable "size" {}\noutput "id" {\n  value = var.name\n}\n',
            "README.md": "# m\n\nInputs: name\n",
        },
    )
    findings, _ = ma.audit(tmp_path)
    by_check = {f["check"]: f["message"] for f in findings}
    assert "size" in by_check["docs.inputs"] and "name" not in by_check["docs.inputs"]
    assert "id" in by_check["docs.outputs"]


def test_root_kind_relaxes_module_rules():
    findings, _ = ma.audit(TF / "module-bad", "root")
    got = checks(findings)
    assert "module.provider_block" not in got and "module.backend" not in got and "docs.readme" not in got
    assert {"hardcoded_account_id", "output.count_index"} <= got
    assert "module.hardcoded_region" not in got


def test_count_index_with_try_is_fine(tmp_path):
    write_tf(
        tmp_path,
        {
            "main.tf": 'resource "aws_instance" "w" {\n  count = 1\n}\n'
            'output "ip" {\n  value = try(aws_instance.w[0].public_ip, null)\n}\n'
            'resource "aws_eip" "e" {}\noutput "eip" {\n  value = aws_eip.e[0].id\n}\n'
        },
    )
    findings, _ = ma.audit(tmp_path)
    assert "output.count_index" not in checks(findings)


def test_examples_without_tf_and_large_interface(tmp_path):
    variables = "".join(f'variable "v{i}" {{}}\n' for i in range(41))
    write_tf(tmp_path, {"main.tf": variables, "README.md": " ".join(f"v{i}" for i in range(41))})
    (tmp_path / "examples").mkdir()
    (tmp_path / "examples" / "README.md").write_text("todo")
    findings, _ = ma.audit(tmp_path)
    got = {f["check"]: f for f in findings}
    assert "examples/ contains no .tf files" in got["layout.examples"]["message"]
    assert "41 input variables" in got["interface.large"]["message"]
    assert "interface.no_outputs" in got


def test_name_prefix_and_interpolated_names_ok(tmp_path):
    write_tf(
        tmp_path,
        {
            "main.tf": 'resource "aws_s3_bucket" "a" {\n  bucket = "${var.name}-a"\n}\n'
            'resource "aws_iam_role" "r" {\n  name_prefix = "app-"\n}\n'
        },
    )
    findings, _ = ma.audit(tmp_path)
    assert "module.hardcoded_name" not in checks(findings)


def test_cli(tmp_path):
    r = run_script(SKILL, SCRIPT, str(TF / "module-bad"))
    assert r.returncode == 1 and "module.provider_block" in r.stdout
    assert run_script(SKILL, SCRIPT, str(TF / "module-good")).returncode == 0
    assert run_script(SKILL, SCRIPT, str(TF / "module-bad"), "--fail-on", "none").returncode == 0
    j = json.loads(run_script(SKILL, SCRIPT, str(TF / "module-bad"), "--json").stdout)
    assert j["parse_errors"] == [] and j["findings"]
    assert run_script(SKILL, SCRIPT, str(tmp_path / "missing")).returncode == 2
    empty = tmp_path / "empty"
    empty.mkdir()
    r = run_script(SKILL, SCRIPT, str(empty))
    assert r.returncode == 2 and "no .tf files" in r.stderr
