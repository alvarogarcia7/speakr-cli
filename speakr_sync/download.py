"""Download Speakr transcripts for a selection of recordings. Nothing else: no upload, no
state file, no job polling, no change feed.

Selection uses the names of the Speakr API (GET /api/v1/recordings):
  folder_id         a folder id, or "none" for recordings in no folder
  all_folders       true: recordings in every folder (no folder filter)
  tag_ids           a list of tag ids; a recording with any of them is selected
  include_children  with folder_id: also recordings in its subfolders
  status            all | pending | processing | completed | failed (default: completed)
  date_from, date_to, date_field   ISO dates; date_field is created_at or meeting_date
  destination       where the files go, relative to the job folder (job runs only)

A job folder is a folder whose .speakr-sync.yaml has a `download:` section with these keys.
Flags given on the command line replace the same keys of the job section.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import transforms
from .api import SpeakrClient, SpeakrError
from .transcript import from_speakr_json, render_markdown

STATUSES = {"all", "pending", "processing", "completed", "failed"}
DATE_FIELDS = {"created_at", "meeting_date"}
ALLOWED = {
    "folder_id", "all_folders", "tag_ids", "include_children", "status",
    "date_from", "date_to", "date_field", "destination",
}


class SelectionError(Exception):
    pass


@dataclass
class Selection:
    folder_id: int | str | None = None
    all_folders: bool = False
    tag_ids: list[int] = field(default_factory=list)
    include_children: bool = False
    status: str = "completed"
    date_from: str | None = None
    date_to: str | None = None
    date_field: str = "created_at"
    destination: str | None = None


def selection_from_mapping(data: dict[str, Any], where: str = "download") -> Selection:
    unknown = set(data) - ALLOWED
    if unknown:
        raise SelectionError(f"{where}: unknown key(s) {', '.join(sorted(unknown))}")
    folder_id = data.get("folder_id")
    if folder_id is not None and folder_id != "none":
        if isinstance(folder_id, bool) or not isinstance(folder_id, int):
            raise SelectionError(f"{where}: folder_id must be an integer or \"none\"")
    tags = data.get("tag_ids") or []
    if not isinstance(tags, list) or not all(isinstance(t, int) and not isinstance(t, bool) for t in tags):
        raise SelectionError(f"{where}: tag_ids must be a list of integers")
    status = data.get("status") or "completed"
    if status not in STATUSES:
        raise SelectionError(f"{where}: status must be one of {', '.join(sorted(STATUSES))}")
    date_field = data.get("date_field") or "created_at"
    if date_field not in DATE_FIELDS:
        raise SelectionError(f"{where}: date_field must be created_at or meeting_date")
    selection = Selection(
        folder_id=folder_id,
        all_folders=bool(data.get("all_folders", False)),
        tag_ids=list(tags),
        include_children=bool(data.get("include_children", False)),
        status=status,
        date_from=data.get("date_from") or None,
        date_to=data.get("date_to") or None,
        date_field=date_field,
        destination=data.get("destination") or None,
    )
    if selection.folder_id is None and not selection.all_folders and not selection.tag_ids:
        raise SelectionError(
            f"{where}: nothing selected. Give a folder (folder_id), all_folders: true, or tag_ids"
        )
    if selection.folder_id is not None and selection.all_folders:
        raise SelectionError(f"{where}: folder_id and all_folders cannot both be set")
    if selection.include_children and not isinstance(selection.folder_id, int):
        raise SelectionError(f"{where}: include_children needs an integer folder_id")
    return selection


def select(client: SpeakrClient, selection: Selection) -> list[dict[str, Any]]:
    """Recordings matching the selection. Tags are asked one at a time (the API takes one tag_id),
    and the results are joined by recording id."""
    base: dict[str, Any] = {"status": selection.status}
    if selection.folder_id is not None:
        base["folder_id"] = selection.folder_id
        if selection.include_children:
            base["include_children"] = "true"
    if selection.date_from:
        base["date_from"] = selection.date_from
    if selection.date_to:
        base["date_to"] = selection.date_to
    if selection.date_from or selection.date_to:
        base["date_field"] = selection.date_field

    found: dict[int, dict[str, Any]] = {}
    for tag in selection.tag_ids or [None]:
        params = dict(base) if tag is None else {**base, "tag_id": tag}
        for rec in client.list_recordings(params):
            found.setdefault(int(rec["id"]), rec)
    return [found[key] for key in sorted(found)]


def _safe_name(text: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", text).strip()
    return (cleaned or "untitled")[:80]


def _folder_label(rec: dict[str, Any]) -> str:
    folder = rec.get("folder")
    return folder.get("name") if isinstance(folder, dict) and folder.get("name") else "-"


def _tags_label(rec: dict[str, Any]) -> str:
    return ", ".join(t.get("name", str(t.get("id"))) for t in rec.get("tags") or []) or "-"


def download(
    client: SpeakrClient,
    selection: Selection,
    dest: Path,
    server_url: str,
    transform_specs: list | None = None,
    show_timestamps: bool = True,
) -> tuple[int, int]:
    """Write the transcripts of the selected recordings into `dest`. Returns (written, failed)."""
    rows = select(client, selection)
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "raw").mkdir(exist_ok=True)
    index_rows = []
    written = failed = 0
    for rec in rows:
        rid = int(rec["id"])
        title = rec.get("title") or f"Recording {rid}"
        try:
            raw = client.transcript(rid)
        except SpeakrError as exc:
            failed += 1
            index_rows.append((rec, None, f"failed: {exc}"))
            continue
        (dest / "raw" / f"{rid}.json").write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        text = transforms.apply(from_speakr_json(raw), transform_specs or [])
        name = f"{rid} - {_safe_name(title)}.transcript.md"
        (dest / name).write_text(render_markdown(text, title, show_timestamps), encoding="utf-8")
        index_rows.append((rec, name, "ok"))
        written += 1

    lines = [
        "# Downloads", "",
        f"Selection: {json.dumps(selection.__dict__, ensure_ascii=False, default=str)}", "",
        "| Recording | Title | Folder | Tags | Date | Transcript | Result |",
        "|---|---|---|---|---|---|---|",
    ]
    for rec, name, result in index_rows:
        rid = int(rec["id"])
        title = (rec.get("title") or f"Recording {rid}").replace("|", "/")
        link = f"[{rid}]({server_url}/recordings/{rid})"
        when = rec.get("meeting_date") or rec.get("created_at") or "-"
        transcript = f"[{name}](./{name})" if name else "-"
        lines.append(f"| {link} | {title} | {_folder_label(rec)} | {_tags_label(rec)} | {when} | {transcript} | {result} |")
    (dest / "downloads.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return written, failed
