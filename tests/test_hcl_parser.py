"""The embedded HCL parser (identical in every script; tested through the scanner copy)."""

import pytest

from conftest import ROOT, load_script

scan = load_script("terraform-security-scan", "hcl_security_scan.py")
parse, Attr, Block, Expr = scan.parse_hcl, scan.Attr, scan.Block, scan.Expr


def first(text):
    return parse(text)[0]


def test_blocks_labels_and_lines():
    items = parse('\nresource "aws_s3_bucket" "b" {\n  bucket = "x"\n}\n')
    b = items[0]
    assert isinstance(b, Block) and b.type == "resource" and b.labels == ["aws_s3_bucket", "b"]
    assert (b.line, b.end_line) == (2, 4)
    assert b.address == "aws_s3_bucket.b"
    assert b.attrs()["bucket"].line == 3


def test_address_for_non_resource():
    assert first('data "aws_iam_policy_document" "d" {}').address == "data.aws_iam_policy_document.d"
    assert first('module "m" {}').address == "module.m"


def test_literals():
    b = first(
        'x {\n a = "s"\n b = 3\n c = 1.5\n d = true\n e = null\n f = ["a", 2]\n g = { k = "v", "q" = 1 }\n h = -2\n}'
    )
    assert b.get("a") == "s" and b.get("b") == 3 and b.get("c") == 1.5
    assert b.get("d") is True and b.get("e") is None and b.get("h") == -2
    assert b.get("f") == ["a", 2] and b.get("g") == {"k": "v", "q": 1}


def test_expressions_stay_expr():
    b = first('x {\n a = var.x\n b = "pre-${var.y}"\n c = jsonencode({ A = "*" })\n d = local.z[0]\n}')
    for k in "abcd":
        assert isinstance(b.get(k), Expr), k
    assert b.get("a") == "var.x"


def test_one_line_block_and_trailing_comment():
    b = first('variable "v" { type = string }  # comment')
    assert b.get("type") == "string" and b.labels == ["v"]


def test_comments_everywhere():
    text = """
# hash
// slashes
/* block
   comment */
r "a" "b" {
  x = 1 # trailing
  y = [ # inside list
    "a", // more
    "b",
  ]
}
"""
    b = first(text)
    assert b.get("x") == 1 and b.get("y") == ["a", "b"]


def test_multiline_list_and_object():
    b = first('r "a" "b" {\n  list = [\n    "one",\n    "two",\n  ]\n  obj = {\n    A = 1\n    B = "x"\n  }\n}')
    assert b.get("list") == ["one", "two"] and b.get("obj") == {"A": 1, "B": "x"}


def test_heredoc():
    b = first('r "a" "b" {\n  p = <<EOT\n{"Action": "*"}\nEOT\n  q = <<-EOF\n    indented\n    EOF\n  z = 1\n}')
    assert '"Action": "*"' in b.raw("p") and b.get("z") == 1
    assert b.get("p").strip() == '{"Action": "*"}'
    assert "indented" in b.get("q")


def test_heredoc_with_interpolation_is_expr():
    b = first('r "a" "b" {\n  p = <<EOT\n${var.x}\nEOT\n}')
    assert isinstance(b.get("p"), Expr)


def test_strings_with_braces_and_escapes():
    b = first('r "a" "b" {\n  s = "a } b { c"\n  t = "q\\"uote"\n  u = "${join(",", ["a", "}"])}"\n}')
    assert b.get("s") == "a } b { c" and b.get("t") == 'q"uote'
    assert isinstance(b.get("u"), Expr)


def test_nested_blocks_and_dynamic():
    b = first(
        'r "a" "b" {\n  ingress {\n    from_port = 22\n  }\n  dynamic "egress" {\n    for_each = var.x\n    content {\n      to_port = 1\n    }\n  }\n}'
    )
    assert b.blocks("ingress")[0].get("from_port") == 22
    dyn = b.blocks("dynamic")[0]
    assert dyn.labels == ["egress"] and dyn.blocks("content")[0].get("to_port") == 1


def test_multiline_conditional_expression():
    b = first('r "a" "b" {\n  count = var.on ?\n    1 : 0\n  z = 2\n}')
    assert b.raw("count") == "var.on ? 1 : 0" and b.get("z") == 2


def test_function_call_across_lines():
    b = first('r "a" "b" {\n  tags = merge(\n    var.tags,\n    { A = "b" },\n  )\n  z = 1\n}')
    assert "merge(" in b.raw("tags") and b.get("z") == 1


def test_top_level_attributes_tfvars():
    items = parse('region = "eu-west-1"\ncount = 2\ntags = { a = "b" }\n')
    assert all(isinstance(i, Attr) for i in items)
    assert [i.value for i in items] == ["eu-west-1", 2, {"a": "b"}]


def test_equality_not_attribute():
    b = first('r "a" "b" {\n  x = var.a == "b" ? 1 : 2\n}')
    assert b.raw("x") == 'var.a == "b" ? 1 : 2'


@pytest.mark.parametrize(
    "text,msg",
    [
        ('r "a" {\n  x = 1\n', "missing '}'"),
        ('r "a" {\n  x = "unterminated\n}', "unterminated string"),
        ("}", "unexpected '}'"),
        ('r "a" {\n  x = (1\n}', "unexpected '}'"),
        ('r "a" {\n  p = <<EOT\nnever closed\n}', "unterminated heredoc"),
    ],
)
def test_errors(text, msg):
    with pytest.raises(scan.HCLError) as exc:
        parse(text, "bad.tf")
    assert msg in str(exc.value) and "bad.tf" in str(exc.value)


def test_load_tf_dir_reports_errors_and_skips_dot_terraform(tmp_path):
    (tmp_path / "ok.tf").write_text('resource "a_b" "c" {}\n')
    (tmp_path / "bad.tf").write_text('resource "a_b" "d" {\n')
    (tmp_path / "x.tofu").write_text('resource "a_b" "e" {}\n')
    hidden = tmp_path / ".terraform" / "modules" / "m"
    hidden.mkdir(parents=True)
    (hidden / "main.tf").write_text('resource "a_b" "hidden" {}\n')
    blocks, errors = scan.load_tf_dir(tmp_path, recursive=True)
    assert sorted(b.labels[1] for b in blocks) == ["c", "e"]
    assert len(errors) == 1 and "bad.tf" in errors[0]


def test_parses_every_fixture_and_asset():
    for path in list((ROOT / "tests" / "fixtures" / "tf").rglob("*.tf")) + list(ROOT.glob("skills/*/assets/*.tf")):
        parse(path.read_text(), str(path))


def test_parser_copies_are_identical():
    import subprocess
    import sys

    r = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "sync_hcl_parser.py"), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stdout
    assert "identical" in r.stdout


def test_sync_tool_rewrites_a_differing_copy(tmp_path, monkeypatch):
    import shutil
    import sys

    sys.path.insert(0, str(ROOT / "tools"))
    import sync_hcl_parser as sync

    fake = tmp_path / "repo"
    shutil.copytree(ROOT / "skills", fake / "skills")
    target = fake / "skills" / "terraform-version-pinning" / "scripts" / "pin_audit.py"
    target.write_text(target.read_text().replace("class HCLError(ValueError):", "class HCLError(ValueError):  # x"))
    monkeypatch.setattr(sync, "ROOT", fake)
    monkeypatch.setattr(
        sync, "CANONICAL", fake / "skills" / "terraform-security-scan" / "scripts" / "hcl_security_scan.py"
    )
    assert sync.main(["--check"]) == 1
    assert sync.main([]) == 0
    assert sync.main(["--check"]) == 0
