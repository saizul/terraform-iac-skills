import json

import pytest

from conftest import CI, SKILLS, checks, load_script, run_script

SKILL, SCRIPT = "terraform-ci-pipelines", "ci_workflow_audit.py"
ca = load_script(SKILL, SCRIPT)
ASSETS = SKILLS / SKILL / "assets"


@pytest.fixture(scope="module")
def bad():
    return ca.audit_workflow(CI / "bad-workflow.yml")


@pytest.mark.parametrize(
    "check,severity",
    [
        ("ci.pr_target_checkout", "critical"),
        ("ci.literal_credentials", "critical"),
        ("ci.apply_on_pr", "high"),
        ("ci.lock_disabled", "high"),
        ("ci.oidc_permission", "high"),
        ("ci.permissions", "medium"),
        ("ci.tf_log", "medium"),
        ("ci.no_environment", "medium"),
        ("ci.no_concurrency", "medium"),
        ("ci.static_credentials", "medium"),
        ("ci.mutable_action", "medium"),
        ("ci.apply_without_plan", "medium"),
        ("ci.plan_artifact", "low"),
        ("ci.input", "low"),
    ],
)
def test_bad_workflow(bad, check, severity):
    hits = [f for f in bad if f["check"] == check]
    assert hits and hits[0]["severity"] == severity


def test_literal_value_never_printed(bad):
    assert "example-not-a-real-secret" not in json.dumps(bad)


def test_mutable_action_details(bad):
    msgs = [f["message"] for f in bad if f["check"] == "ci.mutable_action"]
    assert any("hashicorp/setup-terraform@main" in m for m in msgs)
    assert any("example-org/tf-helper has no version" in m for m in msgs)
    assert not any("actions/checkout" in m for m in msgs)


def test_line_numbers(bad):
    lock = next(f for f in bad if f["check"] == "ci.lock_disabled")
    lines = (CI / "bad-workflow.yml").read_text().splitlines()
    assert "-lock=false" in lines[lock["line"] - 1]


def test_asset_workflow_is_clean():
    assert ca.audit_workflow(ASSETS / "github-actions-terraform.yml") == []


def test_asset_workflow_is_valid_yaml():
    yaml = pytest.importorskip("yaml")
    data = yaml.safe_load((ASSETS / "github-actions-terraform.yml").read_text())
    jobs = data["jobs"]
    assert jobs["apply"]["environment"] == "production"
    assert jobs["plan"]["permissions"]["id-token"] == "write"
    assert True in data or "on" in data  # PyYAML reads the "on" key as True


def test_non_terraform_workflow_is_skipped():
    assert ca.audit_workflow(CI / "not-terraform.yml") == []


def test_guarded_apply_on_pr_workflow(tmp_path):
    wf = tmp_path / "w.yml"
    wf.write_text(
        "on:\n  pull_request:\n  push:\n    branches: [main]\npermissions:\n  contents: read\n"
        "concurrency: tf\njobs:\n  apply:\n    if: github.event_name == 'push'\n    environment: prod\n"
        "    runs-on: ubuntu-latest\n    steps:\n      - run: terraform apply -input=false tfplan\n"
    )
    assert ca.audit_workflow(wf) == []


def test_tf_input_env_satisfies_input_check(tmp_path):
    wf = tmp_path / "w.yml"
    wf.write_text(
        "on: [pull_request]\npermissions:\n  contents: read\nenv:\n  TF_INPUT: 0\n"
        "jobs:\n  plan:\n    runs-on: ubuntu-latest\n    steps:\n      - run: tofu plan -out=tfplan\n"
    )
    assert ca.audit_workflow(wf) == []


def test_azure_oidc_requires_id_token(tmp_path):
    wf = tmp_path / "w.yml"
    wf.write_text(
        "on: [push]\npermissions:\n  contents: read\njobs:\n  plan:\n    runs-on: ubuntu-latest\n    steps:\n"
        "      - uses: azure/login@v2\n        with:\n          client-id: ${{ vars.AZURE_CLIENT_ID }}\n"
        "      - run: terraform plan -input=false\n"
    )
    assert checks(ca.audit_workflow(wf)) == {"ci.oidc_permission"}


def test_jobs_parser():
    text = (ASSETS / "github-actions-terraform.yml").read_text()
    names = [j[0] for j in ca.jobs(text)]
    assert names == ["plan", "apply"]
    assert ca.triggers(text) == {"pull_request", "push"}
    assert ca.triggers("on: [push, workflow_dispatch]\njobs:\n") == {"push", "workflow_dispatch"}


def test_trust_policy_bad():
    findings = ca.audit_trust_policy(CI / "trust-bad.json")
    got = {(f["check"], f["severity"]) for f in findings}
    assert ("trust.no_sub", "critical") in got
    assert ("trust.sub_repo_wildcard", "high") in got
    assert ("trust.sub_any_ref", "medium") in got
    assert ("trust.no_aud", "medium") in got
    assert ("trust.wildcard_equals", "low") in got


def test_trust_policy_asset_clean():
    assert ca.audit_trust_policy(ASSETS / "aws-oidc-trust-policy.json") == []


@pytest.mark.parametrize(
    "sub,check",
    [
        ("*", "trust.sub_wildcard"),
        ("repo:*", "trust.sub_wildcard"),
        ("repo:*/infra:ref:refs/heads/main", "trust.sub_wildcard"),
        ("repo:org/*:ref:refs/heads/main", "trust.sub_repo_wildcard"),
        ("repo:org/infra:*", "trust.sub_any_ref"),
        ("repo:org/infra:ref:refs/heads/main", None),
        ("repo:org/infra:pull_request", None),
    ],
)
def test_trust_sub_values(tmp_path, sub, check):
    policy = {
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {
                    "Federated": "arn:aws:iam::111122223333:oidc-provider/token.actions.githubusercontent.com"
                },
                "Action": "sts:AssumeRoleWithWebIdentity",
                "Condition": {
                    "StringLike": {"token.actions.githubusercontent.com:sub": sub},
                    "StringEquals": {"token.actions.githubusercontent.com:aud": "sts.amazonaws.com"},
                },
            }
        ]
    }
    f = tmp_path / "p.json"
    f.write_text(json.dumps(policy))
    got = checks(ca.audit_trust_policy(f))
    assert got == ({check} if check else set())


def test_trust_policy_ignores_other_principals(tmp_path):
    f = tmp_path / "p.json"
    f.write_text(json.dumps({"Statement": {"Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"}}}))
    assert ca.audit_trust_policy(f) == []


def test_cli(tmp_path):
    r = run_script(SKILL, SCRIPT, str(CI))
    assert r.returncode == 1 and "finding(s)" in r.stdout
    assert run_script(SKILL, SCRIPT, str(ASSETS / "github-actions-terraform.yml"), "--fail-on", "info").returncode == 0
    t = run_script(SKILL, SCRIPT, "--trust-policy", str(CI / "trust-bad.json"), "--json")
    assert t.returncode == 1 and json.loads(t.stdout)["findings"]
    ok = run_script(SKILL, SCRIPT, "--trust-policy", str(ASSETS / "aws-oidc-trust-policy.json"), "--fail-on", "info")
    assert ok.returncode == 0
    assert run_script(SKILL, SCRIPT, str(tmp_path / "missing.yml")).returncode == 2
    bad_json = tmp_path / "t.json"
    bad_json.write_text("{nope")
    assert run_script(SKILL, SCRIPT, "--trust-policy", str(bad_json)).returncode == 2


def test_cli_default_path(tmp_path):
    wf_dir = tmp_path / ".github" / "workflows"
    wf_dir.mkdir(parents=True)
    (wf_dir / "tf.yml").write_text((CI / "bad-workflow.yml").read_text())
    r = run_script(SKILL, SCRIPT, cwd=tmp_path)
    assert r.returncode == 1 and "tf.yml" in r.stdout
