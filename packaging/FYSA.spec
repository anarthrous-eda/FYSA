# -*- mode: python ; coding: utf-8 -*-
#
# PyInstaller spec for FYSA  --  onedir build (FYPA's packaging/FYPA.spec,
# adapted)
#
# Run via packaging/build_dist.bat, or manually from the project root:
#   uv run pyinstaller packaging/FYSA.spec
#
# This spec lives in packaging/, but the project files it references sit one
# level up at the repo root. SPECPATH (injected by PyInstaller) is this file's
# own directory, so _REPO_ROOT below resolves correctly no matter what the
# current working directory is.

import glob
import os

from PyInstaller.utils.hooks import (
    collect_delvewheel_libs_directory,
    collect_submodules,
    copy_metadata,
)

_REPO_ROOT = os.path.abspath(os.path.join(SPECPATH, os.pardir))

# altium_monkey loads ~16 submodules via importlib.import_module at package
# import time (_mark_declared_public_surfaces) plus more in its lazy __getattr__.
# Static analysis misses these, so pull the whole package in explicitly.
_altium_monkey_submodules = collect_submodules('altium_monkey')

# Its dist-info, so Help > About and the extract cache's key can read the
# release FYSA was built with (importlib.metadata) without importing it.
_altium_monkey_metadata = copy_metadata('altium-monkey')

# The window icon, the launcher's logo and the splash panel's - named file by file, so working
# folders under assets/logo (drafts, references) never ship.
_assets = [(os.path.join(_REPO_ROOT, 'assets', 'icon.ico'), 'assets')] + [
    (p, os.path.join('assets', 'logo'))
    for p in (glob.glob(os.path.join(_REPO_ROOT, 'assets', 'logo', 'fysa_*'))
              + glob.glob(os.path.join(_REPO_ROOT, 'assets', 'logo', 'copperhead_*.svg')))
] + [
    # The launcher's mode cards (marks and hero images).
    (p, os.path.join('assets', 'modes'))
    for p in glob.glob(os.path.join(_REPO_ROOT, 'assets', 'modes', '*.svg'))
] + [
    # Interface profiles (fysa/profiles.py reads fysa/data/profiles.json).
    (os.path.join(_REPO_ROOT, 'fysa', 'data', 'profiles.json'), os.path.join('fysa', 'data')),
    # Built-in eye masks (fysa/sim/eye_mask.py reads fysa/data/eye_masks.json).
    (os.path.join(_REPO_ROOT, 'fysa', 'data', 'eye_masks.json'), os.path.join('fysa', 'data')),
    # DDR timing parameters and layout rules (fysa/ddr_data.py).
    (os.path.join(_REPO_ROOT, 'fysa', 'data', 'ddr_timing.json'), os.path.join('fysa', 'data')),
    # I2C pin figures from datasheets (fysa/i2c_bus.py).
    (os.path.join(_REPO_ROOT, 'fysa', 'data', 'i2c_devices.json'), os.path.join('fysa', 'data')),
] + [
    # The example designs the launcher opens (fysa/examples.py): the shipped
    # source files only, never a project file or cache left beside them.
    (p, os.path.join('ExampleDesigns', 'Sandbox'))
    for ext in ('SchDoc', 'SchLib', 'PcbDoc', 'PcbLib', 'PrjPcb', 'PrjPcbStructure')
    for p in glob.glob(os.path.join(_REPO_ROOT, 'ExampleDesigns', 'Sandbox', '*.' + ext))
] + [
    (p, os.path.join('ExampleDesigns', 'KiCad_Sandbox'))
    for p in glob.glob(os.path.join(_REPO_ROOT, 'ExampleDesigns', 'KiCad_Sandbox', '*.kicad_*'))
] + [
    (p, os.path.join('ExampleDesigns', 'SI_Lab'))
    for p in glob.glob(os.path.join(_REPO_ROOT, 'ExampleDesigns', 'SI_Lab', '*.whatif'))
] + [
    # Both PDN lessons share one folder. Keep all model references relative.
    (os.path.join(_REPO_ROOT, 'ExampleDesigns', 'Multiport_PDN', name),
     os.path.join('ExampleDesigns', 'Multiport_PDN'))
    for name in ('01_Quiet_Victim.whatif', '02_Simultaneous_Switching.whatif',
                 'shared.s3p', 'shared.ports.json', 'switch.ibs', 'README.md')
] + [
    (os.path.join(_REPO_ROOT, 'ExampleDesigns', name, name + '.' + ext),
     os.path.join('ExampleDesigns', name))
    for name in ('Via_Transition', 'Via_Transition_One_Return', 'Via_Transition_Four_Returns')
    for ext in ('kicad_pcb', 'example.fysa', 'whatif')
] + [
    (p, os.path.join('ExampleDesigns', 'Demo_Board'))
    for ext in ('kicad_pcb', 'kicad_pro', 'example.fysa')
    for p in glob.glob(os.path.join(_REPO_ROOT, 'ExampleDesigns', 'Demo_Board', '*.' + ext))
] + [
    (p, os.path.join('ExampleDesigns', 'Demo_Board', '3dmodels'))
    for p in glob.glob(os.path.join(_REPO_ROOT, 'ExampleDesigns', 'Demo_Board', '3dmodels',
                                    '*.step'))
] + [
    (p, os.path.join('ExampleDesigns', 'I2C_Board'))
    for p in glob.glob(os.path.join(_REPO_ROOT, 'ExampleDesigns', 'I2C_Board', '*.kicad_p*'))
    if p.endswith(('.kicad_pcb', '.kicad_pro'))
] + [
    # The validation cases: boards, SI Lab designs, licences, notes and
    # reference data. Not the scripts, which need a source checkout, nor the
    # fysa_* files they write.
    (p, os.path.relpath(os.path.dirname(p), _REPO_ROOT))
    for ext in ('kicad_pcb', 'example.fysa', 'whatif', 'md', 'csv', 's2p', 'json', 'png')
    for p in glob.glob(os.path.join(_REPO_ROOT, 'ExampleDesigns', 'Validation_*', '**',
                                    '*.' + ext), recursive=True)
    if not os.path.basename(p).startswith('fysa_')
] + [
    (p, os.path.relpath(os.path.dirname(p), _REPO_ROOT))
    for p in glob.glob(os.path.join(_REPO_ROOT, 'ExampleDesigns', 'Validation_*', 'LICENSE'))
]

# cascadio ships the Open CASCADE DLLs in a sibling directory.
_step_data, _step_bins = collect_delvewheel_libs_directory("cascadio")

a = Analysis(
    [os.path.join(_REPO_ROOT, 'FYSA.py')],
    pathex=[_REPO_ROOT],
    binaries=_step_bins,
    datas=_assets + _altium_monkey_metadata + _step_data + copy_metadata('cascadio'),
    hiddenimports=[
        'cascadio', 'cascadio._core',
        # PyOpenGL resolves its platform backend and array handlers at runtime
        # via string-based imports - static analysis cannot see them.
        'OpenGL.platform.win32',
        'OpenGL.arrays.numpymodule',
        'OpenGL.arrays.ctypespointers',
        # The board canvas (fysa/viewer/canvas.py).
        'PySide6.QtOpenGL',
        # The launcher's mode-card artwork (QSvgRenderer, imported lazily).
        'PySide6.QtSvg',
        # scipy uses lazy sub-module loading; hooks sometimes miss these
        # (the 2D field solver and the circuit engine).
        'scipy.sparse.linalg',
        'scipy.sparse.csgraph',
        # The plots (fysa/viewer/plotting.py) and the report's charts.
        'matplotlib.backends.backend_qtagg',
        'matplotlib.backends.backend_agg',
        # Clipper2 fuse backend (compiled pybind11 ext) is imported behind a
        # try/except in fysa/geometry/_clipper_fuse.py, which PyInstaller's
        # analysis can skip - name it explicitly so the fast path ships.
        'pyclipr',
        # 3Dconnexion SpaceMouse (optional extra: uv sync --extra spacemouse)
        'pynavlib',
        'pynavlib.pynavlib_interface',
        # KiCad import: reached through design-source dispatch - named so a
        # frozen build can't ship without it.
        'fysa.importers.kicad',
        'fysa.importers.kicad.extract',
        'fysa.importers.kicad.sexpr',
        'fysa.importers.design_source',
        # IPC-2581 import: reached the same way.
        'fysa.importers.ipc2581',
        'fysa.importers.ipc2581.extract',
        'fysa.importers.ipc2581.reader',
        # ODB++ import: reached the same way.
        'fysa.importers.odbpp',
        'fysa.importers.odbpp.extract',
        'fysa.importers.odbpp.job',
        'fysa.importers.odbpp.parse',
        'fysa.importers.odbpp.stack',
        'fysa.importers.odbpp.symbols',
        # The Allegro .brd decoder, imported lazily by fysa/importers/allegro.
        *collect_submodules('allegro_brd'),
        # Installer and updater, imported inside functions in fysa/updates.py.
        'velopack', 'velopack.velopack',
    ] + _altium_monkey_submodules,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # Trim ~400 MB of unused dependencies. altium_monkey has a deferred
    # `import cadquery` for STEP-file 3D-model bounds, which FYSA never
    # uses (it is guarded by try/except ImportError).
    excludes=[
        'tkinter',           # ~10 MB, never used
        # ---- cadquery / OpenCASCADE stack: ~370 MB ----
        'cadquery',
        'OCP',
        'cadquery_ocp',
        'vtk',
        'vtkmodules',
        'casadi',
        # ---- unused PySide6 modules: ~18 MB ----
        # FYSA uses QtCore / QtGui / QtWidgets / QtOpenGL / QtSvg.
        'PySide6.QtQml',
        'PySide6.QtQmlModels',
        'PySide6.QtQmlWorkerScript',
        'PySide6.QtQuick',
        'PySide6.QtQuickWidgets',
        'PySide6.QtPdf',
        'PySide6.QtPdfWidgets',
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='FYSA',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    # GUI launcher - no terminal window. CLI subcommands still run but their
    # stdout/stderr is discarded; rely on the file logger for diagnostics.
    console=False,
    icon=os.path.join(_REPO_ROOT, 'assets', 'icon.ico'),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name='FYSA',
)
