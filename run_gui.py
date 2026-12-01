#!/usr/bin/env python
"""Run the ANYsection beam-section library straight from a checkout.

Point an IDE's Run button at this file, or::

    python run_gui.py
    python run_gui.py --db path/to/beam_sections.sqlite

``src`` is put on ``sys.path`` first, so this works in a fresh clone with nothing
installed -- which is the whole point of the file. The GUI needs PySide6
(``pip install PySide6``, or ``pip install -e ".[gui]"``); the catalogue is found
at ``$ANYSECTION_BEAM_DB``, in ``src/anysection/data/`` or ``./beam_sections.sqlite``,
otherwise the window offers *Open catalogue...*.
"""

from __future__ import annotations

import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    # Prepended so a checkout is what runs, not a stale installed copy: running
    # this file is a statement about *this* working tree.
    sys.path.insert(0, str(_SRC))

try:
    from anysection.gui import main  # noqa: E402  - import follows the path setup
except ImportError as exc:  # PySide6 is an optional extra of ANYsection
    if "PySide6" not in str(exc):
        raise
    raise SystemExit(
        f"The ANYsection GUI needs PySide6 ({exc}).\n"
        'Install it with:  python -m pip install PySide6   (or  pip install -e ".[gui]")'
    )

if __name__ == "__main__":
    raise SystemExit(main())
