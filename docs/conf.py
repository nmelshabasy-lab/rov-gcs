"""Sphinx configuration for the ROV GCS documentation (python -m sphinx -b html docs docs/_build/html)."""
import os
import sys

sys.path.insert(0, os.path.abspath("../src"))

project = "AAST Triton ROV Ground Control Station"
author = "AAST Triton ROVs"
release = "0.4.0"
extensions = ["sphinx.ext.autodoc", "sphinx.ext.napoleon", "sphinx.ext.viewcode"]
templates_path = []
exclude_patterns = ["_build"]
html_theme = "alabaster"
# Hardware and GUI libraries are not needed to BUILD the documentation.
autodoc_mock_imports = ["pygame", "pymavlink", "serial", "cv2", "numpy", "PySide6"]
autodoc_member_order = "bysource"
