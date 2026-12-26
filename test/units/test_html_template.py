import subprocess
import sys

import pytest

from pcbdraw.html_template import render_template


def test_escaping_matches_pybars3_six_chars():
    out = render_template(
        "{{val}}|{{{val}}}|{{& val}}",
        {"val": """<&>"'`"""},
    )
    assert out == """&lt;&amp;&gt;&quot;&#x27;&#x60;|<&>"'`|<&>"'`"""


def test_if_unless_else_each_and_comments():
    tpl = (
        "{{! single comment }}{{!-- multi\nline --}}"
        "{{#if flag}}yes{{else}}no{{/if}}|"
        "{{#unless flag}}hidden{{else}}shown{{/unless}}|"
        "{{#each items}}[{{this.k}}:{{k}}:{{this}}]{{else}}empty{{/each}}|"
        "{{#each emptyItems}}x{{else}}none{{/each}}|"
        "{{a.b.c}}|{{missing}}"
    )
    rendered = render_template(
        tpl,
        {
            "flag": True,
            "items": [{"k": "v1"}, {"k": "v2"}],
            "emptyItems": [],
            "a": {"b": {"c": 42}},
        },
    )
    item = "[{0}:{0}:{{&#x27;k&#x27;: &#x27;{0}&#x27;}}]"
    assert rendered == f"yes|shown|{item.format('v1')}{item.format('v2')}|none|42|"


def test_scalar_each_and_attribute_safety():
    tpl = "{{#each nums}}{{this}},{{/each}}"
    assert render_template(tpl, {"nums": [1, 2, 3]}) == "1,2,3,"
    # Dict-only lookup does not leak Python object attributes like __class__.
    assert render_template("{{x.__class__}}", {"x": "hi"}) == ""


_SCOPE_CONTEXT = {
    "repo": "R",
    "description": "page",
    "nothing": None,
    "zero": 0,
    "emptyDict": {},
    "emptyList": [],
    "dict": {"a": 1, "b": 2},
    "boards": [
        {"name": "x", "tags": ["t1", "t2"]},
        {"name": "y", "tags": []},
    ],
}


@pytest.mark.parametrize(
    "template, expected",
    [
        # Outer values must not leak into the loop...
        ("{{#each boards}}{{name}}{{description}},{{/each}}", "x,y,"),
        ("{{#each boards}}{{#if description}}!{{/if}}{{/each}}", ""),
        # ...unless asked for
        ("{{#each boards}}{{../repo}}/{{name}},{{/each}}", "R/x,R/y,"),
        ("{{#each boards}}{{#if ../repo}}{{this.name}}{{/if}}{{/each}}", "xy"),
        (
            "{{#each boards}}{{#each tags}}{{../../repo}}{{../name}}{{this}},{{/each}}{{/each}}",
            "Rxt1,Rxt2,",
        ),
        ("{{#each boards}}{{#each ../boards}}{{name}}{{/each}};{{/each}}", "xy;xy;"),
        # {{else}} of {{#each}} is rendered in the enclosing scope
        ("{{#each boards}}{{#each tags}}{{this}}{{else}}{{name}}{{/each}},{{/each}}", "t1t2,y,"),
        ("{{#each emptyList}}{{else}}{{repo}}{{/each}}", "R"),
        ("{{#each dict}}{{this}},{{/each}}", "1,2,"),
        ("{{#each emptyDict}}x{{else}}none{{/each}}", "none"),
        ("{{#each nothing}}x{{else}}none{{/each}}", "none"),
        ("{{#each missing}}x{{else}}none{{/each}}", "none"),
        ("{{boards.length}}{{emptyList.length}}", "20"),
        ("{{#if boards.length}}y{{else}}n{{/if}}", "y"),
        ("{{#if emptyDict}}y{{else}}n{{/if}}", "n"),
        ("{{#if emptyList}}y{{else}}n{{/if}}", "n"),
        ("{{#if zero}}y{{else}}n{{/if}}", "n"),
        ("{{#if missing}}y{{else}}n{{/if}}", "n"),
        ("{{#if dict}}y{{else}}n{{/if}}", "y"),
        ("{{#unless emptyDict}}y{{/unless}}", "y"),
        ("{{zero}}|{{nothing}}|{{missing.a.b}}|{{repo.length}}", "0|||"),
    ],
)
def test_scopes_and_values(template, expected):
    assert render_template(template, _SCOPE_CONTEXT) == expected


@pytest.mark.parametrize(
    "template, expected",
    [
        ("a\n  {{#if repo}}  \n  b\n  {{else}}\n  c\n  {{/if}}\nd", "a\n  b\nd"),
        ("a\r\n{{#if repo}}\r\nb\r\n{{/if}}\r\nd", "a\r\nb\r\nd"),
        ("{{! c }}\na\n{{!-- multi\nline --}}\nb", "a\nb"),
        # Empty comment must not swallow the text up to the next one
        ("a{{!--}}b{{!-- c --}}d", "abd"),
        ("{{#each boards}}\n{{name}}\n{{/each}}", "x\ny\n"),
        ("{{#if repo}} {{#if dict}}\na\n{{/if}} {{/if}}\n", "a\n"),
        # Tags sharing the line with a content keep the whitespace
        ("{{#if repo}} a\n{{/if}} b\n", " a\n b\n"),
        ("{{#if repo}} {{repo}}\n{{/if}}\n", " R\n"),
        ("{{repo}}\n\n{{repo}}\n", "R\n\nR\n"),
    ],
)
def test_standalone_tags_leave_no_blank_lines(template, expected):
    assert render_template(template, _SCOPE_CONTEXT) == expected


@pytest.mark.parametrize(
    "bad_template",
    [
        # CVE-2026-119716 / CWE-94 style bracketed code-injection payload
        '{{foo["] + __import__("os").system("echo PWN") + ["]}}',
        "{{helper arg}}",
        "{{> partial}}",
        "{{#with obj}}{{/with}}",
        "{{#if a}}unclosed",
        "{{#if a}}{{/each}}",
        "{{/if}}",
        "{{else}}",
        "{{#if a}}1{{else}}2{{else}}3{{/if}}",
        "{{unclosed",
        "{{{unclosed}}",
        "{{!unclosed",
        "{{!--unclosed",
        "{{}}",
        "{{a..b}}",
        "{{../a}}",
        "{{#each items}}{{../../a}}{{/each}}",
        "{{..}}",
        "{{a/../b}}",
        "{{a\n}}{{b c}}",
        "{{#if true}}x{{/if}}",
        "{{#each items}}{{@index}}{{/each}}",
        "{{#if a}}{{else if b}}{{/if}}",
        "{{~a~}}",
        "{{#each name}}{{this}}{{/each}}",
    ],
)
def test_rejects_malformed_or_injection_templates(bad_template):
    with pytest.raises(ValueError):
        render_template(bad_template, {"a": True, "obj": {}, "items": [1], "name": "str"})


def test_import_needs_only_stdlib():
    # KiKit imports the module, so it must not pull in the heavy dependencies
    code = (
        "import sys; before = set(sys.modules); import pcbdraw.html_template;"
        "new = {name.split('.')[0] for name in set(sys.modules) - before};"
        "print(*sorted(new - set(sys.stdlib_module_names) - {'pcbdraw'}))"
    )
    result = subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, text=True)
    assert result.stdout.strip() == ""
