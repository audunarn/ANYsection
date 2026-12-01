"""Table model and filter for the section library."""

from __future__ import annotations

import re

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt

from ..beams import BeamSection

COLUMNS = ("Name", "Profile", "Series", "Standard", "hw", "tw", "b", "tf")
_NUMERIC = {4: "web_height", 5: "web_thickness", 6: "flange_width", 7: "flange_thickness"}
SECTION_ROLE = Qt.UserRole + 2


def _natural(text: str) -> list:
    """Sort key that orders 'HEA 100' before 'HEA 1000' and 'L 20x3' before 'L 100x8'."""
    return [(0, float(part)) if i % 2 else (1, part) for i, part in enumerate(re.split(r"(\d+(?:\.\d+)?)", text.casefold()))]


def _fmt(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".") if value else "-"


class SectionTableModel(QAbstractTableModel):
    """All catalogue entries; dimensions in millimetres, as stored."""

    def __init__(self, sections: list[BeamSection] | None = None, parent=None):
        super().__init__(parent)
        self._sections: list[BeamSection] = []
        self._haystack: list[str] = []
        self.set_sections(sections or [])

    def set_sections(self, sections: list[BeamSection]) -> None:
        self.beginResetModel()
        self._sections = sorted(sections, key=lambda s: _natural(s.name))
        self._haystack = [self._text(s) for s in self._sections]
        self.endResetModel()

    @staticmethod
    def _text(s: BeamSection) -> str:
        return " ".join(filter(None, (s.name, s.series, s.standard, s.manufacturer))).casefold()

    def sort(self, column: int, order=Qt.AscendingOrder) -> None:
        """Sort the rows here, in one Python pass, instead of through a proxy role.

        A proxy re-sorting 12,000 rows through ``data()`` callbacks takes seconds.
        """
        if column in _NUMERIC:
            attribute = _NUMERIC[column]
            key = lambda s: (getattr(s, attribute), _natural(s.name))
        else:
            key = lambda s: (_natural((s.name, s.profile, s.series or "", s.standard or "")[column]), _natural(s.name))
        self.layoutAboutToBeChanged.emit()
        self._sections.sort(key=key, reverse=order == Qt.DescendingOrder)
        self._haystack = [self._text(s) for s in self._sections]
        self.layoutChanged.emit()

    def row_of(self, section: BeamSection) -> int:
        for row, candidate in enumerate(self._sections):
            if candidate is section:
                return row
        return -1

    def section(self, row: int) -> BeamSection:
        return self._sections[row]

    def haystack(self, row: int) -> str:
        return self._haystack[row]

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._sections)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return COLUMNS[section]
        if orientation == Qt.Horizontal and role == Qt.ToolTipRole and section in _NUMERIC:
            return {4: "Web height", 5: "Web thickness", 6: "Flange width", 7: "Flange thickness"}[section] + " [mm]"
        if orientation == Qt.Horizontal and role == Qt.TextAlignmentRole and section in _NUMERIC:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        s, col = self._sections[index.row()], index.column()
        if role == SECTION_ROLE:
            return s
        if role == Qt.DisplayRole:
            if col in _NUMERIC:
                return _fmt(getattr(s, _NUMERIC[col]))
            name = s.name + (" *" if s.derived and col == 0 else "")
            return (name, s.profile, s.series or "", s.standard or "")[col]
        if role == Qt.TextAlignmentRole and col in _NUMERIC:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.ToolTipRole and col == 0 and s.derived:
            return "Equivalent angle fitted to the published area and strong-axis inertia of a bulb flat"
        return None


class SectionFilterProxy(QSortFilterProxyModel):
    """Free-text, profile and standard filter.  Sorting is done by the source model."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tokens: list[str] = []
        self._profile: str | None = None
        self._standard: str | None = None

    def set_text(self, text: str) -> None:
        self._tokens = [t for t in text.casefold().split() if t]
        self._refilter()

    def set_profile(self, profile: str | None) -> None:
        self._profile = profile or None
        self._refilter()

    def set_standard(self, standard: str | None) -> None:
        self._standard = standard or None
        self._refilter()

    def _refilter(self) -> None:
        # invalidateFilter() is deprecated from Qt 6.10 in favour of begin/endFilterChange()
        if hasattr(self, "beginFilterChange"):
            self.beginFilterChange()
            self.endFilterChange()
        else:  # pragma: no cover - older PySide6
            self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        model: SectionTableModel = self.sourceModel()
        section = model.section(row)
        if self._profile and section.profile != self._profile:
            return False
        if self._standard and section.standard != self._standard:
            return False
        if self._tokens:
            haystack = model.haystack(row)
            return all(token in haystack for token in self._tokens)
        return True

    def section_at(self, proxy_row: int) -> BeamSection:
        return self.mapToSource(self.index(proxy_row, 0)).data(SECTION_ROLE)
