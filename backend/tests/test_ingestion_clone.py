import asyncio
from pathlib import Path
import random
import subprocess
import sys
import time
import pytest

from app.ingestion.url_validator import normalize_github_url, URLValidationError
from app.ingestion.clone_runner import (
    preflight_ls_remote,
    bare_clone_with_watchdog,
    read_head_tree_and_blobs,
    IngestionError,
)


@pytest.mark.parametrize(
    "raw,owner,repo,branch",
    [
        ("https://github.com/upstash/jstack/tree/main", "upstash", "jstack", "main"),
        ("https://github.com/Owner/My-Repo.git/", "Owner", "My-Repo", None),
        (
            "https://github.com/a/b/tree/feat/nested-slash?tab=readme-ov-file",
            "a",
            "b",
            "feat/nested-slash",
        ),
        ("https://www.github.com/foo/bar#readme", "foo", "bar", None),
    ],
)
def test_normalize_github_url_variants(raw, owner, repo, branch):
    res = normalize_github_url(raw)
    assert res.owner == owner and res.repo == repo
    assert res.clone_url == f"https://github.com/{owner}/{repo}.git"
    assert res.requested_branch == branch
    assert res.repo_slug


@pytest.mark.parametrize(
    "bad",
    [
        "git@github.com:a/b.git",
        "https://gitlab.com/a/b",
        "not-a-url",
        "https://github.com/onlyowner",
        "https://github.com/a/b/../c",
        "https://github.com/a/b/tree/",
        "https://github.com/a/b/blob/main/README.md",
        "https://user@github.com/a/b",
        "",
    ],
)
def test_reject_invalid_urls(bad):
    with pytest.raises(URLValidationError):
        normalize_github_url(bad)


def _init_repo_with_files(repo_dir: Path, files: dict[str, bytes]) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", str(repo_dir)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo_dir), "config", "user.email", "a@b.c"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(repo_dir), "config", "user.name", "A"],
        check=True,
        capture_output=True,
    )
    for rel_path, content in files.items():
        full_path = repo_dir / rel_path
        full_path.parent.mkdir(parents=True, exist_ok=True)
        full_path.write_bytes(content)
    subprocess.run(["git", "-C", str(repo_dir), "add", "."], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo_dir), "commit", "-m", "initial commit"],
        check=True,
        capture_output=True,
    )


@pytest.mark.asyncio
async def test_preflight_empty_repo_and_watchdog_oversize(tmp_path: Path):
    empty_remote = tmp_path / "empty.git"
    subprocess.run(["git", "init", "--bare", str(empty_remote)], check=True)
    with pytest.raises(IngestionError) as exc:
        await preflight_ls_remote(str(empty_remote))
    assert exc.value.code == "empty_repo"

    big_src = tmp_path / "big_src"
    big_src.mkdir()
    subprocess.run(["git", "init", str(big_src)], check=True)
    subprocess.run(["git", "-C", str(big_src), "config", "user.email", "a@b.c"], check=True)
    subprocess.run(["git", "-C", str(big_src), "config", "user.name", "A"], check=True)
    (big_src / "blob.bin").write_bytes(random.Random(0).randbytes(2 * 1024 * 1024))
    subprocess.run(["git", "-C", str(big_src), "add", "."], check=True)
    subprocess.run(["git", "-C", str(big_src), "commit", "-m", "big"], check=True)

    dest = tmp_path / "dest.git"
    with pytest.raises(IngestionError) as size_exc:
        await bare_clone_with_watchdog(f"file://{big_src}", dest, max_size_mb=1)
    assert size_exc.value.code == "oversized"
    assert not dest.exists()


@pytest.mark.asyncio
async def test_preflight_populated_and_inaccessible(tmp_path: Path):
    src = tmp_path / "src_repo"
    _init_repo_with_files(src, {"README.md": b"# Hello\n"})

    refs = await preflight_ls_remote(f"file://{src}")
    assert "HEAD" in refs
    assert any(ref.startswith("refs/heads/") for ref in refs)

    missing = tmp_path / "does_not_exist.git"
    with pytest.raises(IngestionError) as exc:
        await preflight_ls_remote(f"file://{missing}")
    assert exc.value.code == "inaccessible"


@pytest.mark.asyncio
async def test_bare_clone_and_read_head_tree_and_blobs(tmp_path: Path):
    src = tmp_path / "src_unicode"
    _init_repo_with_files(
        src,
        {
            "src/main.py": b"print('hello')\n",
            "dir with spaces/café file.txt": "café content\n".encode("utf-8"),
            "assets/large.bin": b"Z" * 1000,
        },
    )

    events: list[tuple[str, int]] = []

    async def on_progress(stage: str, size_bytes: int) -> None:
        events.append((stage, size_bytes))

    bare_dest = tmp_path / "repo.git"
    size_bytes = await bare_clone_with_watchdog(
        f"file://{src}",
        bare_dest,
        max_size_mb=10,
        progress_cb=on_progress,
    )
    assert size_bytes > 0
    assert bare_dest.exists()
    assert events and events[-1][1] == size_bytes

    all_paths, blobs = read_head_tree_and_blobs(bare_dest, max_blob_bytes=500)
    assert all_paths == {
        "src/main.py",
        "dir with spaces/café file.txt",
        "assets/large.bin",
    }
    assert blobs["src/main.py"] == b"print('hello')\n"
    assert blobs["dir with spaces/café file.txt"] == "café content\n".encode("utf-8")
    assert "assets/large.bin" not in blobs


@pytest.mark.asyncio
async def test_watchdog_kills_mid_clone_during_polling(tmp_path: Path, monkeypatch):
    dest = tmp_path / "slow_oversize.git"
    real_create_subprocess_exec = asyncio.create_subprocess_exec

    async def fake_git_clone(*args, **kwargs):
        script = (
            "from pathlib import Path; import time; "
            f"d = Path({str(dest)!r}); d.mkdir(parents=True, exist_ok=True); "
            "(d / 'pack.tmp').write_bytes(b'A' * (1500 * 1024)); "
            "time.sleep(5)"
        )
        return await real_create_subprocess_exec(
            sys.executable,
            "-c",
            script,
            stdin=kwargs.get("stdin"),
            stdout=kwargs.get("stdout"),
            stderr=kwargs.get("stderr"),
        )

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_git_clone)

    started = time.monotonic()
    with pytest.raises(IngestionError) as exc:
        await bare_clone_with_watchdog(
            "https://github.com/octocat/Hello-World.git",
            dest,
            max_size_mb=1,
        )
    elapsed = time.monotonic() - started

    assert exc.value.code == "oversized"
    assert not dest.exists()
    assert elapsed < 2.0


@pytest.mark.asyncio
async def test_clone_target_rejects_local_when_disallowed_and_option_injection(tmp_path: Path):
    src = tmp_path / "local.git"
    subprocess.run(["git", "init", "--bare", str(src)], check=True, capture_output=True)

    with pytest.raises(IngestionError) as local_exc:
        await preflight_ls_remote(f"file://{src}", allow_local_file_scheme=False)
    assert local_exc.value.code == "invalid_url"

    with pytest.raises(IngestionError) as flag_exc:
        await preflight_ls_remote("--upload-pack=evil")
    assert flag_exc.value.code == "invalid_url"

    with pytest.raises(IngestionError) as clone_flag_exc:
        await bare_clone_with_watchdog("-u/bin/sh", tmp_path / "bad.git", max_size_mb=1)
    assert clone_flag_exc.value.code == "invalid_url"


@pytest.mark.asyncio
async def test_read_head_tree_duplicate_sha_blobs(tmp_path: Path):
    src = tmp_path / "dup_repo"
    _init_repo_with_files(
        src,
        {
            "pkg_a/__init__.py": b"__all__ = []\n",
            "pkg_b/__init__.py": b"__all__ = []\n",
        },
    )
    bare_dest = tmp_path / "dup.git"
    await bare_clone_with_watchdog(f"file://{src}", bare_dest, max_size_mb=5)

    all_paths, blobs = read_head_tree_and_blobs(bare_dest)
    assert all_paths == {"pkg_a/__init__.py", "pkg_b/__init__.py"}
    assert blobs["pkg_a/__init__.py"] == b"__all__ = []\n"
    assert blobs["pkg_b/__init__.py"] == b"__all__ = []\n"


@pytest.mark.asyncio
async def test_credential_prompt_guard_env_and_stdin(tmp_path: Path, monkeypatch):
    src = tmp_path / "cred_guard_src"
    _init_repo_with_files(src, {"README.md": b"hi\n"})

    captured_calls: list[dict] = []
    real_create_subprocess_exec = asyncio.create_subprocess_exec

    async def spy_create_subprocess_exec(*args, **kwargs):
        captured_calls.append({"args": args, "env": kwargs.get("env"), "stdin": kwargs.get("stdin")})
        return await real_create_subprocess_exec(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy_create_subprocess_exec)

    await preflight_ls_remote(f"file://{src}")
    bare_dest = tmp_path / "cred_guard.git"
    await bare_clone_with_watchdog(f"file://{src}", bare_dest, max_size_mb=5)

    assert len(captured_calls) == 2
    for call in captured_calls:
        assert call["stdin"] == asyncio.subprocess.DEVNULL
        env = call["env"]
        assert env is not None
        assert env["GIT_TERMINAL_PROMPT"] == "0"
        assert env["GCM_INTERACTIVE"] == "never"
        assert env["GIT_ASKPASS"] == ""


@pytest.mark.asyncio
async def test_read_head_tree_terminates_cleanly_on_malformed_cat_file_output(
    tmp_path: Path, monkeypatch
):
    src = tmp_path / "err_repo"
    _init_repo_with_files(src, {"a.txt": b"hello\n"})
    bare_dest = tmp_path / "err.git"
    await bare_clone_with_watchdog(f"file://{src}", bare_dest, max_size_mb=5)

    real_popen = subprocess.Popen

    def fake_popen(cmd, *args, **kwargs):
        if "cat-file" in cmd:
            script = (
                "import sys, time; "
                "sys.stdout.write('deadbeef blob notanint\\n'); "
                "sys.stdout.flush(); "
                "time.sleep(10)"
            )
            return real_popen([sys.executable, "-c", script], *args, **kwargs)
        return real_popen(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    started = time.monotonic()
    with pytest.raises(IngestionError) as exc:
        read_head_tree_and_blobs(bare_dest)
    elapsed = time.monotonic() - started

    assert exc.value.code == "clone_failed"
    assert elapsed < 2.0
