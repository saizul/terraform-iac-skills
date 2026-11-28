import json

import pytest

from conftest import PLANS, load_plan, load_script, run_script

SKILL, SCRIPT = "terraform-drift-cost-review", "drift_cost_review.py"
dc = load_script(SKILL, SCRIPT)


@pytest.fixture(scope="module")
def result():
    return dc.review(load_plan("drift-cost-plan.json"))


def find(result, check, address=None):
    return [f for f in result["findings"] if f["check"] == check and (address is None or f["address"] == address)]


def test_drift_classification(result):
    assert find(result, "drift.security", "aws_security_group.web")[0]["severity"] == "high"
    assert find(result, "drift.deleted", "aws_sqs_queue.jobs")[0]["severity"] == "high"
    assert find(result, "drift.tags", "aws_instance.app")[0]["severity"] == "low"
    assert find(result, "drift.changed", "aws_db_instance.main")[0]["severity"] == "medium"
    assert len(result["drift"]) == 4


def test_drift_plan_reverts_flag(result):
    flags = {d["address"]: d["plan_reverts"] for d in result["drift"]}
    assert flags["aws_db_instance.main"] is True and flags["aws_sqs_queue.jobs"] is False


def test_size_changes(result):
    up = find(result, "cost.size", "aws_instance.app")[0]
    assert up["severity"] == "medium" and "increases" in up["message"] and "m5.2xlarge" in up["message"]
    down = find(result, "cost.size", "aws_instance.batch")[0]
    assert down["severity"] == "info" and "decreases" in down["message"]


def test_amounts_multi_az_retention(result):
    msgs = [f["message"] for f in find(result, "cost.amount")]
    assert any("allocated_storage increases: 100 -> 500" in m for m in msgs)
    assert any("scaling_config[0].desired_size increases: 3 -> 10" in m for m in msgs)
    assert find(result, "cost.multi_az", "aws_db_instance.main")
    assert find(result, "cost.log_retention", "aws_cloudwatch_log_group.app")
    assert not any("iops" in m for m in msgs)  # unchanged


def test_new_billable_and_many(result):
    nat = find(result, "cost.new_billable", "aws_nat_gateway.az[0]")[0]
    assert nat["severity"] == "medium" and "3 x aws_nat_gateway" in nat["message"]
    eip = find(result, "cost.new_billable", "aws_eip.extra[0]")[0]
    assert eip["severity"] == "high" and "6 x aws_eip" in eip["message"]


def test_many_non_billable():
    plan = {
        "format_version": "1.2",
        "resource_changes": [
            {"address": f"aws_s3_object.o[{i}]", "type": "aws_s3_object", "change": {"actions": ["create"]}}
            for i in range(7)
        ],
    }
    r = dc.review(plan)
    assert [f["check"] for f in r["findings"]] == ["cost.many"]
    assert dc.review(plan, many=10)["findings"] == []


def test_sensitive_size_values_hidden():
    plan = {
        "format_version": "1.2",
        "resource_changes": [
            {
                "address": "x_y.z",
                "type": "x_y",
                "change": {
                    "actions": ["update"],
                    "before": {"size": "small"},
                    "after": {"size": "large"},
                    "before_sensitive": {"size": True},
                    "after_sensitive": {"size": True},
                },
            }
        ],
    }
    assert dc.review(plan)["findings"] == []


@pytest.mark.parametrize(
    "before,after,expected",
    [
        (1, 2, "up"),
        (5, 2, "down"),
        ("t3.micro", "t3.large", "up"),
        ("m5.2xlarge", "m5.large", "down"),
        ("t3.medium", "m5.2xlarge", "up"),
        ("n2-standard-4", "n2-standard-8", "up"),
        (["m5.large"], ["m5.xlarge"], "up"),
        ("gp2", "gp3", "changed"),
        ("Standard", "Premium", "changed"),
    ],
)
def test_direction(before, after, expected):
    assert dc.direction(before, after) == expected


def test_safe_plan_and_no_drift():
    r = dc.review(load_plan("safe-plan.json"))
    assert r == {"drift": [], "cost_signals": [], "findings": []}


def test_cli():
    p = str(PLANS / "drift-cost-plan.json")
    r = run_script(SKILL, SCRIPT, p)
    assert r.returncode == 1 and r.stdout.startswith("Drift: 4 resource(s)")
    assert run_script(SKILL, SCRIPT, p, "--fail-on", "none").returncode == 0
    assert run_script(SKILL, SCRIPT, str(PLANS / "safe-plan.json")).returncode == 0
    j = json.loads(run_script(SKILL, SCRIPT, p, "--json").stdout)
    assert j["cost_signals"] and j["drift"]
    assert run_script(SKILL, SCRIPT, str(PLANS / "missing.json")).returncode == 2
    assert run_script(SKILL, SCRIPT, "-", stdin="[]").returncode == 2
