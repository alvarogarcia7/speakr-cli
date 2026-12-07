import pytest

from conftest import PASSWORD, TOKEN, FakeServer, default_library
from speakr_sync.cli import main
from speakr_sync.folder_download import folder_paths


def make_config(tmp_path, url):
    config = tmp_path / "config.yaml"
    config.write_text(
        f"server:\n  url: {url}\n  username: admin\nstate_file: {tmp_path / 'state.sqlite3'}\n", encoding="utf-8")
    return config


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("SPEAKR_PASSWORD", PASSWORD)
    monkeypatch.setenv("SPEAKR_API_TOKEN", TOKEN)


def nested_library():
    """The default library plus a recording in Work/Meetings and one in Work/Client Calls (id 6)."""
    return default_library() + [
        {"id": 11, "title": "Standup", "status": "COMPLETED", "folder_id": 5, "tag_ids": [1]},
        {"id": 12, "title": "Old call", "status": "COMPLETED", "folder_id": 6, "tag_ids": [2]},
    ]


def run(tmp_path, url, dest, extra=()):
    return main(["--config", str(make_config(tmp_path, url)), "download-all-folders", "--dest", str(dest), *extra])


# --- folder paths (no server) ---------------------------------------------------------------

def test_folder_paths_follow_the_parent_chain_and_append_ids_to_duplicate_names():
    folders = [
        {"id": 3, "name": "Work", "parent_id": None},
        {"id": 4, "name": "Client Calls", "parent_id": None},
        {"id": 5, "name": "Meetings", "parent_id": 3},
        {"id": 6, "name": "Client Calls", "parent_id": 3},
    ]
    paths = folder_paths(folders, [])
    assert paths[3] == ("Work",)
    assert paths[5] == ("Work", "Meetings")
    assert paths[4] == ("Client Calls - 4",)
    assert paths[6] == ("Work", "Client Calls - 6")
    assert paths[None] == ("Unfiled",)


def test_folder_paths_survive_bad_parents_and_names():
    folders = [
        {"id": 1, "name": "A", "parent_id": 2},
        {"id": 2, "name": "B", "parent_id": 1},  # a cycle: both end up at the top
        {"id": 7, "name": "C", "parent_id": 99},  # parent not in the list: top level
        {"id": 8, "name": "..", "parent_id": None},  # must not leave the destination
    ]
    paths = folder_paths(folders, [{"id": 1, "folder_id": 42, "folder": {"id": 42, "name": "Ghost"}}])
    assert paths[7] == ("C",)
    assert paths[8] == ("untitled",)
    assert paths[42] == ("Ghost",)  # a folder only the recording knows about
    assert set(paths[1]) <= {"A", "B"} and set(paths[2]) <= {"A", "B"}


# --- the command, against the fake server ---------------------------------------------------

def test_tree_mirrors_the_speakr_folders(tmp_path, fake_server, env):
    FakeServer.library = nested_library()
    out = tmp_path / "tree"
    assert run(tmp_path, fake_server, out) == 0

    transcripts = sorted(str(p.relative_to(out)) for p in out.rglob("*.transcript.md"))
    assert transcripts == [
        "Client Calls - 4/8 - Client call.transcript.md",
        "Unfiled/9 - Loose memo.transcript.md",
        "Work/7 - Team sync.transcript.md",
        "Work/Client Calls - 6/12 - Old call.transcript.md",
        "Work/Meetings/11 - Standup.transcript.md",
    ]  # 10 is still processing: not downloaded

    indexes = sorted(str(p.parent.relative_to(out)) for p in out.rglob("downloads.md"))
    assert indexes == ["Client Calls - 4", "Unfiled", "Work", "Work/Client Calls - 6", "Work/Meetings"]
    work = (out / "Work" / "downloads.md").read_text(encoding="utf-8")
    assert f"[7]({fake_server}/recordings/7)" in work and "Standup" not in work  # only its own recordings
    assert "Standup" in (out / "Work" / "Meetings" / "downloads.md").read_text(encoding="utf-8")
    assert "[7 - Team sync.transcript.md](./7 - Team sync.transcript.md)" in work  # relative link in its folder
    assert "Text of recording 9" in (out / "Unfiled" / "9 - Loose memo.transcript.md").read_text(encoding="utf-8")


def test_rerun_overwrites_unchanged_files_and_skips_the_edited_one(tmp_path, fake_server, env, capsys):
    FakeServer.library = nested_library()
    out = tmp_path / "tree"
    assert run(tmp_path, fake_server, out) == 0
    capsys.readouterr()

    # an unchanged file is overwritten with what the server now says
    FakeServer.transcript_text = ["Second version"]
    assert run(tmp_path, fake_server, out) == 0
    assert "Second version" in (out / "Work" / "7 - Team sync.transcript.md").read_text(encoding="utf-8")
    assert "skipped" not in capsys.readouterr().out

    # an edited file is kept and reported; the others are still written
    edited = out / "Work" / "7 - Team sync.transcript.md"
    edited.write_text("my own notes\n", encoding="utf-8")
    FakeServer.transcript_text = ["Third version"]
    assert run(tmp_path, fake_server, out) == 0
    assert edited.read_text(encoding="utf-8") == "my own notes\n"
    out_text = capsys.readouterr().out
    assert "wrote 4 transcript(s)" in out_text  # 5 completed, one kept
    assert "skipped (edited on disk, not overwritten): Work/7 - Team sync.transcript.md" in out_text
    assert "kept: edited on disk" in (out / "Work" / "downloads.md").read_text(encoding="utf-8")
    assert (out / "Unfiled" / "9 - Loose memo.transcript.md").is_file()


def test_a_file_the_command_did_not_write_is_not_overwritten(tmp_path, fake_server, env, capsys):
    FakeServer.library = nested_library()
    out = tmp_path / "tree"
    (out / "Unfiled").mkdir(parents=True)
    (out / "Unfiled" / "9 - Loose memo.transcript.md").write_text("written by hand\n", encoding="utf-8")
    assert run(tmp_path, fake_server, out) == 0
    assert (out / "Unfiled" / "9 - Loose memo.transcript.md").read_text(encoding="utf-8") == "written by hand\n"
    assert "skipped" in capsys.readouterr().out


def test_failed_transcript_is_counted_and_listed(tmp_path, fake_server, env, capsys):
    FakeServer.library = nested_library() + [
        {"id": 13, "title": "Broken", "status": "COMPLETED", "folder_id": None, "tag_ids": [1]}]
    FakeServer.broken = {13}
    out = tmp_path / "tree"
    assert run(tmp_path, fake_server, out) == 1
    assert not (out / "Unfiled" / "13 - Broken.transcript.md").exists()
    assert "failed" in (out / "Unfiled" / "downloads.md").read_text(encoding="utf-8")
    assert "could not be downloaded" in capsys.readouterr().err
