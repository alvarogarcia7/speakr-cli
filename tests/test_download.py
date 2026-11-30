import json

import pytest

from conftest import PASSWORD, TOKEN, FakeServer
from speakr_sync.cli import main
from speakr_sync.download import SelectionError, selection_from_mapping


def make_config(tmp_path, url):
    config = tmp_path / "config.yaml"
    config.write_text(
        f"server:\n  url: {url}\n  username: admin\nstate_file: {tmp_path / 'state.sqlite3'}\n", encoding="utf-8")
    return config


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("SPEAKR_PASSWORD", PASSWORD)
    monkeypatch.setenv("SPEAKR_API_TOKEN", TOKEN)


def downloaded(out):
    return sorted(p.name for p in out.glob("*.transcript.md"))


# --- selection rules (no server) -----------------------------------------------------------

def test_selection_accepts_folder_all_and_tags():
    assert selection_from_mapping({"folder_id": 3}).folder_id == 3
    assert selection_from_mapping({"folder_id": "none"}).folder_id == "none"
    assert selection_from_mapping({"all_folders": True}).all_folders
    assert selection_from_mapping({"tag_ids": [1, 2]}).tag_ids == [1, 2]


@pytest.mark.parametrize("data, message", [
    ({}, "nothing selected"),
    ({"folder_id": 3, "all_folders": True}, "cannot both be set"),
    ({"folder_id": "work"}, "integer or"),
    ({"tag_ids": ["one"]}, "list of integers"),
    ({"tag_ids": [1], "status": "done"}, "status must be"),
    ({"tag_ids": [1], "date_field": "day"}, "date_field must be"),
    ({"tag_ids": [1], "colour": "red"}, "unknown key"),
    ({"include_children": True, "tag_ids": [1]}, "include_children needs"),
])
def test_selection_rejects_bad_input(data, message):
    with pytest.raises(SelectionError, match=message):
        selection_from_mapping(data)


# --- the command, against the fake server --------------------------------------------------

def test_one_folder_downloads_only_that_folder(tmp_path, fake_server, env):
    config = make_config(tmp_path, fake_server)
    out = tmp_path / "out"
    assert main(["--config", str(config), "download", "--folder-id", "3", "--dest", str(out)]) == 0
    assert downloaded(out) == ["7 - Team sync.transcript.md"]  # 10 is still processing: not completed
    index = (out / "downloads.md").read_text(encoding="utf-8")
    assert f"[7]({fake_server}/recordings/7)" in index and "Client call" not in index
    # download only: nothing uploaded, no state file, no per-file log
    assert FakeServer.uploads == []
    assert not (tmp_path / "state.sqlite3").exists()
    assert not list(out.glob("*.log.md"))


def test_all_folders_downloads_every_completed_recording(tmp_path, fake_server, env):
    config = make_config(tmp_path, fake_server)
    out = tmp_path / "out"
    assert main(["--config", str(config), "download", "--all-folders", "--dest", str(out)]) == 0
    assert downloaded(out) == ["7 - Team sync.transcript.md", "8 - Client call.transcript.md",
                               "9 - Loose memo.transcript.md"]
    out_all = tmp_path / "all"
    assert main(["--config", str(config), "download", "--all-folders", "--status", "all",
                 "--dest", str(out_all)]) == 0
    assert "10 - Still running.transcript.md" in downloaded(out_all)


def test_tag_filter_and_several_tags(tmp_path, fake_server, env):
    config = make_config(tmp_path, fake_server)
    out = tmp_path / "tag1"
    assert main(["--config", str(config), "download", "--tag-id", "1", "--dest", str(out)]) == 0
    assert downloaded(out) == ["7 - Team sync.transcript.md", "9 - Loose memo.transcript.md"]
    out2 = tmp_path / "tags"
    assert main(["--config", str(config), "download", "--tag-id", "1", "--tag-id", "2",
                 "--dest", str(out2)]) == 0
    assert downloaded(out2) == ["7 - Team sync.transcript.md", "8 - Client call.transcript.md",
                                "9 - Loose memo.transcript.md"]  # each recording once


def test_job_folder_configuration_is_used(tmp_path, fake_server, env):
    config = make_config(tmp_path, fake_server)
    job = tmp_path / "weekly-job"
    job.mkdir()
    (job / ".speakr-sync.yaml").write_text(
        "download:\n  tag_ids: [2]\n  destination: exports\n"
        "transforms:\n  - drop_speakers_if_single\n", encoding="utf-8")
    assert main(["--config", str(config), "download", "--job", str(job)]) == 0
    out = job / "exports"
    assert downloaded(out) == ["8 - Client call.transcript.md"]
    text = (out / "8 - Client call.transcript.md").read_text(encoding="utf-8")
    assert "Text of recording 8" in text and "**Alice:**" not in text  # the job's transform applied

    # a flag on the command line replaces the job's selection for that key
    assert main(["--config", str(config), "download", "--job", str(job), "--tag-id", "1"]) == 0
    assert downloaded(out) == ["7 - Team sync.transcript.md", "8 - Client call.transcript.md",
                               "9 - Loose memo.transcript.md"]  # the new files are added alongside


def test_job_folder_with_no_selection_is_an_error(tmp_path, fake_server, env, capsys):
    config = make_config(tmp_path, fake_server)
    job = tmp_path / "empty-job"
    job.mkdir()
    (job / ".speakr-sync.yaml").write_text("language: en\n", encoding="utf-8")
    assert main(["--config", str(config), "download", "--job", str(job)]) == 1
    assert "nothing selected" in capsys.readouterr().err


def test_folder_and_all_folders_on_the_command_line_conflict(tmp_path, fake_server, env, capsys):
    config = make_config(tmp_path, fake_server)
    assert main(["--config", str(config), "download", "--folder-id", "3", "--all-folders"]) == 1
    assert "cannot both be set" in capsys.readouterr().err


def test_missing_token_is_reported(tmp_path, fake_server, env, monkeypatch, capsys):
    monkeypatch.delenv("SPEAKR_API_TOKEN")
    config = make_config(tmp_path, fake_server)
    assert main(["--config", str(config), "download", "--all-folders"]) == 1
    assert "no Speakr API token" in capsys.readouterr().err
