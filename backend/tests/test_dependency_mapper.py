"""Tests for AST/tree-sitter/regex import parsers, dual-granularity dependency mapper, and FTS indexing."""

import json
import sys

import pytest

from app.analysis.dependency_mapper import (
    _resolve_tsconfig_paths,
    build_dependency_maps,
    discover_modules,
    persist_dependencies_and_fts,
)
from app.analysis.import_parsers import parse_source_file
from app.storage.db import RepoDatabase


def test_multilang_tricky_imports_cycles_and_fallback():
    blobs = {
        "tsconfig.json": b'{"compilerOptions":{"baseUrl":".","paths":{"@/*":["src/*"]}}}',
        "src/routes/user.ts": (
            b"import { getUser } from '@/services/userService.js';\n"
            b"import './local';\n"
            b"import React from 'react';"
        ),
        "src/routes/local.ts": b"import { helper } from '../utils';",
        "src/services/userService.ts": b"import { db } from '../utils';\nexport const getUser = () => db;",
        "src/utils/index.ts": b"import { ping } from '../routes/local';\nexport const db = {};",
        "styles/app.css": b"body { color: black; }",
    }
    maps = build_dependency_maps(set(blobs.keys()), blobs)
    sub = maps["submodule"]
    edges = {(e["source_module"], e["target_module"]): e for e in sub.dependencies}
    assert ("src/routes", "src/services") in edges
    assert ("src/routes", "src/utils") in edges
    assert ("src/services", "src/utils") in edges
    assert ("src/utils", "src/routes") in edges  # cycle preserved cleanly
    assert all(m["id"] != "react" for m in sub.modules)  # external ignored
    css_mod = next(m for m in sub.modules if m["id"] == "styles")
    assert css_mod["parsing_mode"] == "folder_fallback"
    assert css_mod["parser_engine"] == "folder-fallback"

    routes_mod = next(m for m in sub.modules if m["id"] == "src/routes")
    assert routes_mod["parsing_mode"] == "ast_parsed"

    # Evidence checks
    routes_to_services = edges[("src/routes", "src/services")]
    assert routes_to_services["weight"] == 1
    assert routes_to_services["evidence"][0]["source_file"] == "src/routes/user.ts"
    assert routes_to_services["evidence"][0]["target_file"] == "src/services/userService.ts"
    assert routes_to_services["evidence"][0]["line"] == 1

    top = maps["top_level"]
    assert {m["id"] for m in top.modules} >= {"src", "styles", "(root)"}


def test_tsconfig_jsonc_comments_trailing_commas_and_workspace_packages():
    blobs = {
        "tsconfig.json": (
            b"{\n"
            b"  // Line comment about paths\n"
            b"  \"compilerOptions\": {\n"
            b"    \"baseUrl\": \".\",\n"
            b"    /* block comment */\n"
            b"    \"paths\": {\n"
            b"      \"@/*\": [\"packages/web/src/*\"],\n"
            b"    },\n"
            b"  },\n"
            b"}\n"
        ),
        "packages/core/package.json": b'{"name": "@acme/core", "main": "dist/index.js"}',
        "packages/core/src/index.ts": b"export * from './math';\nexport function initCore() {}\n",
        "packages/core/src/math.ts": b"export const add = (a: number, b: number) => a + b;\n",
        "packages/web/package.json": b'{"name": "@acme/web"}',
        "packages/web/src/App.tsx": (
            b"import { add } from '@acme/core';\n"
            b"import { formatLabel } from '@/helpers';\n"
            b"const lazy = import('./LazyPanel');\n"
            b"export function App() { return null; }\n"
        ),
        "packages/web/src/helpers.ts": b"export const formatLabel = (s: string) => s;\n",
        "packages/web/src/LazyPanel.tsx": b"export const LazyPanel = () => null;\n",
        "apps/worker/index.js": b"const core = require('@acme/core');\nfunction runWorker() {}\n",
        "services/auth/server.mjs": b"export { verify } from './jwt.mjs';\n",
        "services/auth/jwt.mjs": b"export function verify() { return true; }\n",
    }

    maps = build_dependency_maps(set(blobs.keys()), blobs)
    sub = maps["submodule"]
    sub_ids = {m["id"] for m in sub.modules}
    assert {"packages/core", "packages/web", "apps/worker", "services/auth"} <= sub_ids

    edges = {(e["source_module"], e["target_module"]): e for e in sub.dependencies}
    assert ("packages/web", "packages/core") in edges
    assert ("apps/worker", "packages/core") in edges

    app_info = parse_source_file("packages/web/src/App.tsx", blobs["packages/web/src/App.tsx"].decode())
    assert app_info.parser_engine == "tree-sitter"
    assert "App" in app_info.symbols

    top = maps["top_level"]
    assert {m["id"] for m in top.modules} >= {"packages", "apps", "services"}


def test_python_ast_src_layout_relative_imports_and_syntax_fallback():
    blobs = {
        "src/mypkg/__init__.py": b"from .core import Engine\n",
        "src/mypkg/core/__init__.py": b"from .db import connect\n",
        "src/mypkg/core/db.py": (
            b"import os\n"
            b"import re\n"
            b"PATTERN = r'\\d+'\n"
            b"class Engine:\n"
            b"    pass\n"
            b"async def connect():\n"
            b"    return True\n"
        ),
        "src/mypkg/web/routes.py": (
            b"from ..core import x\n"
            b"from mypkg.core.db import connect\n"
            b"import json\n"
            b"def handle_index():\n"
            b"    return 'ok'\n"
        ),
        "src/mypkg/broken/bad_syntax.py": (
            b"from ..core import Engine\n"
            b"def broken(:\n"
            b"    pass\n"
        ),
    }

    maps = build_dependency_maps(set(blobs.keys()), blobs)
    sub = maps["submodule"]
    sub_ids = {m["id"] for m in sub.modules}
    assert {"src/mypkg/core", "src/mypkg/web", "src/mypkg/broken"} <= sub_ids

    edges = {(e["source_module"], e["target_module"]): e for e in sub.dependencies}
    assert ("src/mypkg/web", "src/mypkg/core") in edges
    assert edges[("src/mypkg/web", "src/mypkg/core")]["weight"] == 2
    assert ("src/mypkg/broken", "src/mypkg/core") in edges

    db_info = parse_source_file("src/mypkg/core/db.py", blobs["src/mypkg/core/db.py"].decode())
    assert db_info.language == "python"
    assert db_info.parser_engine == "stdlib-ast"
    assert db_info.symbols == ["Engine", "connect"]

    bad_info = parse_source_file(
        "src/mypkg/broken/bad_syntax.py",
        blobs["src/mypkg/broken/bad_syntax.py"].decode(),
    )
    assert bad_info.parser_engine == "regex-fallback"
    assert len(bad_info.imports) == 1


def test_java_maven_unwrapping_wildcards_and_static_imports():
    blobs = {
        "pom.xml": b"<project/>",
        "src/main/java/com/acme/web/UserController.java": (
            b"package com.acme.web;\n"
            b"import com.acme.data.*;\n"
            b"import java.util.List;\n"
            b"public class UserController {\n"
            b"    public void listUsers() {}\n"
            b"}\n"
        ),
        "src/main/java/com/acme/data/UserRepo.java": (
            b"package com.acme.data;\n"
            b"public interface UserRepo {\n"
            b"    void findAll();\n"
            b"}\n"
        ),
        "src/main/java/com/acme/service/UserService.java": (
            b"package com.acme.service;\n"
            b"import com.acme.data.UserRepo;\n"
            b"import static com.acme.model.Role.ADMIN;\n"
            b"public class UserService {\n"
            b"    public void run() {}\n"
            b"}\n"
        ),
        "src/main/java/com/acme/model/Role.java": (
            b"package com.acme.model;\n"
            b"public enum Role { ADMIN, USER }\n"
        ),
        "src/test/java/com/acme/web/UserControllerTest.java": (
            b"package com.acme.web;\n"
            b"import com.acme.service.UserService;\n"
            b"public class UserControllerTest {}\n"
        ),
    }

    maps = build_dependency_maps(set(blobs.keys()), blobs)
    sub = maps["submodule"]
    sub_ids = {m["id"] for m in sub.modules}
    assert {"web", "data", "service", "model"} <= sub_ids
    assert "src/main" not in sub_ids
    assert "src/test" not in sub_ids

    edges = {(e["source_module"], e["target_module"]): e for e in sub.dependencies}
    assert ("web", "data") in edges
    assert ("service", "data") in edges
    assert ("service", "model") in edges
    assert all("java.util" not in m["id"] for m in sub.modules)

    ctrl_info = parse_source_file(
        "src/main/java/com/acme/web/UserController.java",
        blobs["src/main/java/com/acme/web/UserController.java"].decode(),
    )
    assert ctrl_info.language == "java"
    assert ctrl_info.parser_engine == "tree-sitter"
    assert ctrl_info.package_name == "com.acme.web"
    assert "UserController" in ctrl_info.symbols
    assert "listUsers" in ctrl_info.symbols

    role_info = parse_source_file(
        "src/main/java/com/acme/model/Role.java",
        blobs["src/main/java/com/acme/model/Role.java"].decode(),
    )
    assert "Role" in role_info.symbols


def test_tree_sitter_regex_fallback_and_comment_stripping(monkeypatch):
    monkeypatch.setitem(sys.modules, "tree_sitter", None)

    ts_code = (
        "// import { ghost } from './ghost';\n"
        "/* const x = require('./ghost2'); */\n"
        "import { svc } from '../services/api.js';\n"
        "const url = 'https://example.com';\n"
        "export async function fetchItems() { return url; }\n"
        "export const arrowFn = (n: number) => n + 1;\n"
        "export class ItemClient {}\n"
    )
    ts_info = parse_source_file("src/routes/items.ts", ts_code)
    assert ts_info.parser_engine == "regex-fallback"
    assert [i["specifier"] for i in ts_info.imports] == ["../services/api.js"]
    assert "fetchItems" in ts_info.symbols
    assert "arrowFn" in ts_info.symbols
    assert "ItemClient" in ts_info.symbols

    java_code = (
        "// import com.acme.ghost.*;\n"
        "/* import com.acme.other.Fake; */\n"
        "package com.acme.web;\n"
        "import com.acme.data.*;\n"
        "import static com.acme.model.Role.ADMIN;\n"
        "public class WebHandler {\n"
        "    public void serve() {}\n"
        "}\n"
    )
    java_info = parse_source_file("src/main/java/com/acme/web/WebHandler.java", java_code)
    assert java_info.parser_engine == "regex-fallback"
    assert java_info.package_name == "com.acme.web"
    assert [i["specifier"] for i in java_info.imports] == [
        "com.acme.data.*",
        "com.acme.model.Role.ADMIN",
    ]
    assert "WebHandler" in java_info.symbols
    assert "serve" in java_info.symbols

    blobs = {
        "src/routes/items.ts": ts_code.encode(),
        "src/services/api.ts": b"export const svc = {};\n",
    }
    maps = build_dependency_maps(set(blobs.keys()), blobs)
    sub = maps["submodule"]
    edges = {(e["source_module"], e["target_module"]) for e in sub.dependencies}
    assert ("src/routes", "src/services") in edges
    routes_mod = next(m for m in sub.modules if m["id"] == "src/routes")
    assert routes_mod["parsing_mode"] == "mixed"


def test_ignored_vendor_dirs_and_persist_dependencies_and_fts(repo_db: RepoDatabase):
    long_py = ("def search_target_symbol():\n    return 'needle_token'\n" + "# pad\n" * 1000).encode()
    blobs = {
        ".git/HEAD": b"ref: refs/heads/main\n",
        "node_modules/react/index.js": b"export default {};",
        "dist/app.js": b"console.log(1);",
        "build/out.py": b"x = 1",
        "__pycache__/mod.cpython-314.pyc": b"\x00\x01",
        ".venv/lib/site.py": b"x = 2",
        "target/classes/Main.class": b"\xca\xfe\xba\xbe\x00",
        "src/api/server.py": long_py,
        "src/core/retry.py": b"class RetryBackoff:\n    pass\n",
        "src/api/app.py": b"from ..core.retry import RetryBackoff\n",
        "assets/logo.png": b"\x89PNG\r\n\x1a\n\x00\x00\x00",
    }

    discovered = discover_modules(set(blobs.keys()), "submodule")
    assert all(
        not p.startswith((".git/", "node_modules/", "dist/", "build/", "__pycache__/", ".venv/", "target/"))
        for p in discovered
    )

    maps = build_dependency_maps(set(blobs.keys()), blobs)
    persist_dependencies_and_fts(repo_db, maps, blobs)
    # Verify idempotent re-persistence
    persist_dependencies_and_fts(repo_db, maps, blobs)

    with repo_db.connect() as conn:
        mod_rows = conn.execute("SELECT * FROM modules").fetchall()
        assert len(mod_rows) > 0
        dep_rows = conn.execute("SELECT * FROM module_dependencies WHERE granularity = 'submodule'").fetchall()
        assert len(dep_rows) == 1
        assert dep_rows[0]["source_module"] == "src/api"
        assert dep_rows[0]["target_module"] == "src/core"
        assert dep_rows[0]["weight"] == 1
        evidence = json.loads(dep_rows[0]["evidence_json"])
        assert evidence[0]["source_file"] == "src/api/app.py"

        fts_server = conn.execute(
            "SELECT * FROM fts_files WHERE path = ?", ("src/api/server.py",)
        ).fetchone()
        assert fts_server is not None
        assert fts_server["module_id"] == "src/api"
        assert len(fts_server["content_preview"]) <= 4000
        assert "search_target_symbol" in fts_server["symbols"]

        fts_png = conn.execute(
            "SELECT * FROM fts_files WHERE path = ?", ("assets/logo.png",)
        ).fetchone()
        assert fts_png is not None
        assert fts_png["content_preview"] == ""

    hits = repo_db.search_files_fts("RetryBackoff", limit=5)
    assert len(hits) >= 1
    assert hits[0]["path"] == "src/core/retry.py"
    assert hits[0]["module_id"] == "src/core"

    sym_hits = repo_db.search_files_fts("search_target_symbol", limit=5)
    assert len(sym_hits) == 1
    assert sym_hits[0]["path"] == "src/api/server.py"


def test_app_container_keeps_tests_unexpanded_and_handles_missing_large_blobs():
    file_paths = {
        "README.md",
        "app/api/routes.py",
        "app/db/session.py",
        "app/main.py",
        "tests/unit/test_routes.py",
        "tests/e2e/test_flow.py",
        "assets/huge_data.json",
    }
    blobs = {
        "README.md": b"# Project\n",
        "app/api/routes.py": b"from app.db import session\n",
        "app/db/session.py": b"def get_session():\n    return None\n",
        "app/main.py": b"from app.api.routes import *\n",
        "tests/unit/test_routes.py": b"from app.api import routes\n",
        "tests/e2e/test_flow.py": b"import pytest\n",
        # assets/huge_data.json intentionally omitted from blobs (simulating >250KB cap)
    }

    maps = build_dependency_maps(file_paths, blobs)
    sub = maps["submodule"]
    sub_ids = {m["id"] for m in sub.modules}
    assert sub_ids == {"(root)", "app", "app/api", "app/db", "tests", "assets"}
    assert "tests/unit" not in sub_ids
    assert "tests/e2e" not in sub_ids

    edges = {(e["source_module"], e["target_module"]) for e in sub.dependencies}
    assert ("app", "app/api") in edges
    assert ("app/api", "app/db") in edges
    assert ("tests", "app/api") in edges

    assets_mod = next(m for m in sub.modules if m["id"] == "assets")
    assert assets_mod["parsing_mode"] == "folder_fallback"
    assert assets_mod["file_count"] == 1


def test_tsconfig_specific_path_priority_and_empty_repo(repo_db: RepoDatabase):
    empty_maps = build_dependency_maps(set(), {})
    assert empty_maps["submodule"].modules == []
    assert empty_maps["top_level"].dependencies == []
    persist_dependencies_and_fts(repo_db, empty_maps, {})

    blobs = {
        "tsconfig.json": (
            b'{"compilerOptions":{"baseUrl":".","paths":{"@/*":["src/*"],"@/ui/*":["src/design/*"]}}}'
        ),
        "src/routes/home.tsx": b"import { Button } from '@/ui/Button';\n",
        "src/design/Button.tsx": b"export const Button = () => <button />;\n",
        "src/ui/Button.tsx": b"export const LegacyButton = () => null;\n",
    }
    maps = build_dependency_maps(set(blobs.keys()), blobs)
    edges = {(e["source_module"], e["target_module"]) for e in maps["submodule"].dependencies}
    assert ("src/routes", "src/design") in edges
    assert ("src/routes", "src/ui") not in edges


def test_extensionless_dotted_js_ts_filenames_and_barrel_dirs():
    blobs = {
        "src/routes/user.controller.ts": (
            b"import { UserService } from '../services/user.service';\n"
            b"import { routerV1 } from '../v1.0';\n"
            b"import { helper } from './local.util';\n"
        ),
        "src/routes/local.util.ts": b"export const helper = () => 1;\n",
        "src/services/user.service.ts": b"export class UserService {}\n",
        "src/v1.0/index.ts": b"export const routerV1 = {};\n",
    }

    maps = build_dependency_maps(set(blobs.keys()), blobs)
    edges = {(e["source_module"], e["target_module"]): e for e in maps["submodule"].dependencies}
    assert ("src/routes", "src/services") in edges
    assert edges[("src/routes", "src/services")]["evidence"][0]["target_file"] == "src/services/user.service.ts"
    assert ("src/routes", "src/v1.0") in edges
    assert edges[("src/routes", "src/v1.0")]["evidence"][0]["target_file"] == "src/v1.0/index.ts"


def test_java_method_symbol_does_not_hijack_class_fqcn():
    blobs = {
        # Alphabetically earlier A.java defines a method named B() that should not shadow B.java
        "src/main/java/com/acme/core/A.java": (
            b"package com.acme.core;\n"
            b"public class A {\n"
            b"    public void B() {}\n"
            b"}\n"
        ),
        "src/main/java/com/acme/core/B.java": (
            b"package com.acme.core;\n"
            b"public class B {\n"
            b"    public void run() {}\n"
            b"}\n"
        ),
        "src/main/java/com/acme/web/Controller.java": (
            b"package com.acme.web;\n"
            b"import com.acme.core.B;\n"
            b"public class Controller {\n"
            b"    private B service;\n"
            b"}\n"
        ),
    }
    maps = build_dependency_maps(set(blobs.keys()), blobs)
    edges = {(e["source_module"], e["target_module"]): e for e in maps["submodule"].dependencies}
    assert ("web", "core") in edges
    assert (
        edges[("web", "core")]["evidence"][0]["target_file"]
        == "src/main/java/com/acme/core/B.java"
    )


def test_tsconfig_wildcard_requires_non_overlapping_prefix_and_suffix():
    paths_map = {
        "foo*foo": ["src/foo/*.ts"],
        "@app/*-service": ["src/services/*.ts"],
    }
    valid_paths = {
        "src/foo/bar.ts",
        "src/foo/index.ts",
        "src/services/auth.ts",
    }
    # Specifier shorter than len(prefix) + len(suffix) must not overlap-match
    assert _resolve_tsconfig_paths("foo", "", paths_map, valid_paths) is None
    assert (
        _resolve_tsconfig_paths("foofoo", "", {"foo*foo": ["src/foo/index.ts"]}, valid_paths)
        == "src/foo/index.ts"
    )
    assert (
        _resolve_tsconfig_paths("@app/auth-service", "", paths_map, valid_paths)
        == "src/services/auth.ts"
    )



