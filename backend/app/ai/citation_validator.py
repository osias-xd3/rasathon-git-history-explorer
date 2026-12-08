"""Post-generation validators for exact commit rationale quotes and packet-scoped citations."""

import json
import re
from typing import Any

_HEX_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)
_TRUNCATED_WHAT_RE = re.compile(r'"what_changed"\s*:\s*"((?:[^"\\]|\\.)*)"')

_BRACKETED_TAG_RE = re.compile(
    r"(`?)\[(commit|file):([^\[\]\n]+?)\]\1",
    re.IGNORECASE,
)
_UNBRACKETED_COMMIT_RE = re.compile(
    r"(`?)(?<!\[)\bcommit:\s*([0-9a-f]{7,40})\b\1",
    re.IGNORECASE,
)
_UNBRACKETED_FILE_RE = re.compile(
    r"(`?)(?<!\[)\bfile:(?!//)\s*([A-Za-z0-9_.\-/]*(?:/[A-Za-z0-9_.\-/]*[A-Za-z0-9_\-]|\.[A-Za-z0-9_]+))\1",
    re.IGNORECASE,
)
_BARE_FULL_SHA_RE = re.compile(
    r"(?<!\[commit:)(?<!\[)\b(?=[0-9a-f]*[a-f])(?=[0-9a-f]*[0-9])[0-9a-f]{40}\b(?![^\[\]]*\])",
    re.IGNORECASE,
)


def _normalize_with_spans(text: str) -> tuple[str, list[int], list[int]]:
    """Collapse whitespace and lowercase while mapping each normalized char to original indices."""
    norm_chars: list[str] = []
    orig_starts: list[int] = []
    orig_ends: list[int] = []
    seen_non_space = False
    space_start: int | None = None

    for idx, ch in enumerate(text):
        if ch.isspace():
            if seen_non_space and space_start is None:
                space_start = idx
            continue

        if space_start is not None:
            norm_chars.append(" ")
            orig_starts.append(space_start)
            orig_ends.append(idx)
            space_start = None

        seen_non_space = True
        for low_ch in ch.lower():
            norm_chars.append(low_ch)
            orig_starts.append(idx)
            orig_ends.append(idx + 1)

    return "".join(norm_chars), orig_starts, orig_ends


def _resolve_sha(raw_sha: str, allowed_shas_lower: dict[str, str]) -> str | None:
    """Resolve an exact SHA or unambiguous 7+ char hex prefix against ``allowed_shas_lower``."""
    candidate = raw_sha.strip().lower()
    if not candidate:
        return None
    if candidate in allowed_shas_lower:
        return allowed_shas_lower[candidate]
    if _HEX_SHA_RE.fullmatch(candidate):
        matches = [
            full
            for lower_key, full in allowed_shas_lower.items()
            if lower_key.startswith(candidate)
        ]
        if len(matches) == 1:
            return matches[0]
    return None


def verify_stated_why_quote(quote: str | None, commit_message: str) -> str | None:
    """Verify a rationale quote against ``commit_message`` and return the exact original slice."""
    if not quote or not commit_message:
        return None

    norm_quote = " ".join(quote.split()).lower()
    if not norm_quote or not any(ch.isalnum() for ch in norm_quote):
        return None

    norm_msg, orig_starts, orig_ends = _normalize_with_spans(commit_message)
    pos = norm_msg.find(norm_quote)
    if pos == -1:
        return None

    start = orig_starts[pos]
    end = orig_ends[pos + len(norm_quote) - 1]
    return commit_message[start:end]


def verify_range_why_quotes(
    quotes: list[dict], commits_by_sha: dict[str, str]
) -> list[dict]:
    """Validate ``{sha, quote}`` rationale items against each commit's exact message."""
    if not isinstance(quotes, list) or not commits_by_sha:
        return []

    sha_lookup = {
        sha.strip().lower(): sha
        for sha in commits_by_sha
        if isinstance(sha, str) and sha.strip()
    }
    verified_items: list[dict] = []
    seen: set[tuple[str, str]] = set()

    for item in quotes:
        if not isinstance(item, dict):
            continue
        raw_sha = item.get("sha")
        raw_quote = item.get("quote")
        if not isinstance(raw_sha, str) or not isinstance(raw_quote, str):
            continue

        resolved_sha = _resolve_sha(raw_sha, sha_lookup)
        if resolved_sha is None:
            continue

        verified_quote = verify_stated_why_quote(raw_quote, commits_by_sha[resolved_sha])
        if verified_quote is None:
            continue

        key = (resolved_sha, verified_quote)
        if key not in seen:
            seen.add(key)
            verified_items.append({"sha": resolved_sha, "quote": verified_quote})

    return verified_items


def _extract_json_dict(raw_text: str) -> dict[str, Any] | None:
    stripped = raw_text.strip()
    if not stripped:
        return None

    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    for match in _FENCED_JSON_RE.finditer(stripped):
        candidate = match.group(1).strip()
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    decoder = json.JSONDecoder()
    for idx, ch in enumerate(stripped):
        if ch != "{":
            continue
        try:
            parsed, _ = decoder.raw_decode(stripped, idx)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue

    return None


def _fallback_prose_text(raw_text: str) -> str:
    cleaned = raw_text.strip()
    if not cleaned:
        return "No explanation returned."
    # Recover clean text if a small model emitted a truncated JSON object.
    partial_match = _TRUNCATED_WHAT_RE.search(cleaned)
    if partial_match:
        try:
            recovered = json.loads(f'"{partial_match.group(1)}"')
            if isinstance(recovered, str) and recovered.strip():
                return recovered.strip()
        except json.JSONDecodeError:
            pass

    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip() or "No explanation returned."


def parse_structured_explanation(raw_text: str, commit_message: str) -> dict:
    """Parse structured LLM explanation JSON with safe fallback and verified ``stated_why``."""
    data = _extract_json_dict(raw_text or "")
    if data is None:
        return {
            "what_changed": _fallback_prose_text(raw_text or ""),
            "stated_why": None,
            "cited_files": [],
            "stated_why_items": [],
        }

    raw_what = next(
        (
            val
            for key in ("what_changed", "summary", "explanation")
            if isinstance((val := data.get(key)), str) and val.strip()
        ),
        None,
    )
    what_changed = raw_what.strip() if raw_what is not None else _fallback_prose_text(raw_text or "")

    raw_quote = data.get("stated_why_quote")
    if raw_quote is None:
        raw_quote = data.get("stated_why")
    stated_why = (
        verify_stated_why_quote(raw_quote, commit_message)
        if isinstance(raw_quote, str)
        else None
    )

    cited_files: list[str] = []
    seen_files: set[str] = set()
    raw_files = data.get("cited_files")
    if isinstance(raw_files, list):
        for entry in raw_files:
            if isinstance(entry, str):
                cleaned_path = entry.strip()
                if cleaned_path and cleaned_path not in seen_files:
                    seen_files.add(cleaned_path)
                    cited_files.append(cleaned_path)

    stated_why_items: list[dict] = []
    raw_items = data.get("stated_why_items")
    if not isinstance(raw_items, list):
        raw_items = data.get("stated_why_quotes")
    if isinstance(raw_items, list) and commit_message:
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            item_sha = item.get("sha")
            item_quote = item.get("quote")
            if isinstance(item_sha, str) and item_sha.strip() and isinstance(item_quote, str):
                verified = verify_stated_why_quote(item_quote, commit_message)
                if verified is not None:
                    stated_why_items.append(
                        {"sha": item_sha.strip(), "quote": verified}
                    )

    return {
        "what_changed": what_changed,
        "stated_why": stated_why,
        "cited_files": cited_files,
        "stated_why_items": stated_why_items,
    }


def validate_packet_citations(
    text: str, allowed_shas: set[str], allowed_paths: set[str]
) -> tuple[str, list[dict], list[str]]:
    """Verify ``[commit:...]`` and ``[file:...]`` references strictly against the Evidence Packet."""
    if not text:
        return "", [], []

    sha_lookup = {
        sha.strip().lower(): sha.strip()
        for sha in allowed_shas
        if isinstance(sha, str) and sha.strip()
    }
    path_set = {
        path.strip()
        for path in allowed_paths
        if isinstance(path, str) and path.strip()
    }

    verified_citations: list[dict] = []
    seen_verified: set[tuple[str, str]] = set()
    stripped_unverified: list[str] = []
    seen_stripped: set[str] = set()

    def record_verified(cit_type: str, ref: str, label: str) -> None:
        key = (cit_type, ref)
        if key not in seen_verified:
            seen_verified.add(key)
            verified_citations.append({"type": cit_type, "ref": ref, "label": label})

    def record_stripped(label: str) -> None:
        if label not in seen_stripped:
            seen_stripped.add(label)
            stripped_unverified.append(label)

    sentinel = "\x00__STRIPPED_CITATION__\x00"
    while sentinel in text:
        sentinel += "_"

    def resolve_path(raw_path: str) -> str | None:
        candidate = raw_path.strip()
        if candidate in path_set:
            return candidate
        if candidate.startswith("./") and candidate[2:] in path_set:
            return candidate[2:]
        return None

    def handle_commit_ref(tick: str, raw_val: str) -> str:
        resolved = _resolve_sha(raw_val, sha_lookup)
        if resolved is None:
            record_stripped(f"commit:{raw_val}")
            return sentinel
        label = resolved[:7] if len(resolved) >= 7 else resolved
        record_verified("commit", resolved, label)
        display_sha = (
            resolved[: len(raw_val)] if len(raw_val) <= len(resolved) else resolved
        )
        return f"{tick}[commit:{display_sha}]{tick}"

    def handle_file_ref(tick: str, raw_val: str) -> str:
        resolved_path = resolve_path(raw_val)
        if resolved_path is None:
            record_stripped(f"file:{raw_val}")
            return sentinel
        record_verified("file", resolved_path, resolved_path)
        return f"{tick}[file:{resolved_path}]{tick}"

    def replace_bracketed(match: re.Match[str]) -> str:
        tick = match.group(1)
        kind = match.group(2).lower()
        raw_val = match.group(3).strip()
        if kind == "commit":
            return handle_commit_ref(tick, raw_val)
        return handle_file_ref(tick, raw_val)

    def replace_unbracketed_commit(match: re.Match[str]) -> str:
        return handle_commit_ref(match.group(1), match.group(2).strip())

    def replace_unbracketed_file(match: re.Match[str]) -> str:
        return handle_file_ref(match.group(1), match.group(2).strip())

    def replace_bare_sha(match: re.Match[str]) -> str:
        raw_val = match.group(0).strip().lower()
        if raw_val in sha_lookup:
            return match.group(0)
        record_stripped(f"commit:{raw_val}")
        return sentinel

    cleaned = _BRACKETED_TAG_RE.sub(replace_bracketed, text)
    cleaned = _UNBRACKETED_COMMIT_RE.sub(replace_unbracketed_commit, cleaned)
    cleaned = _UNBRACKETED_FILE_RE.sub(replace_unbracketed_file, cleaned)
    cleaned = _BARE_FULL_SHA_RE.sub(replace_bare_sha, cleaned)

    # Remove parenthesized groups ONLY when they became empty due to stripped citations
    # (never alter valid function-call syntax like withRetry(), main(), listUsers()).
    esc_sentinel = re.escape(sentinel)
    cleaned = re.sub(
        rf"\(\s*{esc_sentinel}(?:\s*(?:[,;/]|\band\b)\s*{esc_sentinel}|\s+{esc_sentinel})*\s*\)",
        "",
        cleaned,
    )
    cleaned = re.sub(rf"\s*[,;]\s*{esc_sentinel}", "", cleaned)
    cleaned = re.sub(rf"{esc_sentinel}\s*[,;]\s*", "", cleaned)
    cleaned = cleaned.replace(sentinel, "")
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"[ \t]+([.,;:!?])", r"\1", cleaned)
    cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
    cleaned = cleaned.strip()

    return cleaned, verified_citations, stripped_unverified
