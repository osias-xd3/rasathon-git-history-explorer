"""Dual-granularity module discovery, import resolution, and SQLite/FTS5 persistence."""

from collections import defaultdict
import json
import posixpath
import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.analysis.import_parsers import ParsedFileInfo, detect_language, parse_source_file
from app.storage.db import RepoDatabase

Granularity = Literal["submodule", "top_level"]

IGNORED_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        "dist",
        "build",
        "__pycache__",
        ".venv",
        "venv",
        ".next",
        "target",
        ".idea",
        ".vscode",
    }
)

_WORKSPACE_ROOTS = ("packages", "apps", "services")
_SOURCE_CONTAINERS = ("src", "app", "lib")

_JS_TS_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mts", ".cts", ".mjs", ".cjs")
_JS_TS_INDEX_FILES = (
    "index.ts",
    "index.tsx",
    "index.js",
    "index.jsx",
    "index.mts",
    "index.mjs",
    "index.cjs",
)
_JS_EXTENSION_REMAP = {
    ".js": (".ts", ".tsx", ".d.ts", ".js", ".jsx", ".mjs", ".cjs"),
    ".jsx": (".tsx", ".ts", ".jsx", ".js"),
    ".mjs": (".mts", ".ts", ".mjs"),
    ".cjs": (".cts", ".ts", ".cjs"),
}

_JSONC_STRIP_RE = re.compile(r'("(?:\\.|[^"\\])*"|//[^\n]*|/\*[\s\S]*?\*/)')
_TRAILING_COMMA_RE = re.compile(r'("(?:\\.|[^"\\])*")|,\s*([}\]])')

_MAX_FTS_PREVIEW_CHARS = 4000
_AST_ENGINES = frozenset({"stdlib-ast", "tree-sitter"})


class DependencyMapResult(BaseModel):
    """Module inventory, file memberships, and resolved directed edges for one granularity."""

    granularity: Granularity
    modules: list[dict[str, Any]] = Field(default_factory=list)
    module_files: list[dict[str, Any]] = Field(default_factory=list)
    dependencies: list[dict[str, Any]] = Field(default_factory=list)


def _normalize_repo_path(path: str) -> str:
    cleaned = path.replace("\\", "/").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def _is_ignored_path(path: str) -> bool:
    if not path:
        return True
    parts = path.split("/")
    return any(part in IGNORED_DIRS for part in parts[:-1])


def _filter_valid_paths(file_paths: set[str]) -> list[str]:
    normalized = {_normalize_repo_path(p) for p in file_paths}
    return sorted(p for p in normalized if p and not _is_ignored_path(p))


def _assign_java_maven_modules(
    paths: list[str],
    prefix: str,
    out_prefix: str,
    fallback_root_name: str,
) -> dict[str, str]:
    """Unwrap Maven/Gradle source prefixes and single-child package roots to the first branching layer."""
    if not paths:
        return {}

    rel_entries: list[tuple[str, tuple[str, ...]]] = []
    for path in paths:
        rel = path[len(prefix):]
        parts = rel.split("/")
        dir_parts = tuple(parts[:-1])
        rel_entries.append((path, dir_parts))

    depth = 0
    common_prefix: tuple[str, ...] = ()
    while True:
        direct_files = sum(1 for _, dirs in rel_entries if len(dirs) == depth)
        child_dirs = {dirs[depth] for _, dirs in rel_entries if len(dirs) > depth}
        if direct_files == 0 and len(child_dirs) == 1:
            next_seg = next(iter(child_dirs))
            common_prefix = (*common_prefix, next_seg)
            depth += 1
            continue
        break

    assigned: dict[str, str] = {}
    for path, dirs in rel_entries:
        if len(dirs) > depth:
            mod_name = f"{out_prefix}{dirs[depth]}"
        elif common_prefix:
            mod_name = f"{out_prefix}{common_prefix[-1]}"
        else:
            mod_name = fallback_root_name
        assigned[path] = mod_name
    return assigned


def _pick_dominant_source_container(remaining_paths: list[str]) -> str | None:
    counts: dict[str, int] = {}
    has_subdirs: dict[str, bool] = {}
    for path in remaining_paths:
        parts = path.split("/")
        if len(parts) < 2:
            continue
        top = parts[0]
        if top not in _SOURCE_CONTAINERS:
            continue
        counts[top] = counts.get(top, 0) + 1
        if len(parts) >= 3:
            has_subdirs[top] = True

    candidates = [c for c in _SOURCE_CONTAINERS if has_subdirs.get(c)]
    if not candidates:
        return None
    return max(candidates, key=lambda name: (counts.get(name, 0), -_SOURCE_CONTAINERS.index(name)))


def _expand_container_paths(container: str, container_paths: list[str]) -> dict[str, str]:
    """Expand a dominant src/app/lib container, unwrapping single-child namespace dirs."""
    split_parts = [p.split("/") for p in container_paths]
    depth = 1
    while True:
        direct_files = sum(1 for parts in split_parts if len(parts) == depth + 1)
        child_dirs = {parts[depth] for parts in split_parts if len(parts) >= depth + 2}
        if direct_files == 0 and len(child_dirs) == 1:
            # Peek if the single child actually has subdirs; if it has only files, stop here.
            next_has_subdirs = any(len(parts) >= depth + 3 for parts in split_parts)
            if next_has_subdirs:
                depth += 1
                continue
        break

    assigned: dict[str, str] = {}
    for path, parts in zip(container_paths, split_parts):
        if len(parts) >= depth + 2:
            assigned[path] = "/".join(parts[: depth + 1])
        else:
            assigned[path] = "/".join(parts[:depth])
    return assigned


def discover_modules(file_paths: set[str], granularity: Granularity) -> dict[str, str]:
    """Map non-ignored repository file paths to module IDs at the requested granularity."""
    valid_paths = _filter_valid_paths(file_paths)
    if granularity == "top_level":
        return {
            path: (path.split("/", 1)[0] if "/" in path else "(root)")
            for path in valid_paths
        }

    assigned: dict[str, str] = {}
    remaining: list[str] = []

    # 1. Monorepo workspace packages: packages/*, apps/*, services/*
    for path in valid_paths:
        parts = path.split("/")
        if len(parts) >= 3 and parts[0] in _WORKSPACE_ROOTS:
            assigned[path] = f"{parts[0]}/{parts[1]}"
        else:
            remaining.append(path)

    # 2. Java Maven/Gradle layouts under src/main/java and src/test/java
    java_main = [p for p in remaining if p.startswith("src/main/java/")]
    java_test = [p for p in remaining if p.startswith("src/test/java/")]
    assigned.update(_assign_java_maven_modules(java_main, "src/main/java/", "", "main"))
    assigned.update(_assign_java_maven_modules(java_test, "src/test/java/", "test/", "test"))

    still_remaining: list[str] = []
    for path in remaining:
        if path in assigned:
            continue
        if path.startswith("src/main/resources/"):
            assigned[path] = "src/main/resources"
        elif path.startswith("src/test/resources/"):
            assigned[path] = "src/test/resources"
        else:
            still_remaining.append(path)

    # 3. Dominant single source container (src/, app/, lib/)
    dominant = _pick_dominant_source_container(still_remaining)
    if dominant is not None:
        container_paths = [p for p in still_remaining if p.startswith(f"{dominant}/")]
        assigned.update(_expand_container_paths(dominant, container_paths))

    # 4. Remaining top-level folders and root files
    for path in still_remaining:
        if path in assigned:
            continue
        assigned[path] = path.split("/", 1)[0] if "/" in path else "(root)"

    return assigned


def _strip_jsonc(raw_text: str) -> str:
    def _comment_repl(match: re.Match[str]) -> str:
        token = match.group(0)
        return token if token.startswith('"') else ""

    no_comments = _JSONC_STRIP_RE.sub(_comment_repl, raw_text)
    return _TRAILING_COMMA_RE.sub(lambda m: m.group(1) if m.group(1) else m.group(2), no_comments)


def _parse_jsonc_dict(raw_bytes: bytes | None) -> dict[str, Any] | None:
    if not raw_bytes:
        return None
    try:
        cleaned = _strip_jsonc(raw_bytes.decode("utf-8", errors="replace"))
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _decode_text_blob(raw_bytes: bytes | None) -> str | None:
    if raw_bytes is None:
        return None
    if b"\x00" in raw_bytes[:8192]:
        return None
    return raw_bytes.decode("utf-8", errors="replace")


def _norm_join(base_dir: str, rel_part: str) -> str | None:
    joined = posixpath.normpath(posixpath.join(base_dir, rel_part) if base_dir else rel_part)
    if joined == ".":
        return ""
    if joined == ".." or joined.startswith("../"):
        return None
    return joined


def _load_tsconfig_configs(
    valid_paths_set: set[str],
    blobs_norm: dict[str, bytes],
) -> list[tuple[str, str, dict[str, list[str]]]]:
    """Parse tsconfig*.json files with comment/trailing-comma stripping and extends inheritance."""
    raw_configs: dict[str, dict[str, Any]] = {}
    for path in sorted(valid_paths_set):
        name = posixpath.basename(path)
        if name.startswith("tsconfig") and name.endswith(".json"):
            parsed = _parse_jsonc_dict(blobs_norm.get(path))
            if parsed is not None:
                raw_configs[path] = parsed

    resolved_cache: dict[str, dict[str, Any]] = {}

    def _resolve_opts(cfg_path: str, visiting: set[str]) -> dict[str, Any]:
        if cfg_path in resolved_cache:
            return resolved_cache[cfg_path]
        if cfg_path in visiting or cfg_path not in raw_configs:
            return {}
        visiting.add(cfg_path)
        cfg = raw_configs[cfg_path]
        merged: dict[str, Any] = {}
        extends_val = cfg.get("extends")
        if isinstance(extends_val, str):
            cfg_dir = posixpath.dirname(cfg_path)
            parent_rel = extends_val if extends_val.endswith(".json") else f"{extends_val}.json"
            parent_path = _norm_join(cfg_dir, parent_rel)
            if parent_path and parent_path in raw_configs:
                merged.update(_resolve_opts(parent_path, visiting))
        compiler_opts = cfg.get("compilerOptions")
        if isinstance(compiler_opts, dict):
            if "baseUrl" in compiler_opts:
                merged["baseUrl"] = compiler_opts["baseUrl"]
            if isinstance(compiler_opts.get("paths"), dict):
                base_paths = dict(merged.get("paths", {}))
                base_paths.update(compiler_opts["paths"])
                merged["paths"] = base_paths
        resolved_cache[cfg_path] = merged
        return merged

    configs: list[tuple[str, str, dict[str, list[str]]]] = []
    for cfg_path in sorted(raw_configs):
        opts = _resolve_opts(cfg_path, set())
        cfg_dir = posixpath.dirname(cfg_path)
        base_url_raw = opts.get("baseUrl")
        raw_paths = opts.get("paths")
        if base_url_raw is None and not raw_paths:
            continue
        base_url_str = str(base_url_raw) if isinstance(base_url_raw, str) else "."
        base_dir = _norm_join(cfg_dir, base_url_str)
        if base_dir is None:
            base_dir = cfg_dir
        paths_map: dict[str, list[str]] = {}
        if isinstance(raw_paths, dict):
            for key, targets in raw_paths.items():
                if isinstance(key, str) and isinstance(targets, list):
                    paths_map[key] = [str(t) for t in targets if isinstance(t, str)]
        configs.append((cfg_dir, base_dir, paths_map))

    # Longest directory prefix first for nearest-ancestor matching
    configs.sort(key=lambda item: len(item[0]), reverse=True)
    return configs


def _load_workspace_packages(
    valid_paths_set: set[str],
    blobs_norm: dict[str, bytes],
) -> dict[str, tuple[str, list[str]]]:
    """Index workspace package.json names to owning directory and candidate entrypoints."""
    packages: dict[str, tuple[str, list[str]]] = {}
    for path in sorted(valid_paths_set):
        if posixpath.basename(path) != "package.json":
            continue
        parsed = _parse_jsonc_dict(blobs_norm.get(path))
        if not parsed:
            continue
        name = parsed.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        pkg_dir = posixpath.dirname(path)
        entry_candidates: list[str] = []

        exports_field = parsed.get("exports")
        if isinstance(exports_field, str):
            entry_candidates.append(exports_field)
        elif isinstance(exports_field, dict):
            dot_entry = exports_field.get(".")
            if isinstance(dot_entry, str):
                entry_candidates.append(dot_entry)
            elif isinstance(dot_entry, dict):
                for cond_key in ("import", "default", "require", "types"):
                    val = dot_entry.get(cond_key)
                    if isinstance(val, str):
                        entry_candidates.append(val)

        for field in ("module", "main"):
            val = parsed.get(field)
            if isinstance(val, str):
                entry_candidates.append(val)

        # Fallback source entrypoints if package.json main points to dist/ or is omitted
        expanded_entries: list[str] = []
        for entry in entry_candidates:
            cleaned = entry[2:] if entry.startswith("./") else entry
            expanded_entries.append(cleaned)
            for build_prefix in ("dist/", "build/", "lib/"):
                if cleaned.startswith(build_prefix):
                    expanded_entries.append("src/" + cleaned[len(build_prefix):])
        expanded_entries.extend(["src/index", "index", "src/main", "main"])
        packages[name.strip()] = (pkg_dir, expanded_entries)
    return packages


def _resolve_js_ts_candidate(candidate: str, valid_paths_set: set[str]) -> str | None:
    norm = posixpath.normpath(candidate)
    if norm in (".", "..") or norm.startswith("../"):
        return None
    if norm in valid_paths_set:
        return norm

    stem, ext = posixpath.splitext(norm)
    if ext in _JS_EXTENSION_REMAP:
        for alt_ext in _JS_EXTENSION_REMAP[ext]:
            alt = f"{stem}{alt_ext}"
            if alt in valid_paths_set:
                return alt

    if ext not in _JS_TS_EXTENSIONS and not norm.endswith(".d.ts"):
        for alt_ext in _JS_TS_EXTENSIONS:
            alt = f"{norm}{alt_ext}"
            if alt in valid_paths_set:
                return alt
        for index_name in _JS_TS_INDEX_FILES:
            alt = f"{norm}/{index_name}"
            if alt in valid_paths_set:
                return alt
    return None


def _resolve_tsconfig_paths(
    specifier: str,
    base_dir: str,
    paths_map: dict[str, list[str]],
    valid_paths_set: set[str],
) -> str | None:
    def _match_sort_key(pattern: str) -> tuple[int, int]:
        has_wildcard = 1 if "*" in pattern else 0
        return (has_wildcard, -len(pattern.replace("*", "")))

    for pattern in sorted(paths_map, key=_match_sort_key):
        targets = paths_map[pattern]
        candidates: list[str] = []
        if "*" in pattern:
            prefix, suffix = pattern.split("*", 1)
            if (
                len(specifier) >= len(prefix) + len(suffix)
                and specifier.startswith(prefix)
                and specifier.endswith(suffix)
            ):
                end_idx = len(specifier) - len(suffix) if suffix else None
                captured = specifier[len(prefix):end_idx]
                candidates = [target.replace("*", captured, 1) for target in targets]
        elif specifier == pattern:
            candidates = targets

        for candidate in candidates:
            joined = _norm_join(base_dir, candidate)
            if joined is not None:
                hit = _resolve_js_ts_candidate(joined, valid_paths_set)
                if hit is not None:
                    return hit
    return None


def _resolve_js_ts_import(
    src_path: str,
    specifier: str,
    valid_paths_set: set[str],
    tsconfigs: list[tuple[str, str, dict[str, list[str]]]],
    workspace_packages: dict[str, tuple[str, list[str]]],
) -> str | None:
    if not specifier:
        return None

    src_dir = posixpath.dirname(src_path)
    if specifier.startswith("./") or specifier.startswith("../") or specifier in (".", ".."):
        joined = _norm_join(src_dir, specifier)
        return _resolve_js_ts_candidate(joined, valid_paths_set) if joined is not None else None

    # Nearest ancestor tsconfig.json
    matching_cfg = next(
        (
            cfg
            for cfg in tsconfigs
            if cfg[0] == "" or src_path.startswith(f"{cfg[0]}/")
        ),
        None,
    )
    if matching_cfg is not None:
        hit = _resolve_tsconfig_paths(specifier, matching_cfg[1], matching_cfg[2], valid_paths_set)
        if hit is not None:
            return hit

    # Workspace package aliases
    if specifier in workspace_packages:
        pkg_dir, entries = workspace_packages[specifier]
        for entry in entries:
            joined = _norm_join(pkg_dir, entry)
            if joined is not None:
                hit = _resolve_js_ts_candidate(joined, valid_paths_set)
                if hit is not None:
                    return hit

    for pkg_name, (pkg_dir, _entries) in workspace_packages.items():
        if specifier.startswith(f"{pkg_name}/"):
            subpath = specifier[len(pkg_name) + 1:]
            for base_prefix in ("", "src/"):
                joined = _norm_join(pkg_dir, f"{base_prefix}{subpath}")
                if joined is not None:
                    hit = _resolve_js_ts_candidate(joined, valid_paths_set)
                    if hit is not None:
                        return hit

    # BaseUrl fallback (handles non-relative imports under tsconfig baseUrl)
    if matching_cfg is not None:
        joined = _norm_join(matching_cfg[1], specifier)
        if joined is not None:
            hit = _resolve_js_ts_candidate(joined, valid_paths_set)
            if hit is not None:
                return hit

    return None


def _compute_python_roots(valid_paths: list[str]) -> list[str]:
    roots = [""]
    py_paths = [p for p in valid_paths if p.endswith(".py")]
    if any(p.startswith("src/") for p in py_paths):
        roots.append("src")
    for p in py_paths:
        parts = p.split("/")
        if len(parts) >= 3 and parts[0] in _WORKSPACE_ROOTS:
            ws_root = f"{parts[0]}/{parts[1]}"
            if ws_root not in roots:
                roots.append(ws_root)
            if len(parts) >= 4 and parts[2] == "src":
                ws_src = f"{ws_root}/src"
                if ws_src not in roots:
                    roots.append(ws_src)
    return roots


def _resolve_python_rel_path(rel_base: str, valid_paths_set: set[str]) -> str | None:
    if not rel_base:
        return None
    py_file = f"{rel_base}.py"
    if py_file in valid_paths_set:
        return py_file
    init_file = f"{rel_base}/__init__.py"
    if init_file in valid_paths_set:
        return init_file
    return None


def _resolve_python_import(
    src_path: str,
    imp: dict[str, Any],
    valid_paths_set: set[str],
    python_roots: list[str],
) -> list[str]:
    specifier = str(imp.get("specifier") or "")
    level = int(imp.get("level") or 0)
    names = [str(n) for n in imp.get("names") or [] if n and n != "*"]

    if level > 0:
        src_dir = posixpath.dirname(src_path)
        dir_parts = src_dir.split("/") if src_dir else []
        up_steps = level - 1
        if up_steps > len(dir_parts):
            return []
        anchor_parts = dir_parts[: len(dir_parts) - up_steps]
        anchor = "/".join(anchor_parts)
        mod_rel = specifier.replace(".", "/")
        base_rel = "/".join(part for part in (anchor, mod_rel) if part)

        hits: list[str] = []
        for name in names:
            sub_rel = f"{base_rel}/{name}" if base_rel else name
            hit = _resolve_python_rel_path(sub_rel, valid_paths_set)
            if hit is not None and hit not in hits:
                hits.append(hit)
        if not hits and base_rel:
            hit = _resolve_python_rel_path(base_rel, valid_paths_set)
            if hit is not None:
                hits.append(hit)
        return hits

    if not specifier:
        return []

    mod_rel = specifier.replace(".", "/")
    hits = []
    if imp.get("kind") == "import_from" and names:
        for root in python_roots:
            root_mod = f"{root}/{mod_rel}" if root else mod_rel
            for name in names:
                hit = _resolve_python_rel_path(f"{root_mod}/{name}", valid_paths_set)
                if hit is not None and hit not in hits:
                    hits.append(hit)
        if hits:
            return hits

    for root in python_roots:
        root_mod = f"{root}/{mod_rel}" if root else mod_rel
        hit = _resolve_python_rel_path(root_mod, valid_paths_set)
        if hit is not None:
            return [hit]
    return []


def _build_java_index(
    parsed_by_path: dict[str, ParsedFileInfo],
) -> tuple[dict[str, str], dict[str, list[str]]]:
    fqcn_to_path: dict[str, str] = {}
    pkg_to_paths: dict[str, list[str]] = defaultdict(list)

    java_items = [
        (path, info)
        for path, info in parsed_by_path.items()
        if info.language == "java"
    ]
    # Pass 1: register all file-stem primary class FQCNs before secondary/method symbols
    # so a method named B() in A.java cannot hijack pkg.B from B.java.
    for path, info in java_items:
        pkg = info.package_name or ""
        if pkg:
            pkg_to_paths[pkg].append(path)
        stem = posixpath.splitext(posixpath.basename(path))[0]
        fqcn = f"{pkg}.{stem}" if pkg else stem
        fqcn_to_path.setdefault(fqcn, path)

    # Pass 2: register declared symbols (e.g. non-public/inner types) without overriding stems.
    for path, info in java_items:
        pkg = info.package_name or ""
        for type_name in info.symbols:
            fqcn = f"{pkg}.{type_name}" if pkg else type_name
            fqcn_to_path.setdefault(fqcn, path)

    return fqcn_to_path, pkg_to_paths


def _resolve_java_import(
    imp: dict[str, Any],
    fqcn_to_path: dict[str, str],
    pkg_to_paths: dict[str, list[str]],
) -> list[str]:
    specifier = str(imp.get("specifier") or "")
    if not specifier:
        return []
    is_static = bool(imp.get("static"))
    is_wildcard = bool(imp.get("wildcard")) or specifier.endswith(".*")

    if is_static:
        target = specifier[:-2] if is_wildcard else specifier.rsplit(".", 1)[0]
        if target in fqcn_to_path:
            return [fqcn_to_path[target]]
        if not is_wildcard and specifier in fqcn_to_path:
            return [fqcn_to_path[specifier]]
        return []

    if is_wildcard:
        pkg = specifier[:-2]
        return list(pkg_to_paths.get(pkg, ()))

    if specifier in fqcn_to_path:
        return [fqcn_to_path[specifier]]

    if "." in specifier:
        outer = specifier.rsplit(".", 1)[0]
        if outer in fqcn_to_path:
            return [fqcn_to_path[outer]]
    return []


def _summarize_module_parser(file_records: list[dict[str, Any]]) -> tuple[str, str]:
    engines = [f["parser_engine"] for f in file_records]
    unique_engines = set(engines)
    if unique_engines == {"folder-fallback"}:
        return "folder_fallback", "folder-fallback"

    if unique_engines <= _AST_ENGINES:
        parser_engine = (
            next(iter(unique_engines))
            if len(unique_engines) == 1
            else ",".join(sorted(unique_engines))
        )
        return "ast_parsed", parser_engine

    non_folder = [eng for eng in engines if eng != "folder-fallback"]
    unique_non_folder = set(non_folder)
    if len(unique_non_folder) == 1:
        parser_engine = next(iter(unique_non_folder))
    else:
        parser_engine = ",".join(sorted(unique_non_folder))
    return "mixed", parser_engine


def _build_granularity_result(
    granularity: Granularity,
    valid_paths: list[str],
    parsed_by_path: dict[str, ParsedFileInfo],
    resolved_file_edges: list[tuple[str, str, dict[str, Any]]],
) -> DependencyMapResult:
    file_to_mod = discover_modules(set(valid_paths), granularity)
    files_by_mod: dict[str, list[dict[str, Any]]] = defaultdict(list)
    module_files: list[dict[str, Any]] = []

    for path in valid_paths:
        mod_id = file_to_mod[path]
        parsed = parsed_by_path[path]
        record = {
            "module_id": mod_id,
            "granularity": granularity,
            "path": path,
            "language": parsed.language,
            "parser_engine": parsed.parser_engine,
            "symbols": list(parsed.symbols),
        }
        module_files.append(record)
        files_by_mod[mod_id].append(record)

    modules: list[dict[str, Any]] = []
    for mod_id in sorted(files_by_mod):
        mod_file_records = files_by_mod[mod_id]
        parsing_mode, parser_engine = _summarize_module_parser(mod_file_records)
        modules.append(
            {
                "id": mod_id,
                "granularity": granularity,
                "name": mod_id,
                "parsing_mode": parsing_mode,
                "parser_engine": parser_engine,
                "file_count": len(mod_file_records),
            }
        )

    edge_evidence: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    seen_statement_keys: set[tuple[str, str, str, int, str]] = set()
    for src_file, dst_file, imp in resolved_file_edges:
        src_mod = file_to_mod.get(src_file)
        dst_mod = file_to_mod.get(dst_file)
        if not src_mod or not dst_mod or src_mod == dst_mod:
            continue
        line = int(imp.get("line") or 0)
        specifier = str(imp.get("specifier") or "")
        stmt_key = (src_mod, dst_mod, src_file, line, specifier)
        if stmt_key in seen_statement_keys:
            continue
        seen_statement_keys.add(stmt_key)
        edge_evidence[(src_mod, dst_mod)].append(
            {
                "source_file": src_file,
                "target_file": dst_file,
                "line": line,
                "specifier": specifier,
                "statement": str(imp.get("statement") or ""),
            }
        )

    dependencies: list[dict[str, Any]] = []
    for (src_mod, dst_mod) in sorted(edge_evidence):
        evidence = edge_evidence[(src_mod, dst_mod)]
        dependencies.append(
            {
                "source_module": src_mod,
                "target_module": dst_mod,
                "weight": len(evidence),
                "evidence": evidence,
            }
        )

    return DependencyMapResult(
        granularity=granularity,
        modules=modules,
        module_files=module_files,
        dependencies=dependencies,
    )


def build_dependency_maps(
    file_paths: set[str],
    blobs: dict[str, bytes],
) -> dict[str, DependencyMapResult]:
    """Parse HEAD source files and build both 'submodule' and 'top_level' dependency maps."""
    valid_paths = _filter_valid_paths(file_paths)
    valid_paths_set = set(valid_paths)
    blobs_norm = {_normalize_repo_path(k): v for k, v in blobs.items()}

    parsed_by_path: dict[str, ParsedFileInfo] = {}
    for path in valid_paths:
        text = _decode_text_blob(blobs_norm.get(path))
        if text is None:
            parsed_by_path[path] = ParsedFileInfo(
                language=detect_language(path),
                parser_engine="folder-fallback",
            )
        else:
            parsed_by_path[path] = parse_source_file(path, text)

    tsconfigs = _load_tsconfig_configs(valid_paths_set, blobs_norm)
    workspace_packages = _load_workspace_packages(valid_paths_set, blobs_norm)
    python_roots = _compute_python_roots(valid_paths)
    java_fqcn_to_path, java_pkg_to_paths = _build_java_index(parsed_by_path)

    resolved_file_edges: list[tuple[str, str, dict[str, Any]]] = []
    for src_path in valid_paths:
        info = parsed_by_path[src_path]
        if not info.imports:
            continue

        for imp in info.imports:
            targets: list[str] = []
            if info.language in ("javascript", "typescript"):
                hit = _resolve_js_ts_import(
                    src_path,
                    str(imp.get("specifier") or ""),
                    valid_paths_set,
                    tsconfigs,
                    workspace_packages,
                )
                if hit is not None:
                    targets = [hit]
            elif info.language == "python":
                targets = _resolve_python_import(src_path, imp, valid_paths_set, python_roots)
            elif info.language == "java":
                targets = _resolve_java_import(imp, java_fqcn_to_path, java_pkg_to_paths)

            for dst_path in targets:
                if dst_path != src_path:
                    resolved_file_edges.append((src_path, dst_path, imp))

    return {
        "submodule": _build_granularity_result(
            "submodule", valid_paths, parsed_by_path, resolved_file_edges
        ),
        "top_level": _build_granularity_result(
            "top_level", valid_paths, parsed_by_path, resolved_file_edges
        ),
    }


def persist_dependencies_and_fts(
    db: RepoDatabase,
    maps: dict[str, DependencyMapResult],
    blobs: dict[str, bytes],
) -> None:
    """Atomically store module inventories, dependency edges, and fts_files rows in SQLite."""
    blobs_norm = {_normalize_repo_path(k): v for k, v in blobs.items()}

    module_rows: list[tuple[str, str, str, str, str, int]] = []
    module_file_rows: list[tuple[str, str, str, str, str, str]] = []
    dep_rows: list[tuple[str, str, str, int, str]] = []

    for granularity, result in maps.items():
        for mod in result.modules:
            module_rows.append(
                (
                    mod["id"],
                    granularity,
                    mod["name"],
                    mod["parsing_mode"],
                    mod["parser_engine"],
                    int(mod["file_count"]),
                )
            )
        for mf in result.module_files:
            module_file_rows.append(
                (
                    mf["module_id"],
                    granularity,
                    mf["path"],
                    mf["language"],
                    mf["parser_engine"],
                    json.dumps(mf.get("symbols", [])),
                )
            )
        for dep in result.dependencies:
            dep_rows.append(
                (
                    dep["source_module"],
                    dep["target_module"],
                    granularity,
                    int(dep["weight"]),
                    json.dumps(dep.get("evidence", [])),
                )
            )

    fts_source = maps.get("submodule") or next(iter(maps.values()), None)
    fts_rows: list[tuple[str, str, str, str]] = []
    if fts_source is not None:
        for mf in fts_source.module_files:
            path = mf["path"]
            decoded = _decode_text_blob(blobs_norm.get(path))
            preview = decoded[:_MAX_FTS_PREVIEW_CHARS] if decoded is not None else ""
            symbols_text = " ".join(mf.get("symbols", []))
            fts_rows.append((path, mf["module_id"], preview, symbols_text))

    with db.connect() as conn:
        conn.execute("DELETE FROM fts_files")
        conn.execute("DELETE FROM module_dependencies")
        conn.execute("DELETE FROM module_files")
        conn.execute("DELETE FROM modules")

        conn.executemany(
            """
            INSERT INTO modules (id, granularity, name, parsing_mode, parser_engine, file_count)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            module_rows,
        )
        conn.executemany(
            """
            INSERT INTO module_files (module_id, granularity, path, language, parser_engine, symbols_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            module_file_rows,
        )
        conn.executemany(
            """
            INSERT INTO module_dependencies (source_module, target_module, granularity, weight, evidence_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            dep_rows,
        )
        conn.executemany(
            """
            INSERT INTO fts_files (path, module_id, content_preview, symbols)
            VALUES (?, ?, ?, ?)
            """,
            fts_rows,
        )
