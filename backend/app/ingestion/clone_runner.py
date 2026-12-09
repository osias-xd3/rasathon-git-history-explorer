"""Non-interactive Git preflight, bare-clone size watchdog, and batch object reader."""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
from typing import IO, Literal

from app.ingestion.url_validator import URLValidationError, normalize_github_url

IngestionErrorCode = Literal[
    "invalid_url",
    "inaccessible",
    "empty_repo",
    "oversized",
    "clone_failed",
]

_WATCHDOG_POLL_INTERVAL_S = 0.25
_MAX_STDERR_BYTES = 16_384
_CLONE_TIMEOUT_S = 300
_CLONE_IDLE_TIMEOUT_S = 45


class IngestionError(RuntimeError):
    """Structured error raised during repository preflight, cloning, or Git reading."""

    def __init__(self, code: IngestionErrorCode, message: str) -> None:
        super().__init__(message)
        self.code: IngestionErrorCode = code
        self.message: str = message


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    env["GIT_ASKPASS"] = ""
    return env


def _validate_clone_target(clone_url: str, allow_local_file_scheme: bool) -> str:
    if not clone_url or not isinstance(clone_url, str):
        raise IngestionError("invalid_url", "Repository target URL must not be empty.")
    target = clone_url.strip()
    if not target or target.startswith("-"):
        raise IngestionError("invalid_url", "Invalid repository target URL.")

    if target.startswith("https://"):
        try:
            return normalize_github_url(target).clone_url
        except URLValidationError as exc:
            raise IngestionError("invalid_url", str(exc)) from exc

    if allow_local_file_scheme:
        if target.startswith("file://") and len(target) > len("file://"):
            return target
        local_path = Path(target)
        if "://" not in target and ":" not in target.split("/", 1)[0] and local_path.exists():
            return str(local_path)

    raise IngestionError("invalid_url", f"Unsupported or invalid repository URL: {clone_url!r}")


def _dir_size_bytes(path: Path) -> int:
    """Return total byte size of all regular files under ``path``."""
    if not path.exists():
        return 0
    total = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


async def _drain_stream(stream: asyncio.StreamReader | None, capture_limit: int = 0) -> bytes:
    if stream is None:
        return b""
    collected = bytearray()
    while True:
        chunk = await stream.read(4096)
        if not chunk:
            break
        if capture_limit > 0:
            collected.extend(chunk)
            if len(collected) > capture_limit:
                del collected[: len(collected) - capture_limit]
    return bytes(collected)


async def _terminate_process(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    with suppress(ProcessLookupError):
        proc.kill()
    with suppress(ProcessLookupError):
        await proc.wait()


async def preflight_ls_remote(
    clone_url: str,
    timeout_s: float = 15.0,
    *,
    allow_local_file_scheme: bool = True,
) -> dict[str, str]:
    """Run non-interactive ``git ls-remote`` and return ``{ref: sha}``."""
    target = _validate_clone_target(clone_url, allow_local_file_scheme)

    proc = await asyncio.create_subprocess_exec(
        "git",
        "ls-remote",
        "--",
        target,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=_git_env(),
    )

    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    except TimeoutError as exc:
        await _terminate_process(proc)
        raise IngestionError(
            "inaccessible",
            f"Repository preflight check timed out after {timeout_s:.1f}s.",
        ) from exc

    if proc.returncode != 0:
        err_text = stderr_bytes.decode("utf-8", errors="replace").strip()
        raise IngestionError(
            "inaccessible",
            err_text or f"Repository is inaccessible (git ls-remote exited {proc.returncode}).",
        )

    refs: dict[str, str] = {}
    for line in stdout_bytes.decode("utf-8", errors="replace").splitlines():
        if "\t" not in line:
            continue
        sha, ref = line.split("\t", 1)
        refs[ref] = sha

    if not refs:
        raise IngestionError("empty_repo", "Repository exists but contains no commits or branches.")

    return refs


async def bare_clone_with_watchdog(
    clone_url: str,
    dest_dir: Path,
    max_size_mb: int,
    progress_cb: Callable[[str, int], Awaitable[None]] | None = None,
    *,
    allow_local_file_scheme: bool = True,
) -> int:
    """Clone ``clone_url`` as a bare repository while enforcing ``max_size_mb``."""
    if max_size_mb <= 0:
        raise ValueError("max_size_mb must be positive.")

    target = _validate_clone_target(clone_url, allow_local_file_scheme)
    max_bytes = max_size_mb * 1024 * 1024

    dest_dir.parent.mkdir(parents=True, exist_ok=True)
    if dest_dir.exists():
        shutil.rmtree(dest_dir, ignore_errors=True)

    proc = await asyncio.create_subprocess_exec(
        "git",
        "clone",
        "--bare",
        "--progress",
        "--",
        target,
        str(dest_dir),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=_git_env(),
    )

    stdout_task = asyncio.create_task(_drain_stream(proc.stdout))
    stderr_task = asyncio.create_task(_drain_stream(proc.stderr, capture_limit=_MAX_STDERR_BYTES))
    wait_task = asyncio.create_task(proc.wait())
    started = last_progress = time.monotonic()
    last_size = 0

    try:
        while not wait_task.done():
            await asyncio.wait({wait_task}, timeout=_WATCHDOG_POLL_INTERVAL_S)
            current_bytes = _dir_size_bytes(dest_dir)
            now = time.monotonic()
            if current_bytes > last_size:
                last_progress = now
                last_size = current_bytes
            if now - started > _CLONE_TIMEOUT_S or now - last_progress > _CLONE_IDLE_TIMEOUT_S:
                raise IngestionError("clone_failed", "Repository clone timed out. Please retry.")
            if current_bytes > max_bytes:
                await _terminate_process(proc)
                shutil.rmtree(dest_dir, ignore_errors=True)
                raise IngestionError(
                    "oversized",
                    f"Repository exceeds the {max_size_mb} MB bare-clone limit.",
                )
            if progress_cb is not None and not wait_task.done():
                await progress_cb("cloning", current_bytes)

        await wait_task
        await stdout_task
        stderr_bytes = await stderr_task
    except BaseException:
        await _terminate_process(proc)
        for task in (wait_task, stdout_task, stderr_task):
            if not task.done():
                task.cancel()
        await asyncio.gather(wait_task, stdout_task, stderr_task, return_exceptions=True)
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise

    if proc.returncode != 0:
        shutil.rmtree(dest_dir, ignore_errors=True)
        err_text = stderr_bytes.decode("utf-8", errors="replace").strip()
        raise IngestionError(
            "clone_failed",
            err_text or f"git clone --bare failed with exit code {proc.returncode}.",
        )

    final_bytes = _dir_size_bytes(dest_dir)
    if final_bytes > max_bytes:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise IngestionError(
            "oversized",
            f"Repository bare size ({final_bytes} bytes) exceeds the {max_size_mb} MB limit.",
        )

    if progress_cb is not None:
        await progress_cb("cloning", final_bytes)

    return final_bytes


def _read_exact(stream: IO[bytes], length: int) -> bytes:
    chunks: list[bytes] = []
    remaining = length
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            raise IngestionError("clone_failed", "Unexpected EOF from git cat-file --batch.")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _skip_exact(stream: IO[bytes], length: int) -> None:
    remaining = length
    while remaining > 0:
        chunk = stream.read(min(remaining, 65_536))
        if not chunk:
            raise IngestionError("clone_failed", "Unexpected EOF from git cat-file --batch.")
        remaining -= len(chunk)


def read_head_tree_and_blobs(
    bare_dir: Path,
    max_blob_bytes: int = 250_000,
    tree_ref: str = "HEAD",
) -> tuple[set[str], dict[str, bytes]]:
    """Return ``(all_head_paths, blobs_under_limit)`` from a bare repository's ``HEAD``."""
    ls_res = subprocess.run(
        [
            "git",
            "-C",
            str(bare_dir),
            "-c",
            "core.quotePath=false",
            "ls-tree",
            "-r",
            "-z",
            tree_ref,
        ],
        capture_output=True,
        check=False,
    )
    if ls_res.returncode != 0:
        err_text = ls_res.stderr.decode("utf-8", errors="replace").strip()
        raise IngestionError("clone_failed", err_text or "Failed to read HEAD tree.")

    all_paths: set[str] = set()
    blob_entries: list[tuple[str, str]] = []
    unique_shas: list[str] = []
    seen_shas: set[str] = set()

    for record in ls_res.stdout.split(b"\x00"):
        if not record:
            continue
        meta_bytes, path_bytes = record.split(b"\t", 1)
        _mode, obj_type, sha = meta_bytes.decode("ascii").split(" ", 2)
        if obj_type != "blob":
            continue
        path = path_bytes.decode("utf-8", errors="surrogateescape")
        all_paths.add(path)
        blob_entries.append((path, sha))
        if sha not in seen_shas:
            seen_shas.add(sha)
            unique_shas.append(sha)

    if not unique_shas:
        return all_paths, {}

    proc = subprocess.Popen(
        ["git", "-C", str(bare_dir), "cat-file", "--batch"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None

    writer_error: list[BaseException] = []

    def _feed_stdin() -> None:
        try:
            for sha in unique_shas:
                proc.stdin.write(f"{sha}\n".encode("ascii"))
            proc.stdin.flush()
        except BaseException as exc:
            writer_error.append(exc)
        finally:
            with suppress(OSError):
                proc.stdin.close()

    writer = threading.Thread(target=_feed_stdin, daemon=True)
    writer.start()

    sha_to_bytes: dict[str, bytes] = {}
    completed = False
    stderr_bytes = b""
    try:
        for sha in unique_shas:
            header_line = proc.stdout.readline()
            if not header_line:
                raise IngestionError("clone_failed", "Unexpected EOF reading git cat-file header.")
            header = header_line.rstrip(b"\r\n").decode("ascii", errors="replace")
            if header.endswith(" missing"):
                continue
            parts = header.split(" ")
            if len(parts) != 3:
                raise IngestionError("clone_failed", f"Malformed cat-file header: {header!r}")
            try:
                size = int(parts[2])
            except ValueError as exc:
                raise IngestionError(
                    "clone_failed",
                    f"Malformed cat-file size in header: {header!r}",
                ) from exc
            if size < 0:
                raise IngestionError("clone_failed", f"Negative cat-file size in header: {header!r}")
            if size <= max_blob_bytes:
                sha_to_bytes[sha] = _read_exact(proc.stdout, size)
            else:
                _skip_exact(proc.stdout, size)
            trailing = proc.stdout.read(1)
            if trailing != b"\n":
                raise IngestionError("clone_failed", "Missing newline after cat-file blob payload.")
        completed = True
    finally:
        if completed:
            writer.join(timeout=5.0)
            stderr_bytes = proc.stderr.read()
            proc.wait()
        else:
            with suppress(OSError):
                proc.kill()
            with suppress(OSError):
                proc.stdout.close()
            with suppress(OSError):
                proc.stderr.close()
            proc.wait()
            writer.join(timeout=5.0)

    if writer_error:
        raise IngestionError("clone_failed", f"Failed writing to git cat-file: {writer_error[0]}")
    if proc.returncode != 0:
        err_text = stderr_bytes.decode("utf-8", errors="replace").strip()
        raise IngestionError("clone_failed", err_text or "git cat-file --batch failed.")

    blobs = {path: sha_to_bytes[sha] for path, sha in blob_entries if sha in sha_to_bytes}
    return all_paths, blobs
