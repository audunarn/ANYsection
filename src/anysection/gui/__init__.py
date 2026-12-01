"""Qt (PySide6) section library for ANYfem and standalone use.

Importing this package needs PySide6 (``pip install anysection[gui]``); the rest
of ANYsection does not.  Typical use from ANYfem::

    from anysection.gui import choose_section

    choice = choose_section(parent=window)          # modal; None if cancelled
    if choice is not None:
        BeamSection(material="S355", **choice.anyfem_kwargs(web_direction=(0, 0, 1)))

or embed ``SectionLibraryPanel`` in a task panel and connect ``sectionChosen``.
"""

from .dialog import SectionLibraryDialog, SectionLibraryWindow, choose_section, main
from .panel import SectionLibraryPanel
from .theme import apply_theme

__all__ = [
    "SectionLibraryDialog",
    "SectionLibraryPanel",
    "SectionLibraryWindow",
    "apply_theme",
    "choose_section",
    "main",
]
