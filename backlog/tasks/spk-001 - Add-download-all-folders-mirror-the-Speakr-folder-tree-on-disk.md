---
id: SPK-001
title: 'Add download-all-folders: mirror the Speakr folder tree on disk'
status: Done
assignee: []
created_date: '2026-12-07T10:49:00Z'
labels: []
dependencies: []
ordinal: 1000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Implements https://github.com/alvarogarcia7/speakr-cli/issues/1: download every completed recording into a nested folder tree that mirrors the Speakr folders.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 A run over a test instance with nested folders writes the expected tree
- [ ] #2 A second run overwrites unchanged files and skips an edited one, with a message
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 make test passes
- [ ] #2 make build passes
<!-- DOD:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Added speakr-sync download-all-folders --dest DIR (make download-all-folders DEST=DIR). Folder tree from GET /api/v1/folders (name, parent_id); Unfiled/ for no folder; downloads.md per directory; duplicate folder names get the id appended; DEST/.speakr-manifest.json keeps SHA-256 per written file and skips edited ones. Tests in tests/test_folder_download.py; make test and make build pass.
<!-- SECTION:FINAL_SUMMARY:END -->
