"""Trace sanitization, system-prompt SHA-256 redaction, gitleaks check, and manifests."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tarfile
from collections.abc import Iterable, Sequence
from pathlib import Path

import zstandard as zstd

SECRET_PATTERNS = (
    re.compile(r"sk-ant-[A-Za-z0-9_-]{12,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"hf_[A-Za-z0-9]{20,}"),
)

HOME_PATH_RE = re.compile(
    r"(?:/home/[A-Za-z0-9._-]+|/Users/[A-Za-z0-9._-]+|[A-Za-z]:\\Users\\[A-Za-z0-9._-]+)"
)


def sanitize_text_line(text: str, extra_tokens: Sequence[str] = ()) -> str:
    """Scrub host home directories and secret patterns from trace strings."""
    cleaned = HOME_PATH_RE.sub("<USER_HOME>", text)
    for pat in SECRET_PATTERNS:
        cleaned = pat.sub("<REDACTED_SECRET>", cleaned)
    for tok in extra_tokens:
        if tok:
            cleaned = cleaned.replace(tok, "<REDACTED_SECRET>")
    return cleaned


def redact_system_prompt(prompt: str, cli_version: str) -> str:
    """Replace vendor system prompt contents with an immutable SHA-256 marker."""
    digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    return f"<REDACTED_SYSTEM_PROMPT sha256={digest} cli_version={cli_version}>"


def sanitize_trace_events(
    raw_lines: Iterable[str],
    *,
    cli_version: str,
) -> list[str]:
    """Sanitize NDJSON trace lines, redacting system prompts and user paths/secrets."""
    out: list[str] = []
    for raw in raw_lines:
        stripped = raw.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            out.append(sanitize_text_line(stripped))
            continue

        if isinstance(obj, dict):
            if isinstance(obj.get("system_prompt"), str):
                obj["system_prompt"] = redact_system_prompt(obj["system_prompt"], cli_version)
            if obj.get("type") == "system" and isinstance(obj.get("prompt"), str):
                obj["prompt"] = redact_system_prompt(obj["prompt"], cli_version)
            serialized = json.dumps(obj, ensure_ascii=False)
            out.append(sanitize_text_line(serialized))
        else:
            out.append(sanitize_text_line(stripped))
    return out


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of a file incrementally."""
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def run_gitleaks(target_dir: Path) -> tuple[bool, str]:
    """Run gitleaks secret scan if installed on PATH."""
    exe = shutil.which("gitleaks")
    if exe is None:
        return True, "gitleaks binary not found on PATH; skipped external binary scan."
    cmd = [exe, "detect", "--no-git", "--source", str(target_dir), "--redact"]
    cfg = target_dir / ".gitleaks.toml"
    if cfg.is_file():
        cmd.extend(["--config", str(cfg)])
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return proc.returncode == 0, (proc.stdout + "\n" + proc.stderr).strip()


def package_traces_archive(source_dir: Path, archive_path: Path) -> tuple[str, int]:
    """Bundle sanitized trace files into a deterministic .tar.zst archive outside git."""
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in source_dir.rglob("*") if p.is_file())
    cctx = zstd.ZstdCompressor(level=3)
    with (
        archive_path.open("wb") as raw_out,
        cctx.stream_writer(raw_out) as zst_out,
        tarfile.open(fileobj=zst_out, mode="w") as tar,
    ):
        for file_path in files:
            rel = file_path.relative_to(source_dir).as_posix()
            info = tar.gettarinfo(file_path, arcname=rel)
            info.mtime = 0
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            with file_path.open("rb") as f_in:
                tar.addfile(info, f_in)
    return sha256_file(archive_path), archive_path.stat().st_size


def write_traces_manifest(
    manifest_path: Path,
    entries: Sequence[dict[str, object]],
) -> None:
    """Write deterministic traces.manifest.json checksum manifest."""
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": "traces.v1",
        "artifacts": sorted(entries, key=lambda e: str(e.get("name", ""))),
    }
    manifest_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def verify_traces_manifest(manifest_path: Path, archive_dir: Path) -> list[str]:
    """Verify local downloaded trace archives against committed SHA-256 digests."""
    if not manifest_path.is_file():
        return [f"Missing manifest: {manifest_path}"]
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    errors: list[str] = []
    for entry in data.get("artifacts", []):
        name = str(entry["name"])
        expected_sha = str(entry["sha256"])
        target = archive_dir / name
        if not target.is_file():
            errors.append(f"Missing trace archive: {target}")
            continue
        actual_sha = sha256_file(target)
        if actual_sha != expected_sha:
            errors.append(f"SHA-256 mismatch for {name}: expected {expected_sha}, got {actual_sha}")
    return errors
