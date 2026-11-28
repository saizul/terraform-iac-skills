import json

import pytest

from conftest import PLANS, load_plan, load_script, run_script

SKILL, SCRIPT = "terraform-state-operations", "state_moves.py"
sm = load_script(SKILL, SCRIPT)


@pytest.fixture(scope="module")
def result():
    return sm.suggest_moves(load_plan("refactor-plan.json"))


def test_count_to_for_each_pairs(result):
    pairs = {(m["from"], m["to"]) for m in result["moves"]}
    assert ("aws_instance.web[0]", 'aws_instance.web["a"]') in pairs
    assert ("aws_instance.web[1]", 'aws_instance.web["b"]') in pairs


def test_module_extraction(result):
    m = next(m for m in result["moves"] if m["from"] == "aws_s3_bucket.logs")
    assert m["to"] == "module.storage.aws_s3_bucket.this"
    assert m["confidence"] in ("high", "medium")


def test_unmatched_deletes_and_types_never_cross(result):
    assert set(result["unmatched_deletes"]) == {"aws_iam_role.old_name", "aws_sqs_queue.jobs"}
    assert all(m["to"] != "aws_sns_topic.alerts" for m in result["moves"])


def test_each_address_used_once(result):
    froms = [m["from"] for m in result["moves"]]
    tos = [m["to"] for m in result["moves"]]
    assert len(froms) == len(set(froms)) and len(tos) == len(set(tos))


def rc(addr, rtype, actions, before=None, after=None, reason=None, mode="managed"):
    r = {"address": addr, "type": rtype, "mode": mode, "change": {"actions": actions, "before": before, "after": after}}
    if reason:
        r["action_reason"] = reason
    return r


def test_unique_pair_with_partial_similarity_is_matched():
    plan = {
        "resource_changes": [
            rc("aws_iam_role.a", "aws_iam_role", ["delete"], {"name": "x", "path": "/", "max": 3600}),
            rc("aws_iam_role.b", "aws_iam_role", ["create"], after={"name": "y", "path": "/", "max": 7200}),
        ]
    }
    (m,) = sm.suggest_moves(plan)["moves"]
    assert m["from"] == "aws_iam_role.a" and m["to"] == "aws_iam_role.b"


def test_dissimilar_objects_not_matched():
    plan = {
        "resource_changes": [
            rc("aws_s3_bucket.a", "aws_s3_bucket", ["delete"], {"bucket": "one", "x": 1}),
            rc("aws_s3_bucket.b", "aws_s3_bucket", ["delete"], {"bucket": "two", "x": 1}),
            rc("aws_s3_bucket.c", "aws_s3_bucket", ["create"], after={"bucket": "three", "x": 2}),
        ]
    }
    r = sm.suggest_moves(plan)
    assert r["moves"] == [] and len(r["unmatched_deletes"]) == 2


def test_replacements_and_tainted_are_not_moves():
    plan = {
        "resource_changes": [
            rc("aws_instance.a", "aws_instance", ["delete", "create"], {"ami": "1"}, {"ami": "2"}),
            rc("aws_instance.b", "aws_instance", ["delete"], {"ami": "1"}, reason="replace_because_tainted"),
            rc("data.aws_ami.x", "aws_ami", ["delete"], {"id": "1"}, mode="data"),
        ]
    }
    assert sm.suggest_moves(plan) == {"moves": [], "unmatched_deletes": []}


def test_similarity_ignores_computed():
    assert sm.similarity({"id": "1", "arn": "a", "name": "n"}, {"id": None, "arn": "b", "name": "n"}) == 1.0
    assert sm.similarity({}, {"a": 1}) == 0.0
    assert sm.flatten({"a": {"b": [1, {"c": 2}]}}) == {"a.b[0]": 1, "a.b[1].c": 2}


def test_moved_and_removed_blocks():
    assert sm.moved_block("a.b", "c.d") == "moved {\n  from = a.b\n  to   = c.d\n}\n"
    blk = sm.removed_block('module.x.aws_instance.y["k"]')
    assert "from = module.x.aws_instance.y\n" in blk and "destroy = false" in blk
    with pytest.raises(ValueError):
        sm.removed_block("not an address; rm -rf")


def test_import_blocks(tmp_path):
    csv_file = tmp_path / "imports.csv"
    csv_file.write_text(
        "address,id\n# comment\naws_s3_bucket.assets,acme-assets-example\nmodule.dns.aws_route53_zone.main,Z1\n"
        'aws_instance.web["a"],i-0123\naws_lb_listener.x,arn:aws:elasticloadbalancing:x,y\n'
    )
    blocks = sm.import_blocks(str(csv_file))
    assert len(blocks) == 4
    assert 'to = aws_instance.web["a"]' in blocks[2]
    assert 'id = "arn:aws:elasticloadbalancing:x,y"' in blocks[3]


@pytest.mark.parametrize("line", ["aws_s3_bucket.a\n", "not-an-address,id\n", 'x.y,"a"\nbad address,1\n'])
def test_import_csv_errors(tmp_path, line):
    f = tmp_path / "i.csv"
    f.write_text(line)
    with pytest.raises(ValueError):
        sm.import_blocks(str(f))


def test_import_id_is_escaped(tmp_path):
    f = tmp_path / "i.csv"
    f.write_text('aws_s3_bucket.a,we"ird\\id\n')
    assert 'id = "we\\"ird\\\\id"' in sm.import_blocks(str(f))[0]


def test_cli_moves():
    r = run_script(SKILL, SCRIPT, str(PLANS / "refactor-plan.json"))
    assert r.returncode == 1
    assert "moved {" in r.stdout and "# UNMATCHED: aws_sqs_queue.jobs" in r.stdout
    assert "acme-logs-example" not in r.stdout  # values are never printed
    cli = run_script(SKILL, SCRIPT, str(PLANS / "refactor-plan.json"), "--cli")
    assert "terraform state mv 'aws_instance.web[0]' 'aws_instance.web[\"a\"]'" in cli.stdout
    j = run_script(SKILL, SCRIPT, str(PLANS / "refactor-plan.json"), "--json")
    assert len(json.loads(j.stdout)["moves"]) == 3


def test_cli_nothing_to_move():
    r = run_script(SKILL, SCRIPT, str(PLANS / "safe-plan.json"))
    assert r.returncode == 0 and "nothing to move" in r.stdout


def test_cli_import_and_removed(tmp_path):
    f = tmp_path / "i.csv"
    f.write_text("aws_s3_bucket.a,bucket-a\n")
    r = run_script(SKILL, SCRIPT, "--import-csv", str(f), "--removed", "aws_instance.old")
    assert r.returncode == 0 and "import {" in r.stdout and "removed {" in r.stdout
    j = run_script(SKILL, SCRIPT, "--removed", "aws_instance.old", "--json")
    assert len(json.loads(j.stdout)["blocks"]) == 1


def test_cli_errors(tmp_path):
    assert run_script(SKILL, SCRIPT).returncode == 2
    assert run_script(SKILL, SCRIPT, str(tmp_path / "nope.json")).returncode == 2
    assert run_script(SKILL, SCRIPT, "--removed", "bad address").returncode == 2
    (tmp_path / "s.json").write_text('{"values": {}}')
    assert run_script(SKILL, SCRIPT, str(tmp_path / "s.json")).returncode == 2
