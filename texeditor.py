#!/usr/bin/env python3
"""
QTeX — a small local LaTeX editor for whole projects, with live PDF preview.
Copyright (C) 2026 André Lopes

This program is free software: you can redistribute it and/or modify it under the
terms of the GNU General Public License as published by the Free Software Foundation,
either version 3 of the License, or (at your option) any later version.
This program is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. See the GNU General Public License (LICENSE file) for details.

Requires: Python 3.9+, PySide6 (python -m pip install PySide6), TeX Live or MiKTeX.
Run:      python texeditor.py                 (reopens the last project)
          python texeditor.py path/to/folder  (opens a project folder)
          python texeditor.py path/to/file.tex
"""
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unicodedata
from urllib.parse import quote

from PySide6.QtCore import (QBuffer, QByteArray, QDir, QEvent, QFile, QLocale, QObject,
                            QFileSystemWatcher, QIODevice, QPointF, QProcess,
                            QProcessEnvironment, QRect, QRectF,
                            QRegularExpression, QSettings, QSize,
                            QSortFilterProxyModel, Qt, QTimer, QUrl, Signal)
from PySide6.QtGui import (QAction, QActionGroup, QColor, QDesktopServices, QFont, QPalette, QShortcut,
                           QTextDocument,
                           QFontDatabase, QGuiApplication, QKeySequence,
                           QPainter, QPen,
                           QSyntaxHighlighter, QTextCharFormat, QTextCursor,
                           QTextFormat)
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox,
                               QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFileSystemModel, QHBoxLayout,
                               QFormLayout, QHeaderView, QLineEdit, QProgressDialog, QSpinBox,
                               QStyleFactory, QTextBrowser, QToolButton,
                               QTreeWidget, QTreeWidgetItem,
                               QInputDialog, QLabel, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu,
                               QMessageBox, QPlainTextEdit, QPushButton,
                               QSplitter, QStackedWidget, QStatusBar,
                               QTabWidget, QTextEdit, QToolBar, QTreeView,
                               QVBoxLayout, QWidget)

APP_NAME = "QTeX"

# Files opened in the editor; anything else opens in the system's default app.
TEXT_EXTS = {".tex", ".bib", ".sty", ".cls", ".bst", ".bbx", ".cbx", ".dtx", ".ins",
             ".txt", ".md", ".cfg", ".def", ".tikz", ".pgf", ".csv", ".dat", ".ltx",
             ".latexmkrc", ".py", ".json", ".yaml", ".yml", ".log"}
# Build by-products hidden from the project tree.
AUX_EXTS = (".aux", ".log", ".out", ".toc", ".fls", ".fdb_latexmk", ".synctex.gz",
            ".synctex", ".bbl", ".blg", ".bcf", ".run.xml", ".nav", ".snm", ".lof",
            ".lot", ".xdv", ".idx", ".ilg", ".ind", ".glo", ".gls", ".glg", ".ist",
            ".vrb", ".synctex(busy)", ".dvi")

NEW_DOC = r"""\documentclass[11pt]{article}
\usepackage[utf8]{inputenc}
\usepackage[T1]{fontenc}
\usepackage{amsmath, amssymb}
\usepackage{graphicx}
\usepackage{hyperref}

\title{Untitled}
\author{}
\date{\today}

\begin{document}
\maketitle

\section{Introduction}
Hello, \LaTeX! Here is an equation:
\begin{equation}
  e^{i\pi} + 1 = 0
\end{equation}

\end{document}
"""

# File → New Project: path → content (None = an empty folder). Chapters live in their own files.
NEW_PROJECT = {
    "main.tex": r"""\documentclass[11pt]{report}
\usepackage[utf8]{inputenc}
\usepackage[T1]{fontenc}
\usepackage{amsmath, amssymb}
\usepackage{graphicx}
\graphicspath{{images/}}   % \includegraphics finds pictures in the images folder
\usepackage{hyperref}

\title{Untitled}
\author{}
\date{\today}

\begin{document}
\maketitle

\begin{abstract}
A short summary of the work.
\end{abstract}

\tableofcontents

% Each chapter is a file in the chapters folder
\input{chapters/introduction}
\input{chapters/background}
\input{chapters/conclusion}

\bibliographystyle{plain}
\bibliography{references}   % references.bib

\end{document}
""",
    "chapters/introduction.tex": r"""% !TEX root = ../main.tex

\chapter{Introduction}
\label{chap:introduction}

Write the introduction here. Cite entries from \texttt{references.bib}
like this~\cite{lamport1994latex}, and refer to other chapters like
Chapter~\ref{chap:background}.
""",
    "chapters/background.tex": r"""% !TEX root = ../main.tex

\chapter{Background}
\label{chap:background}

\section{Equations}
Equations are numbered automatically:
\begin{equation}
  e^{i\pi} + 1 = 0
  \label{eq:euler}
\end{equation}
and referred to as Equation~\eqref{eq:euler}.

\section{Figures}
Pictures go in the \texttt{images} folder. Uncomment the figure below and
replace \texttt{my-picture} with your file's name.

% \begin{figure}[h]
%     \centering
%     \includegraphics[width=0.7\linewidth]{my-picture}
%     \caption{A caption.}
%     \label{fig:my-picture}
% \end{figure}
""",
    "chapters/conclusion.tex": r"""% !TEX root = ../main.tex

\chapter{Conclusion}
\label{chap:conclusion}

Summarise the results here.
""",
    "references.bib": r"""@book{lamport1994latex,
  title     = {{\LaTeX}: A Document Preparation System},
  author    = {Lamport, Leslie},
  edition   = {2},
  publisher = {Addison-Wesley},
  year      = {1994}
}
""",
    "images": None,
}


def norm(p):
    """Canonical key for comparing paths (handles / vs \\ and case on Windows)."""
    return os.path.normcase(os.path.normpath(os.path.abspath(p)))


def is_text_file(path):
    name = os.path.basename(path).lower()
    return os.path.splitext(name)[1] in TEXT_EXTS or name in TEXT_EXTS


def read_text(path):
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        return f.read().replace("\r\n", "\n")


def looks_like_main(path):
    try:
        head = read_text(path)[:20000]
    except OSError:
        return False
    return "\\documentclass" in head and "\\begin{document}" in head


def tex_root_magic(path):
    """Return the main file named by a '% !TEX root = ...' comment, if any."""
    try:
        head = read_text(path)[:3000]
    except OSError:
        return None
    m = re.search(r"^\s*%\s*!\s*TEX\s+root\s*=\s*(.+?)\s*$", head, re.M | re.I)
    if m:
        target = os.path.normpath(os.path.join(os.path.dirname(path), m[1]))
        if os.path.isfile(target):
            return target
    return None


def settings_key(prefix, root):
    return f"{prefix}/{hashlib.md5(norm(root).encode()).hexdigest()}"


# --------------------------------------------------------------------------- #
#  Themes (View → Theme)
# --------------------------------------------------------------------------- #
THEMES = ("system", "light", "dark")
_SYSTEM_LOOK = {}   # style name and palette Qt chose at startup, to restore "System"

SYNTAX_COLORS = {
    #            environments  sectioning  input/include  commands   brackets   math       comments
    "light": dict(env="#a626a4", sect="#b06d00", incl="#d14d00", cmd="#1f62c4", brace="#8a8a8a",
                  math="#1d8a4a", comment="#8a8a8a"),
    "dark":  dict(env="#d19af0", sect="#f0c040", incl="#ff9a52", cmd="#6cb6ff", brace="#8f8f8f",
                  math="#62d38f", comment="#7f8a8f"),
}


def _palette(colors):
    pal = QPalette()
    roles = {
        QPalette.Window: "window", QPalette.WindowText: "text", QPalette.Base: "base",
        QPalette.AlternateBase: "alt", QPalette.Text: "text", QPalette.Button: "button",
        QPalette.ButtonText: "text", QPalette.BrightText: "bright", QPalette.Highlight: "highlight",
        QPalette.HighlightedText: "hl_text", QPalette.ToolTipBase: "tooltip", QPalette.ToolTipText: "text",
        QPalette.PlaceholderText: "placeholder", QPalette.Link: "link", QPalette.Light: "light",
        QPalette.Midlight: "midlight", QPalette.Mid: "mid", QPalette.Dark: "dark", QPalette.Shadow: "shadow",
    }
    for role, key in roles.items():
        pal.setColor(role, QColor(colors[key]))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor(colors["disabled"]))
    pal.setColor(QPalette.Disabled, QPalette.Highlight, QColor(colors["mid"]))
    return pal


LIGHT_PALETTE = dict(window="#f3f3f3", text="#1f1f1f", base="#ffffff", alt="#f2f4f7", button="#f3f3f3",
                     bright="#ffffff", highlight="#2f6fd6", hl_text="#ffffff", tooltip="#ffffdc",
                     placeholder="#8a8a8a", link="#1f62c4", light="#ffffff", midlight="#e6e6e6",
                     mid="#b8b8b8", dark="#a0a0a0", shadow="#6e6e6e", disabled="#a0a0a0")
DARK_PALETTE = dict(window="#2b2d30", text="#e3e3e3", base="#1e1f22", alt="#25272b", button="#34363a",
                    bright="#ffffff", highlight="#3574f0", hl_text="#ffffff", tooltip="#3c3f41",
                    placeholder="#7f8389", link="#6cb6ff", light="#4a4d52", midlight="#3e4146",
                    mid="#2a2c2f", dark="#1b1c1e", shadow="#000000", disabled="#6f737a")


def _dark_checkbox_css():
    tick = resource_path("assets", "check-light.svg").replace("\\", "/")
    return ("QCheckBox::indicator { width: 13px; height: 13px; border: 1px solid #8a8f98; border-radius: 3px;"
            " background: #1e1f22; }"
            "QCheckBox::indicator:hover { border-color: #b4b9c2; }"
            "QCheckBox::indicator:checked { background: #3574f0; border-color: #3574f0;"
            f" image: url({tick}); }}"
            "QCheckBox::indicator:disabled { border-color: #4a4d52; background: #2b2d30; }")


def is_dark():
    return QApplication.palette().color(QPalette.Window).lightness() < 128


def apply_theme(mode):
    """mode: 'system' (follow Windows), 'light' or 'dark'. Safe to call while the app is running."""
    app = QApplication.instance()
    if not _SYSTEM_LOOK:
        _SYSTEM_LOOK["style"] = app.style().name() or "Fusion"
        _SYSTEM_LOOK["palette"] = QPalette(app.palette())
    hints = app.styleHints()
    if mode in ("light", "dark"):
        if app.style().name().lower() != "fusion":
            app.setStyle(QStyleFactory.create("Fusion"))
        app.setPalette(_palette(LIGHT_PALETTE if mode == "light" else DARK_PALETTE))
        # Fusion draws checkbox outlines darker than the window, which vanishes on a dark background
        app.setStyleSheet(_dark_checkbox_css() if mode == "dark" else "")
        try:  # also tells Windows, so the title bar matches
            hints.setColorScheme(Qt.ColorScheme.Light if mode == "light" else Qt.ColorScheme.Dark)
        except AttributeError:
            pass
    else:
        try:
            hints.setColorScheme(Qt.ColorScheme.Unknown)
        except AttributeError:
            pass
        app.setStyleSheet("")
        if app.style().name().lower() != _SYSTEM_LOOK["style"].lower():
            style = QStyleFactory.create(_SYSTEM_LOOK["style"])
            if style is not None:
                app.setStyle(style)
        app.setPalette(_SYSTEM_LOOK["palette"])


# Format → Math Symbols: "preview code" pairs per submenu. ¦ is where the cursor (or selection) goes.
MATH_SYMBOLS = {
    "Greek": r"""α \alpha β \beta γ \gamma δ \delta ε \epsilon ϵ \varepsilon ζ \zeta η \eta θ \theta
        ϑ \vartheta ι \iota κ \kappa λ \lambda μ \mu ν \nu ξ \xi π \pi ρ \rho σ \sigma τ \tau
        υ \upsilon φ \phi ϕ \varphi χ \chi ψ \psi ω \omega Γ \Gamma Δ \Delta Θ \Theta Λ \Lambda
        Ξ \Xi Π \Pi Σ \Sigma Φ \Phi Ψ \Psi Ω \Omega""",
    "Operators": r"""· \cdot × \times ÷ \div ± \pm ∓ \mp ∘ \circ ∗ \ast ⋆ \star • \bullet ⊕ \oplus
        ⊗ \otimes ∩ \cap ∪ \cup ∧ \wedge ∨ \vee ¬ \neg ∖ \setminus""",
    "Relations": r"""≤ \leq ≥ \geq ≠ \neq ≈ \approx ≡ \equiv ∼ \sim ≃ \simeq ≅ \cong ∝ \propto
        ≪ \ll ≫ \gg ∈ \in ∉ \notin ∋ \ni ⊂ \subset ⊆ \subseteq ⊃ \supset ⊇ \supseteq
        ⊥ \perp ∥ \parallel ∣ \mid""",
    "Arrows": r"""→ \to ← \leftarrow ↔ \leftrightarrow ⇒ \Rightarrow ⇐ \Leftarrow ⇔ \Leftrightarrow
        ⟹ \implies ⟺ \iff ↦ \mapsto ↑ \uparrow ↓ \downarrow ⟶ \longrightarrow""",
    "Big Operators": r"""∑ \sum_{¦}^{} ∏ \prod_{¦}^{} ∫ \int_{¦}^{} ∬ \iint ∮ \oint lim \lim_{¦}
        ⋃ \bigcup_{¦} ⋂ \bigcap_{¦} max \max min \min sin \sin cos \cos tan \tan
        log \log ln \ln exp \exp""",
    "Structures": r"""a⁄b \frac{¦}{} √x \sqrt{¦} ⁿ√x \sqrt[¦]{} xⁿ ^{¦} xₙ _{¦} (ⁿₖ) \binom{¦}{}
        x̂ \hat{¦} x̄ \bar{¦} x⃗ \vec{¦} ẋ \dot{¦} x̃ \tilde{¦} (x) \left(¦\right)
        ℝ \mathbb{¦} 𝒜 \mathcal{¦} abc \text{¦}""",
    "Misc": r"""∞ \infty ∂ \partial ∇ \nabla ∀ \forall ∃ \exists ∅ \emptyset … \ldots ⋯ \cdots
        ⋮ \vdots ⋱ \ddots ℏ \hbar ℓ \ell ∠ \angle ° ^\circ ′ \prime ∴ \therefore ∵ \because""",
}


# --------------------------------------------------------------------------- #
#  Syntax highlighting
# --------------------------------------------------------------------------- #
class LatexHighlighter(QSyntaxHighlighter):
    def __init__(self, doc):
        super().__init__(doc)
        self.comment_re = QRegularExpression(r"(?<!\\)%.*$")
        self.update_colors(rehighlight=False)

    def update_colors(self, rehighlight=True):
        """Pick the syntax colors for the current (light or dark) theme."""
        c = SYNTAX_COLORS["dark" if is_dark() else "light"]

        def fmt(color, bold=False, italic=False):
            f = QTextCharFormat()
            f.setForeground(QColor(color))
            if bold:
                f.setFontWeight(QFont.Bold)
            if italic:
                f.setFontItalic(True)
            return f

        self.rules = [
            (QRegularExpression(r"\\(begin|end)\{[^}]*\}"), fmt(c["env"], bold=True)),
            (QRegularExpression(r"\\(part|chapter|section|subsection|subsubsection|paragraph)\*?"),
             fmt(c["sect"], bold=True)),
            (QRegularExpression(r"\\(input|include|includegraphics|bibliography|addbibresource)\b"),
             fmt(c["incl"], bold=True)),
            (QRegularExpression(r"\\[A-Za-z@]+\*?|\\."), fmt(c["cmd"])),
            (QRegularExpression(r"[{}\[\]]"), fmt(c["brace"])),
            (QRegularExpression(r"\$[^$\n]*\$|\\\([^\n]*?\\\)"), fmt(c["math"])),
        ]
        self.comment_fmt = fmt(c["comment"], italic=True)
        if rehighlight:
            self.rehighlight()

    def highlightBlock(self, text):
        for regex, f in self.rules:
            it = regex.globalMatch(text)
            while it.hasNext():
                m = it.next()
                self.setFormat(m.capturedStart(), m.capturedLength(), f)
        m = self.comment_re.match(text)
        if m.hasMatch():
            self.setFormat(m.capturedStart(), m.capturedLength(), self.comment_fmt)


# --------------------------------------------------------------------------- #
#  Code editor with line numbers
# --------------------------------------------------------------------------- #
class LineNumberArea(QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self):
        return QSize(self.editor.line_number_width(), 0)

    def paintEvent(self, event):
        self.editor.paint_line_numbers(event)


class CodeEditor(QPlainTextEdit):
    def __init__(self, path):
        super().__init__()
        self.path = path
        font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        font.setPointSize(11)
        self.setFont(font)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 2)
        self.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.error_lines = set()
        self.search_matches = []         # QTextCursors of find-bar matches (highlighted)
        self.sync_line = None            # line highlighted from the PDF (1-based)
        self._sync_timer = QTimer(self, singleShot=True)
        self._sync_timer.timeout.connect(self.clear_sync_line)

        self.number_area = LineNumberArea(self)
        self.blockCountChanged.connect(self._update_margin)
        self.updateRequest.connect(self._update_number_area)
        self.cursorPositionChanged.connect(self._highlight_current_line)
        self._update_margin()
        self._highlight_current_line()
        if os.path.splitext(path)[1].lower() in (".tex", ".sty", ".cls", ".bib", ".ltx", ".tikz", ".dtx"):
            self.highlighter = LatexHighlighter(self.document())

    def line_number_width(self):
        digits = len(str(max(1, self.blockCount())))
        return 14 + self.fontMetrics().horizontalAdvance("9") * digits

    def _update_margin(self, *_):
        self.setViewportMargins(self.line_number_width(), 0, 0, 0)

    def _update_number_area(self, rect, dy):
        if dy:
            self.number_area.scroll(0, dy)
        else:
            self.number_area.update(0, rect.y(), self.number_area.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_margin()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        cr = self.contentsRect()
        self.number_area.setGeometry(QRect(cr.left(), cr.top(), self.line_number_width(), cr.height()))

    def paint_line_numbers(self, event):
        painter = QPainter(self.number_area)
        pal = self.palette()
        painter.fillRect(event.rect(), pal.alternateBase())
        block = self.firstVisibleBlock()
        num = block.blockNumber()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        current = self.textCursor().blockNumber()
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                line = num + 1
                if line in self.error_lines:
                    painter.fillRect(0, top, self.number_area.width(), bottom - top, QColor(224, 27, 36, 70))
                painter.setPen(pal.text().color() if num == current else QColor("#888"))
                painter.drawText(0, top, self.number_area.width() - 6, self.fontMetrics().height(),
                                 Qt.AlignRight, str(line))
            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
            num += 1

    def _highlight_current_line(self):
        sels = []
        sel = QTextEdit.ExtraSelection()
        c = self.palette().highlight().color()
        c.setAlpha(35)
        sel.format.setBackground(c)
        sel.format.setProperty(QTextFormat.FullWidthSelection, True)
        sel.cursor = self.textCursor()
        sel.cursor.clearSelection()
        sels.append(sel)
        for m in self.search_matches:
            if m.hasSelection():
                hit = QTextEdit.ExtraSelection()
                hit.format.setBackground(QColor(255, 150, 0, 85))
                hit.cursor = m
                sels.append(hit)
        if self.sync_line:
            block = self.document().findBlockByNumber(self.sync_line - 1)
            if block.isValid():
                hl = QTextEdit.ExtraSelection()
                hl.format.setBackground(QColor(255, 196, 0, 110))
                hl.format.setProperty(QTextFormat.FullWidthSelection, True)
                hl.cursor = QTextCursor(block)
                hl.cursor.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)  # cover wrapped lines too
                sels.append(hl)
        self.setExtraSelections(sels)

    def show_sync_line(self, line, flash_ms=0):
        """Highlight a source line (from the PDF) and scroll it into view without moving the cursor."""
        self.sync_line = max(1, line)
        self._sync_timer.stop()
        if flash_ms:
            self._sync_timer.start(flash_ms)
        self._highlight_current_line()
        block = self.document().findBlockByNumber(self.sync_line - 1)
        if not block.isValid():
            return
        geo = self.blockBoundingGeometry(block).translated(self.contentOffset())
        vp = self.viewport().rect()
        if geo.top() >= vp.top() and geo.bottom() <= vp.bottom():
            return  # already visible
        # QPlainTextEdit scrolls in layout lines: count the lines above the block, then centre it.
        lines_above = 0
        b = self.document().firstBlock()
        while b.isValid() and b.blockNumber() < block.blockNumber():
            lines_above += max(1, b.lineCount()) if b.isVisible() else 0
            b = b.next()
        visible_lines = max(1, int(vp.height() / max(1, self.fontMetrics().lineSpacing())))
        self.verticalScrollBar().setValue(max(0, lines_above - visible_lines // 2))

    def clear_sync_line(self):
        if self.sync_line is not None:
            self.sync_line = None
            self._highlight_current_line()

    def set_error_lines(self, lines):
        self.error_lines = set(lines)
        self.number_area.update()

    def goto_line(self, line):
        block = self.document().findBlockByNumber(max(0, line - 1))  # logical line, not wrapped line
        self.setTextCursor(QTextCursor(block))
        self.centerCursor()
        self.setFocus()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not e.modifiers() & Qt.ControlModifier:
            if e.modifiers() & Qt.ShiftModifier:
                # Qt's default Shift+Enter inserts a Unicode line separator (U+2028): the editor counts it
                # as the same line while the saved file gets a real newline, so line numbers drift.
                self.textCursor().insertBlock()
                self.ensureCursorVisible()
                return
            indent = re.match(r"\s*", self.textCursor().block().text()).group(0)
            super().keyPressEvent(e)
            self.insertPlainText(indent)
            return
        if e.key() == Qt.Key_Slash and e.modifiers() & Qt.ControlModifier:
            self.toggle_comment()
            return
        if e.key() == Qt.Key_Backtab or (e.key() == Qt.Key_Tab and e.modifiers() & Qt.ShiftModifier):
            self.indent_lines(more=False)
            return
        if e.key() == Qt.Key_Tab and not e.modifiers() and self.textCursor().hasSelection():
            self.indent_lines(more=True)
            return
        super().keyPressEvent(e)

    # ---------------------------------------------------------------- editing commands (Overleaf-style)
    INDENT = "    "

    def _line_range(self):
        """(first_block, last_block) covered by the cursor/selection (a selection ending at column 0
        of a line doesn't include that line)."""
        c = self.textCursor()
        doc = self.document()
        start, end = sorted((c.selectionStart(), c.selectionEnd()))
        first = doc.findBlock(start)
        last = doc.findBlock(end)
        if c.hasSelection() and end == last.position() and last != first:
            last = last.previous()
        return first, last

    def _select_blocks(self, first, last):
        c = QTextCursor(self.document())
        c.setPosition(first.position())
        c.setPosition(last.position() + len(last.text()), QTextCursor.KeepAnchor)
        return c

    def wrap_command(self, cmd):
        """Bold/italic: wrap the selection in \\cmd{...}, or unwrap it if it's already wrapped (toggle).
        With no selection, insert \\cmd{} and put the cursor inside."""
        c = self.textCursor()
        doc_text = self.toPlainText()
        opener = "\\" + cmd + "{"
        c.beginEditBlock()
        if c.hasSelection():
            a, b = c.selectionStart(), c.selectionEnd()
            sel = c.selectedText().replace("\u2029", "\n")
            inner = re.fullmatch(re.escape(opener) + r"(.*)\}", sel, re.S)
            if inner:                                            # selection is "\cmd{text}" -> "text"
                c.insertText(inner.group(1))
                c.setPosition(a)
                c.setPosition(a + len(inner.group(1)), QTextCursor.KeepAnchor)
            elif doc_text[max(0, a - len(opener)):a] == opener and doc_text[b:b + 1] == "}":   # "\cmd{[text]}"
                c.setPosition(b)
                c.setPosition(b + 1, QTextCursor.KeepAnchor)
                c.removeSelectedText()
                c.setPosition(a - len(opener))
                c.setPosition(a, QTextCursor.KeepAnchor)
                c.removeSelectedText()
                c.setPosition(a - len(opener))
                c.setPosition(b - len(opener), QTextCursor.KeepAnchor)
            else:
                c.insertText(opener + sel + "}")
                c.setPosition(a + len(opener))
                c.setPosition(a + len(opener) + len(sel), QTextCursor.KeepAnchor)
        else:
            pos = c.position()
            if doc_text[max(0, pos - len(opener)):pos] == opener and doc_text[pos:pos + 1] == "}":
                c.setPosition(pos - len(opener))              # empty "\cmd{|}" -> remove it
                c.setPosition(pos + 1, QTextCursor.KeepAnchor)
                c.removeSelectedText()
            else:
                c.insertText(opener + "}")
                c.setPosition(c.position() - 1)
        c.endEditBlock()
        self.setTextCursor(c)

    def wrap_text(self, before, after, placeholder=""):
        """Surround the selection (or a placeholder) with before/after, e.g. $...$."""
        c = self.textCursor()
        sel = c.selectedText().replace("\u2029", "\n") or placeholder
        a = c.selectionStart()
        c.beginEditBlock()
        c.insertText(before + sel + after)
        c.endEditBlock()
        c.setPosition(a + len(before))
        c.setPosition(a + len(before) + len(sel), QTextCursor.KeepAnchor)
        self.setTextCursor(c)

    def insert_block(self, text, cursor_marker="¦"):
        """Insert a multi-line snippet on its own lines, indented like the current line.
        cursor_marker marks where the cursor ends up."""
        c = self.textCursor()
        block = c.block()
        indent = re.match(r"\s*", block.text()).group(0)
        lines = [(indent + l if l else l) for l in text.split("\n")]
        snippet = "\n".join(lines)
        c.beginEditBlock()
        if c.hasSelection():
            c.removeSelectedText()
        if c.block().text().strip():                 # not on an empty line: start a new one
            c.movePosition(QTextCursor.EndOfBlock)
            c.insertText("\n")
        else:
            c.movePosition(QTextCursor.StartOfBlock)
            c.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
            c.removeSelectedText()
        start = c.position()
        offset = snippet.find(cursor_marker)
        c.insertText(snippet.replace(cursor_marker, ""))
        c.endEditBlock()
        if offset >= 0:
            c.setPosition(start + offset)
        self.setTextCursor(c)

    def make_list(self, env):
        """Turn the selected lines into an itemize/enumerate list, or insert an empty one."""
        c = self.textCursor()
        if c.hasSelection():
            first, last = self._line_range()
            lines, b = [], first
            while True:
                lines.append(b.text())
                if b == last:
                    break
                b = b.next()
            indent = re.match(r"\s*", lines[0]).group(0)
            items = [l.strip() for l in lines if l.strip()]
            items = [re.sub(r"^(\\item\s*|[-*•]\s+|\d+[.)]\s+)", "", it) for it in items]   # drop existing bullets
            body = "\n".join(f"{indent}{self.INDENT}\\item {it}" for it in items)
            text = f"{indent}\\begin{{{env}}}\n{body}\n{indent}\\end{{{env}}}"
            sc = self._select_blocks(first, last)
            sc.beginEditBlock()
            sc.insertText(text)
            sc.endEditBlock()
            self.setTextCursor(sc)
        else:
            self.insert_block(f"\\begin{{{env}}}\n{self.INDENT}\\item ¦\n\\end{{{env}}}")

    def insert_table(self, rows, cols):
        I = self.INDENT
        spec = "|" + "|".join("c" * cols) + "|"
        row = " & ".join([""] * cols)
        lines = ["\\begin{table}[h]", f"{I}\\centering", f"{I}\\begin{{tabular}}{{{spec}}}", f"{I}{I}\\hline"]
        for r in range(rows):
            cells = ["¦" if r == 0 and k == 0 else "" for k in range(cols)]
            lines.append(f"{I}{I}" + " & ".join(cells) + " \\\\")
            lines.append(f"{I}{I}\\hline")
        lines += [f"{I}\\end{{tabular}}", f"{I}\\caption{{Caption}}", f"{I}\\label{{tab:label}}", "\\end{table}"]
        self.insert_block("\n".join(lines))

    def indent_lines(self, more=True):
        first, last = self._line_range()
        c = QTextCursor(self.document())
        c.beginEditBlock()
        b = first
        while True:
            t = b.text()
            c.setPosition(b.position())
            if more:
                if t.strip() or first == last:
                    c.insertText(self.INDENT)
            else:
                n = 1 if t.startswith("\t") else min(len(self.INDENT), len(t) - len(t.lstrip(" ")))
                if n:
                    c.setPosition(b.position() + n, QTextCursor.KeepAnchor)
                    c.removeSelectedText()
            if b == last:
                break
            b = b.next()
        c.endEditBlock()
        if self.textCursor().hasSelection() or first != last:
            self.setTextCursor(self._select_blocks(first, last))

    def delete_lines(self):
        first, last = self._line_range()
        c = self._select_blocks(first, last)
        c.beginEditBlock()
        if last.next().isValid():
            c.setPosition(last.next().position(), QTextCursor.KeepAnchor)
        elif first.previous().isValid():
            c.setPosition(first.previous().position() + len(first.previous().text()))
            c.setPosition(last.position() + len(last.text()), QTextCursor.KeepAnchor)
        c.removeSelectedText()
        c.endEditBlock()
        self.setTextCursor(c)

    def duplicate(self):
        """Duplicate the selection, or the current line when nothing is selected."""
        c = self.textCursor()
        c.beginEditBlock()
        if c.hasSelection():
            a, b = c.selectionStart(), c.selectionEnd()
            sel = c.selectedText().replace("\u2029", "\n")
            c.setPosition(b)
            c.insertText(sel)
            c.setPosition(b)
            c.setPosition(b + len(sel), QTextCursor.KeepAnchor)
        else:
            col = c.positionInBlock()
            line = c.block().text()
            c.movePosition(QTextCursor.EndOfBlock)
            c.insertText("\n" + line)
            c.setPosition(c.block().position() + col)
        c.endEditBlock()
        self.setTextCursor(c)

    def move_lines(self, up=True, copy=False):
        """Alt+Up/Down moves the current/selected lines; with copy (Alt+Shift+Up/Down) copies them."""
        first, last = self._line_range()
        if not copy and ((up and not first.previous().isValid()) or (not up and not last.next().isValid())):
            return
        doc = self.document()
        cur = self.textCursor()
        start = first.position()
        end = last.position() + len(last.text())
        rel_a, rel_p = cur.anchor() - start, cur.position() - start
        text = self._select_blocks(first, last).selectedText().replace("\u2029", "\n")
        c = QTextCursor(doc)
        c.beginEditBlock()
        if copy:
            if up:                      # copy above; cursor stays on the upper copy
                c.setPosition(start)
                c.insertText(text + "\n")
                new_start = start
            else:                       # copy below; cursor moves to the lower copy
                c.setPosition(end)
                c.insertText("\n" + text)
                new_start = end + 1
        elif up:
            prev = first.previous()
            p_start, p_text = prev.position(), prev.text()
            c.setPosition(p_start)
            c.setPosition(end, QTextCursor.KeepAnchor)
            c.insertText(text + "\n" + p_text)
            new_start = p_start
        else:
            nxt = last.next()
            n_text = nxt.text()
            c.setPosition(start)
            c.setPosition(nxt.position() + len(n_text), QTextCursor.KeepAnchor)
            c.insertText(n_text + "\n" + text)
            new_start = start + len(n_text) + 1
        c.endEditBlock()
        nc = QTextCursor(doc)
        nc.setPosition(new_start + rel_a)
        nc.setPosition(new_start + rel_p, QTextCursor.KeepAnchor)
        self.setTextCursor(nc)

    def change_case(self, upper=True):
        c = self.textCursor()
        if not c.hasSelection():
            c.select(QTextCursor.WordUnderCursor)
        if not c.hasSelection():
            return
        a, b = c.selectionStart(), c.selectionEnd()
        t = c.selectedText()
        c.beginEditBlock()
        c.insertText(t.upper() if upper else t.lower())
        c.endEditBlock()
        c.setPosition(a)
        c.setPosition(b, QTextCursor.KeepAnchor)
        self.setTextCursor(c)

    def toggle_comment(self):
        cur = self.textCursor()
        start, end = sorted((cur.selectionStart(), cur.selectionEnd()))
        doc = self.document()
        first = doc.findBlock(start).blockNumber()
        last = doc.findBlock(end).blockNumber()
        blocks = [doc.findBlockByNumber(i) for i in range(first, last + 1)]
        all_commented = all(b.text().lstrip().startswith("%") or not b.text().strip() for b in blocks)
        cur.beginEditBlock()
        for b in blocks:
            c = QTextCursor(b)
            text = b.text()
            if all_commented:
                i = text.find("%")
                if i >= 0:
                    c.setPosition(b.position() + i)
                    c.setPosition(b.position() + i + (2 if text[i + 1:i + 2] == " " else 1),
                                  QTextCursor.KeepAnchor)
                    c.removeSelectedText()
            elif text.strip():
                c.insertText("% ")
        cur.endEditBlock()


# --------------------------------------------------------------------------- #
#  Find bar (Ctrl+F)
# --------------------------------------------------------------------------- #
class FindBar(QWidget):
    """Search in the current editor tab: highlights all matches, Enter/Shift+Enter to step through."""
    MAX_HIGHLIGHTS = 5000

    def __init__(self, window):
        super().__init__()
        self.main_window = window
        self.setVisible(False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 3, 6, 3)
        lay.setSpacing(4)

        self.field = QLineEdit()
        self.field.setPlaceholderText("Find")
        self.field.setClearButtonEnabled(True)
        self.field.setMinimumWidth(220)
        self.field.textChanged.connect(lambda _t: self.search(from_start_of_selection=True))
        self.field.installEventFilter(self)

        def tbtn(text, tip, slot, checkable=False):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setCheckable(checkable)
            b.setAutoRaise(True)
            (b.toggled if checkable else b.clicked).connect(slot)
            return b

        self.case_btn = tbtn("Aa", "Match case", lambda _c: self.search(from_start_of_selection=True), True)
        self.word_btn = tbtn("W", "Whole words only", lambda _c: self.search(from_start_of_selection=True), True)
        self.count = QLabel()
        self.count.setMinimumWidth(90)
        prev_btn = tbtn("▲", "Previous match (Shift+Enter, Shift+F3)", self.find_prev)
        next_btn = tbtn("▼", "Next match (Enter, F3)", self.find_next)
        close_btn = tbtn("✕", "Close (Esc)", self.close_bar)

        lay.addWidget(QLabel("Find:"))
        lay.addWidget(self.field, 1)
        lay.addWidget(self.case_btn)
        lay.addWidget(self.word_btn)
        lay.addWidget(self.count)
        lay.addWidget(prev_btn)
        lay.addWidget(next_btn)
        lay.addStretch(0)
        lay.addWidget(close_btn)

        # refresh highlights/count when the text changes (debounced)
        self._refresh = QTimer(self, singleShot=True, interval=250)
        self._refresh.timeout.connect(lambda: self.search(move=False))
        self._watched = None

    # ---- helpers
    def editor(self):
        return self.main_window.current_editor()

    def _flags(self, backward=False):
        f = QTextDocument.FindFlag(0)
        if self.case_btn.isChecked():
            f |= QTextDocument.FindCaseSensitively
        if self.word_btn.isChecked():
            f |= QTextDocument.FindWholeWords
        if backward:
            f |= QTextDocument.FindBackward
        return f

    def _watch(self, ed):
        if self._watched is ed:
            return
        if self._watched is not None:
            try:
                self._watched.textChanged.disconnect(self._refresh.start)
            except (RuntimeError, TypeError):
                pass
        self._watched = ed
        if ed is not None:
            ed.textChanged.connect(self._refresh.start)

    def _all_matches(self, ed, text):
        doc = ed.document()
        out = []
        c = QTextCursor(doc)
        flags = self._flags()
        while len(out) < self.MAX_HIGHLIGHTS:
            c = doc.find(text, c, flags)
            if c.isNull():
                break
            out.append(QTextCursor(c))
        return out

    def _update_count(self, ed):
        n = len(ed.search_matches) if ed else 0
        text = self.field.text()
        if not text:
            self.count.setText("")
            self.field.setStyleSheet("")
            return
        if n == 0:
            self.count.setText("No results")
            self.field.setStyleSheet("QLineEdit { background: #5c2b2e; color: #ffffff; }" if is_dark()
                                     else "QLineEdit { background: #f8d7d7; color: #222222; }")
            return
        self.field.setStyleSheet("")
        cur = ed.textCursor()
        idx = next((i for i, m in enumerate(ed.search_matches)
                    if m.selectionStart() == cur.selectionStart() and m.selectionEnd() == cur.selectionEnd()), None)
        more = "+" if n >= self.MAX_HIGHLIGHTS else ""
        self.count.setText(f"{idx + 1} of {n}{more}" if idx is not None else f"{n}{more} matches")

    # ---- actions
    def open_bar(self):
        ed = self.editor()
        if ed:
            sel = ed.textCursor().selectedText()
            if sel and "\u2029" not in sel and len(sel) < 200:  # use a single-line selection as the search text
                self.field.blockSignals(True)
                self.field.setText(sel)
                self.field.blockSignals(False)
        self.setVisible(True)
        self.field.setFocus()
        self.field.selectAll()
        self.search(move=False)

    def close_bar(self):
        self.setVisible(False)
        for i in range(self.main_window.tabs.count()):
            ed = self.main_window.tabs.widget(i)
            if ed.search_matches:
                ed.search_matches = []
                ed._highlight_current_line()
        self._watch(None)
        ed = self.editor()
        if ed:
            ed.setFocus()

    def tab_changed(self):
        if self.isVisible():
            self.search(move=False)

    def search(self, move=True, from_start_of_selection=False):
        """Re-highlight all matches. With move, select the first match at/after the cursor."""
        ed = self.editor()
        self._watch(ed if self.isVisible() else None)
        if ed is None:
            self.count.setText("")
            return
        if not self.isVisible():  # never leave highlights behind while the bar is closed
            if ed.search_matches:
                ed.search_matches = []
                ed._highlight_current_line()
            return
        text = self.field.text()
        ed.search_matches = self._all_matches(ed, text) if text else []
        if move and text and ed.search_matches:
            cur = ed.textCursor()
            start = cur.selectionStart() if from_start_of_selection else cur.position()
            nxt = next((m for m in ed.search_matches if m.selectionStart() >= start), ed.search_matches[0])
            ed.setTextCursor(QTextCursor(nxt))
            ed.centerCursor() if not self._visible(ed) else None
        ed._highlight_current_line()
        self._update_count(ed)

    def _visible(self, ed):
        r = ed.cursorRect()
        return ed.viewport().rect().contains(r)

    def _step(self, backward):
        ed = self.editor()
        text = self.field.text()
        if not ed or not text:
            if not self.isVisible():
                self.open_bar()
            return
        if not self.isVisible():
            self.setVisible(True)
        doc = ed.document()
        cur = ed.textCursor()
        found = doc.find(text, cur, self._flags(backward))
        if found.isNull():  # wrap around
            c = QTextCursor(doc)
            if backward:
                c.movePosition(QTextCursor.End)
            found = doc.find(text, c, self._flags(backward))
            if not found.isNull():
                self.main_window.status.showMessage("Search wrapped around", 1500)
        if found.isNull():
            self.search(move=False)
            return
        ed.setTextCursor(found)
        if not self._visible(ed):
            ed.centerCursor()
        self.search(move=False)

    def find_next(self):
        self._step(False)

    def find_prev(self):
        self._step(True)

    def eventFilter(self, obj, e):
        if obj is self.field and e.type() == QEvent.KeyPress:
            if e.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.find_prev() if e.modifiers() & Qt.ShiftModifier else self.find_next()
                return True
            if e.key() == Qt.Key_Escape:
                self.close_bar()
                return True
        return super().eventFilter(obj, e)


# --------------------------------------------------------------------------- #
#  Project tree
# --------------------------------------------------------------------------- #
class ProjectModel(QFileSystemModel):
    """File system model that shows the main file in bold."""
    main_key = None

    def data(self, index, role=Qt.DisplayRole):
        if role == Qt.FontRole and index.column() == 0 and self.main_key \
                and norm(self.filePath(index)) == self.main_key:
            f = QFont()
            f.setBold(True)
            return f
        return super().data(index, role)


class HideAuxProxy(QSortFilterProxyModel):
    def filterAcceptsRow(self, row, parent):
        src = self.sourceModel()
        idx = src.index(row, 0, parent)
        if src.isDir(idx):
            return True
        return not src.fileName(idx).lower().endswith(AUX_EXTS)


# --------------------------------------------------------------------------- #
#  PDF preview
# --------------------------------------------------------------------------- #
class PdfOverlay(QWidget):
    """Transparent layer over the PDF that draws SyncTeX highlight boxes."""

    def __init__(self, preview):
        super().__init__(preview.view.viewport())
        self.preview = preview
        self.box = None            # (page, QRectF in PDF points)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self._timer = QTimer(self, singleShot=True)
        self._timer.timeout.connect(self.clear)

    def flash(self, page, rect, ms=2500):
        self.box = (page, rect)
        self._timer.start(ms)
        self.raise_()
        self.update()

    def clear(self):
        self.box = None
        self.update()

    def paintEvent(self, _e):
        if not self.box:
            return
        r = self.preview.points_to_viewport(*self.box)
        if r is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(230, 150, 0), 2))
        p.setBrush(QColor(255, 196, 0, 70))
        p.drawRoundedRect(r.adjusted(-3, -3, 3, 3), 3, 3)


class PdfPreview(QWidget):
    # page (0-based), x, y in PDF points from the top-left, jump (True = Ctrl+click, False = hover)
    sourceRequested = Signal(int, float, float, bool)
    hoverLeft = Signal()

    def __init__(self):
        super().__init__()
        self.doc = QPdfDocument(self)
        self.view = QPdfView(self)
        self.view.setDocument(self.doc)
        self.view.setPageMode(QPdfView.PageMode.MultiPage)
        self.view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        self.view.setPageSpacing(12)
        self._buffer = None

        bar = QToolBar()
        self.page_label = QLabel(" – ")
        for text, slot in (("−", self.zoom_out), ("+", self.zoom_in),
                           ("Fit width", self.fit_width), ("Fit page", self.fit_page)):
            a = QAction(text, self)
            a.triggered.connect(slot)
            bar.addAction(a)
        bar.addSeparator()
        self.track_action = QAction("Highlight source", self)
        self.track_action.setCheckable(True)
        self.track_action.setToolTip("Highlight source: point at the PDF to highlight the matching line "
                                     "in the editor.\nCtrl+click on the PDF jumps to that line (always available).")
        bar.addAction(self.track_action)
        bar.addSeparator()
        bar.addWidget(self.page_label)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(bar)
        lay.addWidget(self.view)

        self.overlay = PdfOverlay(self)
        vp = self.view.viewport()
        vp.setMouseTracking(True)
        vp.installEventFilter(self)
        self.view.verticalScrollBar().valueChanged.connect(self.overlay.update)
        self.view.horizontalScrollBar().valueChanged.connect(self.overlay.update)

        self._hover_pos = None
        self._hover_timer = QTimer(self, singleShot=True, interval=120)
        self._hover_timer.timeout.connect(self._emit_hover)

        self.view.pageNavigator().currentPageChanged.connect(self._update_label)
        self.doc.pageCountChanged.connect(self._update_label)

    # ---- page geometry (mirrors QPdfView's own layout code, which it doesn't expose)
    def _page_rects(self):
        """List of (QRect in document pixels, QSizeF page size in points) per page."""
        v, doc = self.view, self.doc
        n = doc.pageCount()
        if n <= 0:
            return []
        res = QGuiApplication.primaryScreen().logicalDotsPerInch() / 72.0
        m = v.documentMargins()
        vp = v.viewport().size()
        mode = v.zoomMode()
        sizes = []
        for i in range(n):
            pts = doc.pagePointSize(i)
            w, h = int(pts.width() * res + 0.5), int(pts.height() * res + 0.5)
            if mode == QPdfView.ZoomMode.FitToWidth:
                f = (vp.width() - m.left() - m.right()) / max(1, w)
                w, h = int(w * f + 0.5), int(h * f + 0.5)
            elif mode == QPdfView.ZoomMode.FitInView:
                s = QSize(w, h).scaled(QSize(vp.width() - m.left() - m.right(), vp.height() - v.pageSpacing()),
                                       Qt.KeepAspectRatio)
                w, h = s.width(), s.height()
            else:
                z = v.zoomFactor()
                w, h = int(pts.width() * res * z + 0.5), int(pts.height() * res * z + 0.5)
            sizes.append((w, h, pts))
        total_w = max(w for w, _h, _p in sizes) + m.left() + m.right()
        y = m.top()
        rects = []
        for w, h, pts in sizes:
            x = (max(total_w, vp.width()) - w) // 2
            rects.append((QRect(x, y, w, h), pts))
            y += h + v.pageSpacing()
        return rects

    def viewport_to_points(self, pos):
        """Viewport position -> (page, x_pt, y_pt), or None if not over a page."""
        dx = pos.x() + self.view.horizontalScrollBar().value()
        dy = pos.y() + self.view.verticalScrollBar().value()
        for page, (r, pts) in enumerate(self._page_rects()):
            if r.top() <= dy <= r.bottom() + 1 and r.left() <= dx <= r.right() + 1:
                return (page, (dx - r.left()) * pts.width() / r.width(),
                        (dy - r.top()) * pts.height() / r.height())
        return None

    def points_to_viewport(self, page, rect):
        """QRectF in PDF points on a page -> QRectF in viewport pixels."""
        rects = self._page_rects()
        if not 0 <= page < len(rects):
            return None
        r, pts = rects[page]
        sx, sy = r.width() / pts.width(), r.height() / pts.height()
        ox = r.left() - self.view.horizontalScrollBar().value()
        oy = r.top() - self.view.verticalScrollBar().value()
        return QRectF(ox + rect.x() * sx, oy + rect.y() * sy, rect.width() * sx, rect.height() * sy)

    # ---- mouse handling on the PDF
    def eventFilter(self, obj, e):
        t = e.type()
        if t == QEvent.Wheel:
            mods = e.modifiers()
            if mods & Qt.ControlModifier:                       # Ctrl+wheel: zoom
                d = e.angleDelta().y()
                if d:
                    self.zoom_in() if d > 0 else self.zoom_out()
                return True
            if mods & Qt.ShiftModifier:                          # Shift+wheel: scroll sideways
                hbar = self.view.horizontalScrollBar()
                px = e.pixelDelta()
                if not px.isNull():
                    d = px.y() or px.x()
                else:
                    a = e.angleDelta()
                    d = (a.y() or a.x()) / 120 * QApplication.wheelScrollLines() * 20
                hbar.setValue(int(hbar.value() - d))
                return True
        elif t == QEvent.MouseButtonPress and e.button() == Qt.LeftButton and e.modifiers() & Qt.ControlModifier:
            hit = self.viewport_to_points(e.position().toPoint())
            if hit:
                self.sourceRequested.emit(hit[0], hit[1], hit[2], True)
            return True
        elif t == QEvent.MouseMove and self.track_action.isChecked():
            self._hover_pos = e.position().toPoint()
            self._hover_timer.start()
        elif t == QEvent.Leave:
            self._hover_timer.stop()
            if self.track_action.isChecked():
                self.hoverLeft.emit()
        elif t == QEvent.Resize:
            self.overlay.setGeometry(obj.rect())
        return super().eventFilter(obj, e)

    def _emit_hover(self):
        if self._hover_pos is None or not self.track_action.isChecked():
            return
        hit = self.viewport_to_points(self._hover_pos)
        if hit:
            self.sourceRequested.emit(hit[0], hit[1], hit[2], False)

    def _update_label(self, *_):
        n = self.doc.pageCount()
        p = self.view.pageNavigator().currentPage() + 1 if n else 0
        self.page_label.setText(f"  Page {p} / {n}  ")

    def clear(self):
        self.doc.close()
        self.overlay.clear()
        self._update_label()

    def load(self, path):
        """Load from memory so the file isn't locked while LaTeX rewrites it (matters on Windows)."""
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            return False
        vbar, hbar = self.view.verticalScrollBar(), self.view.horizontalScrollBar()
        v, h = vbar.value(), hbar.value()
        buf = QBuffer(self)
        buf.setData(QByteArray(data))
        buf.open(QIODevice.ReadOnly)
        self.doc.close()
        self.doc.load(buf)
        if self._buffer is not None:
            self._buffer.deleteLater()
        self._buffer = buf
        QTimer.singleShot(0, lambda: (vbar.setValue(v), hbar.setValue(h)))
        return True

    def jump_to(self, page, x, y):
        self.view.pageNavigator().jump(page, QPointF(x, max(0.0, y - 40)), self.view.zoomFactor())

    def _effective_zoom(self):
        """The zoom level actually on screen (in Fit modes QPdfView's zoomFactor isn't updated)."""
        rects = self._page_rects()
        if not rects:
            return self.view.zoomFactor()
        r, pts = rects[0]
        res = QGuiApplication.primaryScreen().logicalDotsPerInch() / 72.0
        return r.width() / (pts.width() * res)

    def _set_zoom(self, z):
        self.view.setZoomFactor(min(8.0, max(0.1, z)))
        self.view.setZoomMode(QPdfView.ZoomMode.Custom)
        self.overlay.update()

    def zoom_in(self):
        self._set_zoom(self._effective_zoom() * 1.2)

    def zoom_out(self):
        self._set_zoom(self._effective_zoom() / 1.2)

    def fit_width(self):
        self.view.setZoomMode(QPdfView.ZoomMode.FitToWidth)

    def fit_page(self):
        self.view.setZoomMode(QPdfView.ZoomMode.FitInView)


# --------------------------------------------------------------------------- #
#  LaTeX log parsing
# --------------------------------------------------------------------------- #
ERROR_RE = re.compile(r"^(?P<file>(?:[A-Za-z]:)?[^:\n]*?\.(?:tex|sty|cls|bib|ltx|tikz|def|cfg)):(?P<line>\d+):\s*(?P<msg>.*)$")
WARN_RE = re.compile(r"(?:LaTeX|Package [\w-]+|Class [\w-]+) Warning:\s*(?P<msg>.*?)(?: on input line (?P<line>\d+))?\.?\s*$")
BOX_RE = re.compile(r"^(?P<msg>(?:Over|Under)full \\[hv]box .*?) (?:in paragraph |detected )?at lines? (?P<line>\d+)")
FILE_TOKEN_RE = re.compile(r'\((?:"([^"]+)"|([^\s()"]+))|\)')


def parse_log(text, base_dir):
    """Return a list of (kind, path|None, line|None, message).

    Warnings don't name their file, so the files LaTeX opens/closes are tracked
    through the '(./chapter.tex ... )' parentheses in the log.
    """
    issues = []
    stack = []

    def resolve(p):
        p = p.strip('"')
        full = p if os.path.isabs(p) else os.path.join(base_dir, p)
        return os.path.normpath(full)

    def feed(segment):
        for t in FILE_TOKEN_RE.finditer(segment):
            if t.group(0) == ")":
                if stack:
                    stack.pop()
            else:
                name = t.group(1) or t.group(2)
                stack.append(resolve(name) if os.path.splitext(name)[1] else None)

    def current_tex():
        for p in reversed(stack):
            if p and p.lower().endswith(".tex") and os.path.isfile(p):
                return p
        return None

    lines = unwrap_log(text).splitlines()
    for i, ln in enumerate(lines):
        m = ERROR_RE.match(ln)
        if m:
            if not m["msg"].startswith("==> Fatal error"):
                ctx = next((l.strip() for l in lines[i + 1:i + 4] if l.startswith("l.")), "")
                msg = with_continuation(m["msg"], lines[i + 1:])
                issues.append(("error", resolve(m["file"]), int(m["line"]), f"{msg}  {ctx}".strip()))
            continue
        if ln.startswith("! "):  # error without -file-line-error info
            issues.append(("error", current_tex(), None, with_continuation(ln[2:], lines[i + 1:])))
            continue
        w = WARN_RE.search(ln) or BOX_RE.search(ln)
        if w:
            feed(ln[:w.start()])
            line = w["line"]
            kind = "box" if ln.lstrip().startswith(("Overfull", "Underfull")) else "warning"
            issues.append((kind, current_tex(), int(line) if line else None, w["msg"]))
            feed(ln[w.start():])
            continue
        feed(ln)
    return issues


# MiKTeX ignores the max_print_line environment variable, so its logs are cut into
# 79-character lines: a long path then loses its ':line:' and an error goes unseen.
LOG_WIDTH = 79
_NOT_CONTINUATION = ("! ", "(", "l.", "Package ", "LaTeX ", "Class ", "Overfull", "Underfull", "Runaway")


def unwrap_log(text):
    """Join the lines TeX broke at LOG_WIDTH characters back together."""
    out = []
    joining = False
    for ln in text.split("\n"):
        if joining and not ln.startswith(_NOT_CONTINUATION) and not ERROR_RE.match(ln):
            out[-1] += ln
        else:
            out.append(ln)
        joining = LOG_WIDTH in (len(ln), len(ln.encode("utf-8")))  # pdfTeX counts bytes, LuaTeX characters
    return "\n".join(out)


def with_continuation(msg, following):
    """A package message with its '(package)   more text' lines."""
    for nxt in following[:8]:
        m = re.match(r"\([\w-]+\)\s*", nxt)
        if not m:
            break
        msg += " " + nxt[m.end():]
    return " ".join(msg.split())


def log_errors(log):
    """The error messages in an (unwrapped) log, with their continuation lines."""
    lines = log.splitlines()
    msgs = []
    for i, ln in enumerate(lines):
        m = ERROR_RE.match(ln)
        if m or ln.startswith("! "):
            msgs.append(with_continuation(m["msg"] if m else ln[2:], lines[i + 1:]))
    return msgs


# ---- choosing the engine
TEX_PROGRAM_RE = re.compile(r"^\s*%\s*!\s*TEX\s+(?:TS-)?program\s*=\s*(\w+)", re.I | re.M)
NEEDS_UNICODE_ENGINE_RE = re.compile(r"\b(?:Xe|Lua)(?:La)?TeX\b")


def magic_engine(main):
    """The engine named by '% !TEX program = lualatex' at the top of the main file."""
    try:
        m = TEX_PROGRAM_RE.search(read_text(main)[:3000])
    except OSError:
        return None
    name = m[1].lower() if m else ""
    return {"pdftex": "pdflatex", "xetex": "xelatex", "luatex": "lualatex"}.get(name, name) \
        if name in ("pdflatex", "xelatex", "lualatex", "pdftex", "xetex", "luatex") else None


def latexmkrc_engine(folder):
    """The engine a project's .latexmkrc asks for ($pdf_mode = 4 is LuaLaTeX, 5 XeLaTeX)."""
    for name in (".latexmkrc", "latexmkrc"):
        try:
            rc = read_text(os.path.join(folder, name))
        except OSError:
            continue
        rc = re.sub(r"#.*", "", rc)
        m = re.findall(r"\$pdf_mode\s*=\s*(\d)", rc)
        if m:
            return {"1": "pdflatex", "4": "lualatex", "5": "xelatex"}.get(m[-1])
    return None


def needs_unicode_engine(errors):
    """True if pdfLaTeX failed because a package (fontspec, unicode-math…) needs XeLaTeX/LuaLaTeX:
    their errors say "requires either XeTeX or LuaTeX", "Use XeLaTeX or LuaLaTeX instead"…"""
    return any(NEEDS_UNICODE_ENGINE_RE.search(e) for e in errors)


# ---- fonts that fontspec can't find, and the MiKTeX package that has them
FONT_NOT_FOUND_RE = re.compile(r'The font "([^"]+)" cannot be found')
FONT_PACKAGES = [  # (font name or file prefix, lower case, no spaces) -> package
    ("texgyre", "tex-gyre"), ("latinmodernmath", "lm-math"), ("latinmodern", "lm"), ("lmroman", "lm"),
    ("lmsans", "lm"), ("lmmono", "lm"), ("lato", "lato"), ("firamath", "firamath"), ("fira", "fira"),
    ("sourcesans", "sourcesanspro"), ("sourceserif", "sourceserifpro"), ("sourcecode", "sourcecodepro"),
    ("libertinus", "libertinus-fonts"), ("linuxlibertine", "libertine"), ("linuxbiolinum", "libertine"),
    ("roboto", "roboto"), ("notosans", "noto"), ("notoserif", "noto"), ("stixtwo", "stix2-otf"),
    ("inconsolata", "inconsolata"), ("opensans", "opensans"), ("ebgaramond", "ebgaramond"),
    ("montserrat", "montserrat"), ("dejavu", "dejavu"), ("charissil", "charissil"), ("alegreya", "alegreya"),
    ("cormorantgaramond", "cormorantgaramond"), ("raleway", "raleway"), ("merriweather", "merriweather"),
    ("xcharter", "xcharter"), ("garamondmath", "garamond-math"), ("newcomputermodern", "newcomputermodern"),
]


def font_package(font):
    key = re.sub(r"[\s_-]", "", font.lower())
    return next((pkg for prefix, pkg in FONT_PACKAGES if key.startswith(prefix)), None)


# ---- the programs around TeX
def _no_window():
    return {"creationflags": 0x08000000} if sys.platform == "win32" else {}  # CREATE_NO_WINDOW


def find_python():
    """A Python that actually runs (minted needs one). Windows' 'python' may be the
    Microsoft Store placeholder, which only prints 'Python was not found'."""
    import subprocess
    for name in ("python", "python3", "py"):
        exe = shutil.which(name)
        if not exe:
            continue
        try:
            if subprocess.run([exe, "--version"], capture_output=True, timeout=15, **_no_window()).returncode == 0:
                return exe
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def is_miktex():
    exe = shutil.which("pdflatex") or shutil.which("lualatex") or ""
    return "miktex" in exe.lower() or bool(shutil.which("miktex") or shutil.which("mpm"))


_ENGINE_HELP = {}


def engine_option_supported(engine, option):
    """True if 'engine --help' lists option (MiKTeX's engines take --max-print-line, TeX Live's don't)."""
    import subprocess
    if engine not in _ENGINE_HELP:
        try:
            r = subprocess.run([shutil.which(engine) or engine, "--help"], capture_output=True, timeout=20,
                               **_no_window())
            _ENGINE_HELP[engine] = (r.stdout + r.stderr).decode("utf-8", "replace")
        except (OSError, subprocess.SubprocessError):
            _ENGINE_HELP[engine] = ""
    return option in _ENGINE_HELP[engine]


def refresh_path():
    """Pick up programs installed while QTeX is open (Python, Perl, MiKTeX), without a restart:
    Windows only gives a process the PATH it had when it started."""
    if sys.platform != "win32":
        return
    import winreg
    found = []
    for hive, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(hive, key) as k:
                value = winreg.QueryValueEx(k, "Path")[0]
        except OSError:
            continue
        found += [winreg.ExpandEnvironmentStrings(p) for p in value.split(";") if p.strip()]
    current = os.environ.get("PATH", "").split(os.pathsep)
    known = {os.path.normcase(os.path.normpath(p)) for p in current if p}
    new = [p for p in found if os.path.normcase(os.path.normpath(p)) not in known]
    if new:
        os.environ["PATH"] = os.pathsep.join(current + new)


def running_as_admin():
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


# --------------------------------------------------------------------------- #
#  Export PDF (file name + document properties)
# --------------------------------------------------------------------------- #
_ACCENTS = {"'": "\u0301", "`": "\u0300", "^": "\u0302", '"': "\u0308", "~": "\u0303", "c": "\u0327", "=": "\u0304",
            ".": "\u0307", "u": "\u0306", "v": "\u030C", "H": "\u030B", "r": "\u030A", "k": "\u0328"}


def _braced(text, i):
    """text[i] == '{' -> (content, index after the closing brace)."""
    depth, j = 0, i
    while j < len(text):
        ch = text[j]
        if ch == "\\":
            j += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[i + 1:j], j + 1
        j += 1
    return text[i + 1:], len(text)


# command -> how many leading {arguments} to drop (the rest, if any, is kept as text)
_DROP_ARGS = {
    "includegraphics": 1, "vspace": 1, "hspace": 1, "rule": 2, "phantom": 1, "hphantom": 1, "vphantom": 1,
    "color": 1, "pagecolor": 1, "textcolor": 1, "colorbox": 1, "fcolorbox": 2, "raisebox": 1,
    "scalebox": 1, "resizebox": 2, "setlength": 2, "addtolength": 2, "fontsize": 2, "href": 1,
    "thanks": 1, "footnote": 1, "inst": 1, "orcidlink": 1, "orcid": 1, "email": 1, "affil": 1,
    "label": 1, "ref": 1, "cite": 1, "logo": 1, "input": 1, "includesvg": 1, "tikz": 1,
}


def latex_to_text(s):
    """Rough plain-text version of a LaTeX snippet (for PDF title/author fields)."""
    s = re.sub(r"(?<!\\)%[^\n]*", "", s)
    s = re.sub(r"\\\\\*?\s*(\[[^\]]*\])?", " ", s)        # line breaks: \\  \\*  \\[6pt]
    s = re.sub(r"\\[vh]skip\s*-?[\d.]+\s*[a-z]{2}(\s*plus\s*-?[\d.]+\s*[a-z]+)?", " ", s)
    s = re.sub(r"\\kern\s*-?[\d.]+\s*[a-z]{2}", "", s)
    # commands whose first N arguments aren't text (logos, spacing, colors, notes, links' URLs...)
    for cmd, n in _DROP_ARGS.items():
        pat = re.compile(r"\\" + cmd + r"(?![A-Za-z])\*?")
        while True:
            m = pat.search(s)
            if not m:
                break
            j = m.end()
            for _ in range(n):
                k = j
                while k < len(s) and (s[k].isspace() or s[k] == "["):   # skip optional [..] arguments
                    if s[k] == "[":
                        close = s.find("]", k)
                        k = close + 1 if close >= 0 else len(s)
                    else:
                        k += 1
                if k < len(s) and s[k] == "{":
                    j = _braced(s, k)[1]
                else:
                    break
            s = s[:m.start()] + " " + s[j:]
    s = re.sub(r"\\footnotemark(\[[^\]]*\])?", "", s)
    # accents: \'e  \'{e}  \"{o}  \c{c}
    def accent(m):
        base = m.group(2) or m.group(3) or ""
        return unicodedata.normalize("NFC", base + _ACCENTS[m.group(1)]) if base else ""
    s = re.sub(r"\\(['`^\"~=.])\s*(?:\{(\w)\}|(\w))", accent, s)
    s = re.sub(r"\\([cuvHrk])\s*(?:\{(\w)\}|\s(\w))", accent, s)
    for a, b in ((r"\ss", "ß"), (r"\o", "ø"), (r"\O", "Ø"), (r"\aa", "å"), (r"\AA", "Å"), (r"\ae", "æ"), (r"\AE", "Æ"),
                 (r"\l", "ł"), (r"\L", "Ł"), (r"\&", "&"), (r"\%", "%"), (r"\_", "_"), (r"\#", "#"), (r"\$", "\x00")):
        s = re.sub(re.escape(a) + r"(?![A-Za-z])\s?", b.replace("\\", r"\\"), s)
    s = s.replace("\\\\", " ").replace("~", " ").replace("---", "—").replace("--", "–")
    s = re.sub(r"(?<!\\)\$", "", s)   # math delimiters
    s = re.sub(r"\\[A-Za-z@]+\*?(\[[^\]]*\])?", "", s)   # remaining commands, keep their {arguments}
    s = s.replace("{", "").replace("}", "").replace("\x00", "$")   # \x00 stood in for a literal \$
    return re.sub(r"\s+", " ", s).strip()


def doc_title_authors(main_path):
    """(title, [authors]) from \title{...} and \author{...} in the main file's preamble."""
    try:
        text = read_text(main_path)
    except OSError:
        return "", []
    text = re.sub(r"(?<!\\)%[^\n]*", "", text)

    def arg(cmd):
        m = re.search(r"\\" + cmd + r"\s*(\[[^\]]*\])?\s*(?=\{)", text)
        return _braced(text, m.end())[0] if m else ""
    def hyperref(key):
        """Value of pdftitle=... / pdfauthor=... in \\hypersetup{...} or hyperref's package options."""
        m = re.search(r"\b" + key + r"\s*=\s*", text)
        if not m:
            return None
        j = m.end()
        if j < len(text) and text[j] == "{":
            return _braced(text, j)[0]
        end = re.search(r"[,}\]\n]", text[j:])
        return text[j:j + end.start()] if end else text[j:]

    pdftitle, pdfauthor = hyperref("pdftitle"), hyperref("pdfauthor")
    title = latex_to_text(pdftitle) if pdftitle and latex_to_text(pdftitle) else latex_to_text(arg("title"))
    authors = []
    if pdfauthor and latex_to_text(pdfauthor):
        authors = [a for a in (latex_to_text(x) for x in re.split(r";|,|\\and\b|\s+and\s+", pdfauthor)) if a]
    else:
        for part in re.split(r"\\and\b|\\AND\b", arg("author")):
            first_line = re.split(r"\\\\", part)[0]   # the name; later lines are usually affiliations
            name = latex_to_text(first_line)
            if name:
                authors.append(name)
    return title, authors


def safe_filename(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name)
    name = re.sub(r"\s+", " ", name).strip().rstrip(".")
    return name[:120] or "document"


def write_pdf_with_properties(src, dst, title, authors, subject, keywords):
    """Copy src to dst with the PDF's Title/Author/Subject/Keywords set. Raises on failure."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import NameObject
    with open(src, "rb") as f:
        reader = PdfReader(io.BytesIO(f.read()))
    writer = PdfWriter(clone_from=reader)
    tz = time.strftime("%z") or "+0000"
    meta = {k: v for k, v in (("/Title", title), ("/Author", "; ".join(authors)),
                              ("/Subject", subject), ("/Keywords", keywords)) if v}
    meta["/ModDate"] = time.strftime("D:%Y%m%d%H%M%S") + f"{tz[:3]}'{tz[3:]}'"
    writer.add_metadata(meta)
    # An XMP metadata stream (e.g. from hyperxmp) can override the fields above in some viewers; drop it
    # unless the PDF claims PDF/A conformance, which needs it.
    root = writer._root_object
    if "/Metadata" in root:
        try:
            xmp = root["/Metadata"].get_object().get_data()
        except Exception:
            xmp = b""
        if b"pdfaid" not in xmp:
            del root[NameObject("/Metadata")]
    tmp = dst + ".qtex-tmp"
    try:
        with open(tmp, "wb") as f:
            writer.write(f)
        os.replace(tmp, dst)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


class ExportDialog(QDialog):
    """Folder, title and authors. The file is named after the title."""

    def __init__(self, parent, folder, title, authors):
        super().__init__(parent)
        self.setWindowTitle("Export PDF")
        self.resize(560, 0)
        lay = QVBoxLayout(self)
        form = QFormLayout()

        self.folder = QLineEdit(folder)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(self.folder, 1)
        rl.addWidget(browse)
        form.addRow("Folder:", row)

        self.title = QLineEdit(title)
        self.title.setPlaceholderText("Document title (also the file name)")
        form.addRow("Title:", self.title)
        self.authors = QPlainTextEdit("\n".join(authors))
        self.authors.setPlaceholderText("One author per line")
        self.authors.setFixedHeight(self.authors.fontMetrics().lineSpacing() * 4 + 12)
        self.authors.setTabChangesFocus(True)
        form.addRow("Authors:", self.authors)
        lay.addLayout(form)

        self.target = QLabel()
        self.target.setWordWrap(True)
        self.target.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.target)

        box = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.export_btn = box.addButton("Export", QDialogButtonBox.AcceptRole)
        self.export_btn.setDefault(True)
        box.accepted.connect(self._accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

        self.folder.textChanged.connect(self._update_target)
        self.title.textChanged.connect(self._update_target)
        self._update_target()
        self.title.setFocus()
        self.title.selectAll()

    def path(self):
        return os.path.join(self.folder.text().strip(), safe_filename(self.title.text()) + ".pdf")

    def _update_target(self):
        ok = bool(self.title.text().strip())
        self.export_btn.setEnabled(ok and bool(self.folder.text().strip()))
        self.target.setText(f"<small>Saves as: <b>{self.path().replace('&', '&amp;').replace('<', '&lt;')}</b></small>"
                            if ok else "<small>Enter a title: it's also the file name.</small>")

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Export to folder", self.folder.text())
        if d:
            self.folder.setText(d)

    def _accept(self):
        folder = self.folder.text().strip()
        if not os.path.isdir(folder):
            QMessageBox.warning(self, "Export PDF", f"The folder doesn't exist:\n{folder}")
            return
        self.accept()

    def values(self):
        authors = [a.strip() for a in self.authors.toPlainText().splitlines() if a.strip()]
        return self.folder.text().strip(), self.title.text().strip(), authors


# --------------------------------------------------------------------------- #
#  Word count
# --------------------------------------------------------------------------- #
# Words: letters/digits, keeping "don't", "well-known" and "3,14"/"3.14" as one word each.
_WORD_RE = re.compile(r"\d+(?:[.,]\d+)+|[^\W_]+(?:['’\-][^\W_]+)*")
_COMMENT_RE = re.compile(r"(?<!\\)%[^\n]*")
_INCLUDE_RE = re.compile(r"\\(?:input|include|subfile)\s*\{([^}]*)\}")
_VERB_RE = re.compile(r"\\verb\*?([^\sA-Za-z*])(.*?)\1")

_HEADING_CMDS = ("part", "chapter", "section", "subsection", "subsubsection", "paragraph", "subparagraph",
                 "addchap", "addsec", "frametitle", "framesubtitle")
_TITLE_CMDS = ("title", "subtitle", "author", "date", "institute", "affil", "affiliation")
_FOOTNOTE_CMDS = ("footnote", "footnotetext", "marginpar", "marginnote")
_CAPTION_CMDS = {"caption": 0, "subcaption": 0, "captionof": 1}      # value: leading args to skip
_SKIP_ENVS = ("verbatim", "verbatim*", "Verbatim", "lstlisting", "minted", "comment", "tikzpicture",
              "pgfpicture", "filecontents", "filecontents*", "forest", "circuitikz", "algorithmic")
_MATH_ENVS = tuple(e + star for e in ("equation", "align", "gather", "multline", "eqnarray", "displaymath",
                                      "flalign", "alignat", "dmath", "math") for star in ("", "*"))
_TABLE_ENVS = ("tabular", "tabular*", "tabularx", "longtable", "tabu", "tblr", "longtblr", "supertabular")
# Arguments right after \begin{env} that aren't text (column specs, widths...)
_ENV_ARGS = {"tabular": 1, "tabular*": 2, "tabularx": 2, "longtable": 1, "tabu": 1, "tblr": 1, "longtblr": 1,
             "supertabular": 1, "array": 1, "minipage": 1, "multicols": 1, "multicols*": 1, "wrapfigure": 2,
             "wraptable": 2, "subfigure": 1, "subtable": 1, "adjustbox": 1, "thebibliography": 1,
             "alignat": 1, "alignat*": 1, "otherlanguage": 1, "otherlanguage*": 1, "column": 1}
# Commands whose first N arguments aren't counted as words (references, URLs, settings, layout...)
_COUNT_DROP = dict(_DROP_ARGS, **{
    "input": 0, "eqref": 1, "pageref": 1, "autoref": 1, "cref": 1, "Cref": 1, "nameref": 1, "vref": 1,
    "citep": 1, "citet": 1, "citeauthor": 1, "citeyear": 1, "parencite": 1, "textcite": 1, "autocite": 1,
    "footcite": 1, "nocite": 1, "url": 1, "include": 1, "includeonly": 1, "subfile": 1, "import": 2,
    "bibliography": 1, "bibliographystyle": 1, "addbibresource": 1, "usepackage": 1, "RequirePackage": 1,
    "documentclass": 1, "setcounter": 2, "addtocounter": 2, "newcommand": 2, "renewcommand": 2,
    "providecommand": 2, "newenvironment": 3, "renewenvironment": 3, "DeclareMathOperator": 2,
    "hypersetup": 1, "geometry": 1, "pagestyle": 1, "thispagestyle": 1, "pagenumbering": 1,
    "graphicspath": 1, "newcolumntype": 2, "multicolumn": 2, "multirow": 2, "cline": 1, "cmidrule": 1,
    "titlegraphic": 1, "lstinputlisting": 1, "inputminted": 2, "selectlanguage": 1, "hspace*": 1,
    "vspace*": 1, "linespread": 1, "definecolor": 3, "rowcolor": 1, "cellcolor": 1, "arrayrulecolor": 1,
    "SetKwInOut": 2, "bibitem": 1,
})
_COUNT_DROP.pop("input")
_COUNT_DROP_RE = re.compile(r"\\(" + "|".join(sorted(map(re.escape, _COUNT_DROP), key=len, reverse=True))
                            + r")(?![A-Za-z])\*?")
_BEGIN_END_RE = re.compile(r"\\(begin|end)\s*\{([^}]*)\}")


def _skip_args(s, j, n, take_optional=True):
    """From index j, skip optional [..] args and n {..} args; return the index after them."""
    for _ in range(n):
        k = j
        while k < len(s) and (s[k].isspace() or (take_optional and s[k] == "[")):
            if s[k] == "[":
                close = s.find("]", k)
                k = close + 1 if close >= 0 else len(s)
            else:
                k += 1
        if k < len(s) and s[k] == "{":
            j = _braced(s, k)[1]
        else:
            break
    return j


def _drop_command_args(s):
    out, i = [], 0
    for m in _COUNT_DROP_RE.finditer(s):
        if m.start() < i:
            continue
        out.append(s[i:m.start()])
        out.append(" ")
        i = _skip_args(s, m.end(), _COUNT_DROP[m.group(1)])
    out.append(s[i:])
    return "".join(out)


def _extract_cmds(s, names):
    """Remove \\name[..]{text} (after skipping names[name] leading args); return (rest, [text, ...])."""
    pat = re.compile(r"\\(" + "|".join(sorted(map(re.escape, names), key=len, reverse=True)) + r")(?![A-Za-z])\*?")
    out, found, i = [], [], 0
    for m in pat.finditer(s):
        if m.start() < i:
            continue
        j = _skip_args(s, m.end(), names[m.group(1)])
        k = j
        while k < len(s) and (s[k].isspace() or s[k] == "["):     # optional short title, e.g. \section[short]{long}
            if s[k] == "[":
                close = s.find("]", k)
                k = close + 1 if close >= 0 else len(s)
            else:
                k += 1
        if k < len(s) and s[k] == "{":
            content, end = _braced(s, k)
            found.append(content)
        else:
            end = m.end()
        out.append(s[i:m.start()])
        out.append(" ")
        i = end
    out.append(s[i:])
    return "".join(out), found


def _extract_envs(s, names):
    """Remove \\begin{env}...\\end{env} for env in names (outermost, nesting-aware); return (rest, [body, ...])."""
    names = set(names)
    out, found, i = [], [], 0
    stack = []   # (name, start_of_begin, start_of_body)
    for m in _BEGIN_END_RE.finditer(s):
        kind, name = m.group(1), m.group(2).strip()
        if name not in names or m.start() < i:
            continue
        if kind == "begin":
            body_start = _skip_args(s, m.end(), _ENV_ARGS.get(name, 0))
            stack.append((name, m.start(), body_start))
        elif stack and stack[-1][0] == name:
            name0, b_start, body_start = stack.pop()
            if not stack:                                   # outermost: cut it out
                found.append(s[body_start:m.start()])
                out.append(s[i:b_start])
                out.append(" ")
                i = m.end()
    if stack:                                               # unterminated: take everything after it
        name0, b_start, body_start = stack[0]
        found.append(s[body_start:])
        out.append(s[i:b_start])
        i = len(s)
    out.append(s[i:])
    return "".join(out), found


def _plain_words(s):
    """Number of words in a LaTeX fragment (math already removed)."""
    s = _VERB_RE.sub(" ", s)
    s = _drop_command_args(s)

    # \begin{env}[options]{args} / \end{env}: drop the markers, placement options like [h] and
    # non-text arguments (column specs, widths...)
    out, i = [], 0
    for m in _BEGIN_END_RE.finditer(s):
        if m.start() < i:
            continue
        out.append(s[i:m.start()])
        out.append(" ")
        i = m.end()
        if m.group(1) == "begin":
            while True:                                   # [h], [width=..] etc.
                k = i
                while k < len(s) and s[k] in " \t":
                    k += 1
                if k < len(s) and s[k] == "[":
                    close = s.find("]", k)
                    i = close + 1 if close >= 0 else len(s)
                else:
                    break
            i = _skip_args(s, i, _ENV_ARGS.get(m.group(2).strip(), 0))
    out.append(s[i:])
    s = "".join(out)
    s = re.sub(r"\\item\s*\[", " [", s)          # \item[label] -> label counts
    return len(_WORD_RE.findall(latex_to_text(s)))


_MATH_INLINE_RE = re.compile(r"(?<!\\)\$(?:\\.|[^$\\])+?(?<!\\)\$|\\\((?:.|\n)*?\\\)")
_MATH_DISPLAY_RE = re.compile(r"(?<!\\)\$\$(?:.|\n)*?(?<!\\)\$\$|\\\[(?:.|\n)*?\\\]")


def count_tex(text, mode="body"):
    """Word counts of one piece of LaTeX. mode: 'body', 'preamble' (only \\title etc.) or 'title'."""
    # Each group's pieces are joined and counted at once (word counts add up; this is much faster)
    c = {k: 0 for k in ("text", "headings", "title", "captions", "footnotes", "tables", "bib",
                        "math_inline", "math_display")}
    text = _COMMENT_RE.sub("", text)
    text, _skipped = _extract_envs(text, _SKIP_ENVS)
    text = _VERB_RE.sub(" ", text)
    if mode == "title":
        text = _MATH_DISPLAY_RE.sub(" ", text)
        c["title"] = _plain_words(_MATH_INLINE_RE.sub(" ", text))
        return c
    text, parts = _extract_cmds(text, {n: 0 for n in _TITLE_CMDS})
    c["title"] += _plain_words(_MATH_INLINE_RE.sub(" ", "\n".join(parts)))
    if mode == "preamble":
        return c
    text, parts = _extract_envs(text, ("titlepage",))
    c["title"] += count_tex("\n".join(parts), "title")["title"] if parts else 0
    text, parts = _extract_envs(text, ("thebibliography",))
    c["bib"] = _plain_words("\n".join(parts))
    text, parts = _extract_envs(text, _MATH_ENVS)
    c["math_display"] += len(parts)
    text, n = _MATH_DISPLAY_RE.subn(" ", text)
    c["math_display"] += n
    text, n = _MATH_INLINE_RE.subn(" ", text)
    c["math_inline"] += n
    text, parts = _extract_cmds(text, {n: 0 for n in _FOOTNOTE_CMDS})
    c["footnotes"] = _plain_words("\n".join(parts))
    text, parts = _extract_cmds(text, _CAPTION_CMDS)
    c["captions"] = _plain_words("\n".join(parts))
    text, parts = _extract_cmds(text, {n: 0 for n in _HEADING_CMDS})
    c["headings"] = _plain_words("\n".join(parts))
    text, parts = _extract_envs(text, _TABLE_ENVS)
    c["tables"] = _plain_words("\n".join(parts))
    c["text"] = _plain_words(text)
    return c


def count_project_words(main_path, read):
    """Count the whole project starting at the main file, following \\input / \\include.
    read(path) returns a file's current text (open tabs included). Returns (totals, [(path, counts)])."""
    root = os.path.dirname(main_path)
    seen, per_file = set(), []

    def resolve(name, from_dir):
        name = name.strip()
        for base in (root, from_dir):
            for cand in (name, name + ".tex"):
                p = os.path.normpath(os.path.join(base, cand))
                if os.path.isfile(p):
                    return p
        return None

    def spans_of(text, env):
        spans, depth, start = [], 0, 0
        for m in _BEGIN_END_RE.finditer(text):
            if m.group(2).strip() != env:
                continue
            if m.group(1) == "begin":
                if depth == 0:
                    start = m.start()
                depth += 1
            elif depth:
                depth -= 1
                if depth == 0:
                    spans.append((start, m.end()))
        return spans

    def process_part(path, text, mode, counts):
        title_spans = spans_of(text, "titlepage")
        for m in _INCLUDE_RE.finditer(text):
            child = resolve(m.group(1), os.path.dirname(path))
            if child:
                inside_title = any(a <= m.start() < b for a, b in title_spans)
                process(child, "title" if (mode == "title" or inside_title) else mode)
        part = count_tex(_INCLUDE_RE.sub(" ", text), mode)
        for k, v in part.items():
            counts[k] = counts.get(k, 0) + v

    def process(path, mode):
        key = norm(path)
        if key in seen:
            return
        seen.add(key)
        try:
            text = _COMMENT_RE.sub("", read(path))
        except OSError:
            return
        counts = {}
        per_file.append((path, counts))
        m = re.search(r"\\begin\s*\{document\}", text)
        if m:
            process_part(path, text[:m.start()], "preamble", counts)
            body = text[m.end():]
            e = re.search(r"\\end\s*\{document\}", body)
            process_part(path, body[:e.start()] if e else body, mode if mode != "preamble" else "body", counts)
        else:
            process_part(path, text, mode, counts)

    process(main_path, "body")
    totals = {}
    for _p, counts in per_file:
        for k, v in counts.items():
            totals[k] = totals.get(k, 0) + v
    return totals, per_file


def total_words(c):
    """Every counted word: main text + headings + title page + captions + footnotes + tables."""
    return sum(c.get(k, 0) for k in ("text", "headings", "title", "captions", "footnotes", "tables"))


class WordCountDialog(QDialog):
    ROWS = (("text", "Main text"), ("headings", "Headings"), ("title", "Title page (title, authors, date)"),
            ("captions", "Captions"), ("footnotes", "Footnotes"), ("tables", "Tables"))

    def __init__(self, parent, totals, per_file, root, selection_words=None):
        super().__init__(parent)
        self.setWindowTitle("Word Count")
        loc = QLocale()
        n = lambda v: loc.toString(int(v))
        lay = QVBoxLayout(self)

        def table(rows, bold_rows=()):
            t = QTreeWidget()
            t.setColumnCount(2)
            t.setHeaderHidden(True)
            t.setRootIsDecorated(False)
            t.setSelectionMode(QAbstractItemView.NoSelection)
            t.setFocusPolicy(Qt.NoFocus)
            t.header().setSectionResizeMode(0, QHeaderView.Stretch)
            t.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
            t.header().setStretchLastSection(False)
            bold = QFont()
            bold.setBold(True)
            for i, (label, value) in enumerate(rows):
                it = QTreeWidgetItem(t, [label, value])
                it.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
                if i in bold_rows:
                    it.setFont(0, bold)
                    it.setFont(1, bold)
            t.setFixedHeight(t.sizeHintForRow(0) * len(rows) + 2 * t.frameWidth() + 4)
            return t

        total = total_words(totals)
        rows = [("Total", n(total))] + [(label, n(totals.get(key, 0))) for key, label in self.ROWS]
        lay.addWidget(QLabel("<b>Words</b>"))
        lay.addWidget(table(rows, bold_rows=(0, 1)))
        hint = QLabel("<small><b>Main text</b> is the total without the title page, headings, captions, "
                      "footnotes and tables.</small>")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        extra = [("Inline math (not counted as words)", n(totals.get("math_inline", 0))),
                 ("Displayed equations (not counted)", n(totals.get("math_display", 0)))]
        if totals.get("bib"):
            extra.append(("Bibliography words (not counted)", n(totals["bib"])))
        lay.addWidget(table(extra))

        files = [(p, c) for p, c in per_file if total_words(c)]
        if len(files) > 1:
            lay.addWidget(QLabel("<b>Main text per file</b>"))
            rows = []
            for p, c in files:
                try:
                    rel = os.path.relpath(p, root)
                except ValueError:
                    rel = os.path.basename(p)
                rows.append((rel.replace(os.sep, "/"), n(c.get("text", 0))))
            t = table(rows)
            if len(rows) > 12:
                t.setFixedHeight(t.sizeHintForRow(0) * 12 + 6)
            lay.addWidget(t)
        if selection_words is not None:
            lay.addWidget(QLabel(f"<b>Selection:</b> {n(selection_words)} words"))
        note = QLabel("<small>Counted from the LaTeX source of the whole project (following \\input and "
                      "\\include, with unsaved changes), so it can differ slightly from the PDF.</small>")
        note.setWordWrap(True)
        lay.addWidget(note)
        box = QDialogButtonBox(QDialogButtonBox.Close)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        self.resize(420, self.sizeHint().height())


# --------------------------------------------------------------------------- #
#  Updates from GitHub Releases
# --------------------------------------------------------------------------- #
GITHUB_REPO = "Andre20259/qTex"
RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases/latest"
# QTEX_UPDATE_URL lets tests point the updater at a local server.
UPDATE_API = os.environ.get("QTEX_UPDATE_URL") or f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"


def parse_version(v):
    m = re.match(r"\s*v?(\d+)\.(\d+)\.(\d+)", v or "")
    return tuple(int(x) for x in m.groups()) if m else None


def install_kind():
    """'installer' (installed with QTeX-Setup, can self-update), 'portable' (unzipped .exe) or 'source'."""
    if not getattr(sys, "frozen", False):
        return "source"
    folder = os.path.dirname(sys.executable)
    try:
        has_uninstaller = any(f.lower().startswith("unins") and f.lower().endswith(".exe") for f in os.listdir(folder))
    except OSError:
        has_uninstaller = False
    return "installer" if sys.platform == "win32" and has_uninstaller else "portable"


ZOTERO_API = "http://127.0.0.1:23119/api/"   # Zotero's built-in local API (Zotero 7+)
BIB_KEY_RE = r"@\w+\s*\{\s*([^,\s]+)\s*,"


def bib_entries(text):
    """{citation key: entry} for each @type{key, …} entry in BibTeX text, in order."""
    out = {}
    for entry in re.split(r"\n(?=@)", "\n" + text.strip()):
        m = re.match(BIB_KEY_RE, entry)
        if m:
            out[m.group(1)] = entry.strip()
    return out


def project_bib(main):
    """(path, declared): the .bib that main's \\bibliography / \\addbibresource names,
    else references.bib beside it (declared=False)."""
    try:
        text = re.sub(r"(?<!\\)%.*", "", read_text(main))
    except OSError:
        text = ""
    m = re.search(r"\\(?:bibliography|addbibresource(?:\[[^\]]*\])?)\s*\{\s*([^},]+)", text)
    name = m.group(1).strip() if m else "references"
    if not name.lower().endswith(".bib"):
        name += ".bib"
    return os.path.join(os.path.dirname(main), name), bool(m)


class ZoteroDialog(QDialog):
    """Pick references from a Zotero library or collection through Zotero's local API.
    After exec() is accepted, self.bibtex holds the BibTeX to add, and self.cite is False
    when it's a whole library/collection ("Add All") rather than items to cite."""

    def __init__(self, parent, scope, bib_name):
        super().__init__(parent)
        self.setWindowTitle("Zotero References")
        self.resize(660, 460)
        self.nam = QNetworkAccessManager(self)
        self.bibtex, self.cite, self._seq, self._want = "", True, 0, scope
        self.lib = QComboBox()
        self.lib.addItem("My Library", "users/0/")
        self.search = QLineEdit(placeholderText="Search title, author or year…")
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.setAlternatingRowColors(True)
        self.info = QLabel()
        self.info.setWordWrap(True)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = box.button(QDialogButtonBox.Ok)
        self.ok.setText("Cite")
        self.ok.setEnabled(False)
        self.fill = box.addButton(f"Add All to {bib_name}", QDialogButtonBox.ActionRole)
        self.fill.setToolTip(f"Add every item in the chosen library or collection to {bib_name}")
        for b in box.buttons():   # Enter in the search box searches again instead of closing
            b.setAutoDefault(False)
            b.setDefault(False)
        box.accepted.connect(self._cite)
        box.rejected.connect(self.reject)
        self.fill.clicked.connect(self._fill)
        top = QHBoxLayout()
        top.addWidget(QLabel("Library:"))
        top.addWidget(self.lib, 1)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        for w in (self.search, self.list, self.info, box):
            lay.addWidget(w)
        self.timer = QTimer(self, singleShot=True, interval=300)
        self.timer.timeout.connect(self._search)
        self.search.textChanged.connect(lambda _t: self.timer.start())
        self.search.returnPressed.connect(self._search)
        self.lib.currentIndexChanged.connect(lambda _i: self._search())
        self.lib.activated.connect(lambda _i: setattr(self, "_want", None))   # the user picked one
        self.list.itemSelectionChanged.connect(lambda: self.ok.setEnabled(bool(self.list.selectedItems())))
        self.list.itemActivated.connect(lambda _item: self._cite())
        self._search()
        self._collections("users/0/")
        self._get("users/0/groups", self._add_groups, quiet=True)

    def _get(self, query, done, timeout=15000, quiet=False):
        req = QNetworkRequest(QUrl(ZOTERO_API + query))
        # Zotero refuses browser-like User-Agents such as Qt's default "Mozilla/5.0"
        req.setRawHeader(b"User-Agent", f"{APP_NAME}/{APP_VERSION}".encode())
        req.setTransferTimeout(timeout)
        reply = self.nam.get(req)
        reply.finished.connect(lambda: self._got(reply, done, quiet))

    def _got(self, reply, done, quiet):
        reply.deleteLater()
        err, status = reply.error(), reply.attribute(QNetworkRequest.HttpStatusCodeAttribute)
        if err == QNetworkReply.NoError:
            try:
                done(bytes(reply.readAll()).decode("utf-8"))
            except (ValueError, KeyError, TypeError, AttributeError):
                if not quiet:
                    self.info.setText("Zotero sent an unexpected answer.")
        elif quiet:
            pass
        elif err == QNetworkReply.ConnectionRefusedError:
            self.info.setText("Zotero isn't running. Open Zotero, then press Enter in the search box.")
        elif status == 403:
            self.info.setText("Zotero isn't letting other programs read your library yet. In Zotero, open "
                              "Edit → Settings → Advanced and tick “Allow other applications on this computer "
                              "to communicate with Zotero”, then press Enter in the search box.")
        else:
            self.info.setText(f"Couldn't reach Zotero: {reply.errorString()}")
        self.ok.setEnabled(bool(self.list.selectedItems()))
        self.fill.setEnabled(True)

    # ---- the Library box: My Library, group libraries, and their collections indented below each
    def _add_groups(self, data):
        for g in json.loads(data):
            gid = g.get("id") or g["data"]["id"]
            self.lib.addItem(g.get("data", {}).get("name") or f"Group {gid}", f"groups/{gid}/")
            self._collections(f"groups/{gid}/")
        self._restore()

    def _collections(self, prefix):
        self._get(prefix + "collections?format=json", lambda data: self._add_collections(prefix, data), quiet=True)

    def _add_collections(self, prefix, data):
        kids = {}
        for c in json.loads(data):
            kids.setdefault(c["data"].get("parentCollection") or "", []).append(c)
        rows = []

        def walk(parent, depth):
            for c in sorted(kids.get(parent, []), key=lambda c: c["data"]["name"].lower()):
                rows.append(("    " * depth + c["data"]["name"], f"{prefix}collections/{c['key']}/"))
                walk(c["key"], depth + 1)
        walk("", 1)
        for i, (name, scope) in enumerate(rows, self.lib.findData(prefix) + 1):
            self.lib.insertItem(i, name, scope)
        self._restore()

    def _restore(self):
        """Select the library this project used last time, once it has been listed."""
        i = self.lib.findData(self._want)
        if i >= 0:
            self._want = None
            self.lib.setCurrentIndex(i)

    # ---- searching, citing, adding everything
    def _search(self):
        self.timer.stop()
        self._seq += 1
        seq = self._seq
        self.info.setText("Searching Zotero…")
        self._get(self.lib.currentData() + "items/top?format=json&limit=50&q=" + quote(self.search.text().strip()),
                  lambda data: seq == self._seq and self._show(data))   # skip answers to older searches

    def _show(self, data):
        self.list.clear()
        for it in json.loads(data):
            d, meta = it.get("data", {}), it.get("meta", {})
            if d.get("itemType") in ("note", "attachment", "annotation"):
                continue
            year = (meta.get("parsedDate") or "")[:4]
            who = " · ".join(s for s in (meta.get("creatorSummary", ""), year) if s)
            row = QListWidgetItem(f"{d.get('title') or '(untitled)'}\n{who}".strip())
            row.setData(Qt.UserRole, it["key"])
            self.list.addItem(row)
        self.info.setText("" if self.list.count() else "No matching items in Zotero.")

    def _cite(self):
        keys = [i.data(Qt.UserRole) for i in self.list.selectedItems()]
        if not keys:
            return
        self.ok.setEnabled(False)
        self.info.setText("Getting BibTeX from Zotero…")
        library = self.lib.currentData().split("collections/")[0]   # item keys belong to the library
        self._get(library + "items?format=bibtex&itemKey=" + ",".join(keys), lambda data: self._cited(data, len(keys)))

    def _cited(self, data, n):
        if len(bib_entries(data)) != n:   # never paste a whole library if Zotero ignored itemKey
            raise ValueError
        self.bibtex = data
        self.accept()

    def _fill(self):
        self.fill.setEnabled(False)
        self.info.setText(f"Getting every item in {self.lib.currentText().strip()} from Zotero…")
        self._get(self.lib.currentData() + "items/top?format=bibtex", self._filled, timeout=300000)

    def _filled(self, data):
        self.bibtex, self.cite = data, False
        self.accept()


class Updater(QObject):
    """Checks GitHub for a newer release; for installed copies, downloads, verifies and runs the installer."""
    INSTALLER_RE = re.compile(r"^QTeX-Setup-.*\.exe$", re.I)

    def __init__(self, window):
        super().__init__(window)
        self.win = window
        self.nam = QNetworkAccessManager(self)
        self._busy = False

    def _request(self, url):
        req = QNetworkRequest(QUrl(url))
        req.setRawHeader(b"User-Agent", f"QTeX/{APP_VERSION}".encode())
        req.setAttribute(QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.NoLessSafeRedirectPolicy)
        return req

    # ---- 1. check
    def check(self, manual=False):
        if self._busy:
            return
        self._busy = True
        req = self._request(UPDATE_API)
        req.setRawHeader(b"Accept", b"application/vnd.github+json")
        req.setTransferTimeout(15000)
        reply = self.nam.get(req)
        reply.finished.connect(lambda: self._checked(reply, manual))
        if manual:
            self.win.status.showMessage("Checking for updates…")

    def _checked(self, reply, manual):
        self._busy = False
        err, data = reply.error(), bytes(reply.readAll())
        reply.deleteLater()
        if err != QNetworkReply.NoError:
            if manual:
                QMessageBox.warning(self.win, "Check for Updates",
                                    f"Couldn't reach GitHub to check for updates.\n\n{reply.errorString()}")
            return
        try:
            info = json.loads(data.decode("utf-8"))
            tag = info["tag_name"]
        except (ValueError, KeyError, UnicodeDecodeError):
            if manual:
                QMessageBox.warning(self.win, "Check for Updates", "GitHub sent an unexpected answer.")
            return
        latest, current = parse_version(tag), parse_version(APP_VERSION)
        if not latest or not current or latest <= current:
            if manual:
                self.win.status.showMessage("", 1)
                QMessageBox.information(self.win, "Check for Updates",
                                        f"You're running the latest version ({APP_NAME} {APP_VERSION}).")
            return
        if not manual and self.win.settings.value("skipVersion", "") == tag:
            return
        self._offer(info)

    # ---- 2. offer
    def _offer(self, info):
        tag = info["tag_name"]
        new = tag.lstrip("vV")
        kind = install_kind()
        asset = next((a for a in info.get("assets", []) if self.INSTALLER_RE.match(a.get("name", ""))), None)
        can_install = kind == "installer" and asset is not None

        dlg = QDialog(self.win)
        dlg.setWindowTitle("Update available")
        dlg.resize(560, 440)
        lay = QVBoxLayout(dlg)
        head = QLabel(f"<h3>{APP_NAME} {new} is available</h3>"
                      f"<p>You have version {APP_VERSION}.</p>")
        lay.addWidget(head)
        notes = QTextBrowser()
        notes.setOpenExternalLinks(True)
        body = (info.get("body") or "").split("\n---\n")[0].strip()   # drop the download footer
        notes.setMarkdown(body or "No release notes.")
        lay.addWidget(notes, 1)
        if not can_install:
            why = ("You're running QTeX from source." if kind == "source" else
                   "This copy wasn't installed with the QTeX installer (portable version), so it can't update itself.")
            tip = QLabel(f"<small>{why} Download the new version from the release page.</small>")
            tip.setWordWrap(True)
            lay.addWidget(tip)

        box = QDialogButtonBox()
        go = box.addButton("Update now" if can_install else "Open download page", QDialogButtonBox.AcceptRole)
        box.addButton("Later", QDialogButtonBox.RejectRole)
        skip = box.addButton("Skip this version", QDialogButtonBox.DestructiveRole)
        go.setDefault(True)
        choice = {}
        go.clicked.connect(lambda: (choice.setdefault("v", "go"), dlg.accept()))
        skip.clicked.connect(lambda: (choice.setdefault("v", "skip"), dlg.accept()))
        box.rejected.connect(dlg.reject)
        lay.addWidget(box)
        dlg.exec()

        if choice.get("v") == "skip":
            self.win.settings.setValue("skipVersion", tag)
        elif choice.get("v") == "go":
            if can_install:
                self._download(asset, new)
            else:
                QDesktopServices.openUrl(QUrl(info.get("html_url") or RELEASES_PAGE))

    # ---- 3. download + verify
    def _download(self, asset, new):
        folder = os.path.join(tempfile.gettempdir(), "QTeX-update")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, os.path.basename(asset["name"]))
        try:
            out = open(path + ".part", "wb")
        except OSError as ex:
            QMessageBox.warning(self.win, "Update", f"Couldn't save the download:\n{ex}")
            return
        size = int(asset.get("size") or 0)
        progress = QProgressDialog(f"Downloading {APP_NAME} {new}…", "Cancel", 0, max(1, size), self.win)
        progress.setWindowTitle("Update")
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.setValue(0)

        reply = self.nam.get(self._request(asset["browser_download_url"]))
        sha = hashlib.sha256()

        def on_ready():
            chunk = bytes(reply.readAll())
            sha.update(chunk)
            out.write(chunk)

        def on_progress(done, total):
            if total > 0 and progress.maximum() != total:
                progress.setMaximum(total)
            progress.setValue(done)

        def on_done():
            on_ready()
            out.close()
            progress.close()
            err = reply.error()
            reply.deleteLater()
            if err == QNetworkReply.OperationCanceledError:
                os.remove(path + ".part")
                return
            if err != QNetworkReply.NoError:
                os.remove(path + ".part")
                QMessageBox.warning(self.win, "Update", f"The download failed:\n{reply.errorString()}")
                return
            got = os.path.getsize(path + ".part")
            digest = (asset.get("digest") or "").lower()
            problem = None
            if size and got != size:
                problem = f"size {got} bytes, expected {size}"
            elif digest.startswith("sha256:") and sha.hexdigest() != digest[7:]:
                problem = "its SHA-256 checksum doesn't match the one GitHub published"
            if problem:
                os.remove(path + ".part")
                QMessageBox.warning(self.win, "Update", f"The downloaded installer looks damaged ({problem}), "
                                    "so it wasn't run. Please try again later.")
                return
            os.replace(path + ".part", path)
            self.win.install_update(path)

        reply.readyRead.connect(on_ready)
        reply.downloadProgress.connect(on_progress)
        reply.finished.connect(on_done)
        progress.canceled.connect(reply.abort)


# --------------------------------------------------------------------------- #
#  Main window
# --------------------------------------------------------------------------- #
class MainWindow(QMainWindow):
    def __init__(self, target=None):
        super().__init__()
        self.settings = QSettings(APP_NAME, APP_NAME)
        self.root = None
        self.main = None
        self.proc = None
        self.recompile_pending = False
        self.error_map = {}          # norm(path) -> set(lines)
        self._saving = set()         # paths we're writing ourselves (ignore watcher)
        self._build = {}
        self._pending_export = None
        self._step = None
        self.tree_hidden = self.settings.value("treeHidden", "false") == "true"  # user hid it (Ctrl+Shift+E)
        self._cite_hashes = {}       # main file -> hash of \citation lines when bibtex last ran
        self._idx_hashes = {}
        self._asked = set()          # build questions already asked this session (shell escape, installs)

        # ---- project tree
        self.model = ProjectModel(self)
        self.model.setFilter(QDir.AllDirs | QDir.Files | QDir.NoDotAndDotDot)
        self.proxy = HideAuxProxy(self)
        self.proxy.setSourceModel(self.model)
        self.tree = QTreeView()
        self.tree.setModel(self.proxy)
        for c in (1, 2, 3):
            self.tree.hideColumn(c)
        self.tree.setHeaderHidden(True)
        self.tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        self.tree.activated.connect(self._tree_activated)
        self.tree.doubleClicked.connect(self._tree_activated)

        # ---- editor tabs + welcome screen
        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setDocumentMode(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(lambda _i: self._refresh_ui())
        self.tabs.currentChanged.connect(lambda _i: self._word_totals and self._update_words_label())
        self.welcome = self._build_welcome()
        self.center = QStackedWidget()
        self.center.addWidget(self.welcome)
        self.center.addWidget(self.tabs)

        self.watcher = QFileSystemWatcher(self)
        self.watcher.fileChanged.connect(self._file_changed_on_disk)

        # ---- preview, problems, log
        self.preview = PdfPreview()
        self.preview.sourceRequested.connect(self.inverse_search)
        self.preview.hoverLeft.connect(self._hover_left)
        self.preview.track_action.setChecked(self.settings.value("trackSource", "false") == "true")
        self.preview.track_action.toggled.connect(self._track_toggled)
        self._inv_proc = None
        self._inv_pending = None
        self._hover_clear_timer = QTimer(self, singleShot=True, interval=1500)
        self._hover_clear_timer.timeout.connect(self._clear_sync_highlights)
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.issues = QListWidget()
        self.issues.itemActivated.connect(self._goto_issue)
        self.issues.itemClicked.connect(self._goto_issue)
        self.bottom = QTabWidget()
        self.bottom.addTab(self.issues, "Problems")
        self.bottom.addTab(self.log, "Log")
        hide_btn = QToolButton()
        hide_btn.setText("✕")
        hide_btn.setAutoRaise(True)
        hide_btn.setToolTip("Hide the Problems/Log panel (Ctrl+Shift+M)")
        hide_btn.clicked.connect(self.toggle_bottom)
        self.bottom.setCornerWidget(hide_btn, Qt.TopRightCorner)
        self.bottom_hidden = self.settings.value("bottomHidden", "false") == "true"
        self.bottom.setVisible(not self.bottom_hidden)

        self.find_bar = FindBar(self)
        self.tabs.currentChanged.connect(lambda _i: self.find_bar.tab_changed())
        editor_area = QWidget()
        ea = QVBoxLayout(editor_area)
        ea.setContentsMargins(0, 0, 0, 0)
        ea.setSpacing(0)
        self.format_bar = QToolBar("Format")
        self.format_bar.setMovable(False)
        self.format_bar.setIconSize(QSize(16, 16))
        ea.addWidget(self.format_bar)
        ea.addWidget(self.center)
        ea.addWidget(self.find_bar)
        esc = QShortcut(QKeySequence(Qt.Key_Escape), editor_area, context=Qt.WidgetWithChildrenShortcut)
        esc.activated.connect(lambda: self.find_bar.isVisible() and self.find_bar.close_bar())

        mid = QSplitter(Qt.Vertical)
        mid.addWidget(editor_area)
        mid.addWidget(self.bottom)
        mid.setSizes([700, 160])
        mid.setCollapsible(0, False)

        self.split = QSplitter(Qt.Horizontal)
        self.split.addWidget(self.tree)
        self.split.addWidget(mid)
        self.split.addWidget(self.preview)
        self.split.setSizes([220, 600, 600])
        self.split.setCollapsible(1, False)
        self.setCentralWidget(self.split)

        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.words_btn = QToolButton()
        self.words_btn.setAutoRaise(True)
        self.words_btn.setToolTip("Word count. Click for details.")
        self.words_btn.clicked.connect(self.show_word_count)
        self.words_btn.hide()
        self.status.addPermanentWidget(self.words_btn)
        self._word_totals = None
        self._words_timer = QTimer(self, singleShot=True, interval=1200)
        self._words_timer.timeout.connect(self._recount_words)
        self.main_label = QLabel()
        self.status.addPermanentWidget(self.main_label)

        self.typing_timer = QTimer(self, singleShot=True, interval=1500)
        self.typing_timer.timeout.connect(self._auto_compile)

        self._build_actions()
        self.resize(1500, 880)
        geo = self.settings.value("geometry")
        if geo:
            self.restoreGeometry(geo)

        if target and os.path.isdir(target):
            self.open_project(target)
        elif target and os.path.isfile(target):
            self.open_single_file(target)
        else:
            last = self.settings.value("lastProject")
            if last and os.path.isdir(last):
                self.open_project(last)
        self._refresh_ui()

        self._pending_installer = None
        self.updater = Updater(self)
        # Check GitHub for a newer release shortly after startup (built app only, not when run from source)
        if getattr(sys, "frozen", False) and self.check_updates_action.isChecked():
            QTimer.singleShot(2500, lambda: self.updater.check(manual=False))

    # ------------------------------------------------------------------ UI
    def _build_welcome(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addStretch()
        title = QLabel(f"<h2>{APP_NAME}</h2><p>Open a LaTeX project folder to get started.</p>")
        title.setAlignment(Qt.AlignCenter)
        lay.addWidget(title)
        for text, slot in (("Open Project Folder…", self.open_folder_dialog),
                           ("New Project…", self.new_project),
                           ("Open File…", self.open_file_dialog)):
            b = QPushButton(text)
            b.setFixedWidth(240)
            b.clicked.connect(slot)
            lay.addWidget(b, alignment=Qt.AlignCenter)
        lay.addStretch()
        return w

    def _build_actions(self):
        tb = QToolBar("Main")
        tb.setMovable(False)
        self.addToolBar(tb)
        m_file = self.menuBar().addMenu("&File")
        m_edit = self.menuBar().addMenu("&Edit")
        m_format = self.menuBar().addMenu("F&ormat")
        m_build = self.menuBar().addMenu("&Build")
        m_view = self.menuBar().addMenu("&View")
        m_help = self.menuBar().addMenu("&Help")

        def act(text, slot, shortcut=None, menu=None, toolbar=False):
            a = QAction(text, self)
            a.triggered.connect(slot)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            if menu is not None:
                menu.addAction(a)
            if toolbar:
                tb.addAction(a)
            return a

        act("Open Folder…", self.open_folder_dialog, "Ctrl+Shift+O", m_file, True)
        act("Open File…", self.open_file_dialog, QKeySequence.Open, m_file)
        act("New Project…", self.new_project, None, m_file)
        act("New File…", self.new_file, QKeySequence.New, m_file, True)
        m_file.addSeparator()
        act("Save", self.save_current, None, m_file, True)
        act("Save and Compile", self.save_and_compile, QKeySequence.Save, m_file)
        act("Save All", self.save_all, "Ctrl+Alt+S", m_file)
        m_file.addSeparator()
        act("Export PDF…", self.export_pdf, "Ctrl+E", m_file)
        act("Close Tab", lambda: self.close_tab(self.tabs.currentIndex()), "Ctrl+W", m_file)
        self.recent_menu = m_file.addMenu("Recent Projects")
        self._fill_recent_menu()
        m_file.addSeparator()
        act("Quit", self.close, QKeySequence.Quit, m_file)

        act("Find…", lambda: self.find_bar.open_bar(), QKeySequence.Find, m_edit)
        a = act("Find Next", lambda: self.find_bar.find_next(), None, m_edit)
        a.setShortcuts([QKeySequence(QKeySequence.FindNext), QKeySequence("Ctrl+G")])
        a = act("Find Previous", lambda: self.find_bar.find_prev(), None, m_edit)
        a.setShortcuts([QKeySequence(QKeySequence.FindPrevious), QKeySequence("Ctrl+Shift+G")])
        act("Go to Line…", self.go_to_line, "Ctrl+Shift+L", m_edit)
        act("Word Count…", self.show_word_count, None, m_edit)
        m_edit.addSeparator()
        act("Delete Line", lambda: self._ed("delete_lines"), "Ctrl+D", m_edit)
        act("Duplicate", lambda: self._ed("duplicate"), "Ctrl+Shift+D", m_edit)
        act("Move Line Up", lambda: self._ed("move_lines", up=True), "Alt+Up", m_edit)
        act("Move Line Down", lambda: self._ed("move_lines", up=False), "Alt+Down", m_edit)
        act("Copy Line Up", lambda: self._ed("move_lines", up=True, copy=True), "Alt+Shift+Up", m_edit)
        act("Copy Line Down", lambda: self._ed("move_lines", up=False, copy=True), "Alt+Shift+Down", m_edit)
        m_edit.addSeparator()
        act("Toggle Comment", lambda: self.current_editor() and self.current_editor().toggle_comment(), "Ctrl+/", m_edit)

        # ---- Format menu + the formatting toolbar above the editor (like Overleaf's)
        fb = self.format_bar

        def fmt(text, tip, slot, shortcut, bar=True, font=None):
            a = act(text, slot, shortcut, m_format)
            if shortcut:
                a.setToolTip(f"{tip} ({a.shortcut().toString(QKeySequence.NativeText)})")
            else:
                a.setToolTip(tip)
            if bar:
                fb.addAction(a)
                if font:
                    w = fb.widgetForAction(a)
                    f = w.font()
                    f.setBold(font == "bold")
                    f.setItalic(font == "italic")
                    w.setFont(f)
            return a

        b = fmt("Bold", "Bold — \\textbf{…}", lambda: self._ed("wrap_command", "textbf"), "Ctrl+B", font="bold")
        i = fmt("Italic", "Italic — \\textit{…}", lambda: self._ed("wrap_command", "textit"), "Ctrl+I", font="italic")
        fb.widgetForAction(b).setText("B")
        fb.widgetForAction(i).setText("I")
        fb.addSeparator()
        fmt("Inline Math", "Inline math — $…$", lambda: self._ed("wrap_text", "$", "$"), "Ctrl+M")
        fb.widgetForAction(m_format.actions()[-1]).setText("$x$")
        fmt("Display Math", "Display math — \\[ … \\]",
            lambda: self._ed("insert_block", "\\[\n    ¦\n\\]"), None)
        fb.widgetForAction(m_format.actions()[-1]).setText("\\[x\\]")
        fmt("Link…", "Link — \\href{url}{text}", self.insert_link, "Ctrl+K")
        fmt("Cite from Zotero…", "Cite from Zotero — \\cite{…}, or add a whole Zotero library to the .bib file",
            self.cite_from_zotero, "Ctrl+Shift+C")
        fb.widgetForAction(m_format.actions()[-1]).setText("Cite")
        sym_menu = m_format.addMenu("Math Symbols")
        for cat, pairs in MATH_SYMBOLS.items():
            sub = sym_menu.addMenu(cat)
            f = sub.font()
            f.setPointSizeF(f.pointSizeF() * 1.25)   # so a tiny glyph like · is visible
            sub.setFont(f)
            it = iter(pairs.split())
            for glyph, code in zip(it, it):
                # after "\t" Qt draws the code right-aligned, in the shortcut column
                a = sub.addAction(f"{glyph}\t{code.replace('¦', '')}")
                a.triggered.connect(lambda _c=False, code=code: self.insert_math_symbol(code))
        sym_btn = QToolButton()
        sym_btn.setText("Σ")
        sym_btn.setToolTip("Math symbols — \\cdot, \\alpha, \\frac…")
        sym_btn.setAutoRaise(True)
        sym_btn.setPopupMode(QToolButton.InstantPopup)
        sym_btn.setMenu(sym_menu)
        fb.addWidget(sym_btn)
        m_format.addSeparator()
        fb.addSeparator()
        fmt("Bullet List", "Bullet list — itemize", lambda: self._ed("make_list", "itemize"), "Ctrl+Shift+I")
        fb.widgetForAction(m_format.actions()[-1]).setText("• List")
        fmt("Numbered List", "Numbered list — enumerate", lambda: self._ed("make_list", "enumerate"), "Ctrl+Shift+N")
        fb.widgetForAction(m_format.actions()[-1]).setText("1. List")
        fmt("Table…", "Insert table", self.insert_table, "Ctrl+Shift+T")
        fmt("Figure", "Insert figure", lambda: self._ed("insert_block",
            "\\begin{figure}[h]\n    \\centering\n    \\includegraphics[width=0.8\\linewidth]{¦}\n"
            "    \\caption{Caption}\n    \\label{fig:label}\n\\end{figure}"), None)
        m_format.addSeparator()
        fb.addSeparator()
        fmt("Indent Less", "Indent less (or Shift+Tab)", lambda: self._ed("indent_lines", more=False), "Ctrl+[")
        fb.widgetForAction(m_format.actions()[-1]).setText("⇤")
        fmt("Indent More", "Indent more (or Tab with a selection)", lambda: self._ed("indent_lines", more=True), "Ctrl+]")
        fb.widgetForAction(m_format.actions()[-1]).setText("⇥")
        m_format.addSeparator()
        fmt("To Uppercase", "To uppercase", lambda: self._ed("change_case", upper=True), "Ctrl+U", bar=False)
        fmt("To Lowercase", "To lowercase", lambda: self._ed("change_case", upper=False), "Ctrl+Shift+U", bar=False)

        tb.addSeparator()
        a = act("▶ Compile", self.compile, None, m_build, True)
        a.setShortcuts([QKeySequence("Ctrl+Return"), QKeySequence("Ctrl+.")])
        exp = QAction("Export PDF", self)
        exp.setToolTip("Export PDF: save a copy with your file name, title and authors (Ctrl+E)")
        exp.triggered.connect(self.export_pdf)
        tb.addAction(exp)
        act("Stop", self.stop_compile, None, m_build)
        act("Set Current File as Main", lambda: self.current_editor() and self.set_main(self.current_editor().path),
            None, m_build)
        act("Clean Aux Files", self.clean, None, m_build)
        act("Sync PDF to Cursor", self.forward_search, "Ctrl+J", m_view, True)
        act("Next Tab", lambda: self.tabs.setCurrentIndex((self.tabs.currentIndex() + 1) % max(1, self.tabs.count())),
            "Ctrl+PgDown", m_view)
        act("Previous Tab", lambda: self.tabs.setCurrentIndex((self.tabs.currentIndex() - 1) % max(1, self.tabs.count())),
            "Ctrl+PgUp", m_view)
        act("Show/Hide Project Tree", self.toggle_tree, "Ctrl+Shift+E", m_view)
        self.format_toolbar_action = QAction("Show Formatting Toolbar", self, checkable=True)
        self.format_toolbar_action.setChecked(self.settings.value("formatBar", "true") == "true")
        self.format_toolbar_action.toggled.connect(self._toggle_format_bar)
        m_view.addAction(self.format_toolbar_action)
        self.format_bar.setVisible(self.format_toolbar_action.isChecked())
        act("Show/Hide Problems Panel", self.toggle_bottom, "Ctrl+Shift+M", m_view)
        m_view.addSeparator()
        m_theme = m_view.addMenu("Theme")
        group = QActionGroup(self)
        group.setExclusive(True)
        current = self.settings.value("theme", "system")
        for key, label in (("light", "Light"), ("dark", "Dark"), ("system", "System (follow Windows)")):
            a = QAction(label, self, checkable=True)
            a.setChecked(key == current)
            a.triggered.connect(lambda _c=False, k=key: self.set_theme(k))
            group.addAction(a)
            m_theme.addAction(a)
        act("Keyboard Shortcuts", self.show_shortcuts, "F1", m_help)
        m_help.addSeparator()
        act("Check for Updates…", lambda: self.updater.check(manual=True), None, m_help)
        self.check_updates_action = QAction("Check for Updates at Startup", self, checkable=True)
        self.check_updates_action.setChecked(self.settings.value("checkUpdates", "true") == "true")
        self.check_updates_action.toggled.connect(
            lambda on: self.settings.setValue("checkUpdates", "true" if on else "false"))
        m_help.addAction(self.check_updates_action)
        m_help.addSeparator()
        act(f"About {APP_NAME}", self.show_about, None, m_help)

        tb.addSeparator()
        tb.addWidget(QLabel(" Engine: "))
        self.engine = QComboBox()
        self.engine.addItems(["pdflatex", "xelatex", "lualatex"])
        tb.addWidget(self.engine)

        self.use_latexmk = QCheckBox("latexmk")
        self.use_latexmk.setToolTip("Build with latexmk instead of QTeX's built-in build.\n"
                                    "Both run bibtex/biber/makeindex and rerun LaTeX as needed;\n"
                                    "latexmk needs Perl (not bundled with MiKTeX).")
        has_mk = shutil.which("latexmk") is not None
        self.use_latexmk.setEnabled(has_mk)
        self.use_latexmk.setChecked(has_mk and self.settings.value("useLatexmk", "false") == "true")
        tb.addWidget(self.use_latexmk)

        self.shell_escape = QCheckBox("Shell escape")
        self.shell_escape.setToolTip("Let the document run programs while it compiles (-shell-escape).\n"
                                     "Packages like minted (code highlighting) and svg need it.\n"
                                     "Only turn it on for documents you trust. Remembered per project.")
        self.shell_escape.toggled.connect(self._shell_escape_toggled)
        tb.addWidget(self.shell_escape)

        self.auto = QCheckBox("Live")
        self.auto.setToolTip("Recompile automatically shortly after you stop typing")
        self.auto.setChecked(self.settings.value("live", "true") == "true")
        tb.addWidget(self.auto)

        self.show_boxes = QCheckBox("Box warnings")
        self.show_boxes.setToolTip("List overfull/underfull box warnings in Problems")
        self.show_boxes.setChecked(self.settings.value("boxes", "false") == "true")
        self.show_boxes.toggled.connect(lambda: self.main and self._parse_log())
        tb.addWidget(self.show_boxes)

    def _shortcut_sections(self):
        """(section, [(action, keys)]) built from the menus, so the list never goes out of date."""
        native = QKeySequence.NativeText
        sections = []
        for menu_action in self.menuBar().actions():
            menu = menu_action.menu()
            if not menu:
                continue
            rows = []
            for a in menu.actions():
                if a.isSeparator() or a.menu() or a.shortcut().isEmpty():
                    continue
                name = a.text().replace("&", "").replace("▶", "").replace("…", "").strip()
                rows.append((name, a.shortcut().toString(native)))
            if rows:
                sections.append((menu_action.text().replace("&", ""), rows))

        def std(key):
            return QKeySequence(key).toString(native)
        sections.append(("Editor", [
            ("Undo / Redo", f"{std(QKeySequence.Undo)} / {std(QKeySequence.Redo)}"),
            ("Cut / Copy / Paste", f"{std(QKeySequence.Cut)} / {std(QKeySequence.Copy)} / {std(QKeySequence.Paste)}"),
            ("Select all", std(QKeySequence.SelectAll)),
            ("New line keeping indentation", "Enter"),
            ("New line without indentation", "Shift+Enter"),
        ]))
        sections.append(("PDF preview", [
            ("Jump to the source line", "Ctrl+Click"),
            ("Highlight the source line under the mouse", "“Highlight source” button"),
            ("Scroll sideways (when zoomed in)", "Shift+Wheel"),
            ("Zoom in / out", "Ctrl+Wheel"),
        ]))
        return sections

    def show_shortcuts(self):
        dlg = getattr(self, "_shortcuts_dlg", None)
        if dlg is None:
            dlg = QDialog(self)
            dlg.setWindowTitle("Keyboard Shortcuts")
            dlg.resize(520, 600)
            lay = QVBoxLayout(dlg)
            search = QLineEdit()
            search.setPlaceholderText("Search shortcuts…")
            search.setClearButtonEnabled(True)
            tree = QTreeWidget()
            tree.setColumnCount(2)
            tree.setHeaderLabels(["Action", "Shortcut"])
            tree.setRootIsDecorated(False)
            tree.setAlternatingRowColors(True)
            tree.setSelectionMode(QAbstractItemView.NoSelection)
            tree.setFocusPolicy(Qt.NoFocus)
            tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
            tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
            tree.header().setStretchLastSection(False)
            bold = QFont()
            bold.setBold(True)
            mono = QFontDatabase.systemFont(QFontDatabase.FixedFont)
            for title, rows in self._shortcut_sections():
                sec = QTreeWidgetItem(tree, [title])
                sec.setFont(0, bold)
                sec.setFirstColumnSpanned(True)
                for name, keys in rows:
                    it = QTreeWidgetItem(sec, [name, keys])
                    it.setFont(1, mono)
            tree.expandAll()

            def apply_filter(text):
                t = text.strip().lower()
                for i in range(tree.topLevelItemCount()):
                    sec = tree.topLevelItem(i)
                    any_shown = False
                    for j in range(sec.childCount()):
                        ch = sec.child(j)
                        show = not t or t in ch.text(0).lower() or t in ch.text(1).lower() or t in sec.text(0).lower()
                        ch.setHidden(not show)
                        any_shown |= show
                    sec.setHidden(not any_shown)
            search.textChanged.connect(apply_filter)
            buttons = QDialogButtonBox(QDialogButtonBox.Close)
            buttons.rejected.connect(dlg.close)
            lay.addWidget(search)
            lay.addWidget(tree)
            lay.addWidget(buttons)
            self._shortcuts_dlg = dlg
            dlg._search = search
        dlg._search.clear()
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        dlg._search.setFocus()

    def show_about(self):
        QMessageBox.about(
            self, f"About {APP_NAME}",
            f"<h3>{APP_NAME} {APP_VERSION}</h3>"
            "<p>A LaTeX project editor with live PDF preview.</p>"
            "<p>Copyright © 2026 André Lopes</p>"
            "<p>This program is free software, licensed under the "
            "<a href='https://www.gnu.org/licenses/gpl-3.0.html'>GNU General Public License v3</a> "
            "or later. It comes with ABSOLUTELY NO WARRANTY.</p>"
            "<p>Built with Qt and PySide6 (LGPLv3).</p>")

    def set_theme(self, mode):
        self.settings.setValue("theme", mode)
        apply_theme(mode)
        for i in range(self.tabs.count()):
            ed = self.tabs.widget(i)
            if getattr(ed, "highlighter", None):
                ed.highlighter.update_colors()
            ed._highlight_current_line()
            ed.number_area.update()
        self.find_bar._update_count(self.current_editor())
        self.status.showMessage(f"Theme: {mode.capitalize()}", 2000)

    def _ed(self, method, *args, **kwargs):
        """Run an editing command on the current editor tab (if any) and keep focus there."""
        ed = self.current_editor()
        if ed is None:
            return
        getattr(ed, method)(*args, **kwargs)
        ed.setFocus()

    def _toggle_format_bar(self, on):
        self.format_bar.setVisible(on)
        self.settings.setValue("formatBar", "true" if on else "false")

    def save_and_compile(self):
        """Ctrl+S, like Overleaf: save everything and compile."""
        self.save_all()
        self.status.showMessage("Saved", 1500)
        if self.main:
            self.compile()

    def go_to_line(self):
        ed = self.current_editor()
        if ed is None:
            return
        n = ed.blockCount()
        line, ok = QInputDialog.getInt(self, "Go to Line", f"Line (1–{n}):", ed.textCursor().blockNumber() + 1, 1, n)
        if ok:
            ed.goto_line(line)

    def insert_link(self):
        ed = self.current_editor()
        if ed is None:
            return
        text = ed.textCursor().selectedText().replace("\u2029", " ")
        url, ok = QInputDialog.getText(self, "Insert Link", "URL:", text="https://")
        if not ok or not url.strip():
            return
        ed.wrap_text("\\href{" + url.strip() + "}{", "}", placeholder=text or url.strip())
        ed.setFocus()

    def cite_from_zotero(self):
        """Zotero dialog: appends the picked items (or a whole library/collection) that aren't in the
        project's .bib yet, and inserts \\cite{keys} for picked items."""
        ed = self.current_editor()
        doc = self.main or (ed.path if ed else None)
        if doc is None:
            return
        bib, declared = project_bib(doc)
        lib_key = settings_key("zoteroLibrary", self.root or os.path.dirname(doc))
        dlg = ZoteroDialog(self, self.settings.value(lib_key, "users/0/"), os.path.basename(bib))
        accepted = dlg.exec() == QDialog.Accepted
        self.settings.setValue(lib_key, dlg.lib.currentData())
        if not accepted:
            if ed:
                ed.setFocus()
            return
        entries = bib_entries(dlg.bibtex)
        bib_ed = self.find_editor(bib)
        try:
            old = bib_ed.toPlainText() if bib_ed else (read_text(bib) if os.path.exists(bib) else "")
            have = set(re.findall(BIB_KEY_RE, old))
            new = [e for k, e in entries.items() if k not in have]
            if new:
                sep = "" if not old.strip() else "\n" if old.endswith("\n") else "\n\n"
                add = sep + "\n\n".join(new) + "\n"
                if bib_ed:
                    c = QTextCursor(bib_ed.document())
                    c.movePosition(QTextCursor.End)
                    c.insertText(add)
                    self._save_editor(bib_ed)
                else:
                    with open(bib, "a", encoding="utf-8", newline="") as f:
                        f.write(add)
        except OSError as e:
            QMessageBox.warning(self, "Zotero References", f"Couldn't add the references to {bib}:\n\n{e}")
            return
        if dlg.cite and ed:
            ed.insertPlainText("\\cite{" + ",".join(entries) + "}")
            ed.setFocus()
        self.status.showMessage(f"{os.path.basename(bib)}: added {len(new)} new reference(s)", 5000)
        if not declared:
            name = os.path.splitext(os.path.basename(bib))[0]
            QMessageBox.information(self, "Zotero References",
                                    f"The references are in {os.path.basename(bib)}, but the document doesn't "
                                    f"load a bibliography yet. Add this where the list should appear:\n\n"
                                    f"\\bibliographystyle{{plain}}\n\\bibliography{{{name}}}\n\n"
                                    f"(or \\addbibresource{{{name}.bib}} in the preamble with biblatex)")

    def insert_math_symbol(self, code):
        """Insert a Math Symbols entry: a template like \\frac{¦}{} wraps the selection at ¦,
        a plain symbol replaces it (with a space after \\cdot etc., so "\\cdot x" isn't "\\cdotx")."""
        if "¦" in code:
            self._ed("wrap_text", *code.split("¦", 1))
        else:
            self._ed("insertPlainText", code + " " * code[-1].isalpha())

    def insert_table(self):
        ed = self.current_editor()
        if ed is None:
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Insert Table")
        form = QFormLayout(dlg)
        rows, cols = QSpinBox(), QSpinBox()
        for sp, v in ((rows, int(self.settings.value("tableRows", 3))), (cols, int(self.settings.value("tableCols", 3)))):
            sp.setRange(1, 50)
            sp.setValue(v)
        form.addRow("Rows:", rows)
        form.addRow("Columns:", cols)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText("Insert")
        box.accepted.connect(dlg.accept)
        box.rejected.connect(dlg.reject)
        form.addRow(box)
        rows.setFocus()
        rows.selectAll()
        if dlg.exec() != QDialog.Accepted:
            return
        self.settings.setValue("tableRows", rows.value())
        self.settings.setValue("tableCols", cols.value())
        ed.insert_table(rows.value(), cols.value())
        ed.setFocus()

    def toggle_bottom(self):
        self.bottom_hidden = not self.bottom_hidden
        self.settings.setValue("bottomHidden", "true" if self.bottom_hidden else "false")
        self.bottom.setVisible(not self.bottom_hidden)

    def toggle_tree(self):
        self.tree_hidden = not self.tree_hidden
        self.settings.setValue("treeHidden", "true" if self.tree_hidden else "false")
        self._refresh_ui()

    def _fill_recent_menu(self):
        self.recent_menu.clear()
        for p in self._recent():
            a = self.recent_menu.addAction(p)
            a.triggered.connect(lambda _=False, p=p: self.open_project(p))
        if not self.recent_menu.actions():
            self.recent_menu.addAction("(none)").setEnabled(False)

    def _recent(self):
        r = self.settings.value("recent", [])
        r = [r] if isinstance(r, str) else list(r or [])
        return [p for p in r if os.path.isdir(p)]

    def _refresh_ui(self):
        has_tabs = self.tabs.count() > 0
        self.center.setCurrentWidget(self.tabs if has_tabs else self.welcome)
        self.tree.setVisible(self.root is not None and not self.tree_hidden)
        proj = os.path.basename(self.root) if self.root else ""
        ed = self.current_editor()
        cur = ""
        if ed:
            cur = (os.path.relpath(ed.path, self.root) if self.root else os.path.basename(ed.path))
            if ed.document().isModified():
                cur = "• " + cur
        self.setWindowTitle(" — ".join(x for x in (cur, proj, APP_NAME) if x))
        if self.main:
            rel = os.path.relpath(self.main, self.root) if self.root else os.path.basename(self.main)
            self.main_label.setText(f"Main file: {rel}  ")
        else:
            self.main_label.setText("No main file — right-click a .tex file → Set as Main  " if self.root else "")

    # ------------------------------------------------------------------ project
    def open_folder_dialog(self):
        start = self.root or self.settings.value("lastdir", os.path.expanduser("~"))
        d = QFileDialog.getExistingDirectory(self, "Open Project Folder", start)
        if d:
            self.open_project(d)

    def open_file_dialog(self):
        start = self.root or self.settings.value("lastdir", os.path.expanduser("~"))
        p, _ = QFileDialog.getOpenFileName(self, "Open File", start,
                                           "TeX files (*.tex *.bib *.sty *.cls);;All files (*)")
        if p:
            if self.root and norm(p).startswith(norm(self.root) + os.sep):
                self.open_in_editor(p)
            else:
                self.open_single_file(p)

    def new_project(self):
        d = QFileDialog.getExistingDirectory(self, "Choose an (empty) folder for the new project",
                                             self.settings.value("lastdir", os.path.expanduser("~")))
        if not d:
            return
        main = os.path.join(d, "main.tex")
        if not os.path.exists(main):   # a folder that already has a main.tex is just opened
            try:
                for rel, content in NEW_PROJECT.items():
                    p = os.path.join(d, rel)
                    os.makedirs(p if content is None else os.path.dirname(p), exist_ok=True)
                    if content is not None and not os.path.exists(p):
                        with open(p, "w", encoding="utf-8") as f:
                            f.write(content)
            except OSError as e:
                QMessageBox.warning(self, APP_NAME, f"Couldn't create the project files:\n\n{e}")
                return
        self.open_project(d, main)

    def open_single_file(self, path):
        """Open a file, treating its folder (or its '% !TEX root' main file's folder) as the project."""
        path = os.path.abspath(path)
        main = tex_root_magic(path)
        if main:
            root = os.path.dirname(main)
        else:
            root = os.path.dirname(path)
            main = path if looks_like_main(path) else None
        self.open_project(root, main, open_files=[path])

    def open_project(self, root, main=None, open_files=None):
        root = os.path.abspath(root)
        if self.root and norm(root) != norm(self.root):
            if not self._maybe_save_all():
                return
            self._save_session()
            while self.tabs.count():
                self._remove_tab(0)
            self.preview.clear()
            self.issues.clear()
            self.log.clear()
            self.error_map.clear()

        self.root = root
        self.settings.setValue("lastProject", root)
        self.settings.setValue("lastdir", os.path.dirname(root))
        recent = [root] + [p for p in self._recent() if norm(p) != norm(root)]
        self.settings.setValue("recent", recent[:10])
        self._fill_recent_menu()

        src_root = self.model.setRootPath(root)
        self.tree.setRootIndex(self.proxy.mapFromSource(src_root))

        if not main:
            saved = self.settings.value(settings_key("main", root))
            main = saved if saved and os.path.isfile(saved) else self._detect_main(root)
        self.set_main(main, compile_if_needed=False)

        engine = self.settings.value(settings_key("engine", root))
        if not engine and self.main:
            engine = magic_engine(self.main) or latexmkrc_engine(os.path.dirname(self.main))
        self.engine.setCurrentText(engine or "pdflatex")
        self.shell_escape.blockSignals(True)
        self.shell_escape.setChecked(self.settings.value(settings_key("shellEscape", root), "false") == "true")
        self.shell_escape.blockSignals(False)

        files = open_files
        if files is None:
            saved = self.settings.value(settings_key("tabs", root), [])
            files = [saved] if isinstance(saved, str) else list(saved or [])
            files = [f for f in files if os.path.isfile(f)]
            if not files and self.main:
                files = [self.main]
        for f in files:
            self.open_in_editor(f)

        pdf = self._pdf_path()
        if pdf and os.path.exists(pdf):
            self.preview.load(pdf)
        elif self.main:
            QTimer.singleShot(0, self.compile)
        self._refresh_ui()

    def _detect_main(self, root):
        cand = os.path.join(root, "main.tex")
        if os.path.isfile(cand) and looks_like_main(cand):
            return cand
        found = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            depth = os.path.relpath(dirpath, root).count(os.sep) + (dirpath != root)
            if depth > 2:
                dirnames[:] = []
                continue
            for fn in filenames:
                if fn.lower().endswith(".tex"):
                    p = os.path.join(dirpath, fn)
                    if looks_like_main(p):
                        found.append((depth, fn.lower() not in ("main.tex", "thesis.tex", "paper.tex"), p))
        return sorted(found)[0][2] if found else None

    def set_main(self, path, compile_if_needed=True):
        self.main = os.path.abspath(path) if path else None
        self.model.main_key = norm(self.main) if self.main else None
        self.tree.viewport().update()
        if self.root and self.main:
            self.settings.setValue(settings_key("main", self.root), self.main)
        self._refresh_ui()
        QTimer.singleShot(200, self._recount_words)   # (not _words_timer.start(n): that would change its interval)
        if compile_if_needed and self.main:
            pdf = self._pdf_path()
            if pdf and os.path.exists(pdf):
                self.preview.load(pdf)
            else:
                self.compile()

    def _save_session(self):
        if not self.root:
            return
        tabs = [self.tabs.widget(i).path for i in range(self.tabs.count())]
        self.settings.setValue(settings_key("tabs", self.root), tabs)
        self.settings.setValue(settings_key("engine", self.root), self.engine.currentText())

    # ------------------------------------------------------------------ tree actions
    def _tree_path(self, proxy_index):
        return self.model.filePath(self.proxy.mapToSource(proxy_index))

    def _tree_activated(self, index):
        path = self._tree_path(index)
        if os.path.isdir(path):
            return
        if is_text_file(path):
            self.open_in_editor(path)
        elif path.lower().endswith(".pdf") and self.main and norm(path) == norm(self._pdf_path()):
            self.preview.load(path)
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _tree_menu(self, pos):
        index = self.tree.indexAt(pos)
        path = self._tree_path(index) if index.isValid() else self.root
        if not path:
            return
        is_dir = os.path.isdir(path)
        folder = path if is_dir else os.path.dirname(path)
        menu = QMenu(self)
        if not is_dir:
            menu.addAction("Open", lambda: self._tree_activated(index))
            if path.lower().endswith(".tex"):
                menu.addAction("Set as Main File", lambda: self.set_main(path))
            menu.addSeparator()
        menu.addAction("New File…", lambda: self.new_file(folder))
        menu.addAction("New Folder…", lambda: self.new_folder(folder))
        if index.isValid():
            menu.addAction("Rename…", lambda: self.rename_path(path))
            menu.addAction("Delete", lambda: self.delete_path(path))
            menu.addSeparator()
            rel = os.path.relpath(path, os.path.dirname(self.main) if self.main else self.root).replace(os.sep, "/")
            menu.addAction("Copy Relative Path", lambda: QApplication.clipboard().setText(rel))
        menu.addAction("Show in File Manager", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(folder)))
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def new_file(self, folder=None):
        if not self.root:
            p, _ = QFileDialog.getSaveFileName(self, "New File", self.settings.value("lastdir", os.path.expanduser("~")),
                                               "TeX files (*.tex);;All files (*)")
            if not p:
                return
            if not os.path.splitext(p)[1]:
                p += ".tex"
            with open(p, "w", encoding="utf-8") as f:
                f.write(NEW_DOC)
            self.open_single_file(p)
            return
        folder = folder if isinstance(folder, str) else self.root
        base = os.path.relpath(folder, self.root)
        default = "" if base == "." else base.replace(os.sep, "/") + "/"
        name, ok = QInputDialog.getText(self, "New File", "File name (relative to the project, e.g. chapters/intro.tex):",
                                        text=default + "untitled.tex")
        if not ok or not name.strip():
            return
        p = os.path.normpath(os.path.join(self.root, name.strip()))
        if not os.path.splitext(p)[1]:
            p += ".tex"
        if os.path.exists(p):
            QMessageBox.warning(self, APP_NAME, "A file with that name already exists.")
            return
        os.makedirs(os.path.dirname(p), exist_ok=True)
        content = ""
        if p.lower().endswith(".tex") and self.main:
            rel_main = os.path.relpath(self.main, os.path.dirname(p)).replace(os.sep, "/")
            content = f"% !TEX root = {rel_main}\n\n"
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
        self.open_in_editor(p)
        if self.main and p.lower().endswith(".tex"):
            rel = os.path.relpath(os.path.splitext(p)[0], os.path.dirname(self.main)).replace(os.sep, "/")
            self.status.showMessage(f"Created. Include it in the main file with \\input{{{rel}}}", 8000)

    def new_folder(self, folder):
        name, ok = QInputDialog.getText(self, "New Folder", "Folder name:")
        if ok and name.strip():
            os.makedirs(os.path.join(folder, name.strip()), exist_ok=True)

    def rename_path(self, path):
        new, ok = QInputDialog.getText(self, "Rename", "New name:", text=os.path.basename(path))
        if not ok or not new.strip() or new == os.path.basename(path):
            return
        dest = os.path.join(os.path.dirname(path), new.strip())
        if os.path.exists(dest):
            QMessageBox.warning(self, APP_NAME, "Something with that name already exists.")
            return
        os.rename(path, dest)
        # update open editors and main file that lived at/under the old path
        old_key = norm(path)
        for i in range(self.tabs.count()):
            ed = self.tabs.widget(i)
            k = norm(ed.path)
            if k == old_key or k.startswith(old_key + os.sep):
                self.watcher.removePath(ed.path)
                ed.path = os.path.join(dest, os.path.relpath(ed.path, path)) if k != old_key else dest
                self.watcher.addPath(ed.path)
                self._update_tab(ed)
        if self.main and (norm(self.main) == old_key or norm(self.main).startswith(old_key + os.sep)):
            self.set_main(os.path.join(dest, os.path.relpath(self.main, path)) if norm(self.main) != old_key else dest,
                          compile_if_needed=False)
        self._refresh_ui()

    def delete_path(self, path):
        what = "folder" if os.path.isdir(path) else "file"
        r = QMessageBox.question(self, APP_NAME, f"Move the {what} '{os.path.basename(path)}' to the trash?")
        if r != QMessageBox.Yes:
            return
        key = norm(path)
        for i in reversed(range(self.tabs.count())):
            k = norm(self.tabs.widget(i).path)
            if k == key or k.startswith(key + os.sep):
                self._remove_tab(i)
        if not QFile.moveToTrash(path):
            QMessageBox.warning(self, APP_NAME, "Couldn't move it to the trash.")
            return
        if self.main and (norm(self.main) == key or norm(self.main).startswith(key + os.sep)):
            self.set_main(None, compile_if_needed=False)
        self._refresh_ui()

    # ------------------------------------------------------------------ tabs
    def current_editor(self):
        return self.tabs.currentWidget()

    def find_editor(self, path):
        key = norm(path)
        for i in range(self.tabs.count()):
            if norm(self.tabs.widget(i).path) == key:
                return self.tabs.widget(i)
        return None

    def open_in_editor(self, path, line=None):
        path = os.path.abspath(path)
        ed = self.find_editor(path)
        if ed is None:
            if not os.path.isfile(path):
                return None
            ed = CodeEditor(path)
            ed.setPlainText(read_text(path))
            ed.document().setModified(False)
            ed.set_error_lines(self.error_map.get(norm(path), ()))
            ed.document().modificationChanged.connect(lambda _m, e=ed: self._update_tab(e))
            ed.textChanged.connect(self._on_text_changed)
            ed.selectionChanged.connect(self._update_words_label)
            self.tabs.addTab(ed, os.path.basename(path))
            self.watcher.addPath(path)
            self._update_tab(ed)
        self.tabs.setCurrentWidget(ed)
        if line:
            ed.goto_line(line)
        self._refresh_ui()
        return ed

    def _update_tab(self, ed):
        i = self.tabs.indexOf(ed)
        if i < 0:
            return
        name = os.path.basename(ed.path)
        self.tabs.setTabText(i, ("• " if ed.document().isModified() else "") + name)
        self.tabs.setTabToolTip(i, ed.path)
        self._refresh_ui()

    def close_tab(self, i):
        if i < 0:
            return
        ed = self.tabs.widget(i)
        if ed.document().isModified():
            r = QMessageBox.question(self, APP_NAME, f"Save changes to {os.path.basename(ed.path)}?",
                                     QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
            if r == QMessageBox.Cancel:
                return
            if r == QMessageBox.Save:
                self._save_editor(ed)
        self._remove_tab(i)
        self._refresh_ui()

    def _remove_tab(self, i):
        ed = self.tabs.widget(i)
        self.watcher.removePath(ed.path)
        self.tabs.removeTab(i)
        ed.deleteLater()

    def _file_changed_on_disk(self, path):
        ed = self.find_editor(path)
        if ed is None:
            return
        if not os.path.exists(path):
            return
        # editors often save by replacing the file, which drops the watch
        if path not in self.watcher.files():
            self.watcher.addPath(path)
        if norm(path) in self._saving or ed.document().isModified():
            return
        text = read_text(path)
        if text != ed.toPlainText():
            pos = ed.textCursor().position()
            scroll = ed.verticalScrollBar().value()
            ed.blockSignals(True)
            ed.setPlainText(text)
            ed.blockSignals(False)
            ed.document().setModified(False)
            c = ed.textCursor()
            c.setPosition(min(pos, len(text)))
            ed.setTextCursor(c)
            ed.verticalScrollBar().setValue(scroll)
            self.status.showMessage(f"Reloaded {os.path.basename(path)} (changed on disk)", 3000)

    # ------------------------------------------------------------------ saving
    def _save_editor(self, ed):
        key = norm(ed.path)
        self._saving.add(key)
        try:
            with open(ed.path, "w", encoding="utf-8", newline="") as f:
                f.write(ed.toPlainText())
        finally:
            QTimer.singleShot(500, lambda: self._saving.discard(key))
        ed.document().setModified(False)

    def save_current(self):
        ed = self.current_editor()
        if ed:
            self._save_editor(ed)
            self.status.showMessage("Saved", 2000)

    def save_all(self):
        n = 0
        for i in range(self.tabs.count()):
            ed = self.tabs.widget(i)
            if ed.document().isModified():
                self._save_editor(ed)
                n += 1
        return n

    def _maybe_save_all(self):
        dirty = [self.tabs.widget(i) for i in range(self.tabs.count()) if self.tabs.widget(i).document().isModified()]
        if not dirty:
            return True
        names = "\n".join(os.path.basename(e.path) for e in dirty)
        r = QMessageBox.question(self, APP_NAME, f"Save changes to these files?\n\n{names}",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            self.save_all()
            return True
        return r == QMessageBox.Discard

    # ------------------------------------------------------------------ compile
    def _pdf_path(self):
        return os.path.splitext(self.main)[0] + ".pdf" if self.main else None

    # ------------------------------------------------------------------ word count
    def _read_for_count(self, path):
        ed = self.find_editor(path)
        return ed.toPlainText() if ed is not None else read_text(path)

    def _recount_words(self):
        if not self.main:
            self._word_totals = None
        else:
            try:
                self._word_totals, self._word_files = count_project_words(self.main, self._read_for_count)
            except Exception:
                self._word_totals = None
        self._update_words_label()

    def _selection_words(self):
        ed = self.current_editor()
        if ed is None or not ed.textCursor().hasSelection():
            return None
        return total_words(count_tex(ed.textCursor().selectedText().replace("\u2029", "\n")))

    def _update_words_label(self):
        if not self._word_totals:
            self.words_btn.hide()
            return
        loc = QLocale()
        main_words = loc.toString(self._word_totals.get("text", 0))
        sel = self._selection_words()
        self.words_btn.setText(f"{loc.toString(sel)} of {main_words} words" if sel is not None
                               else f"{main_words} words")
        self.words_btn.setToolTip(f"Main text: {main_words} words · Total: "
                                  f"{loc.toString(total_words(self._word_totals))}. Click for details.")
        self.words_btn.show()

    def show_word_count(self):
        if not self.main:
            QMessageBox.information(self, "Word Count", "Open a project with a main file first.")
            return
        self._words_timer.stop()
        self._recount_words()
        if not self._word_totals:
            QMessageBox.warning(self, "Word Count", "Couldn't count the words in this project.")
            return
        WordCountDialog(self, self._word_totals, self._word_files, self.root or os.path.dirname(self.main),
                        self._selection_words()).exec()

    def _on_text_changed(self):
        self._words_timer.start()
        if self.auto.isChecked() and self.main:
            self.typing_timer.start()

    def _auto_compile(self):
        if self.main and self.auto.isChecked():
            self.compile()

    # The build runs as a chain of steps. With latexmk ticked it's a single latexmk
    # call; otherwise QTeX does latexmk's job itself (no Perl needed):
    #   engine → (bibtex|biber) → (makeindex) → engine again while the .aux/.toc
    #   files keep changing or LaTeX asks for a rerun, up to MAX_RUNS runs.
    MAX_RUNS = 5
    RERUN_RE = re.compile(r"Rerun to get|Label\(s\) may have changed|Please rerun LaTeX|"
                          r"\(rerunfilecheck\).*Rerun|Rerun LaTeX|Table widths have changed")

    def _engine_args(self, latexmk=False):
        args = ["-interaction=nonstopmode", "-synctex=1", "-file-line-error", "-halt-on-error"]
        if self.shell_escape.isChecked():
            args.append("-shell-escape")
        if not latexmk and engine_option_supported(self.engine.currentText(), "--max-print-line"):
            args.append("--max-print-line=10000")   # MiKTeX: one line per message in the log
        return args + [os.path.basename(self.main)]

    def _shell_escape_toggled(self, on):
        if self.root:
            self.settings.setValue(settings_key("shellEscape", self.root), "true" if on else "false")

    def compile(self):
        if not self.main:
            ed = self.current_editor()
            if ed and ed.path.lower().endswith(".tex") and looks_like_main(ed.path):
                self.set_main(ed.path, compile_if_needed=False)
            else:
                QMessageBox.information(self, APP_NAME, "This project has no main file yet.\n\n"
                                        "Right-click the main .tex file in the project tree and choose "
                                        "“Set as Main File”.")
                return
        self.save_all()

        if self.proc and self.proc.state() != QProcess.NotRunning:
            self.recompile_pending = True
            return

        refresh_path()
        magic = magic_engine(self.main)
        if magic:
            self.engine.setCurrentText(magic)
        eng = self.engine.currentText()
        if not shutil.which(eng):
            QMessageBox.warning(self, APP_NAME, f"'{eng}' was not found on PATH. Is your TeX distribution "
                                "(TeX Live or MiKTeX) installed and on PATH?")
            return

        self.log.clear()
        self._start_build()

    def _start_build(self, fixes=()):
        """Build from scratch. fixes: what was already changed after a failed build, so it isn't retried."""
        self._build = {"runs": 0, "bib_done": False, "index_done": False, "notes": [], "fixes": set(fixes)}
        if running_as_admin():
            self._build["notes"].append("QTeX is running as administrator, which MiKTeX advises against. "
                                        "Close it and open it normally from the Start menu.")
        if self.use_latexmk.isChecked() and shutil.which("latexmk"):
            flag = {"pdflatex": "-pdf", "xelatex": "-xelatex", "lualatex": "-lualatex"}[self.engine.currentText()]
            self.status.showMessage(f"Compiling {os.path.basename(self.main)} with latexmk…")
            self._run_step("latexmk", "latexmk", [flag, *self._engine_args(latexmk=True)])
        else:
            self._run_engine()

    def _run_engine(self):
        self._build["runs"] += 1
        self._build["snapshot"] = self._aux_snapshot()
        eng = self.engine.currentText()
        n = self._build["runs"]
        self.status.showMessage(f"Compiling {os.path.basename(self.main)} with {eng}" + (f" (run {n})…" if n > 1 else "…"))
        self._run_step("engine", eng, self._engine_args())

    def _run_step(self, kind, prog, args):
        self._step = kind
        if self.log.toPlainText():
            self.log.appendPlainText("")
        self.log.appendPlainText(f"$ {prog} {' '.join(args)}")
        self.log.moveCursor(QTextCursor.End)
        self.log.insertPlainText("\n")
        self.proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("max_print_line", "10000")  # stop TeX wrapping log lines, so file names parse cleanly
        env.insert("PATH", os.environ.get("PATH", ""))  # as updated by refresh_path()
        self.proc.setProcessEnvironment(env)
        self.proc.setWorkingDirectory(os.path.dirname(self.main))
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._read_output)
        self.proc.finished.connect(self._step_done)
        self.proc.errorOccurred.connect(self._step_error)
        self.proc.start(prog, args)

    def _step_error(self, err):
        if err == QProcess.FailedToStart:
            self.log.appendPlainText(f"Could not start the program for step '{self._step}'.")
            self._finish(-1)

    def _read_output(self):
        data = bytes(self.proc.readAllStandardOutput()).decode("utf-8", errors="replace")
        self.log.moveCursor(QTextCursor.End)
        self.log.insertPlainText(data)
        self.log.moveCursor(QTextCursor.End)

    def _base(self):
        return os.path.splitext(self.main)[0]

    def _aux_snapshot(self):
        snap = {}
        for ext in (".aux", ".toc", ".lof", ".lot", ".out", ".nav", ".snm"):
            try:
                with open(self._base() + ext, "rb") as f:
                    snap[ext] = hashlib.md5(f.read()).hexdigest()
            except OSError:
                snap[ext] = None
        return snap

    def _project_bibs_newer_than(self, path):
        try:
            ref = os.path.getmtime(path)
        except OSError:
            return True
        for dirpath, dirnames, files in os.walk(os.path.dirname(self.main)):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for fn in files:
                if fn.lower().endswith(".bib") and os.path.getmtime(os.path.join(dirpath, fn)) > ref:
                    return True
        return False

    def _bib_tool_needed(self, log):
        """Return 'biber', 'bibtex' or None."""
        base = self._base()
        bbl = base + ".bbl"
        if os.path.exists(base + ".bcf"):  # biblatex with biber backend
            if not os.path.exists(bbl) or re.search(r"Please \(?re\)?run Biber", log) \
                    or self._project_bibs_newer_than(bbl):
                return "biber"
            return None
        try:
            aux = read_text(base + ".aux")
        except OSError:
            return None
        if "\\bibdata" not in aux:
            return None
        cites = hashlib.md5("\n".join(l for l in aux.splitlines()
                                      if l.startswith(("\\citation", "\\bibdata", "\\bibstyle"))).encode()).hexdigest()
        key = norm(self.main)
        if not os.path.exists(bbl) or self._project_bibs_newer_than(bbl) or self._cite_hashes.get(key) != cites:
            self._cite_hashes[key] = cites
            return "bibtex"
        return None

    def _index_needed(self):
        idx = self._base() + ".idx"
        if not os.path.exists(idx):
            return False
        with open(idx, "rb") as f:
            h = hashlib.md5(f.read()).hexdigest()
        key = norm(self.main)
        if self._idx_hashes.get(key) == h and os.path.exists(self._base() + ".ind"):
            return False
        self._idx_hashes[key] = h
        return True

    def _step_done(self, code, _status=None):
        step = self._step
        name = os.path.basename(self._base())

        if step == "latexmk":
            out = self.log.toPlainText()
            if code != 0 and re.search(r"script engine 'perl'|perl.*not (found|recognized)", out, re.I):
                # MiKTeX's latexmk needs Perl; fall back to the built-in pipeline.
                self.use_latexmk.setChecked(False)
                self.log.appendPlainText("\nlatexmk needs Perl, which isn't installed. "
                                         "Switching to QTeX's built-in build (latexmk box unticked).")
                self._build["runs"] = 0
                self._run_engine()
                return
            if code != 0 and self._fix_and_rebuild():
                return
            self._finish(code)
            return

        if step == "install":
            if code == 0 and self.engine.currentText() == "lualatex" and shutil.which("luaotfload-tool"):
                self.status.showMessage("Updating LuaLaTeX's font list…")
                self._run_step("fontdb", "luaotfload-tool", ["--update"])
                return
            step = "fontdb"
        if step == "fontdb":
            if code != 0:
                self._build["notes"].append("Installing the package failed; see the Log tab. You can install it "
                                            "yourself in MiKTeX Console → Packages.")
                self._finish(code)
                return
            self.log.appendPlainText("\nCompiling again…")
            self._start_build(self._build["fixes"])
            return

        if step == "engine":
            if code != 0:
                if not self._fix_and_rebuild():
                    self._finish(code)
                return
            try:
                log = read_text(self._base() + ".log")
            except OSError:
                log = ""
            if not self._build["bib_done"]:
                tool = self._bib_tool_needed(log)
                if tool:
                    self._build["bib_done"] = True
                    if shutil.which(tool):
                        self.status.showMessage(f"Running {tool}…")
                        self._run_step("bib", tool, [name])
                        return
                    self._build["notes"].append(f"{tool} is needed for the bibliography but wasn't found on PATH.")
            if not self._build["index_done"] and self._index_needed():
                self._build["index_done"] = True
                if shutil.which("makeindex"):
                    self.status.showMessage("Running makeindex…")
                    self._run_step("index", "makeindex", [name])
                    return
            changed = self._aux_snapshot() != self._build["snapshot"]
            if (changed or self.RERUN_RE.search(log)) and self._build["runs"] < self.MAX_RUNS:
                self._run_engine()
                return
            self._finish(0)
            return

        # bib / index step finished — a non-zero exit is reported but we still rerun LaTeX
        if code != 0:
            self._build["notes"].append(f"{'Bibliography' if step == 'bib' else 'Index'} tool exited with code {code}; "
                                        "see the Log tab.")
        self._run_engine()

    def _failed_log(self):
        try:
            return unwrap_log(read_text(self._base() + ".log"))
        except OSError:
            return unwrap_log(self.log.toPlainText())

    def _fix_and_rebuild(self):
        """After a failed build, fix what QTeX can fix and build again. True if a new step started.

        - pdfLaTeX on a document that needs XeLaTeX/LuaLaTeX (fontspec): switch to LuaLaTeX.
        - A package that runs programs (minted) without -shell-escape: ask to turn shell escape on.
        - A font that isn't installed, on MiKTeX: offer to install its package.
        """
        log = self._failed_log()
        errors = log_errors(log)
        fixes = self._build.setdefault("fixes", set())
        if self.engine.currentText() == "pdflatex" and "engine" not in fixes and needs_unicode_engine(errors):
            self.engine.setCurrentText("lualatex")
            self.log.appendPlainText("\nThis document needs LuaLaTeX or XeLaTeX (it uses fontspec or a similar "
                                     "package), not pdfLaTeX. Switched the engine to lualatex; compiling again…")
            self._start_build(fixes | {"engine"})
            return True

        pkg = self._shell_escape_package(log, errors)
        if pkg and not self.shell_escape.isChecked() and ("shell", self.root) not in self._asked:
            self._asked.add(("shell", self.root))
            r = QMessageBox.question(
                self, APP_NAME,
                f"This document uses the {pkg} package, which runs programs on your computer while it "
                "compiles. LaTeX only allows that with shell escape turned on.\n\n"
                "Turn on shell escape for this project? Only do it for documents you trust, such as your "
                "university's template. The Shell escape box in the toolbar turns it off again.")
            if r == QMessageBox.Yes:
                self.shell_escape.setChecked(True)
                self.log.appendPlainText("\nShell escape turned on for this project; compiling again…")
                self._start_build(fixes)
                return True

        for font in dict.fromkeys(m[1] for e in errors for m in FONT_NOT_FOUND_RE.finditer(e)):
            package = font_package(font)
            installer = shutil.which("miktex") or shutil.which("mpm")
            if not (package and installer and is_miktex()) or ("install", package) in self._asked:
                continue
            self._asked.add(("install", package))
            r = QMessageBox.question(self, APP_NAME, f"The font “{font}” isn't installed. It's in MiKTeX's "
                                     f"“{package}” package.\n\nInstall it now?")
            if r != QMessageBox.Yes:
                break
            args = ["packages", "install", package] if os.path.splitext(os.path.basename(installer))[0].lower() \
                == "miktex" else [f"--install={package}"]
            self.status.showMessage(f"Installing the MiKTeX package {package}…")
            self._run_step("install", installer, args)
            return True
        return False

    @staticmethod
    def _shell_escape_package(log, errors):
        """The package that failed because shell escape is off (e.g. 'minted'), or None."""
        restricted = "restricted \\write18 enabled" in log[:2000] or "\\write18 disabled" in log[:2000] \
            or "restricted system commands" in log[:2000]
        for e in errors:
            m = re.search(r"Package ([\w-]+) Error", e)
            if re.search(r"shell[- ]?escape|write18", e, re.I):
                return m[1] if m else "a"
            if m and m[1] == "minted" and restricted:
                return "minted"
        return None

    def _hints(self, log):
        """Advice for failures QTeX can't fix by itself."""
        errors = log_errors(log)
        hints = []
        miktex = is_miktex()
        for font in dict.fromkeys(m[1] for e in errors for m in FONT_NOT_FOUND_RE.finditer(e)):
            package = font_package(font)
            where = f"In MiKTeX Console → Packages, install “{package}”" if miktex and package else \
                f"Install its TeX package (“{package}”)" if package else "Install it"
            hints.append(f"The font “{font}” isn't installed. {where} and compile again.")
        if any("minted" in e for e in errors) and self.shell_escape.isChecked() and not find_python():
            hints.append("minted needs Python, which isn't installed. Get it from python.org (in the installer, "
                         "tick “Add python.exe to PATH”) and compile again.")
        if miktex and any(re.search(r"File `[^']+' not found", e) for e in errors):
            hints.append("MiKTeX didn't install a missing package. In MiKTeX Console → Settings, choose to install "
                         "missing packages automatically, or install it in Packages.")
        return hints

    def _finish(self, code):
        if code != 0:
            self._build.setdefault("notes", []).extend(self._hints(self._failed_log()))
        n_err = self._parse_log()
        for note in self._build.get("notes", []):
            item = QListWidgetItem(f"⚠  {note}")
            item.setForeground(QColor("#c88800"))
            self.issues.insertItem(0, item)
        if code == 0:
            runs = self._build.get("runs", 0)
            self.status.showMessage("Compiled successfully" + (f" ({runs} runs)" if runs > 1 else ""), 3000)
        else:
            msg = f"Compilation failed — {n_err} error(s)" if n_err else f"Compilation failed (exit {code})"
            if self.bottom_hidden:
                msg += "  ·  Ctrl+Shift+M shows the Problems panel"
            self.status.showMessage(msg)
            self.bottom.setCurrentWidget(self.issues if self.issues.count() else self.log)
        pdf = self._pdf_path()
        if pdf and os.path.exists(pdf):
            self.preview.load(pdf)
        if self._pending_export is not None:
            params, self._pending_export = self._pending_export, None
            if code == 0:
                QTimer.singleShot(0, lambda: self._do_export(params))
            else:
                QMessageBox.warning(self, "Export PDF", "The document didn't compile, so nothing was exported.\n\n"
                                    "Fix the errors in the Problems panel and export again.")
        if self.recompile_pending:
            self.recompile_pending = False
            QTimer.singleShot(0, self.compile)

    # ------------------------------------------------------------------ export
    def _pdf_is_stale(self):
        pdf = self._pdf_path()
        if not pdf or not os.path.exists(pdf):
            return True
        if any(self.tabs.widget(i).document().isModified() for i in range(self.tabs.count())):
            return True
        ref = os.path.getmtime(pdf)
        for dirpath, dirnames, files in os.walk(os.path.dirname(self.main)):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for fn in files:
                if fn.lower().endswith((".tex", ".bib", ".sty", ".cls", ".png", ".jpg", ".jpeg", ".pdf", ".eps", ".svg")) \
                        and not norm(os.path.join(dirpath, fn)) == norm(pdf):
                    try:
                        if os.path.getmtime(os.path.join(dirpath, fn)) > ref + 1:
                            return True
                    except OSError:
                        pass
        return False

    def export_pdf(self):
        """Ask for folder, title and authors; save '<title>.pdf' there with those properties."""
        if not self.main:
            QMessageBox.information(self, "Export PDF", "Open a project with a main file first.")
            return
        doc_title, doc_authors = doc_title_authors(self.main)
        key = settings_key("exportDir", self.root or os.path.dirname(self.main))
        folder = self.settings.value(key, "")
        if not folder or not os.path.isdir(folder):
            folder = os.path.dirname(self.main)
        # Reuse the title/authors typed last time, unless the document's \title/\author changed since
        try:
            saved = json.loads(self.settings.value(key + "/fields", "") or "{}")
        except ValueError:
            saved = {}
        if saved.get("doc") == [doc_title, doc_authors]:
            title, authors = saved.get("title", doc_title), saved.get("authors", doc_authors)
        else:
            title, authors = doc_title, doc_authors
        if not title:
            title = os.path.splitext(os.path.basename(self.main))[0]

        dlg = ExportDialog(self, folder, title, authors)
        if dlg.exec() != QDialog.Accepted:
            return
        folder, title, authors = dlg.values()
        path = dlg.path()
        last_path = self.settings.value(key + "/lastFile", "")
        if os.path.exists(path) and norm(path) != norm(last_path or "") and norm(path) != norm(self._pdf_path()):
            r = QMessageBox.question(self, "Export PDF", f"{os.path.basename(path)} already exists in that folder. "
                                     "Replace it?")
            if r != QMessageBox.Yes:
                return
        self.settings.setValue(key, folder)
        self.settings.setValue(key + "/lastFile", path)
        self.settings.setValue(key + "/fields", json.dumps({"doc": [doc_title, doc_authors],
                                                            "title": title, "authors": authors}))
        params = {"path": path, "title": title, "authors": authors, "subject": "", "keywords": ""}
        if self._pdf_is_stale():
            self._pending_export = params
            self.status.showMessage("Compiling before export…")
            self.compile()
            if self._pending_export is not None and not (self.proc and self.proc.state() != QProcess.NotRunning):
                self._pending_export = None   # compile didn't start (e.g. TeX not found)
        else:
            self._do_export(params)

    def _do_export(self, p):
        src = self._pdf_path()
        try:
            write_pdf_with_properties(src, p["path"], p["title"], p["authors"], p["subject"], p["keywords"])
        except ImportError:
            QMessageBox.warning(self, "Export PDF", "Exporting needs the 'pypdf' package.\n\n"
                                "Install it with:  python -m pip install pypdf")
            return
        except PermissionError:
            QMessageBox.warning(self, "Export PDF", f"Couldn't write {os.path.basename(p['path'])}.\n\n"
                                "Is it open in another program (e.g. a PDF viewer)? Close it and try again.")
            return
        except Exception as ex:
            QMessageBox.warning(self, "Export PDF", f"Export failed:\n{ex}")
            return
        who = f" by {', '.join(p['authors'])}" if p["authors"] else ""
        self.status.showMessage(f"Exported “{os.path.basename(p['path'])}”{who} to {os.path.dirname(p['path'])}", 10000)

    def stop_compile(self):
        if self.proc and self.proc.state() != QProcess.NotRunning:
            self.proc.finished.disconnect()
            self.proc.kill()
            self.proc.waitForFinished(2000)
            self.recompile_pending = False
            self.status.showMessage("Compilation stopped", 3000)

    def _parse_log(self):
        self.issues.clear()
        text = self.log.toPlainText()
        logf = os.path.splitext(self.main)[0] + ".log"
        if os.path.exists(logf):
            text = read_text(logf)
        base = os.path.dirname(self.main)
        self.error_map = {}
        n_err = 0
        seen = set()
        colors = {"error": "#e01b24", "warning": "#c88800", "box": "#888888"}
        icons = {"error": "✖", "warning": "⚠", "box": "▭"}
        for kind, path, line, msg in parse_log(text, base):
            if kind == "box" and not self.show_boxes.isChecked():
                continue
            if (kind, path, line, msg) in seen:
                continue
            seen.add((kind, path, line, msg))
            if kind == "error":
                n_err += 1
                if path and line:
                    self.error_map.setdefault(norm(path), set()).add(line)
            where = ""
            if path:
                try:
                    where = os.path.relpath(path, self.root or base)
                except ValueError:  # different drive on Windows
                    where = path
                if where.startswith(".."):
                    where = os.path.basename(path)
                where += f":{line}" if line else ""
            item = QListWidgetItem(f"{icons[kind]}  {where}  {msg}" if where else f"{icons[kind]}  {msg}")
            item.setForeground(QColor(colors[kind]))
            item.setToolTip(msg)
            item.setData(Qt.UserRole, (path, line))
            self.issues.addItem(item)
        for i in range(self.tabs.count()):
            ed = self.tabs.widget(i)
            ed.set_error_lines(self.error_map.get(norm(ed.path), ()))
        n = self.issues.count()
        self.bottom.setTabText(0, f"Problems ({n})" if n else "Problems")
        return n_err

    def _goto_issue(self, item):
        path, line = item.data(Qt.UserRole) or (None, None)
        if path and os.path.isfile(path):
            self.open_in_editor(path, line)

    def clean(self):
        if not self.main:
            return
        base = os.path.splitext(self.main)[0]
        removed = 0
        for ext in AUX_EXTS:
            try:
                os.remove(base + ext)
                removed += 1
            except (FileNotFoundError, IsADirectoryError):
                pass
        # \include'd chapters leave their own .aux files
        for dirpath, _dirs, files in os.walk(os.path.dirname(self.main)):
            for fn in files:
                if fn.endswith(".aux"):
                    try:
                        os.remove(os.path.join(dirpath, fn))
                        removed += 1
                    except OSError:
                        pass
        self.status.showMessage(f"Removed {removed} auxiliary files", 3000)

    # ------------------------------------------------------------------ SyncTeX
    def forward_search(self):
        ed = self.current_editor()
        if not ed or not self.main or not shutil.which("synctex"):
            self.status.showMessage("SyncTeX unavailable (compile the project first)", 3000)
            return
        line = ed.textCursor().blockNumber() + 1
        col = ed.textCursor().positionInBlock() + 1
        pdf = self._pdf_path()
        main_dir = os.path.dirname(self.main)
        rel = os.path.relpath(ed.path, main_dir)
        # SyncTeX stores names as TeX saw them ("./chapters/a.tex"); try a few spellings.
        for name in ("./" + rel.replace(os.sep, "/"), rel, ed.path):
            p = QProcess(self)
            p.setWorkingDirectory(main_dir)
            p.start("synctex", ["view", "-i", f"{line}:{col}:{name}", "-o", pdf])
            if not p.waitForFinished(3000):
                continue
            out = bytes(p.readAllStandardOutput()).decode(errors="replace")
            page = re.search(r"^Page:(\d+)", out, re.M)
            x = re.search(r"^x:([\d.]+)", out, re.M)
            y = re.search(r"^y:([\d.]+)", out, re.M)
            if page and y:
                pg = int(page[1]) - 1
                self.preview.jump_to(pg, float(x[1]) if x else 0.0, float(y[1]))
                box = [re.search(rf"^{k}:(-?[\d.]+)", out, re.M) for k in ("h", "v", "W", "H")]
                if all(box):
                    h, v, bw, bh = (float(b[1]) for b in box)
                    if bw > 0 and bh > 0:
                        # (h, v) is the left end of the baseline; the box extends up by H
                        QTimer.singleShot(50, lambda: self.preview.overlay.flash(pg, QRectF(h, v - bh, bw, bh)))
                return
        self.status.showMessage("No SyncTeX match for this line (is this file part of the main document?)", 4000)

    def _track_toggled(self, on):
        self.settings.setValue("trackSource", "true" if on else "false")
        if not on:
            self._clear_sync_highlights()

    def _hover_left(self):
        self._inv_pending = None
        self._hover_clear_timer.start()

    def _clear_sync_highlights(self):
        for i in range(self.tabs.count()):
            self.tabs.widget(i).clear_sync_line()

    def inverse_search(self, page, x, y, jump):
        """PDF position -> source line (SyncTeX). Runs in the background; the latest request wins."""
        if not self.main or not shutil.which("synctex"):
            if jump:
                self.status.showMessage("SyncTeX unavailable (compile the project first)", 3000)
            return
        self._hover_clear_timer.stop()
        req = (page, x, y, jump)
        if self._inv_proc and self._inv_proc.state() != QProcess.NotRunning:
            self._inv_pending = req
            return
        pdf = self._pdf_path()
        p = QProcess(self)
        p.setWorkingDirectory(os.path.dirname(self.main))
        p.finished.connect(lambda *_a, p=p, req=req: self._inverse_done(p, req))
        self._inv_proc = p
        p.start("synctex", ["edit", "-o", f"{page + 1}:{x:.2f}:{y:.2f}:{pdf}"])

    def _inverse_done(self, p, req):
        out = bytes(p.readAllStandardOutput()).decode(errors="replace")
        if self._inv_proc is p:
            self._inv_proc = None
        p.deleteLater()
        pending, self._inv_pending = self._inv_pending, None
        if pending:  # the mouse moved on while synctex ran; answer the newest position instead
            self.inverse_search(*pending)
            return
        _page, _x, _y, jump = req
        inp = re.search(r"^Input:(.+)$", out, re.M)
        line = re.search(r"^Line:(-?\d+)", out, re.M)
        if not inp or not line:
            if jump:
                self.status.showMessage("No source found for that spot in the PDF", 3000)
            return
        path = os.path.normpath(os.path.join(os.path.dirname(self.main), inp[1].strip()))
        if not os.path.isfile(path):
            return
        ln = max(1, int(line[1]))
        if jump:
            ed = self.open_in_editor(path, ln)
            if ed:
                ed.show_sync_line(ln, flash_ms=1500)
        else:
            ed = self.find_editor(path)
            if ed is None or self.tabs.currentWidget() is not ed:
                ed = self.open_in_editor(path)
            if ed:
                ed.show_sync_line(ln)
                for i in range(self.tabs.count()):
                    if self.tabs.widget(i) is not ed:
                        self.tabs.widget(i).clear_sync_line()
            rel = os.path.relpath(path, self.root) if self.root else os.path.basename(path)
            self.status.showMessage(f"PDF ↔ {rel}:{ln}", 2000)

    # ------------------------------------------------------------------ close
    def install_update(self, installer):
        """Close QTeX (asking to save unsaved work), then run the installer, which reopens QTeX when done."""
        self._pending_installer = installer
        if not self.close():  # the user cancelled at the "save changes?" prompt
            self._pending_installer = None
            self.status.showMessage("Update postponed. Use Help → Check for Updates… when you're ready.", 6000)

    def _run_installer(self, installer):
        args = ["/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/RELAUNCH=1"]
        ok = QProcess.startDetached(installer, args)
        ok = ok[0] if isinstance(ok, tuple) else ok
        if not ok:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(installer)))

    def closeEvent(self, e):
        if not self._maybe_save_all():
            e.ignore()
            return
        self._save_session()
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("useLatexmk", "true" if self.use_latexmk.isChecked() else "false")
        self.settings.setValue("live", "true" if self.auto.isChecked() else "false")
        self.settings.setValue("boxes", "true" if self.show_boxes.isChecked() else "false")
        self.stop_compile()
        e.accept()
        if self._pending_installer:
            self._run_installer(self._pending_installer)
            QApplication.instance().quit()


APP_VERSION = "1.2.4"


def resource_path(*parts):
    """Path to a bundled file, both when run as a script and as a PyInstaller build."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


def windows_setup():
    """Windows-only fixes for running as a windowed .exe."""
    if sys.platform != "win32":
        return
    import ctypes
    try:
        # Own taskbar group/icon instead of being grouped with python.exe
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("QTeX.Editor")
    except Exception:
        pass
    try:
        # A windowed .exe has no console, so every pdflatex/bibtex/synctex run would pop up
        # its own console window. Give the app one hidden console that the children inherit.
        k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
        if not k32.GetConsoleWindow() and k32.AllocConsole():
            hwnd = k32.GetConsoleWindow()
            if hwnd:
                u32.ShowWindow(hwnd, 0)  # SW_HIDE
    except Exception:
        pass


def main():
    windows_setup()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    icon = resource_path("assets", "qtex.png")
    if os.path.exists(icon):
        from PySide6.QtGui import QIcon
        app.setWindowIcon(QIcon(icon))
    apply_theme(QSettings(APP_NAME, APP_NAME).value("theme", "system"))
    w = MainWindow(sys.argv[1] if len(sys.argv) > 1 else None)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
