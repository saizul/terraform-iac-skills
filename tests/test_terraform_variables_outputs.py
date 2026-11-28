import json

import pytest

from conftest import TF, checks, load_script, run_script, write_tf

SKILL, SCRIPT = "terraform-variables-outputs", "vars_outputs_lint.py"
vo = load_script(SKILL, SCRIPT)


@pytest.fixture(scope="module")
def bad():
    findings, errors = vo.lint_module(TF / "vars-bad")
    assert errors == []
    return findings


def find(findings, check, subject):
    return [f for f in findings if f["check"] == check and f["subject"] == subject]


@pytest.mark.parametrize(
    "check,subject,severity",
    [
        ("variable.description", "var.region", "low"),
        ("variable.type", "var.instance_count", "medium"),
        ("variable.type_any", "var.Settings", "low"),
        ("variable.naming", "var.Settings", "low"),
        ("variable.not_sensitive", "var.db_password", "high"),
        ("variable.secret_default", "var.db_password", "high"),
        ("variable.unused", "var.unused_flag", "medium"),
        ("variable.undeclared", "var.ami_id", "high"),
        ("variable.validation", "var.environment", "info"),
        ("output.description", "output.db_password", "low"),
        ("output.not_sensitive", "output.db_password", "high"),
        ("output.not_sensitive", "output.generated_password", "high"),
        ("output.whole_object", "output.web", "low"),
        ("output.naming", "output.WebIP", "low"),
        ("local.unused", "local.leftover", "low"),
        ("tfvars.undeclared", "api_token", "medium"),
        ("tfvars.secret", "api_token", "high"),
    ],
)
def test_bad_fixture(bad, check, subject, severity):
    hits = find(bad, check, subject)
    assert hits and hits[0]["severity"] == severity, [f for f in bad if f["subject"] == subject]


def test_no_false_positives_in_bad_fixture(bad):
    assert not find(bad, "variable.unused", "var.environment")
    assert not find(bad, "variable.unused", "var.Settings")
    assert not find(bad, "local.unused", "local.name_prefix")
    assert not find(bad, "output.not_sensitive", "output.WebIP")
    assert not find(bad, "tfvars.undeclared", "region")


def test_good_fixture_clean():
    findings, errors = vo.lint_module(TF / "vars-good")
    assert findings == [] and errors == []


@pytest.mark.parametrize(
    "name,expected",
    [
        ("db_password", True),
        ("api_token", True),
        ("client_secret", True),
        ("ssh_private_key", True),
        ("password_length", False),
        ("secret_arn", False),
        ("token_ttl", False),
        ("kms_key_id", False),
        ("environment", False),
        ("credentials_file", False),
    ],
)
def test_is_secret_name(name, expected):
    assert vo.is_secret_name(name) is expected


def test_validation_reference_does_not_count_as_use(tmp_path):
    write_tf(
        tmp_path,
        {
            "main.tf": 'variable "x" {\n  description = "d"\n  type = string\n  validation {\n'
            '    condition = length(var.x) > 0\n    error_message = "e"\n  }\n}\n'
        },
    )
    findings, _ = vo.lint_module(tmp_path)
    assert checks(findings) == {"variable.unused"}


def test_references_in_nested_blocks_and_modules(tmp_path):
    write_tf(
        tmp_path,
        {
            "main.tf": """
variable "ports" {
  description = "p"
  type        = list(number)
}
variable "cidr" {
  description = "c"
  type        = string
}
resource "aws_security_group" "s" {
  dynamic "ingress" {
    for_each = var.ports
    content {
      cidr_blocks = [var.cidr]
    }
  }
}
"""
        },
    )
    findings, _ = vo.lint_module(tmp_path)
    assert findings == []


def test_sensitive_variable_output_needs_sensitive(tmp_path):
    write_tf(
        tmp_path,
        {
            "main.tf": 'variable "conn" {\n  description = "c"\n  type = string\n  sensitive = true\n}\n'
            'output "conn_out" {\n  description = "x"\n  value = var.conn\n}\n'
        },
    )
    findings, _ = vo.lint_module(tmp_path)
    assert find(findings, "output.not_sensitive", "output.conn_out")


def test_non_committed_tfvars_secret_is_medium(tmp_path):
    write_tf(
        tmp_path,
        {
            "main.tf": 'variable "db_password" {\n  description = "p"\n  type = string\n  sensitive = true\n}\n'
            'resource "x_y" "z" {\n  p = var.db_password\n}\n',
            "local.tfvars": 'db_password = "example-only"\n',
        },
    )
    findings, _ = vo.lint_module(tmp_path)
    (f,) = find(findings, "tfvars.secret", "db_password")
    assert f["severity"] == "medium"


def test_extra_var_file_and_parse_error(tmp_path):
    write_tf(
        tmp_path,
        {
            "main.tf": 'variable "a" {\n  description = "a"\n  type = string\n}\noutput "o" {\n'
            '  description = "o"\n  value = var.a\n}\n'
        },
    )
    extra = tmp_path / "other" / "x.tfvars"
    extra.parent.mkdir()
    extra.write_text('b = "1"\n')
    broken = tmp_path / "broken.tfvars"
    broken.write_text('a = "unterminated\n')
    findings, errors = vo.lint_module(tmp_path, [str(extra)])
    assert find(findings, "tfvars.undeclared", "b")
    assert errors and "broken.tfvars" in errors[0]


def test_values_never_printed():
    r = run_script(SKILL, SCRIPT, str(TF / "vars-bad"), "--json")
    assert "example-only" not in r.stdout and "example-token-value" not in r.stdout


def test_cli(tmp_path):
    r = run_script(SKILL, SCRIPT, str(TF / "vars-bad"))
    assert r.returncode == 1 and "finding(s)" in r.stdout
    assert run_script(SKILL, SCRIPT, str(TF / "vars-good")).returncode == 0
    assert run_script(SKILL, SCRIPT, str(TF / "vars-bad"), "--fail-on", "none").returncode == 0
    assert run_script(SKILL, SCRIPT, str(TF / "vars-bad"), "--fail-on", "critical").returncode == 0
    j = json.loads(run_script(SKILL, SCRIPT, str(TF / "vars-bad"), "--json").stdout)
    assert j["parse_errors"] == [] and len(j["findings"]) >= 15
    assert run_script(SKILL, SCRIPT, str(tmp_path / "missing")).returncode == 2


def test_cli_recursive():
    r = run_script(SKILL, SCRIPT, str(TF), "-r", "--json")
    files = {f["file"] for f in json.loads(r.stdout)["findings"]}
    assert any("vars-bad" in f for f in files) and any("module-bad" in f for f in files)
