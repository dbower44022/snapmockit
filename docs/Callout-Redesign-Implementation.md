# Callout Redesign — Implementation Notes

Last Updated: 12-12-26 01:30 · Revision 1.1

These notes cover how the callout redesign was built. The redesign is version 2.3 of the Text & Callout Annotation Tools PRD (`PRDs/SnapMock-Text-Callout-Annotation-Tools-PRD.html`). That PRD is the source of truth for behaviour. These notes record what was built, where it lives, how it was checked, and what remains open.

## Revision control

| Revision | Date | Author | Summary |
|---|---|---|---|
| 1.1 | 12-12-26 01:30 | Claude (Claude Code) for Doug Bower | Section 1: released in v1.9.0. |
| 1.0 | 12-11-26 21:03 | Claude (Claude Code) for Doug Bower | First version, written at the close of the session that specified, built and merged the redesign. |

## Change log

| Date | Change |
|---|---|
| 12-12-26 01:30 | Released in v1.9.0 on 12-12-26 (release commit and tag `c9a86a6`; `docs/Release-Engineering.md` 1.29 and 1.30). |
| 12-11-26 21:03 | Notes created: status, what was built, where it lives, how it was checked, decisions, open items. |

## 1. Status

**Done and merged into `main`.** The work was merged through pull request #12 as merge commit `ace2569`. It contains two commits: `0de047b` (the build) and `ebb322f` (a test fix that the automatic test run on GitHub needed). Doug checked the build on the display three times and approved it each time: the first build, the single-click handles, and the 3D edges. The working folder `~/work/callout-redesign` and the `callout-redesign` branch, local and on GitHub, have been deleted.

**Released in v1.9.0 on 12-12-26** on GitHub, the Python Package Index and the Flatpak repository; Doug received it through the Update Manager (`docs/Release-Engineering.md` 1.29 and 1.30).

**The sequence:**

1. Doug asked for every improvement offered (gaps 1–5 and capabilities A–I). He added two of his own: typing inside the body shape, and tail base points that move one at a time or together.
2. PRD 2.0 was approved on 12-11-26. Doug asked for one build with no stops between its phases ("build it as one build and go now").
3. Four parallel builders wrote the in-place editor, point editing, the tool and toolbar with presets, and the Property Panel. The main session wrote the model, the geometry, the commands, the file format and the Snagit mapping, then merged their work.
4. Doug's checks on the display led to PRD 2.2 (single-click handles, and the fix that made tails clickable), then the fix for the line across each tail's mouth, then PRD 2.3 (the Bevel and Fillet 3D edges).

## 2. What was built, by file

| File | Role |
|---|---|
| `snapmock/items/callout_geometry.py` | **New.** Pure geometry: body outlines for the ten shapes, outline positions (arc-length fractions, starting at top center and running clockwise), text areas, tail paths, `CalloutTail`, and the conversion of the 1.10 tail keys. Added to Technical Architecture PRD 1.85, Section 10. |
| `snapmock/items/callout_item.py` | Rewritten. Any number of tails; anchors that resolve against the scene; the four text fit values; the header strip; gradient fill; the 3D edge; the file format with the 1.10 keys still written; anchor relinking after paste and duplicate. |
| `snapmock/commands/move_tail_command.py` | `MoveTailCommand` (one tail, one drag, merged within 300 ms) and `SetTailsCommand` (whole tail lists, across several callouts). |
| `snapmock/tools/point_edit.py` | `CalloutPointSession`: the four body corner handles plus four handles per tail; the tip drag swings the tail round the body's center; Ctrl+click adds a tail and Delete removes one. |
| `snapmock/tools/select_tool.py` | A single click on one callout starts that session; a press on the body moves the callout; Escape deselects; resize code covers every tail. |
| `snapmock/tools/text_tool.py`, `snapmock/items/text_item.py`, `snapmock/core/rich_text_mixin.py` | Typing in place: an editor that is part of the canvas and draws only the cursor and selection, for the text box and the callout, including the header. |
| `snapmock/tools/callout_tool.py`, `snapmock/ui/tool_options_bar.py`, `snapmock/core/tool_themes.py` | Creation with anchoring and placement inside the canvas; the toolbar's callout controls; the preset gallery and six built-in presets. |
| `snapmock/ui/property_panel.py` | The Callout section: body, fill, 3D edge, header and tails. |
| `snapmock/ui/context_menus.py` | Add tail, Remove tail and Detach tail. |
| `snapmock/io/snagit_reader.py`, `snapmock/io/snagit_writer.py` | Every tail; a Triangle tail's base points read from and written to `ControlPoints`. |
| `snapmock/main_window.py`, `snapmock/commands/layer_commands.py`, `snapmock/io/project_serializer.py`, `snapmock/commands/raster_commands.py` | Anchors relinked on paste, duplicate and layer copy, and dropped on load when the target is missing; all tails restored after an image resize. |

## 3. How it was checked

- **Tests:** 2305 passed. Eight failed, and the same eight fail on `main`: they depend on the desktop (window layout, tray, X11, guides, crosshair). GitHub's automatic test run passed on Python 3.12 and 3.13.
- **New test files:**
  - `tests/test_callout_model.py`
  - `tests/test_callout_point_edit.py`
  - `tests/test_callout_panel.py`
  - `tests/test_callout_tool_v2.py`
  - `tests/test_inplace_editing.py`
  - `tests/test_io/test_callout_snagit.py`
- **Text areas:** every body shape's text area is checked to lie inside its outline, at four proportions and at every allowed setting.
- **Typing in place:** renders while typing match finished renders pixel for pixel at 50, 100 and 200 percent zoom and on a rotated callout.
- **Speed:** rebuilding a callout's geometry takes 1 to 3 ms, and about 6 ms for a cloud.
- **On the display:** Doug checked the build three times, on 12-11-26.

## 4. Decisions and departures

All are recorded with Doug's words in the PRD's change log, versions 2.0 to 2.3. In brief:

- **Text wrapping in round and jagged bodies.** Text wraps in the largest rectangle inside the shape, not along its curve (decision of 12-11-26).
- **Handles appear on a single click.** One click shows four body corners and four handles per tail, and the tip swings the tail round the body's center. This replaces 2.0's double-click entry.
- **Dragging the tip re-centers the tail.** A tip drag turns automatic placement back on and keeps the tail's width. Escape deselects a callout. A single callout has no rotation handle; rotation is set in the Property Panel.
- **The item draws its own text while typing.** The in-place editor draws only the cursor and the selection.
- **Resizing still scales unanchored tips,** as 1.10's code did.
- **Built-in presets are listed, not stored as files.** Deleting a built-in does nothing, and renaming one makes a copy.
- **The pill's and cloud's text areas were corrected** after a test found them crossing the outline.

## 5. Open items

- **Snagit:** what the other `CalloutShape` values look like, and how Snagit draws several tails. This needs a Snagit-made sample to confirm (PRD Section 9).
- **Text that follows the curve of round bodies:** deferred (PRD Section 9).
- **Accented and input-method characters** typed into the in-place editor have not been checked on the display.
