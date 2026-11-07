# Kickoff Prompt: Saved History

Last Updated: 11-07-26 14:32 · Revision 1.1

Paste everything below the line into a new Claude Code session rooted in this repository on the Linux machine. Start it only when no other session is committing in this working directory. The work touches `snapmock/core/command_stack.py`, every file under `snapmock/commands/`, `snapmock/io/project_serializer.py`, `snapmock/library/manager.py` and `snapmock/main_window.py`, which every other session touches too.

This prompt exists because Doug asked on 11-07-26 for every change to be stored, so that undo and redo survive closing and copying a file. Five decisions were taken that day, and the Saved History PRD was written and approved as written. This session builds that PRD.

---

Operating mode: DETAIL

Read the project `CLAUDE.md` at the repository root. No other repository is involved in this session. Every reply opens with the local time from `date`, as the global guidance says.

## Task

Build the Saved History PRD (`PRDs/SnapMock-Saved-History-PRD.html`, version 1.0, approved 11-07-26) in full. Every change is recorded in a SQLite database. While a document is open, the database is a working copy in the application data folder. Every write of a `.smk` file packs it into the archive as `history/history.db`, stored uncompressed. Undo and redo then work after the file is closed, reopened or copied. The first release also includes:

- the history panel with selective undo;
- the history indicator;
- File > Clear History;
- the Include History checkbox on Save As;
- the flatten and erase warning;
- crash recovery;
- pruning.

The PRD is binding, including the draft answers to its Section 11 questions, which Doug adopted. Technical Architecture PRD 1.81 (`PRDs/SnapMock-Technical-Architecture-PRD.html`) is binding too:

- Section 4.1: `document_id` and `history_format_version`.
- New Section 4.5: the saved history model and its rules for other subsystems.
- Section 10: the `snapmock/history/` package with its seven modules, `snapmock/ui/history_panel.py`, and `tests/test_history/`.

Code lands only in the modules Section 10 names. A module the work needs that Section 10 does not name is a stop: raise it with Doug before creating it. Two placements are settled here so that they are not stops:

- **Pruning** (PRD Section 6) lands in `history/store.py`, which Section 10 describes as owning the working copy.
- **The application data folder** is resolved in `history/store.py` with `QStandardPaths`. Tests redirect it through a new `tests/conftest.py` fixture that points it at `tmp_path`.

## Read first, in this order

1. `PRDs/SnapMock-Saved-History-PRD.html`, all of it. Section 1.4 restates the five decisions; Section 1.5 defines every term this prompt uses.
2. `PRDs/SnapMock-Technical-Architecture-PRD.html`: Sections 3.3 (the command stack), 4.1, 4.5, 8 (performance) and 10. Read the change log rows for 1.81 and 1.80.
3. `snapmock/core/command_stack.py`, all of it:
   - `BaseCommand`, with `merge_id`, `merge_with` and `discard`;
   - `CommandStack.push`, which merges into the top command, truncates the redo history and enforces the limit;
   - `undo`, `redo`, `clear`, `mark_clean` and `set_limit`.
4. Every command class under `snapmock/commands/`: 47 classes in 23 files. Read the names and the objects each one changes; each needs `touched_objects()`. Look hardest at:
   - `macro_command.py`;
   - `merge_commands.py`: `MergeLayersCommand`, which is Flatten All, Merge Down and Merge Visible;
   - `raster_commands.py`: `CropCanvasCommand`, `RasterCutCommand`, `ResizeCanvasCommand`, `ResizeImageCommand`;
   - `canvas_transform_commands.py`;
   - `group_commands.py`;
   - `layer_commands.py`;
   - `guide_commands.py`.
5. Item serialization:
   - `snapmock/items/base_item.py`: `serialize`, `deserialize`, `clone` and `item_id` (a uuid4 hex).
   - `snapmock/items/raster_region_item.py`: `_encoded_png` inlines the raster as base64 PNG. Section 3.5's image tiles replace this inside object states only, never in `items.json`.
   - `snapmock/items/blur_item.py`: `serialize` and `mask_side_file`.
   - `snapmock/items/group_item.py`: `serialize` carries the members.
6. `snapmock/io/project_serializer.py`:
   - `save_project`: the manifest, `layers.json`, `items.json`, side files, the thumbnail, and the write to a temporary file followed by a rename.
   - `load_project` at about line 304. It reads entries by name only; this is the compatibility the PRD's Section 3.6 relies on.
   - `update_library_metadata` at about line 204. It recompresses every entry it copies, and must keep each entry's own compression.
7. `snapmock/library/manager.py`:
   - the write-back timer, 300 milliseconds (`LIBRARY_WRITE_BACK_DELAY_MS`);
   - `write_back` and `flush`;
   - `import_file` and `copy_files`, which copy `.smk` files whole.

   Also read `snapmock/library/render.py`: `export_file`, and how the SnapMock Project format reaches `export_scene` with `source_file`.
8. `snapmock/main_window.py`:
   - `_file_save`, `_file_save_as`, `_save_copy_to` and `_save_to` (about lines 2195 to 2265);
   - `_autosave` (about line 4498);
   - `_open_project` (about line 2157);
   - `_layer_flatten` and `_merge` (about lines 3525 to 3600);
   - the View menu's panel toggles (about line 1072);
   - the dock widgets (about line 361);
   - the close and unsaved-changes flow.
9. `snapmock/ui/status_bar.py` (the six zones of General UI PRD Section 9), `snapmock/ui/layer_panel.py` (the dock panel pattern to follow), `snapmock/ui/preferences_dialog.py` (the Performance category and the "Undo history limit" row), `snapmock/config/settings.py` and `snapmock/config/constants.py`.
10. `tests/conftest.py`, especially the isolated settings fixture, the close-prompt bypass and `unmet_messages`. Then `tests/test_command_stack.py`, `tests/test_io/` and `tests/test_library_manager.py`; read the test names to know what each area already asserts.

Do not write anything until all ten are read.

## Starting state, as of commit 2920b45 on 11-07-26

Check every item below at the start, and report any difference before step 1.

- Nothing in the code records history. The command stack holds at most `UNDO_LIMIT` commands (200, adjustable in Preferences > Performance), in memory only.
- The two PRDs above are committed (77bb743), and the working tree is clean.
- The suite is expected to pass with ruff and mypy strict clean, once the two environmental tests are deselected (see the suite command below). Run it once at the start and record the counts in the notes.
- The `*.snagx` sample files are git-ignored. Any test that uses them must skip when they are absent.

## Steps, one commit each, with the stopping points marked

A stopping point is where work pauses for Doug's go-ahead. Between two stopping points, work proceeds without asking.

1. **Notes and starting state.** Create `docs/Saved-History-Implementation.md`, in the shape of `docs/Freehand-Remainder-Implementation.md`: revision control, a phase table and a decisions section. Record the starting state as verified. **Stop.**
2. **The store.** Build `history/records.py`, `history/tiles.py` and `history/store.py`:
   - the five tables of PRD Section 3.3;
   - `secure_delete` on;
   - one transaction per change;
   - the backup-function copy;
   - compaction.

   Tests in `tests/test_history/` cover the round trip of a change record, tile reuse across two states, and the base change.
3. **Every command declares what it touches.** Add `BaseCommand.touched_objects()`, and implement it on all 47 classes. Add the test that serializes the whole document before and after each command class and fails on any undeclared change (PRD Section 4.1). This is the largest step; split it into several commits by file if that keeps each one reviewable.
4. **Recording and packing.** Build:
   - `history/recorder.py`, hooked into `CommandStack.push`, including merged commands and `MacroCommand` (PRD Section 4.2);
   - the base change (PRD Section 4.3);
   - `history/packing.py`, called from `save_project` and the open path;
   - the two manifest fields;
   - the compression fix in `update_library_metadata`;
   - the working copy lifecycle of PRD Section 5, including the saved state check;
   - the compatibility cases of PRD Section 3.6, as tests.

   **Stop:** from this step on, every `.smk` file written carries `history/history.db`. Report the archive listing of one saved file and the round trip of its history before going on.
5. **Undo across sessions.** Build `history/restore.py`'s `RestoreStatesCommand`, and add undo and redo beyond the in-memory commands (PRD Section 4.4). Add the test that every command class undone by its own `undo()` and by its change record serializes identically. **Stop:** Ctrl+Z across a close and reopen now works on the display, with no new UI. Give Doug a short display check.
6. **The history panel and selective undo.** Build:
   - `ui/history_panel.py` and View > Show History Panel;
   - thumbnails drawn in the background and on demand;
   - click to move to a point;
   - Undo This Change;
   - the dependency rule, with the layer membership exception (PRD Sections 2.2, 2.3, 4.5).

   **Stop** for a display check.
7. **Privacy.** Build:
   - the history indicator in the status bar;
   - File > Clear History;
   - Save As with Qt's own file dialog and the Include History checkbox, applied also to Save As on a library file and to Library Export in the SnapMock Project format;
   - the flatten and erase warning, with its three choices, its suppression rule and the sensitive list from PRD Section 11, question 3;
   - the raw-bytes tests of acceptance criteria 12 and 16.
8. **Crash recovery and pruning.** Build `history/recovery.py` and the startup offer (PRD Section 2.8). Build pruning (PRD Section 6), the size-limit preference, and the "In-memory undo steps" label (PRD Section 2.9). **Stop** for a display check that covers step 7 and step 8: the history indicator, File > Clear History and its confirmation, Save As with the Include History checkbox, the flatten and erase warning, and crash recovery (kill the app with unsaved changes, then start it).
9. **Performance.** Add benchmark tests for every limit in PRD Section 8, marked so the normal suite run can skip them. Record the measured numbers in the notes. A limit that is missed is a stop, not a silent change.
10. **Close-out.**
    - Saved History PRD 1.1: change log rows for every deviation and every silence decided.
    - Technical Architecture PRD 1.82, if any rule in Section 4.5 or Section 10 changed.
    - The notes: complete, with the phase table done and the revision bumped.
    - A display checklist covering every acceptance criterion that needs the display, published as a runbook page as the global step-by-step standard requires.
    - The next required step stated.

    **Stop.**

Each commit is ruff-clean and mypy-strict-clean, with the suite passing. Run the full suite in the background to a log file:

```bash
QT_QPA_PLATFORM=offscreen uv run pytest -q --deselect tests/test_app.py::test_main_window_default_size --deselect tests/test_property_panel.py::test_font_combo_reflects_text_item_font -p no:cacheprovider
```

It takes about six minutes here.

- A modal dialog left open by a test hangs the run. Any test that can reach a confirmation or an unmet-requirement message takes the `unmet_messages` fixture of `tests/conftest.py`, or patches the dialog. The flatten warning, the Clear History confirmation and the recovery offer are all new modal dialogs.
- Every test that creates a working copy must point the application data folder at a temporary directory. A test must never write into `~/.local/share/Snapmockit/`.

## Decisions to surface

Apply the two-part test from the global guidance. No decision is expected to pass it: the five that shaped this work are taken and recorded in PRD Section 1.4. If one appears, present it with the consequential decision template and wait. Six silences are known; decide each one, note it in the notes and as a PRD change log row, and continue:

- **Commands that change the whole document,** such as Rotate Canvas, Flip Canvas, Resize Image and Flatten All. They declare every object they change. Check that the recorded size stays reasonable, because tiles are shared.
- **The in-memory limit and the saved history.** When the in-memory stack drops its oldest command, the change record stays. Undo past the in-memory commands switches to change records with no visible seam.
- **A document opened from an image or a `.snagx` file.** It records a base change at open. Its history reaches a file only when the document is saved as `.smk`.
- **Undo This Change on a change that a later selective undo already undid.** It is refused, with the General UI PRD 1.3 message.
- **The working copy of a document whose file is renamed or moved** by the library or the file manager while it is open. Follow `Document.file_path`, which the library already updates.
- **A `.smk` file opened read-only, or on a full disk.** The save fails as it does today. The working copy keeps the changes, so crash recovery still offers them.

## Revision control

| Rev | Date (MM-DD-YY HH:MM) | Author | Change |
|---|---|---|---|
| 1.1 | 11-07-26 14:32 | Claude (Claude Code) | Six changes, approved by Doug (option A) at the start of the build session. A stop added after step 4, the first step that writes history into `.smk` files. The step 8 display check widened to cover step 7's dialogs. Pruning and the application data folder placed in `history/store.py`, with a test fixture for the folder, since Section 10 names neither. Command files corrected from 24 to 23. Starting state: the PRDs are committed in 77bb743. |
| 1.0 | 11-07-26 12:37 | Claude (Claude Code) | First issue, written at the close of the 11-07-26 session that took the five decisions and wrote the Saved History PRD. |
