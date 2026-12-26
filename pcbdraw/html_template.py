import re
from typing import Any, Dict, List, Optional, Tuple

_HTML_ESCAPE_TABLE = str.maketrans(
    {
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#x27;",
        "`": "&#x60;",
    }
)

_PATH_RE = re.compile(
    r"(?P<parents>(?:\.\./)*)"
    r"(?P<path>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)"
)
# Handlebars literals; we don't support them, so don't mistake them for names
_LITERALS = ("true", "false", "null", "undefined")
_SUPPORTED_BLOCKS = ("if", "unless", "each")

# Lines containing nothing but block tags and comments; these leave no trace
# (i.e., no blank line) in the output
_STANDALONE_LINE_RE = re.compile(
    r"^[ \t]*((?:\{\{(?:[#/!][^{}]+|\s*else\s*)\}\}[ \t]*)+)(?:\r?\n|\Z)",
    re.MULTILINE,
)
_SPACE_BETWEEN_TAGS_RE = re.compile(r"(?<=\}\})[ \t]+")


def _escape_html(text: str) -> str:
    """Escape HTML special characters matching pybars3 behavior."""
    return text.translate(_HTML_ESCAPE_TABLE)


def _stringify(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _parse_path(expr: str) -> Tuple[int, List[str]]:
    """
    Split path into the number of leading "../" and the individual segments.
    """
    match = _PATH_RE.fullmatch(expr)
    if match is None or match.group("path") in _LITERALS:
        raise ValueError(f"Unsupported template expression: {expr!r}")
    return match.group("parents").count("../"), match.group("path").split(".")


def _resolve_path(expr: str, scopes: List[Any]) -> Any:
    """
    Look the path up in the current scope, return None if there is no such
    value. The enclosing scopes are, as in Handlebars, accessible only
    explicitly via "../".
    """
    parents, segments = _parse_path(expr)
    if parents >= len(scopes):
        raise ValueError(f"Template expression {expr!r} refers outside of the top-level scope")
    current = scopes[-1 - parents]
    if segments[0] == "this":
        segments = segments[1:]
    for seg in segments:
        if isinstance(current, dict):
            current = current.get(seg)
        elif isinstance(current, (list, tuple)) and seg == "length":
            current = len(current)
        else:
            return None
    return current


def _iter_items(expr: str, value: Any) -> List[Any]:
    if not value:
        return []
    if isinstance(value, dict):
        return list(value.values())
    if isinstance(value, (list, tuple)):
        return list(value)
    raise ValueError(f"Cannot iterate over {expr!r} in {{{{#each}}}}: it is {type(value).__name__}")


def _strip_standalone_lines(template: str) -> str:
    return _STANDALONE_LINE_RE.sub(
        lambda match: _SPACE_BETWEEN_TAGS_RE.sub("", match.group(1)), template)


def _tokenize(template: str) -> List[Tuple[str, str]]:
    tokens: List[Tuple[str, str]] = []
    i = 0
    n = len(template)
    while i < n:
        start = template.find("{{", i)
        if start == -1:
            tokens.append(("text", template[i:]))
            break
        if start > i:
            tokens.append(("text", template[i:start]))

        if template.startswith("{{!--", start):
            # The opening and closing dashes may be shared: {{!--}}
            end = template.find("--}}", start + 3)
            if end == -1:
                raise ValueError(f"Unclosed template comment: {template[start:start + 30]!r}")
            i = end + 4
        elif template.startswith("{{!", start):
            end = template.find("}}", start + 3)
            if end == -1:
                raise ValueError(f"Unclosed template comment: {template[start:start + 30]!r}")
            i = end + 2
        elif template.startswith("{{{", start):
            end = template.find("}}}", start + 3)
            if end == -1:
                raise ValueError(f"Unclosed raw template tag: {template[start:start + 30]!r}")
            expr = template[start + 3 : end].strip()
            _parse_path(expr)
            tokens.append(("raw", expr))
            i = end + 3
        else:
            end = template.find("}}", start + 2)
            if end == -1:
                raise ValueError(f"Unclosed template tag: {template[start:start + 30]!r}")
            content = template[start + 2 : end].strip()
            if not content:
                raise ValueError(f"Empty template tag: {template[start:start + 30]!r}")
            tokens.append(("tag", content))
            i = end + 2
    return tokens


def _parse_block(
    tokens: List[Tuple[str, str]],
    index: int,
    closing_name: Optional[str] = None,
) -> Tuple[List[Any], List[Any], int]:
    body: List[Any] = []
    else_body: List[Any] = []
    target = body
    seen_else = False

    while index < len(tokens):
        kind, value = tokens[index]
        index += 1

        if kind in ("text", "raw"):
            target.append((kind, value))
            continue

        if value.startswith("#"):
            parts = value[1:].split()
            if len(parts) != 2 or parts[0] not in _SUPPORTED_BLOCKS:
                raise ValueError(f"Unsupported template block: {{{{{value}}}}}")
            block_name, expr = parts
            _parse_path(expr)
            sub_body, sub_else, index = _parse_block(tokens, index, block_name)
            target.append(("block", block_name, expr, sub_body, sub_else))
        elif value.startswith("/"):
            name = value[1:].strip()
            if closing_name is None or name != closing_name:
                raise ValueError(f"Unexpected closing tag {{{{{value}}}}}")
            return body, else_body, index
        elif value == "else":
            if closing_name is None or seen_else:
                raise ValueError("Unexpected {{else}} tag")
            seen_else = True
            target = else_body
        elif value.startswith("&"):
            expr = value[1:].strip()
            _parse_path(expr)
            target.append(("raw", expr))
        elif value.startswith(">"):
            raise ValueError(f"Unsupported template partial: {{{{{value}}}}}")
        else:
            _parse_path(value)
            target.append(("var", value))

    if closing_name is not None:
        raise ValueError(f"Unclosed block {{{{#{closing_name}}}}}")
    return body, else_body, index


def _render_nodes(nodes: List[Any], scopes: List[Any], out: List[str]) -> None:
    for node in nodes:
        kind = node[0]
        if kind == "text":
            out.append(node[1])
        elif kind == "var":
            out.append(_escape_html(_stringify(_resolve_path(node[1], scopes))))
        elif kind == "raw":
            out.append(_stringify(_resolve_path(node[1], scopes)))
        elif kind == "block":
            _, block_name, expr, body, else_body = node
            value = _resolve_path(expr, scopes)
            if block_name == "if":
                _render_nodes(body if value else else_body, scopes, out)
            elif block_name == "unless":
                _render_nodes(else_body if value else body, scopes, out)
            elif block_name == "each":
                items = _iter_items(expr, value)
                for item in items:
                    _render_nodes(body, scopes + [item], out)
                if not items:
                    _render_nodes(else_body, scopes, out)


def render_template(template: str, context: Dict[str, Any]) -> str:
    """
    Render a restricted Handlebars-compatible HTML template without eval/exec.

    Supports {{var}} (HTML-escaped), {{{raw}}} / {{& raw}}, comments
    ({{! ... }} / {{!-- ... --}}) and nested {{#if}}/{{#unless}}/{{#each}}
    blocks with optional {{else}}. Values are addressed by dotted paths,
    optionally starting with "this" or "../" (scope enclosing an {{#each}}).
    Only dictionary items and length of lists are accessible, never attributes
    of Python objects.

    Raises ValueError on anything else. See doc/populate.md.

    This function is a public API: besides PcbDraw, it is used by KiKit
    (kikit present). Keep its signature and behavior stable and keep this module
    importable without anything but the standard library.
    """
    tokens = _tokenize(_strip_standalone_lines(template))
    nodes, _, _ = _parse_block(tokens, 0)
    out: List[str] = []
    _render_nodes(nodes, [context], out)
    return "".join(out)
