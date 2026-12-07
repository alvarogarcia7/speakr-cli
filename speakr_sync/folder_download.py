"""Download every completed recording into a folder tree that mirrors the Speakr folders.

    DEST/Parent/Child/<id> - <title>.transcript.md     a recording in Parent/Child
    DEST/Unfiled/<id> - <title>.transcript.md          a recording in no folder

Every directory gets a downloads.md index with links to the recordings directly in it.
Folder names come from GET /api/v1/folders (`name`, and `parent_id` for the tree). Two folders
with the same name both get their id appended to the directory name.

Re-runs overwrite the files, except the files edited on disk. DEST/.speakr-manifest.json keeps the
SHA-256 of every file this command wrote. A file whose hash no longer matches (or that the manifest
does not know) is left alone and reported.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .api import SpeakrClient, SpeakrError
from .download import Selection, _safe_name, _tags_label, select
from .transcript import from_speakr_json, render_markdown

MANIFEST_NAME = ".speakr-manifest.json"
INDEX_NAME = "downloads.md"
UNFILED = "Unfiled"
FolderKey = tuple[str, ...]


@dataclass
class Summary:
    written: int = 0                                    # transcripts written
    failed: int = 0                                     # recordings whose transcript could not be fetched
    skipped: list[str] = field(default_factory=list)    # files left alone because they were edited on disk


def _folder_id_of(rec: dict[str, Any]) -> int | None:
    fid = rec.get("folder_id")
    if fid is None and isinstance(rec.get("folder"), dict):
        fid = rec["folder"].get("id")
    return None if fid is None else int(fid)


def _dir_name(name: str) -> str:
    cleaned = _safe_name(name)
    return "untitled" if set(cleaned) <= {"."} else cleaned  # "." and ".." would leave the destination


def folder_paths(folders: list[dict[str, Any]], recordings: list[dict[str, Any]]) -> dict[int | None, FolderKey]:
    """Directory parts for every folder id that a recording is in, plus None (no folder) -> Unfiled."""
    by_id: dict[int, dict[str, Any]] = {int(f["id"]): f for f in folders}
    for rec in recordings:  # a folder the folder list does not show: use the copy in the recording
        fid = _folder_id_of(rec)
        if fid is not None and fid not in by_id:
            copy = rec.get("folder") if isinstance(rec.get("folder"), dict) else {}
            by_id[fid] = {"id": fid, "name": copy.get("name") or f"Folder {fid}", "parent_id": None}

    names = {fid: _dir_name(str(f.get("name") or f"Folder {fid}")) for fid, f in by_id.items()}
    counts = Counter(names.values())

    def label(fid: int) -> str:
        return f"{names[fid]} - {fid}" if counts[names[fid]] > 1 else names[fid]

    def chain(fid: int, seen: tuple[int, ...]) -> FolderKey:
        parent = by_id[fid].get("parent_id")
        if parent is not None:
            parent = int(parent)
            if parent in by_id and parent not in seen and parent != fid:  # unknown or circular parent: top level
                return chain(parent, seen + (fid,)) + (label(fid),)
        return (label(fid),)

    paths: dict[int | None, FolderKey] = {fid: chain(fid, ()) for fid in by_id}
    paths[None] = (UNFILED,)
    return paths


class Manifest:
    """SHA-256 of each file this command wrote, kept in DEST/.speakr-manifest.json."""

    def __init__(self, dest: Path):
        self.path = dest / MANIFEST_NAME
        self.hashes: dict[str, str] = {}
        if self.path.exists():
            try:
                self.hashes = json.loads(self.path.read_text(encoding="utf-8"))
            except ValueError as exc:
                raise SpeakrError(f"{self.path} is not valid JSON; move it away to start the download again") from exc

    def may_overwrite(self, rel: str, target: Path) -> bool:
        if not target.exists():
            return True
        return self.hashes.get(rel) == hashlib.sha256(target.read_bytes()).hexdigest()

    def record(self, rel: str, target: Path) -> None:
        self.hashes[rel] = hashlib.sha256(target.read_bytes()).hexdigest()  # the bytes as they are on disk
        # saved after every file: a run that stops half way must not leave files the manifest does not know
        self.path.write_text(json.dumps(self.hashes, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _write(dest: Path, manifest: Manifest, summary: Summary, parts: FolderKey, name: str, text: str) -> bool:
    """Writes the file unless it was edited on disk. Returns True when it was written."""
    rel = "/".join((*parts, name))
    target = dest / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    if not manifest.may_overwrite(rel, target):
        summary.skipped.append(rel)
        return False
    target.write_text(text, encoding="utf-8")
    manifest.record(rel, target)
    return True


def _index_text(rows: list[tuple[dict[str, Any], str | None, str]], server_url: str) -> str:
    lines = [
        "# Downloads", "",
        "| Recording | Title | Tags | Date | Transcript | Result |",
        "|---|---|---|---|---|---|",
    ]
    for rec, name, result in rows:
        rid = int(rec["id"])
        title = (rec.get("title") or f"Recording {rid}").replace("|", "/")
        link = f"[{rid}]({server_url}/recordings/{rid})"
        when = rec.get("meeting_date") or rec.get("created_at") or "-"
        transcript = f"[{name}](./{name})" if name else "-"
        lines.append(f"| {link} | {title} | {_tags_label(rec)} | {when} | {transcript} | {result} |")
    return "\n".join(lines) + "\n"


def download_all_folders(client: SpeakrClient, dest: Path, server_url: str) -> Summary:
    """Write the completed recordings of every folder into `dest`, one directory per folder."""
    folders = client.folders()
    recordings = select(client, Selection(all_folders=True, status="completed"))
    paths = folder_paths(folders, recordings)

    dest.mkdir(parents=True, exist_ok=True)
    manifest = Manifest(dest)
    summary = Summary()
    rows_by_dir: dict[FolderKey, list[tuple[dict[str, Any], str | None, str]]] = {}

    for rec in recordings:
        rid = int(rec["id"])
        title = rec.get("title") or f"Recording {rid}"
        parts = paths[_folder_id_of(rec)]
        rows_by_dir.setdefault(parts, [])
        try:
            raw = client.transcript(rid)
        except SpeakrError as exc:
            summary.failed += 1
            rows_by_dir[parts].append((rec, None, f"failed: {exc}"))
            continue
        name = f"{rid} - {_safe_name(title)}.transcript.md"
        text = render_markdown(from_speakr_json(raw), title, True)
        if _write(dest, manifest, summary, parts, name, text):
            summary.written += 1
            rows_by_dir[parts].append((rec, name, "ok"))
        else:
            rows_by_dir[parts].append((rec, name, "kept: edited on disk"))

    # every directory on the way down gets an index too, even one whose recordings are all in subfolders
    all_dirs = {parts[:i] for parts in rows_by_dir for i in range(1, len(parts) + 1)}
    for parts in sorted(all_dirs):
        rows = sorted(rows_by_dir.get(parts, []), key=lambda row: int(row[0]["id"]))
        _write(dest, manifest, summary, parts, INDEX_NAME, _index_text(rows, server_url))
    return summary
