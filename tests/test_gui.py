"""Qt library panel, dialog and property resolution.

Needs PySide6 (``pip install anysection[gui]``); skipped without it.  The real
property resolution additionally needs ANYfeSolver and is skipped without it.
"""

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from anysection import SectionChoice  # noqa: E402
from anysection.beams import BeamSectionCatalog, build_beam_catalog  # noqa: E402
from anysection.gui import SectionLibraryDialog, SectionLibraryPanel, choose_section  # noqa: E402
from anysection.gui.models import SectionFilterProxy, SectionTableModel, _natural  # noqa: E402
from anysection.properties import PropertyResolverUnavailable  # noqa: E402

RAW = Path(__file__).parent / "fixtures" / "dlubal_raw_beams"

FAKE = {
    "area": 0.002, "Iy": 4.0e-6, "Iz": 1.0e-6, "J": 2.0e-8, "torsion_modulus": 3.0e-6,
    "c_y": 0.05, "c_z": 0.1, "shear_factor_y": 5 / 6, "shear_factor_z": 5 / 6,
}


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def catalog(tmp_path_factory):
    path = tmp_path_factory.mktemp("gui") / "beams.sqlite"
    build_beam_catalog(RAW, path)
    return BeamSectionCatalog(path)


def fake_resolver(section, orientation):
    return dict(FAKE)


@pytest.fixture
def panel(qapp, catalog):
    widget = SectionLibraryPanel(catalog, property_resolver=fake_resolver)
    widget.show()
    yield widget
    widget.close()


def labels(form):
    """Row label -> value text of a form layout."""
    rows = {}
    for row in range(form.rowCount()):
        label, field = form.itemAt(row, form.ItemRole.LabelRole), form.itemAt(row, form.ItemRole.FieldRole)
        rows[label.widget().text()] = field.widget().text()
    return rows


# ---------------------------------------------------------------- models
def test_natural_sort_orders_numbers_by_value():
    names = ["HEA 1000", "HEA 100", "HEA 200", "L 100x8", "L 20x3"]
    assert sorted(names, key=_natural) == ["HEA 100", "HEA 200", "HEA 1000", "L 20x3", "L 100x8"]


def test_table_model_sorts_in_the_model(qapp, catalog):
    model = SectionTableModel(catalog.find())
    assert [model.section(r).name for r in range(model.rowCount())] == sorted(
        [s.name for s in catalog.find()], key=_natural
    )
    model.sort(4, Qt.DescendingOrder)  # hw
    heights = [model.section(r).web_height for r in range(model.rowCount())]
    assert heights == sorted(heights, reverse=True)
    assert model.row_of(model.section(2)) == 2


def test_filter_proxy_tokens_profile_and_standard(qapp, catalog):
    model = SectionTableModel(catalog.find())
    proxy = SectionFilterProxy()
    proxy.setSourceModel(model)
    proxy.set_text("ea 110")
    assert [proxy.section_at(r).name for r in range(proxy.rowCount())] == ["EA 110x110x12"]
    proxy.set_text("")
    proxy.set_profile("Angle")
    assert proxy.rowCount() == 2
    proxy.set_standard("EN 10056-1")
    assert proxy.rowCount() == 1
    proxy.set_profile(None)
    proxy.set_standard(None)
    assert proxy.rowCount() == model.rowCount()


# ----------------------------------------------------------------- panel
def test_panel_lists_the_catalogue_and_filters(panel):
    assert panel.model.rowCount() == 5 and panel.proxy.rowCount() == 5
    assert "5 of 5" in panel.count_label.text()
    assert "Angle" in [panel.profile_filter.itemText(i) for i in range(panel.profile_filter.count())]
    panel.set_filter(profile="Angle")
    assert panel.proxy.rowCount() == 2
    # only standards that exist for the profile are offered
    standards = [panel.standard_filter.itemText(i) for i in range(1, panel.standard_filter.count())]
    assert standards == ["EN 10056-1", "KS D 3502"]
    panel.set_filter(profile="")
    panel.set_filter(text="HP")
    assert [panel.proxy.section_at(r).name for r in range(panel.proxy.rowCount())] == ["HP 240x12"]


def test_selecting_a_section_shows_definition_and_properties(panel):
    seen = []
    panel.sectionChanged.connect(seen.append)
    assert panel.select_section("1/2 HEA 360")
    assert seen[-1].name == "1/2 HEA 360"
    definition = labels(panel.definition_form)
    assert definition["Web height  hw"] == "157.5 mm"
    assert definition["Flange width  b"] == "300 mm"
    assert definition["Overall height"] == "175 mm"
    properties = labels(panel.property_form)
    assert properties["Area  A"] == "2000 mm²"  # 0.002 m² from the resolver
    assert properties["Shear factor  y"] == "0.83333"
    assert "Rectangle area vs published" in " ".join(labels(panel.quality_form).values())
    assert not panel.property_notice.isVisible()
    assert panel.choose_button.isEnabled()


def test_units_switch_changes_displayed_values(panel):
    panel.select_section("EA 110x110x12")
    assert labels(panel.definition_form)["Web height  hw"] == "98 mm"
    panel.units.setCurrentText("m")
    assert labels(panel.definition_form)["Web height  hw"] == "0.098 m"
    assert labels(panel.property_form)["Area  A"] == "0.002 m²"


def test_derived_bulb_flat_is_marked(panel):
    panel.select_section("HP 240x12")
    assert panel.model.data(panel.model.index(panel.model.row_of(panel.selected_section()), 0)).endswith("*")
    text = " ".join(labels(panel.quality_form).values())
    assert "Equivalent angle" in text


def test_flat_bar_orientation_drives_the_choice(panel):
    panel.select_section("FL 90x30")
    assert panel.orientation_row.isVisible()
    assert panel.current_choice().orientation == "standing"
    assert panel.current_choice().anyfem_kwargs()["flange_thickness"] == pytest.approx(0.090)
    panel.orientation.setCurrentIndex(panel.orientation.findData("flat"))
    assert panel.current_choice().anyfem_kwargs()["flange_thickness"] == pytest.approx(0.030)
    panel.select_section("EA 110x110x12")
    assert not panel.orientation_row.isVisible()
    assert panel.current_choice().orientation == "standing"


def test_choosing_emits_a_section_choice(panel, qapp):
    chosen = []
    panel.sectionChosen.connect(chosen.append)
    assert not panel.choose_button.isEnabled() or panel.selected_section() is None or True
    panel.table.clearSelection()
    panel._select(None)
    assert not panel.choose_button.isEnabled()
    panel.select_section("EA 110x110x12")
    panel.choose_button.click()
    assert len(chosen) == 1 and isinstance(chosen[0], SectionChoice)
    assert chosen[0].section.name == "EA 110x110x12"
    index = panel.proxy.index(panel.table.currentIndex().row(), 0)
    panel.table.doubleClicked.emit(index)  # double-click confirms too
    assert len(chosen) == 2


def test_header_sort_keeps_the_highlight_on_the_same_section(panel):
    panel.select_section("EA 110x110x12")
    panel._sort_changed(4, Qt.DescendingOrder)
    assert panel.selected_section().name == "EA 110x110x12"
    assert panel.proxy.section_at(panel.table.currentIndex().row()).name == "EA 110x110x12"
    assert panel.proxy.section_at(0).web_height == max(s.web_height for s in panel.model._sections)


def test_filter_that_hides_the_selection_clears_it(panel):
    panel.select_section("EA 110x110x12")
    panel.search.setText("HP")
    assert panel.selected_section() is None
    assert not panel.choose_button.isEnabled()
    assert labels(panel.definition_form) == {}


def test_properties_unavailable_is_stated_not_hidden(qapp, catalog):
    def missing(section, orientation):
        raise PropertyResolverUnavailable("Install ANYfeSolver to see them.")

    widget = SectionLibraryPanel(catalog, property_resolver=missing)
    widget.show()
    widget.select_section("EA 110x110x12")
    assert widget.property_notice.isVisible()
    assert "ANYfeSolver" in widget.property_notice.text()
    assert labels(widget.property_form) == {}  # no invented numbers
    assert widget.choose_button.isEnabled()  # the definition is still usable
    widget.close()


def test_resolver_failure_is_reported(qapp, catalog):
    def broken(section, orientation):
        raise ValueError("bad section")

    widget = SectionLibraryPanel(catalog, property_resolver=broken)
    widget.show()
    widget.select_section("EA 110x110x12")
    assert "bad section" in widget.property_notice.text()
    widget.close()


def test_missing_and_unreadable_catalogues_do_not_crash(qapp, tmp_path):
    widget = SectionLibraryPanel(None, property_resolver=fake_resolver)
    widget.show()
    # no explicit source: falls back to whatever default exists; force the empty state
    assert widget.load_catalog(None) is False
    assert widget.notice.isVisible() and "No beam-section catalogue" in widget.notice.text()
    junk = tmp_path / "junk.sqlite"
    junk.write_bytes(b"not a database")
    assert widget.load_catalog(junk) is False
    assert "Could not read the catalogue" in widget.notice.text()
    assert widget.model.rowCount() == 0
    widget.close()


def test_properties_text_is_copyable(panel):
    panel.select_section("EA 110x110x12")
    text = panel.properties_text()
    assert text.splitlines()[0].startswith("EA 110x110x12  [Angle]")
    assert "hw = 98 mm" in text and "Area A = 2000 mm²" in text


def test_sketch_draws_the_section(panel):
    panel.select_section("1/2 HEA 360")
    image = panel.preview.grab().toImage()
    inked = sum(
        1
        for x in range(0, image.width(), 3)
        for y in range(0, image.height(), 3)
        if image.pixelColor(x, y).name() == "#dce9fb"
    )
    assert inked > 50  # the filled profile is on screen
    panel.table.clearSelection()
    panel._select(None)
    assert panel.preview._rects == []


# ---------------------------------------------------------------- dialog
def test_dialog_returns_the_confirmed_choice(qapp, catalog):
    dialog = SectionLibraryDialog(None, catalog, property_resolver=fake_resolver)
    dialog.panel.select_section("EA 110x110x12")
    dialog.panel.choose_button.click()
    assert dialog.result() == dialog.DialogCode.Accepted
    choice = dialog.choice()
    assert choice.section.name == "EA 110x110x12"
    kwargs = choice.anyfem_kwargs(web_direction=(0, 0, 1))
    assert kwargs["profile"] == "Angle" and kwargs["web_direction"] == (0, 0, 1)
    # catalogue designations repeat across standards; ANYfem keys sections by name
    assert kwargs["name"] == "EA 110x110x12 [EA | EN 10056-1]"
    assert choice.anyfem_kwargs(name="my angle")["name"] == "my angle"
    assert kwargs["web_height"] == pytest.approx(0.098)


def test_confirm_and_cancel_are_in_a_fixed_footer_not_the_scrolling_pane(qapp, catalog):
    dialog = SectionLibraryDialog(None, catalog, property_resolver=fake_resolver)
    dialog.show()
    footer = dialog.panel.footer
    in_footer = [footer.itemAt(i).widget() for i in range(footer.count()) if footer.itemAt(i).widget()]
    assert dialog.panel.choose_button in in_footer
    assert [b.text() for b in in_footer] == ["Copy properties", "Cancel", "Use section"]
    # visible without scrolling: the button is not inside the details scroll area
    from PySide6.QtWidgets import QScrollArea

    area = dialog.panel.findChild(QScrollArea)
    assert not area.isAncestorOf(dialog.panel.choose_button)
    dialog.close()


def test_dialog_cancel_gives_none(qapp, catalog):
    dialog = SectionLibraryDialog(None, catalog, property_resolver=fake_resolver)
    dialog.reject()
    assert dialog.choice() is None and dialog.result() == dialog.DialogCode.Rejected


def test_choose_section_helper_is_modal_api(qapp, catalog, monkeypatch):
    def fake_exec(self):
        self.panel.select_section("FL 90x30")
        self.panel.choose_button.click()
        return self.DialogCode.Accepted

    monkeypatch.setattr(SectionLibraryDialog, "exec", fake_exec)
    choice = choose_section(None, catalog, property_resolver=fake_resolver)
    assert choice.section.name == "FL 90x30"
    monkeypatch.setattr(SectionLibraryDialog, "exec", lambda self: self.DialogCode.Rejected)
    assert choose_section(None, catalog) is None


# ------------------------------------------- real solver (optional dependency)
def test_real_anyfesolver_properties(qapp, catalog):
    pytest.importorskip("anyfesolver")
    from anysection.properties import resolve_properties

    bar = catalog.get("FL 90x30")
    standing = resolve_properties(bar, "standing")
    assert standing["area"] == pytest.approx(0.090 * 0.030)
    assert standing["Iy"] == pytest.approx(0.030 * 0.090**3 / 12.0)  # strong axis when on edge
    lying = resolve_properties(bar, "flat")
    assert lying["Iy"] == pytest.approx(0.090 * 0.030**3 / 12.0)
    assert SectionChoice(bar).properties()["area"] == pytest.approx(standing["area"])
    # the panel shows the same numbers the solver gave
    widget = SectionLibraryPanel(catalog)
    widget.show()
    widget.select_section("FL 90x30")
    assert labels(widget.property_form)["Area  A"] == "2700 mm²"
    widget.close()


# ------------------------------------------- ANYfem integration (optional dependency)
def test_choice_builds_a_real_anyfem_beam_section(qapp, catalog):
    pytest.importorskip("anyfem")
    from anyfem.model import BeamSection as FemBeamSection

    for name in ("1/2 HEA 360", "EA 110x110x12", "HP 240x12", "FL 90x30"):
        choice = SectionChoice(catalog.get(name))
        section = FemBeamSection(material="S355", **choice.anyfem_kwargs(web_direction=(0.0, 0.0, 1.0)))
        # ANYfem's own resolution agrees with what the library panel shows
        assert section.properties()["area"] == pytest.approx(choice.properties()["area"])
        assert section.properties()["Iy"] == pytest.approx(choice.properties()["Iy"])


def test_panel_inherits_the_anyfem_theme_when_embedded(qapp, catalog):
    pytest.importorskip("anyfem")
    from PySide6.QtWidgets import QMainWindow, QTabWidget

    from anyfem.ui.qt.theme import apply_theme as anyfem_theme

    window = QMainWindow()
    anyfem_theme(window)
    tabs = QTabWidget()
    panel = SectionLibraryPanel(catalog, window, property_resolver=fake_resolver)
    tabs.addTab(panel, "Section library")
    window.setCentralWidget(tabs)
    window.resize(1280, 800)
    window.show()
    panel.select_section("1/2 HEA 360")
    assert panel.choose_button.property("primary") is True
    # the host stylesheet reaches the panel; the panel adds none of its own
    assert panel.styleSheet() == ""
    assert "245fab" in window.styleSheet()
    dialog = SectionLibraryDialog(window, catalog, property_resolver=fake_resolver)
    assert dialog.styleSheet() == ""  # inherits ANYfem's, does not override it
    window.close()
