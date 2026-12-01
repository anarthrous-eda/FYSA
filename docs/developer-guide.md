# Developer guide

Building the Windows executable and publishing a release, as FYPA does. To
run TYSA from source, see [Running from source](../README.md#running-from-source)
in the README.

## Building a standalone executable

The project can be packaged into a self-contained Windows folder using
[PyInstaller](https://pyinstaller.org). The recipient needs no Python
installation - they just extract a zip and double-click the `.exe`.

### Prerequisites

PyInstaller is in the opt-in `build` dependency group (not installed by
default `uv sync`) because it is only needed by whoever is doing the build,
not by users of the tool. Pull it in once:

```sh
uv sync --group build --extra spacemouse
```

### Building

From the project root, double-click **`packaging\build_dist.bat`** (or run
it from a terminal). It will:

1. Sync the venv with the `build` group and the `spacemouse` extra
2. Wipe any previous `build/` and `dist/` folders
3. Run `pyinstaller packaging\TYSA.spec`
4. Copy `README.md` into the staged output so it travels with the bundle
5. Delete the intermediate `build/` folder
6. Zip the staged `dist\TYSA\` folder into a single distributable archive
7. Delete the unzipped staging folder so only the zip remains in `dist\`

The first build takes about 5 minutes while PyInstaller scans all packages.
Subsequent builds are quicker. The final artefact is:

```
dist\
  TYSA.zip          ← share this single file
```

Inside the zip:

```
TYSA\
  TYSA.exe
  README.md
  _internal\
    [DLLs, .pyd files, Python runtime, ...]
    assets\
```

### Distributing

The standard distribution channel is **GitHub Releases**, and publishing one
is automated - pushing a version tag runs
[`.github/workflows/release.yml`](../.github/workflows/release.yml), which lints,
type-checks, tests, stamps the tag into `__version__` (`tysa/__init__.py`),
builds the PyInstaller bundle, and uploads `TYSA_v<version>.zip` with
auto-generated release notes:

```
git tag -a v0.1.0 -m "TYSA v0.1.0"
git push origin v0.1.0
```

Run `uv run ruff check .`, `uv run ty check` and `uv run pytest` **before**
tagging - the workflow runs the same gate, and a failure there means no
release is created and the tag has to be deleted locally and on GitHub
before the version number can be reused:

```
git tag -d v0.1.0
git push origin :refs/tags/v0.1.0
```

Everything in the release must already be on `main`; the tag is only a
pointer to a commit. The release publishes live immediately (add `--draft`
to the `gh release create` step if you'd rather review first). The run is
under the repository's **Actions** tab on GitHub.

Users follow the [Download](../README.md#download) instructions in the
README.

To build and share a zip without publishing a release, run
`packaging\build_dist.bat` and send `dist\TYSA.zip` directly.

The extract caches (`.cache\`) are written next to `TYSA.exe`, so they
survive re-extracting a new build over the old folder; a new release's
version is part of each cache's fingerprint, so a cache from an older
release is rebuilt rather than reused.

### Continuous integration

[`.github/workflows/ci.yml`](../.github/workflows/ci.yml) runs the same lint,
type check and tests on every push to `main` and every pull request. Tests
marked `private` need a design that is not in the repository and skip
themselves there.

### Customising the build

All PyInstaller settings live in **`packaging\TYSA.spec`**. Notable options:

| Setting | Default | Notes |
|---|---|---|
| `console` | `False` | No terminal window. CLI subcommands still run, but their output is not shown when launched from Explorer. Set to `True` for a build whose console shows errors on a crash. |
| `datas` | `assets/icon.ico`, `assets/logo/tysa_*` | Named file by file so working folders under `assets/logo` never ship. Add extra data files here if needed. |
| `hiddenimports` | PyOpenGL, PySide6 GL, scipy, matplotlib, pyclipr, pynavlib, the KiCad reader | Extend if the app crashes on launch with `ModuleNotFoundError` - add the missing module name here. |
| `excludes` | `tkinter`, `cadquery`/`OCP`/`vtk`/`casadi`, unused PySide6 modules | Trims ~400 MB by dropping the `altium_monkey` STEP-bounds 3D stack (never used by TYSA) and QML/PDF Qt modules. |

After editing the spec, re-run `packaging\build_dist.bat` to rebuild.
