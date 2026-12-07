"""Language-aware import and symbol extractors using stdlib ast, tree-sitter, and regex fallbacks."""

import ast
import importlib
from pathlib import PurePosixPath
import re
from typing import Any, Literal
import warnings

from pydantic import BaseModel, Field

ParserEngine = Literal["stdlib-ast", "tree-sitter", "regex-fallback", "folder-fallback"]

_JS_EXTENSIONS = {".js", ".jsx", ".mjs", ".cjs"}
_TS_EXTENSIONS = {".ts", ".mts", ".cts"}
_TSX_EXTENSIONS = {".tsx"}
_PYTHON_EXTENSIONS = {".py"}
_JAVA_EXTENSIONS = {".java"}

_FALLBACK_LANGUAGE_MAP = {
    ".css": "css",
    ".scss": "scss",
    ".sass": "sass",
    ".less": "less",
    ".md": "markdown",
    ".mdx": "markdown",
    ".sql": "sql",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".xml": "xml",
    ".html": "html",
    ".htm": "html",
    ".svg": "svg",
    ".sh": "shell",
    ".bash": "shell",
    ".txt": "text",
    ".rst": "rst",
}

_C_COMMENT_RE = re.compile(
    r'("""[\s\S]*?"""|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`|//[^\n]*|/\*[\s\S]*?\*/)'
)
_HASH_COMMENT_RE = re.compile(
    r'("""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|#[^\n]*)'
)

_PY_IMPORT_RE = re.compile(r"^[ \t]*import[ \t]+([^\n;]+)", re.MULTILINE)
_PY_FROM_RE = re.compile(r"^[ \t]*from[ \t]+(\.*[\w.]*)[ \t]+import[ \t]+([^\n;]+)", re.MULTILINE)
_PY_DEF_RE = re.compile(r"^(?:async[ \t]+)?def[ \t]+([A-Za-z_]\w*)\s*\(", re.MULTILINE)
_PY_CLASS_RE = re.compile(r"^class[ \t]+([A-Za-z_]\w*)\b", re.MULTILINE)

_JS_IMPORT_FROM_RE = re.compile(
    r"""(?:^|[;\n])[ \t]*import[ \t]+(?:type[ \t]+)?(?:[\w*{}\s,$]+?[ \t]+from[ \t]+)?(['"])([^'"]+)\1"""
)
_JS_EXPORT_FROM_RE = re.compile(
    r"""(?:^|[;\n])[ \t]*export[ \t]+(?:type[ \t]+)?(?:\*(?:[ \t]+as[ \t]+[\w$]+)?|\{[^;{}]*\})[ \t]+from[ \t]+(['"])([^'"]+)\1"""
)
_JS_REQUIRE_RE = re.compile(r"""(?<!\.)\brequire\s*\(\s*(['"])([^'"]+)\1\s*\)""")
_JS_DYNAMIC_IMPORT_RE = re.compile(r"""(?<!\.)\bimport\s*\(\s*(['"])([^'"]+)\1\s*\)""")

_JS_FN_SYM_RE = re.compile(
    r"^[ \t]*(?:export[ \t]+(?:default[ \t]+)?)?(?:async[ \t]+)?function\s*\*?\s+([A-Za-z_$][\w$]*)",
    re.MULTILINE,
)
_JS_TYPE_SYM_RE = re.compile(
    r"^[ \t]*(?:export[ \t]+(?:default[ \t]+)?)?(?:abstract[ \t]+)?(?:class|interface|enum|type)[ \t]+([A-Za-z_$][\w$]*)",
    re.MULTILINE,
)
_JS_ARROW_SYM_RE = re.compile(
    r"^[ \t]*(?:export[ \t]+)?(?:const|let|var)[ \t]+([A-Za-z_$][\w$]*)\s*(?::[^=\n]+)?=\s*(?:async[ \t]+)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*(?::[^=\n]+)?=>",
    re.MULTILINE,
)
_JS_FN_EXPR_SYM_RE = re.compile(
    r"^[ \t]*(?:export[ \t]+)?(?:const|let|var)[ \t]+([A-Za-z_$][\w$]*)\s*(?::[^=\n]+)?=\s*(?:async[ \t]+)?function\b",
    re.MULTILINE,
)

_JAVA_PACKAGE_RE = re.compile(r"\bpackage\s+([\w.]+)\s*;")
_JAVA_IMPORT_RE = re.compile(r"\bimport\s+(static\s+)?([\w.]+(?:\.\*)?)\s*;")
_JAVA_TYPE_RE = re.compile(r"\b(?:class|interface|enum|record)\s+([A-Za-z_]\w*)\b")
_JAVA_METHOD_RE = re.compile(
    r"^[ \t]*(?:(?:public|protected|private|static|final|abstract|synchronized|native|default)\s+)*"
    r"(?:<[^>{};\n]+>\s+)?[\w.<>\[\],\s]+\s+([A-Za-z_]\w*)\s*\([^;{}\n]*\)\s*(?:throws\s+[\w.,\s]+)?\{",
    re.MULTILINE,
)
_JAVA_CONTROL_KEYWORDS = {"if", "for", "while", "switch", "catch", "synchronized", "return", "throw", "new"}

_TS_TYPE_DECL_NODES = {
    "class_declaration",
    "abstract_class_declaration",
    "interface_declaration",
    "enum_declaration",
    "type_alias_declaration",
}
_TS_FUNC_DECL_NODES = {"function_declaration", "generator_function_declaration"}
_TS_CALLABLE_VALUE_NODES = {"arrow_function", "function_expression", "generator_function"}
_TS_WRAPPER_EXPR_NODES = {"parenthesized_expression", "as_expression", "satisfies_expression"}
_JAVA_TYPE_DECL_NODES = {
    "class_declaration",
    "interface_declaration",
    "enum_declaration",
    "record_declaration",
    "annotation_type_declaration",
}

# Cache tree-sitter Language instances keyed by module identity so monkeypatching sys.modules invalidates cleanly.
_LANGUAGE_CACHE: dict[tuple[str, int, int], Any] = {}


class ParsedFileInfo(BaseModel):
    """Extracted language, parser engine, imports, symbols, and optional package name."""

    language: str
    parser_engine: ParserEngine
    imports: list[dict[str, Any]] = Field(default_factory=list)
    symbols: list[str] = Field(default_factory=list)
    package_name: str | None = None


def detect_language(path: str) -> str:
    """Return a canonical language identifier inferred from a repository file path."""
    lower = path.lower()
    if lower.endswith(".d.ts"):
        return "typescript"
    ext = PurePosixPath(lower).suffix
    if ext in _PYTHON_EXTENSIONS:
        return "python"
    if ext in _TS_EXTENSIONS or ext in _TSX_EXTENSIONS:
        return "typescript"
    if ext in _JS_EXTENSIONS:
        return "javascript"
    if ext in _JAVA_EXTENSIONS:
        return "java"
    if ext in _FALLBACK_LANGUAGE_MAP:
        return _FALLBACK_LANGUAGE_MAP[ext]
    return ext.lstrip(".") or "unknown"


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _collapse_ws(text: str) -> str:
    return " ".join(text.split())


def _line_number_at(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _strip_comments_preserve_lines(text: str, *, style: Literal["c", "hash"]) -> str:
    pattern = _C_COMMENT_RE if style == "c" else _HASH_COMMENT_RE

    def _replace(match: re.Match[str]) -> str:
        token = match.group(0)
        if token.startswith("//") or token.startswith("#"):
            return ""
        if token.startswith("/*"):
            return "\n" * token.count("\n")
        return token

    return pattern.sub(_replace, text)


def _load_tree_sitter_parser(grammar_key: str) -> Any | None:
    """Load a tree-sitter Parser for JS, TS, TSX, or Java, or None if unavailable."""
    try:
        ts_mod = importlib.import_module("tree_sitter")
        language_cls = getattr(ts_mod, "Language")
        parser_cls = getattr(ts_mod, "Parser")

        if grammar_key == "javascript":
            lang_mod = importlib.import_module("tree_sitter_javascript")
            lang_fn = getattr(lang_mod, "language")
        elif grammar_key == "typescript":
            lang_mod = importlib.import_module("tree_sitter_typescript")
            lang_fn = getattr(lang_mod, "language_typescript")
        elif grammar_key == "tsx":
            lang_mod = importlib.import_module("tree_sitter_typescript")
            lang_fn = getattr(lang_mod, "language_tsx")
        elif grammar_key == "java":
            lang_mod = importlib.import_module("tree_sitter_java")
            lang_fn = getattr(lang_mod, "language")
        else:
            return None

        cache_key = (grammar_key, id(ts_mod), id(lang_mod))
        lang_obj = _LANGUAGE_CACHE.get(cache_key)
        if lang_obj is None:
            lang_obj = language_cls(lang_fn())
            _LANGUAGE_CACHE[cache_key] = lang_obj
        return parser_cls(lang_obj)
    except Exception:
        return None


def _parse_python(text: str) -> ParsedFileInfo:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            tree = ast.parse(text)
    except SyntaxError:
        return _parse_python_regex(text)

    lines = text.splitlines()
    raw_imports: list[tuple[int, int, dict[str, Any]]] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            line = getattr(node, "lineno", 1)
            col = getattr(node, "col_offset", 0)
            seg = ast.get_source_segment(text, node) or (
                lines[line - 1].strip() if 0 < line <= len(lines) else ""
            )
            statement = _collapse_ws(seg)
            for alias in node.names:
                raw_imports.append(
                    (
                        line,
                        col,
                        {
                            "kind": "import",
                            "specifier": alias.name,
                            "line": line,
                            "statement": statement or f"import {alias.name}",
                            "level": 0,
                            "names": [],
                        },
                    )
                )
        elif isinstance(node, ast.ImportFrom):
            line = getattr(node, "lineno", 1)
            col = getattr(node, "col_offset", 0)
            seg = ast.get_source_segment(text, node) or (
                lines[line - 1].strip() if 0 < line <= len(lines) else ""
            )
            statement = _collapse_ws(seg)
            names = [alias.name for alias in node.names]
            specifier = node.module or ""
            level = node.level or 0
            raw_imports.append(
                (
                    line,
                    col,
                    {
                        "kind": "import_from",
                        "specifier": specifier,
                        "line": line,
                        "statement": statement or f"from {'.' * level}{specifier} import {', '.join(names)}",
                        "level": level,
                        "names": names,
                    },
                )
            )

    raw_imports.sort(key=lambda item: (item[0], item[1]))
    symbols = _dedupe_preserve_order(
        [
            node.name
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        ]
    )
    return ParsedFileInfo(
        language="python",
        parser_engine="stdlib-ast",
        imports=[item[2] for item in raw_imports],
        symbols=symbols,
    )


def _parse_python_regex(text: str) -> ParsedFileInfo:
    stripped = _strip_comments_preserve_lines(text, style="hash")
    imports_with_pos: list[tuple[int, dict[str, Any]]] = []

    for match in _PY_FROM_RE.finditer(stripped):
        line = _line_number_at(stripped, match.start())
        raw_mod = match.group(1)
        level = len(raw_mod) - len(raw_mod.lstrip("."))
        specifier = raw_mod.lstrip(".")
        names_raw = match.group(2).strip("() ")
        names = [part.strip().split(" as ")[0].strip() for part in names_raw.split(",") if part.strip()]
        imports_with_pos.append(
            (
                match.start(),
                {
                    "kind": "import_from",
                    "specifier": specifier,
                    "line": line,
                    "statement": _collapse_ws(match.group(0)),
                    "level": level,
                    "names": names,
                },
            )
        )

    for match in _PY_IMPORT_RE.finditer(stripped):
        line = _line_number_at(stripped, match.start())
        statement = _collapse_ws(match.group(0))
        for part in match.group(1).split(","):
            mod_name = part.strip().split(" as ")[0].strip()
            if mod_name:
                imports_with_pos.append(
                    (
                        match.start(),
                        {
                            "kind": "import",
                            "specifier": mod_name,
                            "line": line,
                            "statement": statement,
                            "level": 0,
                            "names": [],
                        },
                    )
                )

    imports_with_pos.sort(key=lambda item: item[0])
    symbol_matches = [
        (m.start(), m.group(1))
        for regex in (_PY_DEF_RE, _PY_CLASS_RE)
        for m in regex.finditer(stripped)
    ]
    symbol_matches.sort(key=lambda item: item[0])
    return ParsedFileInfo(
        language="python",
        parser_engine="regex-fallback",
        imports=[item[1] for item in imports_with_pos],
        symbols=_dedupe_preserve_order([name for _, name in symbol_matches]),
    )


def _node_text(node: Any, source_bytes: bytes) -> str:
    return source_bytes[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _extract_js_string(node: Any, source_bytes: bytes) -> str | None:
    if node.type == "string":
        for child in node.children:
            if child.type == "string_fragment":
                return _node_text(child, source_bytes)
        raw = _node_text(node, source_bytes)
        return raw[1:-1] if len(raw) >= 2 else raw
    if node.type == "template_string":
        if any(child.type == "template_substitution" for child in node.children):
            return None
        raw = _node_text(node, source_bytes)
        return raw[1:-1] if len(raw) >= 2 else raw
    return None


def _extract_js_import_names(import_node: Any, source_bytes: bytes) -> list[str]:
    names: list[str] = []
    stack = [import_node]
    while stack:
        cur = stack.pop()
        if cur.type == "import_specifier":
            name_node = cur.child_by_field_name("name") or next(
                (c for c in cur.children if c.type == "identifier"), None
            )
            if name_node is not None:
                names.append(_node_text(name_node, source_bytes))
        elif cur.type == "import_clause":
            for child in cur.children:
                if child.type == "identifier":
                    names.append(_node_text(child, source_bytes))
                else:
                    stack.append(child)
        elif cur.type in ("named_imports", "namespace_import"):
            stack.extend(cur.children)
    return _dedupe_preserve_order(names)


def _unwrap_ts_value_node(node: Any) -> Any:
    cur = node
    while cur is not None and cur.type in _TS_WRAPPER_EXPR_NODES:
        inner = cur.child_by_field_name("expression")
        if inner is None:
            inner = next((c for c in cur.children if c.is_named), None)
        if inner is None or inner is cur:
            break
        cur = inner
    return cur


def _extract_js_ts_symbols_from_node(node: Any, source_bytes: bytes, symbols: list[str]) -> None:
    if node.type in _TS_FUNC_DECL_NODES or node.type in _TS_TYPE_DECL_NODES:
        name_node = node.child_by_field_name("name")
        if name_node is None:
            name_node = next(
                (c for c in node.children if c.type in ("identifier", "type_identifier")),
                None,
            )
        if name_node is not None:
            symbols.append(_node_text(name_node, source_bytes))
        return

    if node.type in ("lexical_declaration", "variable_declaration"):
        for child in node.children:
            if child.type != "variable_declarator":
                continue
            name_node = child.child_by_field_name("name")
            val_node = _unwrap_ts_value_node(child.child_by_field_name("value"))
            if name_node is not None and val_node is not None and val_node.type in _TS_CALLABLE_VALUE_NODES:
                symbols.append(_node_text(name_node, source_bytes))


def _parse_js_ts_tree_sitter(parser: Any, language: str, text: str) -> ParsedFileInfo:
    source_bytes = text.encode("utf-8")
    tree = parser.parse(source_bytes)
    root = tree.root_node

    imports_with_pos: list[tuple[int, dict[str, Any]]] = []
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "import_statement":
            str_node = next((c for c in node.children if c.type == "string"), None)
            if str_node is not None:
                specifier = _extract_js_string(str_node, source_bytes)
                if specifier is not None:
                    imports_with_pos.append(
                        (
                            node.start_byte,
                            {
                                "kind": "import",
                                "specifier": specifier,
                                "line": node.start_point[0] + 1,
                                "statement": _collapse_ws(_node_text(node, source_bytes)),
                                "names": _extract_js_import_names(node, source_bytes),
                            },
                        )
                    )
            continue

        if node.type == "export_statement":
            str_node = next((c for c in node.children if c.type == "string"), None)
            if str_node is not None:
                specifier = _extract_js_string(str_node, source_bytes)
                if specifier is not None:
                    imports_with_pos.append(
                        (
                            node.start_byte,
                            {
                                "kind": "reexport",
                                "specifier": specifier,
                                "line": node.start_point[0] + 1,
                                "statement": _collapse_ws(_node_text(node, source_bytes)),
                                "names": [],
                            },
                        )
                    )

        if node.type == "call_expression":
            func_node = node.child_by_field_name("function") or (node.children[0] if node.children else None)
            kind: str | None = None
            if func_node is not None:
                if func_node.type == "identifier" and _node_text(func_node, source_bytes) == "require":
                    kind = "require"
                elif func_node.type == "import":
                    kind = "dynamic_import"
            if kind is not None:
                args_node = node.child_by_field_name("arguments") or next(
                    (c for c in node.children if c.type == "arguments"), None
                )
                if args_node is not None:
                    first_arg = next((c for c in args_node.children if c.is_named), None)
                    if first_arg is not None:
                        specifier = _extract_js_string(first_arg, source_bytes)
                        if specifier is not None:
                            imports_with_pos.append(
                                (
                                    node.start_byte,
                                    {
                                        "kind": kind,
                                        "specifier": specifier,
                                        "line": node.start_point[0] + 1,
                                        "statement": _collapse_ws(_node_text(node, source_bytes)),
                                        "names": [],
                                    },
                                )
                            )

        for child in reversed(node.children):
            stack.append(child)

    symbols: list[str] = []
    for child in root.children:
        if child.type == "export_statement":
            for inner in child.children:
                _extract_js_ts_symbols_from_node(inner, source_bytes, symbols)
        else:
            _extract_js_ts_symbols_from_node(child, source_bytes, symbols)

    imports_with_pos.sort(key=lambda item: item[0])
    return ParsedFileInfo(
        language=language,
        parser_engine="tree-sitter",
        imports=[item[1] for item in imports_with_pos],
        symbols=_dedupe_preserve_order(symbols),
    )


def _parse_js_ts_regex(language: str, text: str) -> ParsedFileInfo:
    stripped = _strip_comments_preserve_lines(text, style="c")
    imports_with_pos: list[tuple[int, dict[str, Any]]] = []
    seen_keys: set[tuple[str, str, int]] = set()

    patterns = [
        ("import", _JS_IMPORT_FROM_RE, 2),
        ("reexport", _JS_EXPORT_FROM_RE, 2),
        ("require", _JS_REQUIRE_RE, 2),
        ("dynamic_import", _JS_DYNAMIC_IMPORT_RE, 2),
    ]
    for kind, regex, spec_group in patterns:
        for match in regex.finditer(stripped):
            specifier = match.group(spec_group)
            line = _line_number_at(stripped, match.start(spec_group))
            key = (kind, specifier, line)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            imports_with_pos.append(
                (
                    match.start(spec_group),
                    {
                        "kind": kind,
                        "specifier": specifier,
                        "line": line,
                        "statement": _collapse_ws(match.group(0).lstrip(";")),
                        "names": [],
                    },
                )
            )

    imports_with_pos.sort(key=lambda item: item[0])

    symbol_matches = [
        (match.start(), match.group(1))
        for regex in (_JS_FN_SYM_RE, _JS_TYPE_SYM_RE, _JS_ARROW_SYM_RE, _JS_FN_EXPR_SYM_RE)
        for match in regex.finditer(stripped)
    ]
    symbol_matches.sort(key=lambda item: item[0])

    return ParsedFileInfo(
        language=language,
        parser_engine="regex-fallback",
        imports=[item[1] for item in imports_with_pos],
        symbols=_dedupe_preserve_order([name for _, name in symbol_matches]),
    )


def _parse_java_tree_sitter(parser: Any, text: str) -> ParsedFileInfo:
    source_bytes = text.encode("utf-8")
    tree = parser.parse(source_bytes)
    root = tree.root_node

    package_name: str | None = None
    imports_with_pos: list[tuple[int, dict[str, Any]]] = []
    symbols_with_pos: list[tuple[int, str]] = []

    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "package_declaration":
            name_node = next(
                (c for c in node.children if c.type in ("scoped_identifier", "identifier")),
                None,
            )
            if name_node is not None and package_name is None:
                package_name = _node_text(name_node, source_bytes)
            continue

        if node.type == "import_declaration":
            is_static = any(c.type == "static" for c in node.children)
            is_wildcard = any(c.type == "asterisk" for c in node.children)
            name_node = next(
                (c for c in node.children if c.type in ("scoped_identifier", "identifier")),
                None,
            )
            if name_node is not None:
                base_name = _node_text(name_node, source_bytes)
                specifier = f"{base_name}.*" if is_wildcard else base_name
                imports_with_pos.append(
                    (
                        node.start_byte,
                        {
                            "kind": "java_static_import" if is_static else "java_import",
                            "specifier": specifier,
                            "line": node.start_point[0] + 1,
                            "statement": _collapse_ws(_node_text(node, source_bytes)),
                            "static": is_static,
                            "wildcard": is_wildcard,
                        },
                    )
                )
            continue

        if node.type in _JAVA_TYPE_DECL_NODES or node.type == "method_declaration":
            name_node = node.child_by_field_name("name") or next(
                (c for c in node.children if c.type == "identifier"), None
            )
            if name_node is not None:
                symbols_with_pos.append((name_node.start_byte, _node_text(name_node, source_bytes)))

        for child in reversed(node.children):
            stack.append(child)

    imports_with_pos.sort(key=lambda item: item[0])
    symbols_with_pos.sort(key=lambda item: item[0])
    return ParsedFileInfo(
        language="java",
        parser_engine="tree-sitter",
        imports=[item[1] for item in imports_with_pos],
        symbols=_dedupe_preserve_order([name for _, name in symbols_with_pos]),
        package_name=package_name,
    )


def _parse_java_regex(text: str) -> ParsedFileInfo:
    stripped = _strip_comments_preserve_lines(text, style="c")

    pkg_match = _JAVA_PACKAGE_RE.search(stripped)
    package_name = pkg_match.group(1) if pkg_match else None

    imports: list[dict[str, Any]] = []
    for match in _JAVA_IMPORT_RE.finditer(stripped):
        is_static = bool(match.group(1))
        specifier = match.group(2)
        imports.append(
            {
                "kind": "java_static_import" if is_static else "java_import",
                "specifier": specifier,
                "line": _line_number_at(stripped, match.start()),
                "statement": _collapse_ws(match.group(0)),
                "static": is_static,
                "wildcard": specifier.endswith(".*"),
            }
        )

    symbols_with_pos: list[tuple[int, str]] = []
    for match in _JAVA_TYPE_RE.finditer(stripped):
        symbols_with_pos.append((match.start(1), match.group(1)))
    for match in _JAVA_METHOD_RE.finditer(stripped):
        method_name = match.group(1)
        if method_name not in _JAVA_CONTROL_KEYWORDS:
            symbols_with_pos.append((match.start(1), method_name))
    symbols_with_pos.sort(key=lambda item: item[0])

    return ParsedFileInfo(
        language="java",
        parser_engine="regex-fallback",
        imports=imports,
        symbols=_dedupe_preserve_order([name for _, name in symbols_with_pos]),
        package_name=package_name,
    )


def parse_source_file(path: str, text: str) -> ParsedFileInfo:
    """Parse imports and top-level symbols for Python, JS/TS, Java, or unsupported files."""
    normalized_text = text.replace("\r\n", "\n").replace("\r", "\n")
    language = detect_language(path)
    lower = path.lower()
    ext = PurePosixPath(lower).suffix

    if ext in _PYTHON_EXTENSIONS:
        return _parse_python(normalized_text)

    if ext in _TSX_EXTENSIONS or ext in _TS_EXTENSIONS or lower.endswith(".d.ts"):
        grammar = "tsx" if ext in _TSX_EXTENSIONS else "typescript"
        parser = _load_tree_sitter_parser(grammar)
        if parser is not None:
            return _parse_js_ts_tree_sitter(parser, "typescript", normalized_text)
        return _parse_js_ts_regex("typescript", normalized_text)

    if ext in _JS_EXTENSIONS:
        parser = _load_tree_sitter_parser("javascript")
        if parser is not None:
            return _parse_js_ts_tree_sitter(parser, "javascript", normalized_text)
        return _parse_js_ts_regex("javascript", normalized_text)

    if ext in _JAVA_EXTENSIONS:
        parser = _load_tree_sitter_parser("java")
        if parser is not None:
            return _parse_java_tree_sitter(parser, normalized_text)
        return _parse_java_regex(normalized_text)

    return ParsedFileInfo(
        language=language,
        parser_engine="folder-fallback",
        imports=[],
        symbols=[],
        package_name=None,
    )
