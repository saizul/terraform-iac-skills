import json

import pytest

from conftest import PLANS, checks, load_plan, load_script, run_script

SKILL, SCRIPT = "terraform-plan-review", "plan_review.py"
pr = load_script(SKILL, SCRIPT)


@pytest.fixture(scope="module")
def risky():
    return pr.review(load_plan("risky-plan.json"))


def by(result, check, address=None):
    return [f for f in result["findings"] if f["check"] == check and (address is None or f["address"] == address)]


def test_counts(risky):
    assert risky["counts"] == {"replace": 1, "delete": 2, "update": 2, "create": 1, "no-op": 3}


def test_data_reads_are_ignored(risky):
    assert not any(c["address"].startswith("data.") for c in risky["changes"])


def test_stateful_replace_is_critical_with_reason_and_paths(risky):
    (f,) = by(risky, "plan.replace", "aws_db_instance.main")
    assert f["severity"] == "critical"
    assert "storage_encrypted" in f["message"] and "cannot be updated in place" in f["message"]


def test_stateful_delete_critical_and_plain_delete_high(risky):
    assert by(risky, "plan.delete", "aws_s3_bucket.logs")[0]["severity"] == "critical"
    assert by(risky, "plan.delete", "aws_instance.web[1]")[0]["severity"] == "high"


def test_maybe_moved_for_address_changes(risky):
    addrs = {f["address"] for f in by(risky, "plan.maybe_moved")}
    assert addrs == {"aws_s3_bucket.logs", "aws_instance.web[1]"}


def test_protection_disabled(risky):
    (f,) = by(risky, "plan.protection_disabled")
    assert f["severity"] == "high" and "deletion_protection" in f["message"]


def test_sensitive_changes_never_print_values(risky):
    out = json.dumps(risky)
    msgs = {f["address"]: f["message"] for f in by(risky, "plan.sensitive_change")}
    assert "password" in msgs["aws_db_instance.main"]
    assert "value" in msgs["aws_ssm_parameter.api_token"]
    for secret in ('"old"', '"new"'):
        assert secret not in out
    change = next(c for c in risky["changes"] if c["address"] == "aws_db_instance.main")
    assert "password (sensitive, value hidden)" in change["changed"]
    assert "kms_key_id (known after apply)" in change["changed"]


def test_security_changes(risky):
    addrs = {f["address"] for f in by(risky, "plan.security_change")}
    assert addrs == {"aws_security_group.web", "aws_iam_role.ci"}


def test_import_moved_drift_and_outputs(risky):
    assert by(risky, "plan.import", "aws_s3_bucket.assets")
    assert "aws_route53_record.web" in by(risky, "plan.moved")[0]["message"]
    assert "1 resource" in by(risky, "plan.drift")[0]["message"]
    assert by(risky, "plan.sensitive_output", "output.db_password")
    assert not by(risky, "plan.sensitive_output", "output.endpoint")


def test_findings_sorted_by_severity(risky):
    sev = [pr.SEVERITIES.index(f["severity"]) for f in risky["findings"]]
    assert sev == sorted(sev, reverse=True)


def test_replace_paths_rendered(risky):
    change = next(c for c in risky["changes"] if c["address"] == "aws_db_instance.main")
    assert change["replace_paths"] == ["storage_encrypted"]


def test_safe_plan_has_no_findings():
    r = pr.review(load_plan("safe-plan.json"))
    assert r["findings"] == [] and r["counts"] == {"create": 1, "update": 1}
    change = next(c for c in r["changes"] if c["action"] == "update")
    assert change["changed"] == ["tags.Owner"]


def test_errored_and_not_applyable():
    r = pr.review(load_plan("errored-plan.json"))
    assert checks(r["findings"]) == {"plan.errored"}
    r = pr.review(load_plan("no-changes-plan.json"))
    assert checks(r["findings"]) == {"plan.not_applyable"}


def test_incomplete_plan():
    plan = {"format_version": "1.2", "complete": False, "errored": False, "resource_changes": []}
    assert "plan.incomplete" in checks(pr.review(plan)["findings"])


@pytest.mark.parametrize(
    "actions,expected",
    [
        (["delete", "create"], "replace"),
        (["create", "delete"], "replace"),
        (["update"], "update"),
        (["no-op"], "no-op"),
        (["forget"], "forget"),
        ([], "no-op"),
        (["read", "update"], "read+update"),
    ],
)
def test_classify(actions, expected):
    assert pr.classify(actions) == expected


def test_create_before_destroy_replace_counts_as_replace():
    plan = {
        "format_version": "1.2",
        "resource_changes": [
            {
                "address": "aws_lb.main",
                "type": "aws_lb",
                "mode": "managed",
                "change": {"actions": ["create", "delete"], "before": {"name": "a"}, "after": {"name": "b"}},
            }
        ],
    }
    r = pr.review(plan)
    assert r["counts"] == {"replace": 1}
    assert by(r, "plan.replace")[0]["severity"] == "high"


def test_changed_paths_and_marks():
    paths = pr.changed_paths({"a": 1, "l": [1, 2], "m": {"x": 1}}, {"a": 2, "l": [1, 3], "m": {"x": 1, "y": 2}})
    assert {pr.fmt_path(p) for p in paths} == {"a", "l[1]", "m.y"}
    assert pr.is_marked({"a": {"b": True}}, ("a", "b")) and pr.is_marked(True, ("x",))
    assert not pr.is_marked({"a": {"b": False}}, ("a", "b"))
    assert pr.is_marked({"l": [False, True]}, ("l", 1))


def test_markdown():
    md = pr.render_markdown(pr.review(load_plan("risky-plan.json")))
    assert md.startswith("### Terraform plan review")
    assert "| CRITICAL | `aws_db_instance.main` |" in md
    assert "<details>" in md


def test_cli_exit_codes_and_formats():
    risky = str(PLANS / "risky-plan.json")
    r = run_script(SKILL, SCRIPT, risky)
    assert r.returncode == 1 and r.stdout.startswith("Plan: 1 create, 2 update, 1 replace, 2 delete")
    assert run_script(SKILL, SCRIPT, risky, "--fail-on", "none").returncode == 0
    assert run_script(SKILL, SCRIPT, str(PLANS / "safe-plan.json")).returncode == 0
    assert run_script(SKILL, SCRIPT, str(PLANS / "safe-plan.json"), "--fail-on", "info").returncode == 0
    j = run_script(SKILL, SCRIPT, risky, "--json")
    assert json.loads(j.stdout)["counts"]["delete"] == 2
    ch = run_script(SKILL, SCRIPT, risky, "--changes")
    assert "~ ingress[0].from_port" in ch.stdout
    md = run_script(SKILL, SCRIPT, risky, "--markdown")
    assert "### Terraform plan review" in md.stdout


def test_cli_stdin():
    r = run_script(SKILL, SCRIPT, "-", stdin=(PLANS / "safe-plan.json").read_text())
    assert r.returncode == 0 and "1 create" in r.stdout


def test_cli_errors(tmp_path):
    r = run_script(SKILL, SCRIPT, str(PLANS / "state.json"))
    assert r.returncode == 2 and "state JSON" in r.stderr
    bad = tmp_path / "x.json"
    bad.write_text("[1, 2]")
    assert run_script(SKILL, SCRIPT, str(bad)).returncode == 2
    bad.write_text("{not json")
    assert run_script(SKILL, SCRIPT, str(bad)).returncode == 2
    assert run_script(SKILL, SCRIPT, str(tmp_path / "missing.json")).returncode == 2
