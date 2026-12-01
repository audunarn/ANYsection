"""Modal dialog and standalone window around :class:`SectionLibraryPanel`."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QMainWindow, QPushButton, QVBoxLayout

from ..beams import BeamSection, BeamSectionCatalog, SectionChoice
from ..properties import resolve_properties
from .panel import SectionLibraryPanel
from .theme import apply_theme


class SectionLibraryDialog(QDialog):
    """Pick a beam section.  ``exec()`` is accepted when a section was confirmed.

    Without a parent the dialog applies ANYfem's workbench theme itself; with a
    parent (ANYfem's main window) it inherits the host's styling.
    """

    def __init__(
        self,
        parent=None,
        catalog: BeamSectionCatalog | str | Path | None = None,
        *,
        property_resolver: Callable[[BeamSection, str], dict[str, float]] = resolve_properties,
        title: str = "Beam section library",
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(1180, 760)
        if parent is None:
            apply_theme(self)
        self._choice: SectionChoice | None = None

        layout = QVBoxLayout(self)
        self.panel = SectionLibraryPanel(catalog, self, property_resolver=property_resolver)
        self.panel.sectionChosen.connect(self._confirm)
        layout.addWidget(self.panel, 1)
        # Cancel sits in the panel's fixed footer, just before the confirm button
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.panel.footer.insertWidget(self.panel.footer.count() - 1, cancel)

    def _confirm(self, choice: SectionChoice) -> None:
        self._choice = choice
        self.accept()

    def choice(self) -> SectionChoice | None:
        """The confirmed section, or ``None`` if the dialog was cancelled."""
        return self._choice


def choose_section(
    parent=None,
    catalog: BeamSectionCatalog | str | Path | None = None,
    *,
    property_resolver: Callable[[BeamSection, str], dict[str, float]] = resolve_properties,
) -> SectionChoice | None:
    """Show the library modally and return the confirmed choice (``None`` if cancelled)."""
    dialog = SectionLibraryDialog(parent, catalog, property_resolver=property_resolver)
    return dialog.choice() if dialog.exec() == QDialog.Accepted else None


class SectionLibraryWindow(QMainWindow):
    """Standalone viewer: browse sections and copy their properties."""

    def __init__(self, catalog: BeamSectionCatalog | str | Path | None = None):
        super().__init__()
        self.setWindowTitle("ANYsection - beam section library")
        apply_theme(self)
        self.resize(1280, 800)
        self.panel = SectionLibraryPanel(catalog, self, choose_label="Copy properties")
        self.panel.copy_button.hide()  # the primary button does the same here
        self.panel.sectionChosen.connect(self._copy)
        self.panel.sectionChanged.connect(self._changed)
        self.setCentralWidget(self.panel)

        open_action = QAction("Open catalogue…", self)
        open_action.setShortcut(QKeySequence.Open)
        open_action.triggered.connect(self.panel._choose_catalog_file)
        quit_action = QAction("Quit", self)
        quit_action.setShortcut(QKeySequence.Quit)
        quit_action.triggered.connect(self.close)
        menu = self.menuBar().addMenu("&File")
        menu.addAction(open_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        self.statusBar().showMessage("Select a section to see its definition and properties")

    def _changed(self, section: BeamSection | None) -> None:
        if section is not None:
            parts = (section.name, section.series, section.standard)
            self.statusBar().showMessage("  ·  ".join(p for p in parts if p))

    def _copy(self, _choice: SectionChoice) -> None:
        self.panel._copy_properties()
        self.statusBar().showMessage("Section properties copied to the clipboard", 4000)


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(prog="anysection-gui", description="Beam section library")
    parser.add_argument("--db", type=Path, help="beam-section catalogue (default: bundled / $ANYSECTION_BEAM_DB)")
    args = parser.parse_args(argv)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    window = SectionLibraryWindow(args.db)
    window.show()
    return app.exec()
