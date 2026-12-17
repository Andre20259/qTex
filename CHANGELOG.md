# Changelog

Each release's notes on GitHub are taken from its section here.
Write upcoming changes under **Unreleased**; `release.ps1` turns that section into the new version.

## [Unreleased]

## [1.2.4] - 2026-12-17

### Changed
- **New Project** now creates a complete project instead of a single file: `main.tex` (report with title page, abstract, table of contents and bibliography), `chapters/introduction.tex`, `chapters/background.tex` and `chapters/conclusion.tex`, an `images` folder (already on `\graphicspath`) and `references.bib` with a sample entry. It compiles as is. A folder that already has a `main.tex` is opened without adding anything.

## [1.2.3] - 2026-12-17

### Added
- **Zotero references.** *Format → Cite from Zotero…* (`Ctrl+Shift+C`) or **Cite** on the formatting toolbar opens your Zotero library. Choose My Library, a group library or a collection (remembered per project), then search by title, author or year and pick items to insert `\cite{…}`, or click **Add All** to fill the project's `.bib` file with the whole library or collection. Only entries the `.bib` doesn't have yet are added (the file named in `\bibliography{}` / `\addbibresource{}`, else `references.bib`). Needs Zotero 7 or newer running, with *Settings → Advanced → Allow other applications on this computer to communicate with Zotero* ticked.

## [1.2.2] - 2026-12-17

### Added
- **Math symbols menu.** *Format → Math Symbols* and the **Σ** button on the formatting toolbar list about 130 symbols and structures (Greek letters, operators like `\cdot`, relations, arrows, `\sum`, `\frac`, `\sqrt`…), each shown next to its code. Click one to insert it. Structures like `\frac{}{}` wrap the selected text and put the cursor inside the braces.

## [1.2.1] - 2026-12-16

### Added
- **Shell escape** box in the toolbar, remembered per project, for packages that run programs while compiling, such as `minted`. When one fails because shell escape is off, QTeX asks once whether to turn it on.
- **Picks the right engine.** `% !TEX program = lualatex` in the main file and `$pdf_mode` in `.latexmkrc` choose the engine. If pdfLaTeX fails because the document needs XeLaTeX or LuaLaTeX (`fontspec`, `unicode-math`…), QTeX switches to lualatex and compiles again.
- **MiKTeX: missing fonts.** When a font can't be found (e.g. TeX Gyre Pagella, Lato), QTeX offers to install the MiKTeX package that has it, updates LuaLaTeX's font list and compiles again.
- Hints in Problems when `minted` needs Python, when MiKTeX didn't install a missing package, and when QTeX runs as administrator.

### Fixed
- **MiKTeX: errors missing from Problems.** MiKTeX cuts its logs into 79-character lines, so an error from a file with a long path (like `fontspec`'s "requires either XeTeX or LuaTeX") never showed up, and warnings were cut off ("…on inpu"). QTeX now rejoins those lines and asks MiKTeX for unbroken ones. Package errors show their whole message.
- Python, Perl or MiKTeX installed while QTeX is open are found without restarting it.
- A project without a saved engine now starts with pdflatex (or the one its files ask for) instead of the last project's.

## [1.2.0] - 2026-11-12

### Added
- **Word count.** The status bar shows the main text's word count and updates a moment after you stop typing; with text selected it shows e.g. "42 of 3 120 words". Click it, or use *Edit → Word Count…*, for the details: **Total**, **Main text** (without the title page, headings, captions, footnotes and tables), each of those separately, equations and bibliography (not counted as words), and the main text per file. It counts the whole project, following `\input`/`\include`, including unsaved changes. A custom `titlepage` counts as title page, and math, code, comments and `\cite`/`\ref` keys are left out.

## [1.1.0] - 2026-10-24

### Added
- **Overleaf's keyboard shortcuts**: `Ctrl+B` bold, `Ctrl+I` italics (press again to undo), `Ctrl+D` delete line, `Ctrl+Shift+D` duplicate, `Alt+↑/↓` move lines, `Alt+Shift+↑/↓` copy lines, `Ctrl+U`/`Ctrl+Shift+U` upper/lower case, `Ctrl+]`/`Ctrl+[` and `Tab`/`Shift+Tab` (with a selection) to indent, `Ctrl+Shift+L` go to line, `Ctrl+G`/`Ctrl+Shift+G` find next/previous, and `Ctrl+S` / `Ctrl+.` to compile.
- **Formatting toolbar** above the editor and a new **Format** menu, like Overleaf's toolbar: bold, italics, inline/display math, link, bullet list, numbered list, table and figure. Lists turn the selected lines into `\item`s; *Table* asks for rows and columns. Shortcuts for the toolbar-only actions: `Ctrl+M` math, `Ctrl+K` link, `Ctrl+Shift+I` bullet list, `Ctrl+Shift+N` numbered list, `Ctrl+Shift+T` table. These avoid `Ctrl+Shift+7/8` and `Ctrl+Alt`, which clash with `/` and AltGr characters on many non-US keyboards.
- *View → Show Formatting Toolbar* to hide the toolbar.

### Changed
- `Ctrl+B` is now **bold**, as in Overleaf. Show/hide the project tree moved to `Ctrl+Shift+E`.
- `Ctrl+S` saves **and compiles**, as in Overleaf. The toolbar's *Save* button still only saves.

## [1.0.8] - 2026-10-24

### Changed
- **Export PDF** asks for the **folder, title and authors** in one small window. The file is named after the title, with a live preview of the full path. Title and authors start from the document (`\title`/`\author`, or hyperref's `pdftitle`/`pdfauthor`). Your edits are remembered per project until the document's own title or authors change.

## [1.0.7] - 2026-10-23

### Changed
- **Export PDF** now just asks for a folder. The file is named after the document's title, and the title and authors are set automatically. The last folder is remembered per project. If the document sets `\hypersetup{pdftitle=..., pdfauthor=...}`, those values are used instead.

### Fixed
- The exported title no longer includes things like a logo's file name or spacing from `\includegraphics{...}\\[6pt]` in `\title{}`. Images, spacing, colors, notes and links' URLs are now left out.

## [1.0.6] - 2026-10-23

### Added
- **Export PDF** (*File → Export PDF…*, `Ctrl+E`, or the toolbar button): save the PDF under any name and folder, with its **title, authors, subject and keywords** set. These are the properties Windows Explorer, Acrobat and browsers show. Title and authors are filled in from the document's `\title{}` and `\author{}`, accents included. Choices are remembered per project, and the document is compiled first if it has unsaved or newer changes.

## [1.0.5] - 2026-10-23

### Added
- **Automatic updates.** When QTeX opens, it checks GitHub for a newer release. If there is one, it shows what's new and offers *Update now*, *Later* or *Skip this version*. *Update now* downloads the installer, verifies its SHA-256 checksum, closes QTeX (asking to save unsaved work first), installs the update and reopens QTeX. Portable copies offer to open the download page instead.
- *Help → Check for Updates…*, and *Help → Check for Updates at Startup* to turn the automatic check off.

## [1.0.4] - 2026-10-23

### Added
- **Light and dark themes**: *View → Theme* offers Light, Dark, or System (follow Windows). It switches instantly and is remembered. Syntax colors are tuned for each, and the Windows title bar follows the theme.

## [1.0.3] - 2026-10-23

### Added
- **Search** (`Ctrl+F`): a find bar under the editor highlights every match and shows "3 of 12". `Enter`/`Shift+Enter` or `F3`/`Shift+F3` move between matches, with *Match case* and *Whole words* options. `Esc` closes it.
- **Hide the Problems/Log panel** with `Ctrl+Shift+M` (View menu) or the ✕ on the panel. It stays hidden, even after a failed compile, until you show it again; the status bar then reminds you of the shortcut.
- New **Edit** menu with Find, Find Next/Previous and Toggle Comment.

## [1.0.2] - 2026-10-22

### Added
- **Highlight source** button on the PDF toolbar: point at the PDF and the matching line is highlighted in the editor (switching tabs if it's in another file).
- `Ctrl+click` on the PDF jumps to that line in the editor.
- *Sync PDF to Cursor* (`Ctrl+J`) now outlines the matching text in the PDF for a moment.
- `Shift` + mouse wheel scrolls the PDF sideways when zoomed in; `Ctrl` + mouse wheel zooms.
- **Help → Keyboard Shortcuts** (`F1`): searchable list of every shortcut.
- *Toggle Comment* now shows its `Ctrl+/` shortcut in the View menu.

### Fixed
- Zooming in or out from *Fit width* / *Fit page* now continues from the current size instead of jumping to 100%.
- `Shift+Enter` now starts a real new line (without indentation). Before, it inserted a special line break that made line numbers in the editor drift from the file, so error markers and PDF sync could land on the wrong line.

## [1.0.1] - 2026-10-22

### Fixed
- The project tree hidden with `Ctrl+B` no longer reappears when you type, switch tabs or compile. It also stays hidden after restarting.

### Added
- Help → About, with version and license.

## [1.0.0] - 2026-10-22

First release.

- Opens whole LaTeX projects: file tree, tabs, automatic main-file detection, `% !TEX root` support.
- Live PDF preview that recompiles as you type.
- Built-in build pipeline (LaTeX, BibTeX/Biber, makeindex, reruns), so no Perl or latexmk is needed. latexmk is optional.
- Problems panel with errors and warnings per file; click one to jump to it.
- SyncTeX: jump from the cursor to the matching spot in the PDF (`Ctrl+J`).
- Windows installer and portable zip.
