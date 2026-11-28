import json

import pytest

from conftest import TF, load_script, run_script, write_tf

SKILL, SCRIPT = "terraform-security-scan", "hcl_security_scan.py"
sc = load_script(SKILL, SCRIPT)


@pytest.fixture(scope="module")
def insecure():
    findings, errors, _ = sc.scan([str(TF / "insecure")])
    assert errors == []
    return findings


def rules_for(findings, address):
    return {f["rule"] for f in findings if f["address"] == address}


def scan_text(tmp_path, text):
    write_tf(tmp_path, {"main.tf": text})
    findings, errors, _ = sc.scan([str(tmp_path)])
    assert errors == []
    return findings


@pytest.mark.parametrize(
    "address,rule",
    [
        ("aws_security_group.bastion", "SG001"),
        ("aws_security_group_rule.all_in", "SG003"),
        ("aws_vpc_security_group_ingress_rule.postgres", "SG002"),
        ("aws_vpc_security_group_ingress_rule.app", "SG004"),
        ("google_compute_firewall.ssh", "SG001"),
        ("google_compute_firewall.ssh", "SG004"),
        ("azurerm_network_security_group.web", "SG001"),
        ("aws_eks_cluster.main", "EKS001"),
        ("aws_s3_bucket.public", "S3001"),
        ("aws_s3_bucket.public", "S3003"),
        ("aws_s3_bucket_public_access_block.data", "S3002"),
        ("aws_s3_bucket_policy.data", "S3004"),
        ("aws_db_instance.main", "ENC001"),
        ("aws_db_instance.main", "DB001"),
        ("aws_db_instance.main", "SEC001"),
        ("aws_ebs_volume.data", "ENC002"),
        ("aws_efs_file_system.shared", "ENC003"),
        ("aws_instance.web", "ENC004"),
        ("aws_instance.web", "EC2001"),
        ("aws_kms_key.app", "KMS001"),
        ("google_storage_bucket.site", "GCS002"),
        ("google_storage_bucket_iam_member.public", "GCS001"),
        ("google_sql_database_instance.db", "DB002"),
        ("azurerm_storage_account.logs", "AZ001"),
        ("azurerm_storage_account.logs", "AZ002"),
        ("azurerm_storage_account.logs", "AZ003"),
        ("provider.aws", "SEC001"),
        ("variable.api_token", "SEC001"),
        ("aws_iam_policy.admin", "IAM001"),
        ("aws_iam_role_policy.s3_all", "IAM002"),
        ("data.aws_iam_policy_document.wide", "IAM001"),
        ("data.aws_iam_policy_document.wide", "IAM003"),
        ("aws_iam_role.app", "IAM003"),
        ("aws_iam_access_key.ci", "IAM004"),
        ("aws_launch_template.web", "EC2001"),
    ],
)
def test_insecure_fixture(insecure, address, rule):
    assert rule in rules_for(insecure, address), rules_for(insecure, address)


def test_severities(insecure):
    sev = {(f["address"], f["rule"]): f["severity"] for f in insecure}
    assert sev[("provider.aws", "SEC001")] == "critical"
    assert sev[("aws_iam_policy.admin", "IAM001")] == "critical"
    assert sev[("data.aws_iam_policy_document.wide", "IAM001")] == "high"  # resource is scoped


def test_var_default_is_resolved(insecure):
    f = next(f for f in insecure if f["address"] == "aws_security_group.bastion" and f["rule"] == "SG001")
    assert "22 (SSH)" in f["message"]


def test_ignore_comment(insecure):
    assert not rules_for(insecure, "aws_vpc_security_group_ingress_rule.game")


def test_web_port_and_egress_not_flagged(insecure):
    bastion = [f for f in insecure if f["address"] == "aws_security_group.bastion"]
    assert len(bastion) == 1  # only SSH; 443 ingress and the all-egress rule are fine


def test_deny_statement_ignored(insecure):
    assert "IAM001" not in rules_for(insecure, "aws_iam_role_policy.s3_all")


def test_creation_token_not_a_secret(insecure):
    assert "SEC001" not in rules_for(insecure, "aws_efs_file_system.shared")


def test_findings_have_location_and_fix(insecure):
    for f in insecure:
        assert f["file"].endswith(".tf") and f["line"] > 0 and f["fix"] and f["title"] == sc.RULES[f["rule"]]


def test_secret_values_never_printed():
    r = run_script(SKILL, SCRIPT, str(TF / "insecure"), "--json")
    for value in ("example-only", "example-token-value", "example-secret-value", "example-access-key-id"):
        assert value not in r.stdout


def test_secure_fixture_is_clean():
    findings, errors, n = sc.scan([str(TF / "secure")])
    assert findings == [] and errors == [] and n > 5


def test_port_ranges(tmp_path):
    f = scan_text(
        tmp_path,
        """
resource "aws_security_group_rule" "range" {
  type        = "ingress"
  from_port   = 20
  to_port     = 25
  protocol    = "tcp"
  cidr_blocks = ["0.0.0.0/0"]
}
resource "aws_security_group_rule" "all_tcp" {
  type        = "ingress"
  from_port   = 0
  to_port     = 65535
  protocol    = "tcp"
  cidr_blocks = ["0.0.0.0/0"]
}
resource "aws_security_group_rule" "private" {
  type        = "ingress"
  from_port   = 22
  to_port     = 22
  protocol    = "tcp"
  cidr_blocks = ["10.0.0.0/8"]
}
resource "aws_security_group_rule" "egress" {
  type        = "egress"
  from_port   = 0
  to_port     = 0
  protocol    = "-1"
  cidr_blocks = ["0.0.0.0/0"]
}
""",
    )
    got = {(x["address"], x["rule"]) for x in f}
    assert got == {("aws_security_group_rule.range", "SG001"), ("aws_security_group_rule.all_tcp", "SG003")}


def test_dynamic_ingress(tmp_path):
    f = scan_text(
        tmp_path,
        """
resource "aws_security_group" "d" {
  dynamic "ingress" {
    for_each = [1]
    content {
      from_port   = 3306
      to_port     = 3306
      protocol    = "tcp"
      cidr_blocks = ["0.0.0.0/0"]
    }
  }
}
""",
    )
    assert [x["rule"] for x in f] == ["SG002"]


def test_gcp_firewall_without_ports_and_egress(tmp_path):
    f = scan_text(
        tmp_path,
        """
resource "google_compute_firewall" "all" {
  source_ranges = ["0.0.0.0/0"]
  allow {
    protocol = "all"
  }
}
resource "google_compute_firewall" "out" {
  direction     = "EGRESS"
  source_ranges = ["0.0.0.0/0"]
  allow {
    protocol = "tcp"
    ports    = ["22"]
  }
}
""",
    )
    assert {(x["address"], x["rule"]) for x in f} == {("google_compute_firewall.all", "SG003")}


def test_azure_standalone_rule_star_port(tmp_path):
    f = scan_text(
        tmp_path,
        """
resource "azurerm_network_security_rule" "any" {
  direction              = "Inbound"
  access                 = "Allow"
  protocol               = "*"
  source_address_prefix  = "Internet"
  destination_port_range = "*"
}
resource "azurerm_network_security_rule" "deny" {
  direction              = "Inbound"
  access                 = "Deny"
  protocol               = "Tcp"
  source_address_prefix  = "*"
  destination_port_range = "22"
}
""",
    )
    assert [(x["address"], x["rule"]) for x in f] == [("azurerm_network_security_rule.any", "SG003")]


def test_policy_heredoc_json_and_condition(tmp_path):
    f = scan_text(
        tmp_path,
        """
resource "aws_s3_bucket_policy" "ok" {
  bucket = "b"
  policy = jsonencode({
    Statement = [{
      Effect    = "Allow"
      Principal = "*"
      Action    = "s3:GetObject"
      Resource  = "arn:aws:s3:::b/*"
      Condition = { StringEquals = { "aws:SourceVpce" = "vpce-1" } }
    }]
  })
}
resource "aws_iam_policy" "json" {
  policy = <<POLICY
{"Statement": [{"Effect": "Allow", "Action": "*", "Resource": "arn:aws:s3:::b"}]}
POLICY
}
""",
    )
    assert {(x["address"], x["rule"], x["severity"]) for x in f} == {("aws_iam_policy.json", "IAM001", "high")}


def test_secret_detection_rules(tmp_path):
    f = scan_text(
        tmp_path,
        """
resource "aws_db_instance" "a" {
  storage_encrypted = true
  password          = var.db_password
  password_length   = "1234"
  secret_name       = "app/db"
}
resource "aws_lambda_function" "f" {
  environment {
    variables = {
      MODE = "x"
    }
  }
  api_key = "short"
}
variable "token" {
  default = ""
}
""",
    )
    assert [(x["address"], x["rule"]) for x in f] == [("aws_lambda_function.f", "SEC001")]


def test_rds_replica_disabled_imds_and_asymmetric_key(tmp_path):
    f = scan_text(
        tmp_path,
        """
resource "aws_db_instance" "replica" {
  replicate_source_db = aws_db_instance.main.identifier
}
resource "aws_instance" "x" {
  metadata_options {
    http_endpoint = "disabled"
  }
}
resource "aws_kms_key" "asym" {
  customer_master_key_spec = "RSA_2048"
}
""",
    )
    assert f == []


def test_ignore_all_and_multiple(tmp_path):
    f = scan_text(
        tmp_path,
        """
# tfscan:ignore=ALL demo
resource "aws_s3_bucket" "a" {
  acl = "public-read"
}
resource "aws_db_instance" "b" {
  # tfscan:ignore=ENC001,DB001 legacy, tracked in OPS-1
  publicly_accessible = true
}
""",
    )
    assert f == []


def test_ignore_only_named_rule(tmp_path):
    f = scan_text(
        tmp_path,
        """
resource "aws_db_instance" "b" {
  # tfscan:ignore=DB001
  publicly_accessible = true
}
""",
    )
    assert [x["rule"] for x in f] == ["ENC001"]


def test_sarif():
    r = run_script(SKILL, SCRIPT, str(TF / "insecure"), "--sarif")
    data = json.loads(r.stdout)
    assert data["version"] == "2.1.0"
    results = data["runs"][0]["results"]
    assert results and all(x["ruleId"] in sc.RULES for x in results)
    assert {x["level"] for x in results} <= {"error", "warning", "note"}


def test_cli_exit_codes_and_options(tmp_path):
    assert run_script(SKILL, SCRIPT, str(TF / "insecure")).returncode == 1
    assert run_script(SKILL, SCRIPT, str(TF / "secure")).returncode == 0
    assert run_script(SKILL, SCRIPT, str(TF / "insecure"), "--fail-on", "none").returncode == 0
    r = run_script(SKILL, SCRIPT, str(TF / "insecure"), "--json", "--skip", "SG001,SEC001")
    rules = {f["rule"] for f in json.loads(r.stdout)["findings"]}
    assert "SG001" not in rules and "SEC001" not in rules and "S3001" in rules
    assert run_script(SKILL, SCRIPT, str(tmp_path / "missing")).returncode == 2
    text = run_script(SKILL, SCRIPT, str(TF / "secure"))
    assert "0 finding(s)" in text.stdout


def test_parse_errors_reported(tmp_path):
    write_tf(
        tmp_path,
        {"bad.tf": 'resource "a" "b" {\n', "ok.tf": 'resource "aws_s3_bucket" "b" {\n  acl = "public-read"\n}\n'},
    )
    r = run_script(SKILL, SCRIPT, str(tmp_path), "--json")
    data = json.loads(r.stdout)
    assert data["parse_errors"] and any(f["rule"] == "S3001" for f in data["findings"])
    only_bad = tmp_path / "only"
    write_tf(only_bad, {"bad.tf": 'resource "a" "b" {\n'})
    assert run_script(SKILL, SCRIPT, str(only_bad), "--no-recursive").returncode == 2


def test_no_recursive(tmp_path):
    write_tf(tmp_path / "sub", {"main.tf": 'resource "aws_s3_bucket" "b" {\n  acl = "public-read"\n}\n'})
    write_tf(tmp_path, {"main.tf": "locals {}\n"})
    assert run_script(SKILL, SCRIPT, str(tmp_path)).returncode == 1
    assert run_script(SKILL, SCRIPT, str(tmp_path), "--no-recursive").returncode == 0
