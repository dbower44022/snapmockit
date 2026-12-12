# Saved History — Implementation Notes

Last Updated: 12-12-26 01:30 · Revision 2.8

Implements the Saved History PRD (`PRDs/SnapMock-Saved-History-PRD.html`, version 1.0, approved by Doug on 11-07-26) and the parts of the Technical Architecture PRD (`PRDs/SnapMock-Technical-Architecture-PRD.html`, version 1.81) it names: Section 4.1's `document_id` and `history_format_version`, Section 4.5's saved history model, and Section 10's `snapmock/history/` package, `snapmock/ui/history_panel.py` and `tests/test_history/`. The work follows the ten steps of `docs/Saved-History-Kickoff-Prompt.md` (revision 1.1). A session pasting that prompt starts at the first step not marked done in Section 1.

## 1. Phase status

A stop is a point where work pauses for Doug's go-ahead.

| Step | Scope | Status | Commits |
|---|---|---|---|
| 1 | These notes; the starting state verified | Done — **stop** | this commit |
| 2 | The store: `history/records.py`, `history/tiles.py`, `history/store.py` | Done | this commit |
| 3 | `BaseCommand.touched_objects()` on every document command class; the undeclared-change test | Done | this commit |
| 4 | Recording and packing: `history/recorder.py`, the base change, `history/packing.py`, the manifest fields, the compression fix, the working copy lifecycle, the compatibility tests | Done — **stop** | this commit |
| 5 | Undo across sessions: `RestoreStatesCommand`; the two-undo-routes test | Done — **stop**; display check passed 12-04-26 (Section 7.3) | ccf2627 |
| 6 | The history panel and selective undo | Done — **stop**; display check passed 12-04-26 (Section 8.3) | ef6e7d4 |
| 7 | Privacy: the history indicator, Clear History, Save As with Include History, the flatten and erase warning, the raw-bytes tests | Done | 30331ed, this commit |
| 8 | Crash recovery and pruning; the size-limit preference; the "In-memory undo steps" label | Done — **stop**, display check of steps 7 and 8 folded into the step 10 checklist (Doug, 12-04-26) | 0e77c14, this commit |
| 9 | Performance benchmarks for every limit of PRD Section 8 | Done: every limit met after decision A (Section 11) | 47886ee, this commit |
| 10 | Close-out: PRD 1.1, Technical Architecture PRD 1.82, these notes complete, the final checklist runbook | Done — **stop**: the final checklist (Section 12) | this commit |

## 2. Starting state

Verified on 11-07-26 at commit 76c05f0, which is 2920b45 plus the PRDs (77bb743) and kickoff prompt revision 1.1. The working tree was clean.

- **No code records history.** No `snapmock/history/` package exists. `CommandStack` (`snapmock/core/command_stack.py`) holds at most `UNDO_LIMIT` commands (200, `snapmock/config/constants.py:63`), in memory only. Preferences > Performance sets it between 10 and 1000 under the label "Undo history limit:" (`snapmock/ui/preferences_dialog.py:529`, setting `performance/undoLimit`).
- **The two PRDs are committed** in 77bb743.
- **The line numbers the kickoff gives hold**: `update_library_metadata` at 204 and `load_project` at 304 of `snapmock/io/project_serializer.py`; `_open_project` 2157, `_file_save` 2195, `_file_save_as` 2206, `_save_copy_to` 2229, `_save_to` 2241, `_merge` 3525, `_layer_flatten` 3575 and `_autosave` 4498 of `snapmock/main_window.py`. `LIBRARY_WRITE_BACK_DELAY_MS` is 300.
- **`update_library_metadata` recompresses every entry** it copies (`ZIP_DEFLATED` for the whole destination), as the PRD's Section 3.6 says.
- **Nothing resolves an application data folder** for Snapmockit today. `tests/conftest.py` has no fixture for one. Kickoff revision 1.1 places both in `history/store.py` and a new `tests/conftest.py` fixture.
- **The suite**: 1990 passed, 0 failed, 14 skipped, 2 deselected (the two environmental tests), in 7 minutes 33 seconds. Ruff and mypy strict: both clean (mypy: 174 source files).
- **Machine**: Python 3.12.3, SQLite 3.45.1, PyQt6 6.10.2 on Qt 6.10.0, Snapmockit 1.7.0.

## 3. Decisions

### 3.1 The kickoff's six silences

Each is decided as the kickoff prompt states it. Each becomes a change log row in Saved History PRD 1.1 at close-out.

| Silence | Decision |
|---|---|
| Commands that change the whole document | Rotate Canvas, Flip Canvas, Resize Image, Flatten All and the other whole-document commands declare every object they change. Step 9 measures the recorded size, which tiles keep small because unchanged tiles are shared. |
| The in-memory limit and the saved history | When the in-memory stack drops its oldest command, its change record stays. Undo past the in-memory commands switches to change records with no visible seam. |
| A document opened from an image or a `.snagx` file | It records a base change at open. Its history reaches a file only when the document is saved as `.smk`. |
| Undo This Change on a change a later selective undo already undid | Refused, with the General UI PRD 1.3 message. |
| A working copy whose document file is renamed or moved while open | The working copy follows `Document.file_path`, which the library already updates. |
| A `.smk` file that is read-only, or a full disk | The save fails as it does today. The working copy keeps the changes, so crash recovery still offers them. |

### 3.2 Corrections to the kickoff and the PRD, found in the reading

- **Five command classes live outside `snapmock/commands/`.** The PRD and the kickoff count 47, all under `snapmock/commands/`; that count is right for that folder. Outside it:
  - `_AddItemOnNewLayerCommand` in `snapmock/io/importer.py` changes the document (a new layer and an image on it). It gets `touched_objects()` and joins the undeclared-change test, making 48 document command classes.
  - `RenameLibraryFileCommand`, `DeleteLibraryFileCommand`, `MoveLibraryFileCommand` and `CreateFolderCommand` in `snapmock/library/commands.py` run on the library's own `CommandStack`, which no document owns. They change files, not a document, so they record nothing. `touched_objects()` therefore has a default of "nothing touched" on `BaseCommand` rather than being abstract, and the undeclared-change test enumerates the 48 document command classes.

  No decision is needed: the PRD's rule is "every command declares what it touches", and both outcomes follow from it. A change log row records the count.
- **`RemoveLayerCommand` alone leaves the layer's items in the scene.** `LayerManager.remove_layer` removes only the layer. In the app this never happens: the main window's Delete Layer (`snapmock/main_window.py:3484`) pushes a `MacroCommand` that removes the items first. The only route that pushes `RemoveLayerCommand` alone is `LayerPanel._on_remove_layer` (`snapmock/ui/layer_panel.py:1049`), wired only by `_install_fallback_actions` for a panel with no main window (tests). The undeclared-change test therefore runs `RemoveLayerCommand` on an empty layer, as the app's macro leaves it, and declares only the layer.

### 3.3 Findings recorded for the steps ahead

- **A group's members are not objects of their own.** `GroupItem.serialize` carries its members, and `scene.annotation_items()` returns top-level items only. A command that changes a member inside a group declares the top-level group. The dependency rule then treats every change to any member as a change to the group.
- **Selection and `scene.last_added_item` are not document state.** `GroupItemsCommand`, `UngroupItemsCommand` and `AddItemCommand` change them. The history neither records nor restores them.
- **`ModifyPropertyCommand.merge_id` is shared by every item for a given property name.** `merge_with` then refuses a different item, so `push` falls through to a new command. The recorder hooks after the merge decision, so this needs no special case.
- **`ResizeImageCommand` already serializes every top-level item before it runs.** Its own undo uses those snapshots.
- **Blur masks use a `file:` reference in `items.json`** when too large to inline (`BlurItem.mask_side_file`). In an object state, the mask is a tile grid instead (PRD Section 3.5), so the side-file reference never appears in history.

## 4. What step 2 built

- **`snapmock/history/records.py`**: the object kinds (`item`, `layer`, `canvas`, `guides`), object keys, `ObjectChange` (a `None` before means created, a `None` after means removed), `ChangeRecord`, and the canonical JSON and its SHA-256 by which equal states are stored once.
- **`snapmock/history/tiles.py`**: `split` cuts an image into 256 by 256 pixel tiles row by row, smaller at the edges; `join` rebuilds it in its own pixel format. Tiles are hashed and stored as straight ARGB, which PNG keeps exactly, so a premultiplied blur mask comes back bit for bit.
- **`snapmock/history/store.py`**: `HistoryStore`, with the five tables of PRD Section 3.3. `secure_delete` is on, every change is one transaction, and change identifiers increase and are never reused (`AUTOINCREMENT`). The working copy runs in SQLite's write-ahead log mode for fast commits; `backup_to` writes the consistent copy with SQLite's backup function and switches the copy to a single file with no log beside it. `collect_garbage` deletes unused states and then unused tiles; `compact` checkpoints the log and runs `VACUUM`. `history_directory()` resolves `~/.local/share/Snapmockit/history/` through `QStandardPaths`. A database with a newer `history_format_version` is refused with `HistoryFormatError`.
- **`tests/conftest.py`**: the autouse `history_data_directory` fixture points `history_directory()` at a temporary folder for every test.
- **`tests/test_history/test_store.py`**: 15 tests, including the change record round trip, the base change, tile reuse across two states (an edit in one corner of a 1024 by 768 image adds one tile), and removed content absent from the raw bytes after garbage collection and compaction.

**One departure, for PRD 1.1's change log.** A tile's hash covers its width and height as well as its raw pixels (PRD 3.3 says "SHA-256 of the raw pixels"). Without the size, two edge tiles of different shapes but identical bytes, such as 2 by 4 and 4 by 2, would share a name.

**The suite** at this commit: 2005 passed, 14 skipped, 2 deselected, in 6 minutes 51 seconds. Ruff and mypy strict clean.

## 5. What step 3 built

- **`BaseCommand.touched_objects()`** (`snapmock/core/command_stack.py`). It is asked before and after every run, redo or undo. The answer before must name every existing object the run changes; the answer after may add objects the run created, such as a merge's raster region or a new layer. The default is an empty list, kept for the four library file commands; every document command overrides it.
- **All 48 document command classes** declare their objects: the 47 under `snapmock/commands/` and `_AddItemOnNewLayerCommand` in `snapmock/io/importer.py`. `records.item_object` names a group's member by its top-level group. `RasterCutCommand` gains `_targets()`, the images its redo erases, shared by redo and the declaration. Commands that change the active layer (adding, duplicating, removing a layer; merging; the background layer) also declare the canvas, whose state holds the active layer (PRD 3.4).
- **Object state capture** (`snapmock/history/recorder.py`): `item_state`, `layer_state`, `canvas_state`, `guides_state`, `capture`, `snapshot`. `project_serializer.py` gains `canvas_entry` and `layer_entry`, which `save_project` now uses, so saved history and the file share one form.
- **Positions.** An item's state records its place in its layer (`layer_index`); a layer's state leaves its member list out and records its place in the stack (`stack_index`). Removing an item shifts the place of every item above it, and those neighbours are not changed objects: `recorder.comparable` leaves positions out. A command that moves an object, such as Bring to Front or a layer reorder, declares the object it moves.
- **`tests/test_history/test_touched_objects.py`**: a document holding every kind of object, two layers, a group and two guides. Each of the 48 classes, plus Flatten All and a property change on a group's member, runs redo, undo and redo again; the test fails on an undeclared change, on a scenario that changes nothing, and on a document command class with no scenario. Checked by breaking two declarations on purpose: five tests failed, as they should.

**The suite** at this commit: 2057 passed, 14 skipped, 2 deselected, in 7 minutes 42 seconds. Ruff and mypy strict clean.

### 5.1 Decided for step 4: where a change's before states come from

PRD 4.1 has the recorder serialize each declared object before the command runs. Reading the tools shows that this records wrong states. Most tools put the scene back before pushing, as the select tool's drag does (`select_tool.py:1018`). Some do not: the text tool turns auto width off outside any command, and Replace All pushes `TextEditCommand` after the text has already changed. So the recorder keeps its own model of the document, the last recorded state of each object, and a change's before state is that model's entry: the state the previous change left. That is exactly what undo by change record must restore. The after states are read from the scene after the command runs. The cost: the recorder holds one state per object in memory, with images as tile references, not pixels. Only one option works, so this is decided, not surfaced, and becomes a change log row in PRD 1.1.

## 6. What step 4 built

- **`CommandStack` tells a recorder** (`set_recorder`, the `StackRecorder` protocol) before each run, after each push or merge, and after each undo and redo of an in-memory command.
- **`Recorder`** (`snapmock/history/recorder.py`) belongs to one open document. It numbers changes itself, keeps the current change, and holds the model of notes 5.1: the last recorded state of each object. A push records one change whose parent is the current change; a merged command updates the open record, keeping its before states and rewriting its after states (PRD 4.2); a `MacroCommand` is one change touching the union of its parts. An in-memory undo or redo moves the current change and drops the touched objects from the model, so the next change reads their states from the database, which holds them exactly. A change after an undo starts a branch; the undone records stay.
- **One background thread** (`WORKER`), shared by every document, runs the history jobs in order: it cuts images into tiles, hashes and stores them, and writes each change record in one transaction. The main thread only reads states. Items gain `history_state()`: `serialize()` with the pixmap or mask object itself in place of a PNG, so recording never encodes a PNG (`RasterRegionItem`, `BlurItem`, `GroupItem`). An image cache keyed by Qt's cache key cuts and hashes each distinct image once.
- **The base change** records every object's state when a document is created, opened from a file without history, or opened from an image or a `.snagx` file (PRD 4.3).
- **`snapmock/history/packing.py`**: the `history/history.db` entry, read out and written back uncompressed; `file_state_hash`, the saved state hash of PRD 5.6 over `layers.json`, `items.json` and the manifest's canvas and guide fields as written.
- **`save_project(..., history=)`** writes `document_id` and `history_format_version` into the manifest, asks the history for a consistent copy marked as saved now, adds it uncompressed, and, once the archive is renamed into place, records the saved change, the saved state hash and the path. Every write of a document's `.smk` file passes its history: File > Save and Save As (`_save_to`), autosave, and library write-back. Save As on a library file writes a copy (`_save_copy_to`) through `Recorder.for_copy()`: the copy carries the history, and the document's own saved point and path stay. `update_library_metadata` now keeps each entry's own compression.
- **The working copy lifecycle** (PRD 5): `Document` starts its history when created and deletes the working copy in `dispose()`. A document opened from a `.smk` file with history has its database copied out on the background thread; the first edit waits for that copy if it is still running. The saved state check runs on the copy: a mismatch records a new base change and shows "This file was changed outside Snapmockit; earlier history can't be undone." in the status bar. A clean exit closes every document's history, so no working copy is left for crash recovery to find.
- **Tests**: `tests/test_history/test_recording.py`, 22 tests, including every compatibility case of PRD 3.6 and acceptance criteria 2 (a copy carries its history) and 18 (the outside change).

### 6.1 Silences decided in step 4

| Silence | Decision |
|---|---|
| The base change's description | "Start of history", as the history panel will show it. |
| A declared object the command did not change | Left out of the record, so it cannot make later changes dependent (PRD 4.5). A command that changed nothing is still recorded, with no objects, so the undo stack and the records stay in step. |
| Who numbers changes | The recorder, from the largest id ever used plus one, so the main thread knows a change's id at once; `AUTOINCREMENT` still keeps ids from being reused. |
| A file whose history can't be read | Opens with a fresh history from its state, as a file without history does. The fault goes to the log. |
| A history from a newer format | Opens with a fresh history and the status bar message "This file's history was saved by a newer Snapmockit. It is kept in the file unless you save, and can't be used here." The file is untouched until saved. |

### 6.2 The stop: one saved file

A 1920 by 1080 screenshot with an arrow, a blur and a text item, saved, then reopened and edited once more (scratch script, offscreen):

```
manifest.json                  268 bytes  deflated
layers.json                    399 bytes  deflated
items.json                   15612 bytes  deflated
thumbnails/thumb.png           988 bytes  deflated
history/history.db           61440 bytes  stored
document_id 6a29ebf34a1a4df6bdab4379af713952 history_format_version 1
reopened at change 4 notice: ''
  change 1: Start of history   kind=base objects=4
  change 2: Add ArrowItem      kind=edit objects=1
  change 3: Add BlurItem       kind=edit objects=1
  change 4: Add TextItem       kind=edit objects=1
  new change 5: Change opacity_pct parent=4
tiles stored: 4  states stored: 7
working copies left: []
```

The screenshot is one colour, so its 32 tiles are four distinct tiles: a full one, a right edge, a bottom edge and the corner.

**The suite** at this commit: 2079 passed, 14 skipped, 2 deselected, in 7 minutes 15 seconds. Ruff and mypy strict clean.

## 7. What step 5 built

- **`snapmock/history/restore.py`**: `RestoreStatesCommand`, and `apply_states`, which puts each object into a recorded state through the same deserialization opening a file uses, with image tiles joined back into pixels. Layers are created or updated first, then items removed, then added in their recorded places (`layer_index`), then layers removed, then each layer moved to its recorded place in the stack, then the canvas and its active layer, then the guides. An item whose layer has gone since goes to the nearest valid place, the active layer (PRD 4.5). `RestoreStatesCommand` declares its objects, making 49 document command classes.
- **Undo and redo beyond the commands held in memory** (PRD 4.4). The command stack asks the recorder once its in-memory commands run out: Undo applies the current change's before states and moves to its parent; Redo applies the after states of the current change's newest child. Navigation runs `RestoreStatesCommand` directly and adds no change record. The recorder keeps every change's parent, description and kind in memory, read once at open, so the Undo and Redo menu items never wait on the database.
- **Decided: crossing the seam clears the commands held in memory.** A restore puts new item objects in the scene, and in-memory commands still hold the old ones; running them would change items no longer shown. Once undo or redo goes past the in-memory commands, everything continues through the change records, which the user does not see. Only one option works, so this is decided, not surfaced; it becomes a PRD 1.1 change log row.
- **Decided: "unsaved changes" now asks saved history.** For a document with history, it is dirty when its current change is not the change last saved. The in-memory stack alone cannot know a reopened file is dirty after an undo. `CommandStack.mark_clean` passes to the recorder.
- **A reopened file's history loads in the background**; Undo and Redo wait for it if pressed before it lands, and the menu items are refreshed when it does.
- **`project_serializer.layer_entry`** returns a copy of a layer's `item_ids` rather than the live list.
- **Tests**: `tests/test_history/test_restore.py`. All 49 classes, plus Flatten All and a property change on a group member: the document undone by the change record must equal the document before the command, and redo by record must equal the command's own result. Acceptance criteria 1 (undo and redo across close and reopen), 3 (more than 200 changes all undone after reopening, here 211) and 8 without the panel (a branch kept, Redo not reaching it).

### 7.1 Defects found in code older than this work

**Fixed 12-11-26 12:49**, all six and the guide order in one stage, under Doug's choice of 12-11-26 (Technical Architecture PRD 1.83, 3.7). `OWN_UNDO_DEFECTS` is gone: the two-route test now compares every command's own undo with the document before it, and the two maskings in its `document_form` (the stale crop id and the sorted guides) are gone too. The table below is kept as the record of what was wrong.

**Found by the display check of the fix, 12-11-26 14:29:** Move to Layer left the moved item behind the ones it should cover, because no change but opening a file and the Arrange commands set the z-values. Under Doug's decision A the scene now restacks after every change (Technical Architecture PRD 1.84, 3.7).

**Display check passed 12-11-26 15:03:** Doug ran every step of the checklist (artifact V9sf36UT3TL1z5xrpVHQ8e, revision 1.1, 35 steps) on commit 977c02e.

The two-route test compares each command's own undo with the document before the command. Six command classes do not restore it exactly. The change record does, so saved history does not repeat these; the test lists them in `OWN_UNDO_DEFECTS`. None is fixed here: each is a behaviour change outside this PRD, for Doug to schedule.

| Command | What its own undo gets wrong |
|---|---|
| `ResizeImageCommand` | Leaves an emoji's size, a callout's border radius, border width, padding and tail width, and a text item's minimum width and padding at their scaled values. Visible after Image > Resize Image then Undo. |
| `ScaleGeometryCommand` | Divides by the factor, so undo then redo drifts a stroke width (3.5 became 3.57 in the test). |
| `RemoveItemCommand` | Puts the item back at the top of its layer, not in its old place. A deleted item comes back in front of everything after Undo. |
| `MoveItemToLayerCommand` | Puts the items back at the top of their old layers. |
| `DuplicateLayerCommand` | Activates the source layer, not the layer active before. |
| `CropCanvasCommand` | Leaves the id of an item it removed in its layer's `item_ids`, so `layers.json` names an item `items.json` lacks. Harmless on load. |

Also found, not fixed: the command's own undo of Remove Guide appends the guide at the end of the guide list, where the record restores its place. Guide order carries no meaning.

### 7.2 The suite

The first full run crashed in `_SizeWorker.run` (`snapmock/ui/library_panel.py`), a daemon thread emitting after its owner was deleted. That crash was first seen 09-25-26 in the item lock work, passed on a rerun then, and was never fixed; it is not this work's. The rerun at this commit: 2134 passed, 14 skipped, 2 deselected, in 7 minutes 16 seconds. Ruff and mypy strict clean.

### 7.3 The display check

Passed on Doug's display on 12-04-26, from the runbook page "Saved History step 5 check" (artifact 16Mu6PYEdYBnyrVxrXURWx), run at f84a990. After a quit and a reopen, Edit read Undo Add EllipseItem and was not greyed out; Ctrl+Z undid both shapes drawn in the earlier session and Ctrl+Shift+Z redid them; the title's `*` went when the document came back to its saved change; quitting with an undo past that change brought the Unsaved Changes dialog.

One finding, not this work's: File > Open on a file the session restore had already reopened left the Welcome panel showing. Fixed in 32ee0d3 (General UI PRD 2.73).

## 8. What step 6 built

- **`snapmock/ui/history_panel.py`**: `HistoryPanel`, a dock panel titled History. View > Show History Panel shows it, after Show Property Panel in the View menu. It sits in the right dock area below the Property panel and is hidden in the default layout, so View > Reset Layout hides it again. It follows the active document. It lists the current branch newest at the top: the redo changes, dimmed, then the current change, bold on the highlight colour, then the earlier changes down to "Start of history". Each row shows a thumbnail, the description, and the time for a change made today or the date (MM-DD-YY) for an earlier one. A sensitive change carries the style's warning mark in its thumbnail's corner and a tooltip saying its history can restore what it flattened or erased.
- **Click to move** (PRD 2.2): undo or redo along the current branch until the clicked change is current. The rows are read from the recorder's in-memory index, so listing them never waits on the database. Navigation adds no change.
- **Undo This Change** (PRD 2.3): the right-click menu on a change on the current line, except the base change. With dependent changes it reads "Undo This Change and 2 Later Changes…" and asks first, naming them. The command is a `RestoreStatesCommand` that puts each object back to its state before the first change of the group that touched it, pushed after the commands held in memory are released. It is recorded with kind `selective_undo` and the ids it undid, and Ctrl+Z brings the change back by the command's own undo.
- **The dependency rule** (PRD 4.5): `dependent_changes` in `snapmock/history/restore.py`, transitive, over the objects each change recorded. `HistoryStore.touched_keys` reads them for the whole line in one query. Layer membership is no tie, because adding an item declares only the item and a layer's state has no member list.
- **Thumbnails** (PRD 2.2, 11 question 5): the current change's thumbnail is drawn from the live scene once changes pause for 250 ms. Any other row's thumbnail is drawn when the row is in view, one at a time, by rebuilding that point in an off-screen scene from `HistoryStore.states_at`. A row scrolled away leaves the queue. Each is drawn at thumbnail size directly.
- **The recorder** keeps each change's time, sensitive flag and undone ids in memory, read once at open with `HistoryStore.change_details`, beside the index step 5 added.
- **`CommandStack.release_memory()`**: the public form of step 5's seam crossing, for the selective undo.
- **Tests**: `tests/test_history/test_history_panel.py`, 19 tests. Acceptance criteria 9, 10 and 11, the PRD 2.3 example, cancelling the confirmation, the base and redo changes not offered, silence 4's refusal, the layer membership exception, selective undo after a reopen, thumbnails in memory only, and the View menu item.

### 8.1 Decided in step 6

- **Thumbnails are cached in the recorder's memory, not in the working copy.** PRD 11's question 5 draft answer said "cache in the working copy". The working copy is what packing copies into the `.smk` file, so a cache table there would reach every saved file unless it were stripped at each pack. PRD 2.2 says thumbnails are never stored in the file. The cost is that thumbnails are drawn again after a reopen. This is a departure, recorded for the PRD 1.1 change log.
- **The current change is offered Undo This Change too.** PRD 2.3 says the item is offered "for changes that are before the current point". The current change is applied, like those before it, and only the redo changes are not. This is read as including the current change.
- **"In the background" is read as "when idle".** A scene can be drawn only on the main thread. The live thumbnail waits for a 250 ms pause, and on-demand thumbnails are drawn one per event-loop turn.
- **A selective undo with dependents is named "Undo Add Arrow and 1 Later Change".** Without dependents it is "Undo Add Arrow", as PRD 2.3 gives.
- **Silence 4's message**: the General UI PRD 1.3 message, with the action "Undo This Change" and the requirement "a change not already undone by a later Undo This Change".

### 8.2 The suite

At this commit: 2154 passed, 14 skipped, 2 deselected, in 7 minutes 16 seconds. Ruff and mypy strict clean.

### 8.3 The display check

Passed on Doug's display on 12-04-26, from the runbook page "Saved History step 6 check" (artifact AuPwM7Rdk1x9Pv6z2ELZ5p), run at ef6e7d4: the panel and its thumbnails, click to move, Undo This Change alone and with a dependent change, the refusal, the flatten's warning mark, and the panel after a reopen. Doug: "everything ran well".

## 9. What step 7 built

- **The history indicator** (PRD 2.4): a zone of the status bar, between the canvas size and the zoom level. It reads "History: none", "History: 1 change" or "History: 42 changes", counting the changes on the line to the current one, the base change not counted. When the current branch, redo changes included, holds a sensitive change, it carries the style's warning icon and the tooltip "This file's history can restore content that was flattened or erased." A click shows the History panel.
- **File > Clear History...** (PRD 2.5), after Save As. It asks "Remove all 42 changes from this document's history? Undo will not be able to go back past this point. This cannot be undone.", with Clear History and Cancel, Cancel the default. With nothing to remove it shows the General UI PRD 1.3 message "Clear History needs a history with changes to remove."
- **The cut**: `HistoryStore.cut_at` makes one change the base change, from the full state after it, deletes the changes before it and every branch that does not start after it (and, for Clear History, the changes after it), deletes unused states and tiles, and compacts the file. `Recorder.cut_at` does it in the working copy, releases the commands held in memory and reloads its index.
- **The flatten and erase warning** (PRD 2.7), before every File > Save, and Save As to a `.smk` file, of a document whose history holds a sensitive change not covered by Don't Ask Again. The three choices are Keep History, Remove History Before the Flatten, and Don't Ask Again for This File. "Don't Ask Again" stores the newest sensitive change's id in `sensitive_prompt_suppressed_through`, so it lasts in the file. Autosave and library write-back never call it.
- **Tests**: `tests/test_history/test_privacy.py`, 11 tests. Acceptance criteria 12, 13, 14 (autosave), and 16, with the raw-bytes checks.

### 9.1 Decided in step 7

- **Clear History counts every change it removes**, on every branch, which can be more than the indicator's count of the current branch. The message names what is lost, so it counts all of it.
- **After a cut the document is unsaved**, even when its saved change survives: the file still holds the old history until the next save.
- **The warning has a fourth button, Cancel**, and closing the question cancels the save. PRD 2.7 names three choices and is silent on closing the question; a save that goes ahead after the user closed the question would write the history they were warned about.
- **Where Remove History Before the Flatten cuts**: at the newest sensitive change on the line to the current change. When every sensitive change is undone or on an abandoned branch, the cut is at the current change, so the abandoned branches go too.
- **The raw-bytes tests look for a 128-byte piece of each tile**, not the whole tile. SQLite splits a long value across pages, so a whole tile is never found in the raw bytes even when it is present; the first version of the test passed for that reason, not because the content was gone.

### 9.2 Doug's decision B: Save As with Include History unchecked

The problem: Save As binds the open document to the new file, so the next File > Save, or the autosave two minutes later, would pack the full working copy into that file, and the history the user chose to leave out would reach it after all. Doug chose option B on 12-04-26, over A (unchecking clears the document's own history) and C (the PRD's words literally: only the first save is without history).

- **The file floor.** Save As unchecked records the current change and the newest change id at that moment. The open document keeps its whole history; Ctrl+Z still goes back past the Save As while it stays open. Every save to that file, autosave included, packs a copy cut at the floor that keeps only the changes made after it (`HistoryStore.descendants` with `above_id`, `trim_pack`).
- **An undo past the floor.** When the current change no longer follows the floor through changes made after it, the save cuts at the current change, and the floor moves there. A file never receives a change made before the Save As.
- **Checked again** on a later Save As, the floor is dropped and the new file gets the whole history. A Save As that does not happen (the warning cancelled, the write failed) puts the old floor back.
- **The warning** counts only the sensitive changes a save would write: with a floor, those made after it.
- **Save As on a library file** writes a copy and does not rebind the document. Unchecked, the copy holds a base change of the state now (`for_copy(include_history=False)`).
- **Library Export in the project format** gains Include History on its page of the Export dialog, checked every time the dialog opens and never remembered. The copy is written by `copy_with_history`, entry by entry with each entry's own compression, the history changed first. Unchecked: a base change of the file's saved state. Checked: an open file goes through the open document's warning, then a write-back; a closed file's history is read from the archive, and the warning's three choices act on it: Remove cuts the copy only; Don't Ask Again is recorded in the source file's own history.
- **Save As uses Qt's own file dialog**, for the checkbox (PRD 11, question 1).
- **Tests**: 9 more in `tests/test_history/test_privacy.py`, 20 in all: acceptance criterion 15, later saves and autosave, the undo past the floor, checked again, the cancelled Save As, Save As on a library file, Library Export unchecked and with a flatten, and library write-back never asking (criterion 14).

### 9.3 The suite

Steps 7 and 8 were committed together, because they change the same files; the suite at that commit is in Section 10.2.

## 10. What step 8 built

- **`snapmock/history/recovery.py`** (PRD 2.8). At startup, before the session restore, `find_orphans` looks at every working copy in the history folder. One whose owning process is still running is left alone: another Snapmockit holds it. One with nothing unsaved (its current change is its saved change, or an untitled document with only its base change) is deleted without asking. Each other one is offered: "Snapmockit closed unexpectedly. Recover the unsaved changes to login-bug.smk?", or "to an untitled document?", with Recover and Discard. Recover rebuilds the document at the working copy's current change in a new scene, and `Recorder.for_recovery` adopts the working copy, so the whole history comes back and the document is unsaved until its saved change is reached again. A library file is attached to the library again. Discard deletes the working copy. The session restore then finds a recovered file already open.
- **Pruning** (PRD 6), in `HistoryStore.prune`, at every pack: File > Save, Save As, autosave and library write-back. Over the limit, branches off the current branch go first, oldest first, then the oldest changes of the current branch, the base change moving forward. The current change and every change after it stay. The size is measured as the file's pages less its free pages, so the file is compacted once, at the end.
- **Preferences > Performance**: "Saved history size limit per file", Unlimited (0) or 10 MB steps up to 100,000 MB; and "Undo history limit" renamed "In-memory undo steps" (PRD 2.9). `tests/test_acceptance.py` lists the Performance rows by their new labels.
- **Tests**: `tests/test_history/test_recovery_pruning.py`, 13 tests. Acceptance criteria 17 and 20, recovery of an untitled document, Discard, the cases deleted without asking, a running session's working copy left alone, Unlimited pruning nothing, pruning never past the current change, and the Performance rows.

### 10.1 Decided in step 8

- **Recovery comes before the session restore**, so a recovered file is not opened a second time from disk.
- **"Recover Unsaved Changes"** is the question's title; an untitled document is named "an untitled document".
- **A running process's working copy is never offered.** On Windows the liveness check asks the system for a handle, because `os.kill` ends a process there rather than probing it.
- **Pruning measures the live size** rather than compacting after each deletion, which would rewrite the file once per change deleted.
- **The file floor survives a crash.** Found while writing the display check: the floor of decision B lived only in memory, so a recovered document's next save would have written the history the user left out. The floor is now kept in the working copy (`file_floor`), read back by `Recorder.for_recovery`, and cleared when a working copy is made from a file. A test proves the gap: without the fix the secret text reaches the file.

### 10.2 The suite

At this commit: 2187 passed, 14 skipped, 2 deselected, in 7 minutes 50 seconds. Ruff and mypy strict clean. An earlier run hung at 46%: it had collected a test of mine before I fixed it to save before closing its tab, and the Unsaved Changes dialog waited.

## 11. Step 9: performance, measured

`tests/test_history/test_benchmarks.py` measures every limit of PRD Section 8. The tests are marked `benchmark`, and the normal suite skips them (`tests/conftest.py` adds the `--benchmarks` option). Run them with `QT_QPA_PLATFORM=offscreen uv run pytest tests/test_history/test_benchmarks.py --benchmarks -s -p no:cacheprovider`. The 4K images are drawn to look like a screenshot (panels, lines of text, one area of noise). Saves and opens are timed in a throwaway folder under `~/.cache`, with the working copies there too, and from a settled disk (`os.sync` before each timed save).

Measured on 12-04-26 on the desktop computer (16 cores; the home folder on a Samsung 980 PRO NVMe disk), after Doug's decision A:

| Limit (PRD 8) | Measured | Result |
|---|---|---|
| Recording a change without pixels, main thread, 5 ms at the 95th percentile | 0.1 ms | Met |
| Recording a change with pixels, main-thread share, 10 ms | 0.1 ms (4K image, worst of 8) | Met |
| Change with pixels committed, 500 ms | 278 ms (4K, worst of 5) | Met |
| Extra save time packing a 50 MB history, 150 ms | 111 ms (median of 5) | Met |
| Open until the canvas shows, no increase (within 10% or 5 ms) | 69.2 ms against 70.1 ms without history (median of 7) | Met |
| Undo or redo by record, no pixels, 50 ms | 0.6 ms | Met |
| Undo or redo by record, 4K pixels, 200 ms | 62 ms (worst of 3) | Met |
| Dependency check over 10,000 changes, 50 ms | 20 ms (worst of 3) | Met |
| Not a PRD limit: a save with decision B's file floor, 50 MB history | 231 ms extra (median of 3) | Recorded only |

### 11.1 The first measurement, and Doug's decision A

The first run missed two limits: packing 232 ms, and opening 10 ms slower with history; a save with a file floor cost 569 ms. A missed limit is a stop. Doug chose option A on 12-04-26 (try the fixes, measure again; stop again if a limit is still missed), over B (amend the limits) and C (fix the open, amend packing). What changed:

- **Opening.** Two causes, one found only on the second run. The working-copy copy now starts from the event loop once the canvas has been drawn (`Recorder._submit_load`; anything that needs the history sooner starts it at once). And the saved state check, which reads `items.json` again (megabytes for a large screenshot), moved from the main thread into the background load.
- **Packing.** The history is written into the archive in 1 MB pieces (`packing.COPY_CHUNK`); `ZipFile.write` copies 8 KB at a time. The larger cause was the measurement: the tests' `/tmp` is on this machine's older SATA disk (Samsung 850 PRO), while the home folder, where the application writes, is on the NVMe disk. On the SATA disk the same packing measured 222 ms. The first run also timed three 100 MB saves back to back without letting the disk settle.
- **The file floor's trim** is no longer compacted: `secure_delete` has already zeroed what the trim removed. The raw-bytes test of the floor now also looks for the image pieces from before the flatten, and passes. The remaining cost is copying the whole history and deleting most of it at every save; building the trimmed copy from only what is kept would avoid that, and is left for later.

## 12. Step 10: the close-out

- **Saved History PRD 1.1**: a revision row (Approval: Pending), a new paragraph in Section 2.6 for the file floor of decision B, and 14 change log rows: every decision taken during the build, the two departures (thumbnails in memory; the tile hash covering the tile's size), decisions A and B, and the kickoff's six silences.
- **Technical Architecture PRD 1.82**: Section 4.5 amended to match what was built (the meta keys, the uncompacted trim, the file floor, the release of the commands held in memory, the history copied out after the canvas is drawn, thumbnails never stored). Section 10 needs no change: every module it names exists, and no module was added outside it.
- **The final checklist**: one runbook page covering every acceptance criterion that needs the running application (1, 2, 4, 5, 8 to 13, and 15 to 18) and the checks of steps 7 and 8, which Doug folded into it on 12-04-26. Criteria 3, 6, 7, 14, 19, 20 and 22 are proven by the suite, 21 by the benchmarks. Criteria 19 and 22 had no test until the close-out: `tests/test_history/test_criteria.py` adds them (a blur stroke in one corner of a 4K mask adds exactly one tile; a Snagit save and the four image exports hold no history). Earlier notes and a test docstring had called pruning criterion 19; it is 20, corrected.

The suite at the close-out: 2190 passed, 23 skipped, 2 deselected in 464.43s (0:07:44). Ruff and mypy strict clean.

### 12.1 Open findings

- **Six working copies were left in `~/.local/share/Snapmockit/history/`** by two check sessions on 12-04-26 (at about 00:50 and 18:32). A clean quit deletes every working copy, including after a session restore and after Don't Save; both were reproduced and leave nothing. The cause is not found. Inferred, not checked: those sessions did not end through the window's close (a killed process or a closed terminal ends without it). At the next start, five of them are deleted without asking (nothing unsaved) and one, an untitled document with 15 changes, is offered for recovery; the final checklist says so at its first start. Three more, made by my own profiling scripts during step 9, were deleted on 12-04-26.
- **Six older command undo defects** (Section 7.1) are outside this PRD and still unscheduled.
- **A faster trim for the file floor** (Section 11.1): building the trimmed copy from only what is kept, rather than copying everything and deleting, would cut the 231 ms a 50 MB history adds to each save of such a file. Not a PRD limit; left for later.

### 12.2 The next required step

Doug runs the final checklist (runbook page "Saved History final checklist", artifact FkRKPuV5t1u9dT1psVt2DH, 100 steps, written for commit 4049151). A pass closes the Saved History work; the release (version, changelog, tag, the Flatpak repository) is a separate step on Doug's request. Nothing has been pushed since 32ee0d3.

**Status at 12-08-26 00:08:** the session closed for a reboot, on Doug's word. The checklist has not been run. The working tree is clean; ten commits on `main` are not pushed (they are safe in `~/.gitstore/Snagit_FOSS.git`). The runbook pages are published, so nothing in the session's scratch folder is needed.

**Pushed 12-09-26 00:52** on Doug's go-ahead, before the checklist: `32ee0d3..2d2ea7f`. CI run 48239301941 passed.

### 12.3 Findings from the final checklist

- **Section 7 step 6 (runbook step 44): the recovered document was not in front.** Doug saw the Welcome panel; after he closed it, a tab other than `privacy-copy` was in front. Cause: recovery runs before the session restore (PRD 2.8, as decided 12-04-26), so the recovered tab is first; the restore then made the previous clean session's active tab current (index 1 in Doug's settings, his one library file), and the Welcome panel, set to show at startup, opened over both. The recovery itself was not at fault. Fixed under Doug's decision A of 12-10-26: `MainWindow` makes the last recovered document active after the session restore and does not open the Welcome panel on that start (`_offer_recovery` now returns it). Saved History PRD 1.2 adds the rule to 2.8. Two tests in `tests/test_history/test_recovery_pruning.py`: the checklist's situation (a session tab at index 1, Welcome on) leaves the recovered tab in front with no Welcome panel, a test that fails without the fix; with nothing recovered, the Welcome panel still opens.

### 12.4 The final checklist passed

**12-10-26 23:09:** Doug reports every step completed successfully. Section 7 was run again from its first step on commit 220d8b5, through the restart runbook (artifact EaGpMa5MbEkzWwmG9rthQW), and at section 7 step 6 the recovered privacy-copy tab came to the front with no Welcome panel. Checked on the machine afterwards: the clean-up section ran (none of the test files or the test folder remain), and `~/.local/share/Snapmockit/history/` is empty, so no working copy was left behind this time. The one finding was step 44 (Section 12.3), fixed and passed. The Saved History work is complete. The release is a separate step, on Doug's request.

### 12.5 Status at the close of the session, 12-11-26 15:17

- **Released:** Saved History in **v1.8.0** on 12-11-26, with the Lasso fix found by the display check of the 11-07-26 work (`docs/Release-Engineering.md` 1.27 and 1.28). Saved History PRD 1.1 and 1.2 and Navigation PRD 1.2 to 1.18 approved by Doug on 12-11-26.
- **Released in v1.9.0 on 12-12-26** (`docs/Release-Engineering.md` 1.29 and 1.30), with Callout 2.0: what the next line lists.
- **Built after 1.8.0:** the six command undo defects and the guide order of Section 7.1 (`89768ec`), stacking that follows the layers after every change (`977c02e`), and these notes (`4a88625`, then this commit). Display-checked by Doug on 12-11-26; CI run 48865041192 green. Technical Architecture PRD 1.82 to 1.84 still Pending.
- **Open:** `ResizeImageCommand._restore_geometry` in `snapmock/commands/raster_commands.py` is no longer called; it stays until Doug decides whether to delete it. The faster floor trim (Section 11.1) is still left for later. One local full-suite run on 12-11-26 ended in a faulthandler dump with no result line, cause not found; every later run passed.
- **Next:** nothing owed by this work beyond the open items above.

## Change Log

| Rev | Date (MM-DD-YY HH:MM) | Author | Change |
|---|---|---|---|
| 2.8 | 12-12-26 01:30 | Claude (Claude Code) | Section 12.5: the undo and stacking fixes were released in v1.9.0 on 12-12-26. |
| 2.7 | 12-11-26 15:17 | Claude (Claude Code) | Section 12.5: status at the close of the session of 12-10-26 to 12-11-26. |
| 2.6 | 12-11-26 15:03 | Claude (Claude Code) | Section 7.1: the display check of the fixes passed. |
| 2.5 | 12-11-26 14:29 | Claude (Claude Code) | Section 7.1: the stacking finding of the display check, and the restack under decision A. |
| 2.4 | 12-11-26 12:49 | Claude (Claude Code) | Section 7.1: the six older command undo defects and the guide order fixed. |
| 2.3 | 12-10-26 23:09 | Claude (Claude Code) | Section 12.4: the final checklist passed, with section 7 run again on the fix. |
| 2.2 | 12-10-26 22:22 | Claude (Claude Code) | Section 12.2: the push of 12-09-26. Section 12.3: the first checklist finding (section 7 step 6) and its fix under Doug's decision A; Saved History PRD 1.2. |
| 2.1 | 12-08-26 00:08 | Claude (Claude Code) | Section 12.2: status at the close of the session, before a reboot; the checklist not yet run. |
| 2.0 | 12-04-26 23:13 | Claude (Claude Code) | Step 10, the close-out: Section 12; the phase table complete; Saved History PRD 1.1 and Technical Architecture PRD 1.82 written; the final checklist published. |
| 1.12 | 12-04-26 23:02 | Claude (Claude Code) | Step 9 done under Doug's decision A: three fixes, the benchmark moved to the home disk, every limit met (Section 11). |
| 1.11 | 12-04-26 22:53 | Claude (Claude Code) | Step 9 measured (Section 11): two limits missed, a stop. The steps 7 and 8 display check folded into the final checklist, on Doug's word. |
| 1.10 | 12-04-26 19:33 | Claude (Claude Code) | The file floor kept in the working copy, so crash recovery keeps it (Section 10.1). |
| 1.9 | 12-04-26 19:21 | Claude (Claude Code) | Step 7 done under Doug's decision B (Section 9.2); step 8 done (Section 10). |
| 1.8 | 12-04-26 18:51 | Claude (Claude Code) | Step 7 in progress: Section 9, the indicator, Clear History, the save warning and its raw-bytes tests; Save As waits on a decision (9.2). Section 8.2 moved before 8.3. |
| 1.7 | 12-04-26 18:39 | Claude (Claude Code) | Step 6's display check passed (Section 8.3). |
| 1.6 | 12-04-26 09:57 | Claude (Claude Code) | Step 6 done: Section 8, the history panel, click to move, Undo This Change and the dependency rule, thumbnails, five decisions (one a departure from PRD 11 question 5). |
| 1.5 | 12-04-26 09:44 | Claude (Claude Code) | Step 5's display check passed (Section 7.3); the Welcome panel finding it raised, fixed in 32ee0d3. |
| 1.4 | 11-07-26 15:49 | Claude (Claude Code) | Step 5 done: Section 7, undo and redo by change record, two decisions, six older command defects found, the suite's known crash. |
| 1.3 | 11-07-26 15:25 | Claude (Claude Code) | Step 4 done: Section 6, recording, packing and the working copy, five silences decided, and the stop's sample file. |
| 1.2 | 11-07-26 15:09 | Claude (Claude Code) | Step 3 done: Section 5, every command's declaration and its test, and the source of before states decided for step 4. |
| 1.1 | 11-07-26 14:58 | Claude (Claude Code) | Step 2 done: Section 4, the store, its tests, and the tile hash departure. |
| 1.0 | 11-07-26 14:40 | Claude (Claude Code) | First issue: the phase table, the starting state verified at 76c05f0, the six silences decided, two findings that correct the kickoff's reading, and five findings for the steps ahead. |
