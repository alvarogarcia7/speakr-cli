# speakr-sync

Client for a Speakr server. The server itself (Docker Compose, Caddy, Authelia, WhisperX) lives in the separate `speakr-deployment` repository.

Command line client for the Speakr server in this repo. It sends new audio and video files from
local folders to Speakr, waits for the transcription, and writes Markdown next to the audio.

## Install

Needs [uv](https://docs.astral.sh/uv/) and Python 3.10 or newer. uv creates the virtual environment.

```bash
cd speakr-sync
make install        # creates .venv with uv and installs speakr-sync with the test tools
. .venv/bin/activate  # optional: makes `speakr-sync` available directly
```

Without make: `uv venv .venv && uv pip install --python .venv/bin/python -e ".[test]"`.

Every task in the Makefile runs from `.venv` (`make help` lists them): `make check`, `make run`,
`make watch`, `make status`, `make rerender`, `make download`, `make test`, `make build`, `make clean`.

## Set up

1. Global config (servers, folders, refresh rate):
   ```bash
   speakr-sync init-config            # writes ~/.config/speakr-sync/config.yaml
   ```
   Set `server.url` to the `PUBLIC_URL` from the server's `.env`. For the local CA, copy
   `caddy/certs/ca.crt` from the server (the deployment repository, `speakr-deployment`) and set `server.ca_bundle`.
2. Create a Speakr API token in Speakr (API tokens page) and export it:
   ```bash
   export SPEAKR_API_TOKEN=...      # name set by server.api_token_env
   ```
3. Each watched folder needs its own config:
   ```bash
   speakr-sync init-folder ~/Recordings/Meetings   # writes .speakr-sync.yaml in the folder
   ```
   Add the folder to `folders:` in the global config.
4. Check the login and the configs:
   ```bash
   SPEAKR_PASSWORD=... speakr-sync check
   ```
   `SPEAKR_PASSWORD` is the Authelia password (the one from `make password` on the server).
   If it is not set, the command asks for it on a terminal. Unattended runs need the variable.

## Commands

| Command | What it does |
|---|---|
| `speakr-sync check` | Logs in, checks the API token, validates every folder config |
| `speakr-sync run` | Sends new files once, then waits for their transcripts (up to `wait_minutes`) |
| `speakr-sync run --no-wait` | Sends new files and exits; a later `run` or `watch` fetches the results |
| `speakr-sync watch` | Repeats every `refresh_seconds`: sends new files, fetches finished transcripts |
| `speakr-sync status` | Lists every file the client knows, its status and its report |
| `speakr-sync rerender` | Rebuilds the transcripts from the stored JSON with the current `transforms` (no server needed) |
| `speakr-sync retranscribe FILE…` | Asks Speakr to transcribe finished files again with the folder's current settings, waits, rewrites the outputs. `--all` for every finished file |
| `speakr-sync download-all-folders --dest DIR` | Downloads every completed recording into `DIR/Parent/Child/` folders that mirror the Speakr folders (`Unfiled/` for recordings in no folder). Each folder gets a `downloads.md` index. Files edited on disk are not overwritten. `make download-all-folders DEST=DIR` runs it |

Add `--config FILE` to use another global config, and `-v` for debug messages.

## Login

The server puts Authelia in front of Speakr. The client:

1. posts the username and password to `/authelia/api/firstfactor` and keeps the session cookie;
2. sends the Speakr API token as `Authorization: Bearer ...` on every API call.

If the Authelia session expires (12 hours, or 1 hour without activity), the client logs in again
once and retries. Passwords are never written to disk.

## Folder config (`.speakr-sync.yaml`)

```yaml
language: en              # ISO 639-1; empty = auto-detect
transcription_model:      # empty = server default
hotwords: ""
initial_prompt: ""
min_speakers:
max_speakers:
attributes:               # Speakr upload fields: title, participants, notes, folder_id, tag_ids, meeting_date
  participants: "Alice, Bob"
extensions: [.mp3, .m4a, .wav]
output_dir: transcripts   # relative to the folder
show_timestamps: true
apple_transcript: false   # true: add the Apple Voice Memos transcript to .transcript.md
transforms:
  - drop_speakers_if_single
```

Unknown keys are errors, so a typo is reported instead of ignored.

## Files are sent once

Each file is identified by the SHA-256 of its content, stored in the state file
(`state_file`, default `~/.local/state/speakr-sync/state.sqlite3`). A renamed or copied file is
not sent again. Files that are still being copied are skipped until they are `settle_seconds`
old. Upload errors are retried on the next run; the upload carries the SHA-256 as
`idempotency_key`, so the server does not create a second recording for the same file. A job the
server reports as failed is not retried: remove its row from the state file to retry it.

## Edits made in Speakr

Open a finished recording in Speakr, edit the transcript (fix text, rename speakers), and the next
`run` or `watch` pass rewrites its `.transcript.md`, `.job.md` and raw JSON. It uses Speakr's change
feed (`GET /api/v1/recordings/changes`) with a cursor kept in the state file, so it only fetches
recordings that changed. Edits never cause a new upload. Recordings deleted on the server are marked
`removed` in the state file, and their local files are kept and not sent again.

## Download only

`speakr-sync download` fetches transcripts from Speakr and writes them to a folder. It doesn't upload,
process, sync, or read the state file, so it can't change what the other commands have sent.

Selecting recordings uses the names of the Speakr API:

| Flag | Meaning |
|---|---|
| `--folder-id ID` | recordings in one folder; `none` for recordings in no folder |
| `--include-children` | with `--folder-id`: also recordings in its subfolders |
| `--all-folders` | recordings in every folder |
| `--tag-id ID` | recordings with this tag; repeat to take any of several tags |
| `--status` | `completed` (default), `all`, `pending`, `processing`, `failed` |
| `--date-from`, `--date-to`, `--date-field` | `created_at` (default) or `meeting_date` |
| `--dest DIR` | where to write (default `./speakr-downloads`) |

```bash
speakr-sync download --folder-id 3
speakr-sync download --all-folders --dest ~/Downloads/speakr
speakr-sync download --tag-id 1 --tag-id 2
```

**Job folders.** A job is a folder whose `.speakr-sync.yaml` has a `download:` section. Run it again
later without repeating the flags:

```yaml
download:
  tag_ids: [1]
  status: completed
  destination: exports   # relative to the job folder; default: downloads
```

```bash
speakr-sync download --job ~/Jobs/weekly
speakr-sync download --job ~/Jobs/weekly --tag-id 2   # a flag replaces the job's value for that key
```

From the repo root, `make cli-download JOB=~/Jobs/weekly` or
`make cli-download DOWNLOAD_ARGS="--folder-id 3"` does the same. Credentials come from the same
place as the other commands: `SPEAKR_API_TOKEN` and `SPEAKR_PASSWORD` (or the prompt).

Each run writes `<id> - <title>.transcript.md` (with the folder's transforms, for a job), the raw JSON
in `raw/<id>.json`, and `downloads.md`, an index with a link to each recording on the server. Running
again overwrites the files of the same recordings.

## Output

For every file, in `output_dir` next to the audio:

- `<name>.job.md`: a report with the job link (`/recordings/<id>` on the server), a clickable link
  to the local file, processing date, upload date, status, audio duration, language, speakers,
  participants, transforms applied, transcript and raw JSON links, and the SHA-256.
- `<name>.transcript.md`: the transcript after the transforms, one line per segment:
  `[00:01:23] **Alice:** text`.
- `raw/<name>.json`: the transcript as Speakr returned it. `rerender` uses this file.
- `<name>.log.md`: what happened to this file, one line per step: sent (with the Speakr recording id), each
  status change, the transcript download, edits and deletions on the server, retranscription, and the
  Apple Voice Memos transcript (whether it was included, and what was found in the file).

## Apple Voice Memos transcript

When `apple_transcript: true`, `.transcript.md` gets a second section, "Apple Voice Memos transcript", after the
Speakr one. It holds the transcript that Voice Memos generated, read from the `.m4a` file itself (a `tsrp` atom with JSON, reverse engineered from sample
files; Apple does not document it). Use it to compare with the Speakr transcript. A file without one
shows a note instead.

## Transforms

Transforms edit the transcript before it is written. They run in the order listed in the folder
config. Built-in:

| Name | Options | Effect |
|---|---|---|
| `drop_speakers_if_single` | | One speaker in the recording: remove the speaker name from every line |
| `rename_speakers` | `map` | Rename speakers, by raw label (`SPEAKER_00`) or current name |
| `merge_consecutive` | | Join neighbouring segments of the same speaker |
| `drop_empty` | | Remove segments with no text |
| `replace` | `rules: [{pattern, replacement, regex}]` | Find and replace in the text |

To add one, write a function in `speakr_sync/transforms.py` with the `@transform("name")`
decorator. It takes a `Transcript` and returns a new one.

## Tests

```bash
make test
```

The end-to-end tests run against a fake Authelia and Speakr server, not a real deployment.

## Assumptions to check on the first real run

The Speakr endpoints come from the Speakr API v1 reference (`POST /api/v1/recordings/upload`,
`GET /api/v1/recordings/{id}/status`, `/transcript?format=json`, `/recordings/{id}`). Not checked
against a live server here. The client assumes:

- the upload answer has an `id` field, and statuses are `COMPLETED` or `FAILED`/`ERROR`;
- Speakr accepts the Bearer token behind the Authelia forward-auth check (the request also
  carries the Authelia session cookie);
- the Authelia 4.38 endpoints `firstfactor` and `state` exist under `/authelia/api/`.

`speakr-sync check` tests the login and the token. `run --no-wait` on one small file is the
quickest test of the whole path.
