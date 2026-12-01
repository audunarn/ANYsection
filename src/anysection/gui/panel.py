"""The section library panel: browse the catalogue and pick a beam section.

An embeddable ``QWidget`` in ANYfem's workbench style.  It emits

* ``sectionChanged(BeamSection | None)`` whenever the highlighted section changes;
* ``sectionChosen(SectionChoice)`` when the user confirms a section (the "Use
  section" button, a double-click or Enter in the table).

Section properties come from ANYfeSolver (see :mod:`anysection.properties`); the
panel never computes them itself.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QModelIndex, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ..beams import PROFILES, BeamSection, BeamSectionCatalog, SectionChoice, default_catalog_path
from ..properties import (
    PROPERTY_ROWS,
    PropertyResolverUnavailable,
    property_unit,
    resolve_properties,
    scale_properties,
)
from .models import SectionFilterProxy, SectionTableModel
from .preview import ProfilePreview

_PROFILE_NOTE = {
    "T-bar": "T-section: web with a centred flange on top",
    "Angle": "Angle: web with a flange to one side on top",
    "L-bulb": "Equivalent angle fitted to the bulb flat",
    "Flatbar": "Flat bar",
}
_ORIENTATIONS = (("Standing on edge (stiffener)", "standing"), ("Lying flat", "flat"))


def format_number(value: float) -> str:
    if value == 0.0:
        return "0"
    if abs(value) >= 1.0e6 or abs(value) < 1.0e-3:
        return f"{value:.4e}"
    return f"{value:.5g}"


def _value_label(text: str = "", *, wrap: bool = False) -> QLabel:
    """Selectable value text.  Wrap only genuinely long text: word-wrapped labels
    negotiate height-for-width, which lets a scroll pane squeeze them."""
    label = QLabel(text)
    label.setObjectName("Value")
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    label.setWordWrap(wrap)
    return label


def _clear(form: QFormLayout) -> None:
    while form.rowCount():
        form.removeRow(0)


class SectionLibraryPanel(QWidget):
    sectionChanged = Signal(object)
    sectionChosen = Signal(object)

    def __init__(
        self,
        catalog: BeamSectionCatalog | str | Path | None = None,
        parent: QWidget | None = None,
        *,
        property_resolver: Callable[[BeamSection, str], dict[str, float]] = resolve_properties,
        choose_label: str = "Use section",
    ):
        super().__init__(parent)
        self._catalog: BeamSectionCatalog | None = None
        self._resolver = property_resolver
        self._section: BeamSection | None = None
        self._filtering = False
        self._build(choose_label)
        self.load_catalog(catalog if catalog is not None else default_catalog_path())

    # ------------------------------------------------------------------ build
    def _build(self, choose_label: str) -> None:
        root = QVBoxLayout(self)
        header = QHBoxLayout()
        heading = QLabel("SECTION LIBRARY")
        heading.setObjectName("WorkspaceHeading")
        header.addWidget(heading)
        header.addStretch(1)
        self.catalog_info = QLabel()
        self.catalog_info.setObjectName("Hint")
        header.addWidget(self.catalog_info)
        self.open_button = QPushButton("Open catalogue…")
        self.open_button.clicked.connect(self._choose_catalog_file)
        header.addWidget(self.open_button)
        root.addLayout(header)

        self.notice = QLabel()
        self.notice.setObjectName("Notice")
        self.notice.setWordWrap(True)
        self.notice.hide()
        root.addWidget(self.notice)

        splitter = QSplitter(Qt.Horizontal)
        root.addWidget(splitter, 1)

        # ---- left: filters and table
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 6, 0)
        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search, e.g. HEA 200 or L 100x65x8")
        self.search.setClearButtonEnabled(True)
        filters.addWidget(self.search, 1)
        self.profile_filter = QComboBox()
        self.profile_filter.setToolTip("Profile")
        filters.addWidget(self.profile_filter)
        self.standard_filter = QComboBox()
        self.standard_filter.setToolTip("Standard")
        self.standard_filter.setMinimumWidth(150)
        filters.addWidget(self.standard_filter)
        left_layout.addLayout(filters)
        self.count_label = QLabel()
        self.count_label.setObjectName("Hint")
        left_layout.addWidget(self.count_label)

        self.model = SectionTableModel(parent=self)
        self.proxy = SectionFilterProxy(self)
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        # sorting happens in the model (one Python pass), not through the proxy
        header = self.table.horizontalHeader()
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        for column, width in enumerate((140, 64, 90, 170, 56, 56, 56, 56)):
            self.table.setColumnWidth(column, width)
        left_layout.addWidget(self.table, 1)
        splitter.addWidget(left)

        # ---- right: details
        details = QWidget()
        right = QVBoxLayout(details)
        right.setContentsMargins(6, 0, 0, 0)
        self.preview = ProfilePreview()
        right.addWidget(self.preview)

        definition = QGroupBox("Definition")
        definition_layout = QVBoxLayout(definition)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Show lengths in"))
        self.units = QComboBox()
        self.units.addItems(["mm", "m"])
        bar.addWidget(self.units)
        bar.addStretch(1)
        definition_layout.addLayout(bar)
        self.orientation_row = QWidget()
        orient = QHBoxLayout(self.orientation_row)
        orient.setContentsMargins(0, 0, 0, 0)
        orient.addWidget(QLabel("Flat bar"))
        self.orientation = QComboBox()
        for label, value in _ORIENTATIONS:
            self.orientation.addItem(label, value)
        orient.addWidget(self.orientation, 1)
        definition_layout.addWidget(self.orientation_row)
        self.definition_form = QFormLayout()
        definition_layout.addLayout(self.definition_form)
        right.addWidget(definition)

        props = QGroupBox("Section properties")
        props_layout = QVBoxLayout(props)
        self.property_notice = QLabel()
        self.property_notice.setObjectName("Notice")
        self.property_notice.setWordWrap(True)
        self.property_notice.hide()
        props_layout.addWidget(self.property_notice)
        self.property_form = QFormLayout()
        props_layout.addLayout(self.property_form)
        source_hint = QLabel("Resolved by ANYfeSolver, exactly as ANYfem resolves a beam section.")
        source_hint.setObjectName("Hint")
        source_hint.setWordWrap(True)
        props_layout.addWidget(source_hint)
        right.addWidget(props)

        quality = QGroupBox("Source and quality")
        self.quality_form = QFormLayout(quality)
        right.addWidget(quality)

        right.addStretch(1)
        # Word-wrapped labels report a tiny minimum height; without this the groups
        # would be squeezed to the viewport instead of the pane scrolling.
        self._groups = (definition, props, quality)
        for group in self._groups:
            group.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(details)
        splitter.addWidget(scroll)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([640, 440])

        # Fixed footer, outside the scrolling details pane, so the confirm button is
        # always visible.  A hosting dialog adds its own buttons here.
        self.footer = QHBoxLayout()
        self.footer.addStretch(1)
        self.copy_button = QPushButton("Copy properties")
        self.copy_button.clicked.connect(self._copy_properties)
        self.footer.addWidget(self.copy_button)
        self.choose_button = QPushButton(choose_label)
        self.choose_button.setProperty("primary", True)
        self.choose_button.clicked.connect(self._choose)
        self.footer.addWidget(self.choose_button)
        root.addLayout(self.footer)

        # ---- wiring
        self.search.textChanged.connect(lambda text: self._filter(lambda: self.proxy.set_text(text)))
        self.profile_filter.currentIndexChanged.connect(self._profile_changed)
        self.standard_filter.currentIndexChanged.connect(self._standard_changed)
        self.table.horizontalHeader().sortIndicatorChanged.connect(self._sort_changed)
        self.units.currentIndexChanged.connect(self._refresh_details)
        self.orientation.currentIndexChanged.connect(self._refresh_details)
        # follow the *selection*, not Qt's current-row cursor: when a filter hides the
        # highlighted row Qt moves the cursor, which is not a choice by the user
        self.table.selectionModel().selectionChanged.connect(self._selection_changed)
        self.table.doubleClicked.connect(lambda _index: self._choose())
        self.table.activated.connect(lambda _index: self._choose())
        self._set_details_enabled(False)

    # -------------------------------------------------------------- catalogue
    def load_catalog(self, source: BeamSectionCatalog | str | Path | None) -> bool:
        """Load a catalogue (object or path); returns whether it was usable."""
        self._select(None)
        if source is None:
            self._catalog = None
            self.model.set_sections([])
            self._fill_filters()
            self._show_notice(
                "No beam-section catalogue found. Build one with "
                "'anysection dlubal build-beams' or open an existing file."
            )
            self.catalog_info.setText("")
            self._update_count()
            return False
        try:
            catalog = source if isinstance(source, BeamSectionCatalog) else BeamSectionCatalog(source)
            sections = catalog.find()
            meta = catalog.meta()
        except Exception as exc:  # unreadable or foreign file: show it, do not crash a host app
            self._catalog = None
            self.model.set_sections([])
            self._fill_filters()
            self._show_notice(f"Could not read the catalogue: {exc}")
            self._update_count()
            return False
        self._catalog = catalog
        self.notice.hide()
        self.model.set_sections(sections)
        self._fill_filters()
        generated = meta.get("generated", "")[:10]
        self.catalog_info.setText(f"{len(sections):,} sections · {meta.get('source', 'catalogue')}" + (f" · {generated}" if generated else ""))
        header = self.table.horizontalHeader()
        header.blockSignals(True)  # the model is already sorted by name
        header.setSortIndicator(0, Qt.AscendingOrder)
        header.blockSignals(False)
        self._update_count()
        return True

    def _choose_catalog_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open beam-section catalogue", "", "Catalogue (*.sqlite *.db);;All files (*)"
        )
        if path:
            self.load_catalog(path)

    def _show_notice(self, text: str) -> None:
        self.notice.setText(text)
        self.notice.show()

    # ---------------------------------------------------------------- filters
    def _fill_filters(self) -> None:
        present = {self.model.section(r).profile for r in range(self.model.rowCount())}
        for combo, values in (
            (self.profile_filter, [p for p in PROFILES if p in present]),
            (self.standard_filter, sorted({s.standard for s in self._all() if s.standard})),
        ):
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("All" if combo is self.profile_filter else "All standards", None)
            for value in values:
                combo.addItem(value, value)
            combo.blockSignals(False)
        self.proxy.set_profile(None)
        self.proxy.set_standard(None)

    def _all(self) -> list[BeamSection]:
        return [self.model.section(r) for r in range(self.model.rowCount())]

    def _profile_changed(self) -> None:
        def change() -> None:
            profile = self.profile_filter.currentData()
            self.proxy.set_profile(profile)
            # offer only the standards that exist for this profile
            standards = sorted(
                {s.standard for s in self._all() if s.standard and (profile is None or s.profile == profile)}
            )
            keep = self.standard_filter.currentData()
            self.standard_filter.blockSignals(True)
            self.standard_filter.clear()
            self.standard_filter.addItem("All standards", None)
            for value in standards:
                self.standard_filter.addItem(value, value)
            index = self.standard_filter.findData(keep)
            self.standard_filter.setCurrentIndex(max(index, 0))
            self.standard_filter.blockSignals(False)
            self.proxy.set_standard(self.standard_filter.currentData())

        self._filter(change)

    def _standard_changed(self) -> None:
        self._filter(lambda: self.proxy.set_standard(self.standard_filter.currentData()))

    def _filter(self, change: Callable[[], None]) -> None:
        """Apply a filter change without Qt's own re-selection leaking out as a choice.

        When the highlighted row is filtered away, Qt's item view selects a
        neighbouring row by itself.  That is not a choice by the user, so the
        selection signals are ignored while the filter changes and the outcome is
        decided here: keep the highlight if the section is still listed, else none.
        """
        keep = self._section
        self._filtering = True
        try:
            change()
        finally:
            self._filtering = False
        row = -1
        if keep is not None:
            source_row = self.model.row_of(keep)
            index = self.proxy.mapFromSource(self.model.index(source_row, 0)) if source_row >= 0 else QModelIndex()
            row = index.row() if index.isValid() else -1
        selection = self.table.selectionModel()
        if row >= 0:
            self.table.selectRow(row)
        else:
            selection.clearSelection()
            selection.clearCurrentIndex()
            if keep is not None:
                self._select(None)
        self._update_count()

    def _sort_changed(self, column: int, order) -> None:
        selected = self._section
        self.model.sort(column, order)
        if selected is not None:  # the highlight follows the section, not the row number
            source_row = self.model.row_of(selected)
            proxy_index = self.proxy.mapFromSource(self.model.index(source_row, 0)) if source_row >= 0 else QModelIndex()
            if proxy_index.isValid():
                self.table.selectRow(proxy_index.row())
                self.table.scrollTo(proxy_index)

    def _update_count(self) -> None:
        self.count_label.setText(
            f"{self.proxy.rowCount():,} of {self.model.rowCount():,} sections  ·  hw, tw, b, tf in mm  ·  * equivalent angle"
        )

    def set_filter(self, *, text: str | None = None, profile: str | None = None, standard: str | None = None) -> None:
        """Programmatic filter, for hosts that want to pre-select (e.g. by profile)."""
        if profile is not None:
            self.profile_filter.setCurrentIndex(max(self.profile_filter.findData(profile or None), 0))
        if standard is not None:
            self.standard_filter.setCurrentIndex(max(self.standard_filter.findData(standard or None), 0))
        if text is not None:
            self.search.setText(text)

    # -------------------------------------------------------------- selection
    def selected_section(self) -> BeamSection | None:
        return self._section

    def current_choice(self) -> SectionChoice | None:
        if self._section is None:
            return None
        return SectionChoice(self._section, self.orientation.currentData() if self._section.profile == "Flatbar" else "standing")

    def select_section(self, name: str, *, series: str | None = None, standard: str | None = None) -> bool:
        """Highlight a section by name (and optionally series/standard)."""
        self.search.clear()
        self.profile_filter.setCurrentIndex(0)
        self.standard_filter.setCurrentIndex(0)
        for row in range(self.proxy.rowCount()):
            s = self.proxy.section_at(row)
            if s.name.casefold() == name.casefold() and (series is None or s.series == series) and (
                standard is None or s.standard == standard
            ):
                self.table.selectRow(row)
                self.table.scrollTo(self.proxy.index(row, 0))
                return True
        return False

    def _selection_changed(self, *_args) -> None:
        if self._filtering:
            return
        rows = self.table.selectionModel().selectedRows()
        self._select(self.proxy.section_at(rows[0].row()) if rows else None)

    def _select(self, section: BeamSection | None) -> None:
        self._section = section
        self._set_details_enabled(section is not None)
        self._refresh_details()
        self.sectionChanged.emit(section)

    def _set_details_enabled(self, enabled: bool) -> None:
        self.choose_button.setEnabled(enabled)
        self.copy_button.setEnabled(enabled)
        self.units.setEnabled(enabled)
        self.orientation.setEnabled(enabled)

    def _choose(self) -> None:
        choice = self.current_choice()
        if choice is not None:
            self.sectionChosen.emit(choice)

    # ---------------------------------------------------------------- details
    def _refresh_details(self) -> None:
        section = self._section
        _clear(self.definition_form)
        _clear(self.property_form)
        _clear(self.quality_form)
        self.property_notice.hide()
        if section is None:
            self.preview.clear()
            self.orientation_row.hide()
            self._relayout()
            return

        units = self.units.currentText()
        scale = 1.0 if units == "mm" else 1.0e-3
        flat = section.profile == "Flatbar"
        self.orientation_row.setVisible(flat)
        choice = self.current_choice()
        kwargs_mm = section.anyfem_kwargs("mm", orientation=choice.orientation)

        caption = section.name + ("  (equivalent angle)" if section.derived else "")
        self.preview.set_profile(section.profile, kwargs_mm, caption)

        add = self.definition_form.addRow
        add("Name", _value_label(section.name))
        add("Profile", _value_label(f"{section.profile}  ·  {_PROFILE_NOTE[section.profile]}", wrap=True))
        if flat:
            add("Bar width", _value_label(f"{format_number(section.web_height * scale)} {units}"))
            add("Bar thickness", _value_label(f"{format_number(section.web_thickness * scale)} {units}"))
            add(
                "ANYfem Flatbar",
                _value_label(
                    f"flange_width {format_number(kwargs_mm['flange_width'] * scale)} {units}, "
                    f"flange_thickness {format_number(kwargs_mm['flange_thickness'] * scale)} {units}",
                    wrap=True,
                ),
            )
        else:
            for label, value in (
                ("Web height  hw", section.web_height),
                ("Web thickness  tw", section.web_thickness),
                ("Flange width  b", section.flange_width),
                ("Flange thickness  tf", section.flange_thickness),
            ):
                add(label, _value_label(f"{format_number(value * scale)} {units}"))
            add("Overall height", _value_label(f"{format_number((section.web_height + section.flange_thickness) * scale)} {units}"))

        self._fill_properties(section, choice.orientation, units)
        self._fill_quality(section)
        self._relayout()

    def _relayout(self) -> None:
        """Rows were added after the first layout pass: drop the stale size hints."""
        for group in self._groups:
            group.layout().invalidate()
            group.updateGeometry()
        parent = self._groups[0].parentWidget()
        parent.layout().invalidate()
        parent.adjustSize()

    def _fill_properties(self, section: BeamSection, orientation: str, units: str) -> None:
        try:
            si = self._resolver(section, orientation)
        except PropertyResolverUnavailable as exc:
            self.property_notice.setText(str(exc))
            self.property_notice.show()
            return
        except Exception as exc:
            self.property_notice.setText(f"Could not resolve the section properties: {exc}")
            self.property_notice.show()
            return
        scaled = scale_properties(si, units)
        for key, label, dimension in PROPERTY_ROWS:
            if key in scaled:
                unit = property_unit(dimension, units)
                self.property_form.addRow(label, _value_label(f"{format_number(scaled[key])} {unit}".strip()))

    def _fill_quality(self, section: BeamSection) -> None:
        add = self.quality_form.addRow
        for label, value in (
            ("Series", section.series),
            ("Standard", section.standard),
            ("Manufacturer", section.manufacturer),
            ("Region", section.region),
            ("Material", section.material),
        ):
            if value:
                add(label, _value_label(value))
        if section.derived:
            add(
                "Idealisation",
                _value_label(
                    "Equivalent angle: overall height and web thickness kept; flange fitted so area "
                    "and strong-axis inertia match the published values.",
                    wrap=True,
                ),
            )
        elif section.area_deviation is not None:
            add(
                "Idealisation",
                _value_label(
                    f"Rectangle area vs published: {section.area_deviation:+.1%} "
                    "(fillets and flange taper are ignored)",
                    wrap=True,
                ),
            )
        if section.source_url:
            link = QLabel(f'<a href="{section.source_url}">Dlubal cross-section page</a>')
            link.setOpenExternalLinks(True)
            add("Source", link)

    # -------------------------------------------------------------- clipboard
    def properties_text(self) -> str:
        """Plain-text summary of the highlighted section (what 'Copy properties' copies)."""
        section = self._section
        if section is None:
            return ""
        units = self.units.currentText()
        scale = 1.0 if units == "mm" else 1.0e-3
        lines = [
            f"{section.name}  [{section.profile}]  {section.series or ''} | {section.standard or ''}".rstrip(" |"),
            f"hw = {format_number(section.web_height * scale)} {units}",
            f"tw = {format_number(section.web_thickness * scale)} {units}",
            f"b  = {format_number(section.flange_width * scale)} {units}",
            f"tf = {format_number(section.flange_thickness * scale)} {units}",
        ]
        try:
            scaled = scale_properties(self._resolver(section, self.current_choice().orientation), units)
        except Exception:
            return "\n".join(lines)
        for key, label, dimension in PROPERTY_ROWS:
            if key in scaled:
                lines.append(f"{label.replace('  ', ' ')} = {format_number(scaled[key])} {property_unit(dimension, units)}".rstrip())
        return "\n".join(lines)

    def _copy_properties(self) -> None:
        QGuiApplication.clipboard().setText(self.properties_text())
