# Developer guide

Building the Windows executable and publishing a release, as FYPA does. To
run FYSA from source, see [Running from source](../README.md#running-from-source)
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
3. Run `pyinstaller packaging\FYSA.spec`
4. Copy `README.md` into the staged output so it travels with the bundle
5. Delete the intermediate `build/` folder
6. Zip the staged `dist\FYSA\` folder into a single distributable archive
7. Delete the unzipped staging folder so only the zip remains in `dist\`

The first build takes about 5 minutes while PyInstaller scans all packages.
Subsequent builds are quicker. The final artefact is:

```
dist\
  FYSA.zip          ← share this single file
```

Inside the zip:

```
FYSA\
  FYSA.exe
  README.md
  _internal\
    [DLLs, .pyd files, Python runtime, ...]
    assets\
```

### Distributing

The standard distribution channel is **GitHub Releases**, and publishing one
is automated - pushing a version tag runs
[`.github/workflows/release.yml`](../.github/workflows/release.yml), which lints,
type-checks, tests, stamps the tag into
`__version__` (`fysa/__init__.py`), builds the PyInstaller bundle, packs it
with [Velopack](https://velopack.io), and uploads the installer, the update
packages and `FYSA_v<version>.zip` with [release notes](#release-notes).
The build and notes jobs have read access. Only the publishing job can write
to the repository. It runs no code from the checkout.

```
git tag -a v0.1.0 -m "FYSA v0.1.0"
git push origin v0.1.0
```

Push `main` first, and check that its CI run passes, **before** tagging. The
release looks for a successful CI run from a push to `main` of exactly the
tagged commit (`packaging/ci_passed.py`), waiting up to 45 minutes for one
that is still going, and then builds without repeating the checks. With no
such run, a failed one or any trouble reading it, the release runs lint, type
check and all the tests itself. A failure there means no release is created
and the tag has to be deleted locally and on GitHub before the version number
can be reused:

```
git tag -d v0.1.0
git push origin :refs/tags/v0.1.0
```

Everything in the release must already be on `main`; the tag is only a
pointer to a commit. The release publishes live immediately (leave out
the last `gh release edit` command if you'd rather review first). The run is
under the repository's **Actions** tab on GitHub.

A tag with a suffix, such as `v0.2.0-beta.1` or `v0.2.0-rc.1`, becomes a
GitHub **pre-release**, offered only to people on the Pre-release channel. Put
a dot before the number: `rc.10` sorts after `rc.9`, but `rc10` sorts before
`rc9`. Always go up: FYSA offers a version only when it is higher than the
installed one, by the rules of [semver.org](https://semver.org/#spec-item-11).
Don't delete or rename a release's `.nupkg`, `.json` and `RELEASES` files:
installed copies read them.

[`.github/workflows/latest-commit.yml`](../.github/workflows/latest-commit.yml)
does the same for every push to `main`, for the Latest commit channel, unless
only documentation or screenshots changed. There is only ever one such release,
the pre-release tagged `latest-commit`, which each build replaces: Velopack
looks through the ten newest releases only. This workflow doesn't repeat CI's
checks and tests. It builds while CI runs, then publishes only if CI passed on
the same commit (`ci_passed.py --required`). If CI fails and passes when run
again, run this workflow's failed jobs again too. A newer push cancels an
unfinished build, and a build never replaces one of a newer commit. Builds from
before the first release are numbered from 0.0.1.

Both workflows start the release page with a download table (*Write the release
page*), so people can tell the installer and the zip from the updater's files.
The update prompt omits that table.

Users follow the [Download](../README.md#download) instructions in the
README.

To build and share a zip without publishing a release, run
`packaging\build_dist.bat` and send `dist\FYSA.zip` directly.

A packaged FYSA writes nothing beside `FYSA.exe`, because an installer
replaces that folder on every update. The caches go to
`%LOCALAPPDATA%\FYSA\cache`, and an example opens as a copy in
`%LOCALAPPDATA%\FYSA\ExampleDesigns` (`examples.working_copy`), which is
never overwritten once the user has changed it. A new release's version is
part of each cache's fingerprint, so a cache from an older release is
rebuilt rather than reused.

An example can ship with a setup: `<design>.example.fysa` beside it, which is
read when the design has no `.fysa` of its own and is never written to.
`tools/make_example_board.py` writes the demo board, its setup and its part
models; run it after changing it, and commit what it writes.
`tools/make_i2c_board.py` does the same for the I2C board, which has no setup.

### Release notes

Pushing a version tag generates two previews while FYSA builds. GitHub gets
the detailed Markdown with a full comparison link. The installer carries a
plain-text version for the update dialog. The separate `latest-commit`
workflow keeps its short build notice.

GitHub and the update window use the same emoji headings. The generator
asks for British English, short labels and a single warning for each shared
limitation. The update window shows every upgrade step, then up to four
highlights from different areas. It omits empty sections and Markdown.

**Preview without publishing.** On GitHub, open **Actions → Release →
Run workflow**. Enter an existing target tag such as `v1.5.0`. Optionally
enter a starting tag such as `v1.4.0`. Open the run summary to read both
versions or download the `release-notes` artifact within three days.
A manual run skips the build and publication jobs.

The default starting point is the highest earlier stable version in the
target's history, including when the target is a pre-release. An explicit
starting tag must be in that history and can be a pre-release. Without an
earlier stable version, the comparison covers the first release's full tree.
The generator reads tagged files, so later commits and uncommitted work do
not appear in an old release's preview.

**Enable AI summaries.** In the FYSA repository, open **Settings → Secrets
and variables → Actions → New repository secret**. Add
`RELEASE_NOTES_OPENAI_API_KEY` with an OpenAI API key. A preview or release
with this secret makes a billable Responses API request. The default model is
`gpt-5-mini`. To change it, set an Actions variable named
`RELEASE_NOTES_MODEL` to a model supporting structured outputs.
Remove the secret to return to local highlights.

The request includes up to 60,000 characters of evidence from commit messages,
changed file names and added Markdown in the README, docs and example designs.
The generator prioritises upgrade instructions and excludes binary designs
and source file contents. It sets `store` to `false`. The model receives no
tools. Each item must cite evidence numbers in the supplied range. This
checks structure and references, but a summary can still misinterpret a
change. Check the preview for important upgrade instructions.

Without a key, or if generation times out or fails validation, both previews
show up to five selected commit subjects. Only the publishing job has access
to GitHub's standard release notes. It adds those in a collapsible section
on fallback. If the entire summary job fails, the publisher uses GitHub's
notes and directs the updater to the release page. A missing summary cannot
bypass a failed build.

For a local preview, run the following from a full checkout with tags.
The outputs are `build/release-notes/github.md` and
`build/release-notes/updater.txt`. The scripts use only Python and Git.

```sh
python packaging/release_notes.py v1.5.0 --previous v1.4.0 --offline
```

Omit `--offline` to use the key from the environment. The generator can also
run in FYPA or FYTA alongside their `packaging/release_version.py` helper.
It takes the product name and links from `GITHUB_REPOSITORY` in Actions or
`--repository owner/project` locally.

#### Maintain published release notes

On the default branch, open **Actions → Regenerate release notes → Run
workflow**. This [manual workflow](../.github/workflows/regenerate-release-notes.yml)
edits GitHub descriptions only. It leaves the tags, files, release labels and
the notes embedded in existing installers alone.

| Operation | Result |
|---|---|
| `preview` (default) | Back up the originals and prepare complete replacement pages for review. |
| `backup` | Download the current descriptions without generating or publishing anything. |
| `apply` | Publish the exact pages saved by a successful preview. |
| `restore` | Revert the changes using the same preview's originals. |

1. For a preview or backup, choose `single` and enter the tag in **first**,
   or choose `range` and enter **first** and **last**, both inclusive. For
   `all`, leave both blank. Only published stable versions count. Drafts,
   pre-releases and `latest-commit` are excluded.
2. For a preview, choose `reviewed` to use [checked-in Markdown](release-notes/)
   for each selected tag. The seven files from v1.0.0 through v1.6.0 work
   without an API key. For new versions add the corresponding file or choose
   `ai` to generate fresh text with the release notes secret. Each AI summary
   uses the tag's own history and incurs a separate API request. A missing
   file or failed AI summary stops the preview.
3. Open the run summary and download **release-note-plan**. It contains
   `backup/`, the original descriptions, and for previews, `preview/`, the
   complete new pages. Keep the download if you need it beyond 30 days.
4. To publish, run `apply` with the numeric **preview_run** ID shown in
   the preview summary. To undo that batch, run `restore` with the **same
   preview ID**. Both operations use only the saved selection and text.
   A backup-only run has no edits to apply or restore. After the artifact
   expires, the individual Markdown backups can still be pasted into
   GitHub's release description editor.

The workflow checks the whole selection before writing. It checks again
before each edit and verifies each saved description. If a page has changed
independently, review it and create a new preview. If a network failure
interrupts a batch, retry with the same preview ID. Pages already matching
the requested state are skipped.

Keep installation instructions and other permanent text outside the
`<!-- FYSA release notes -->` and `<!-- /FYSA release notes -->` comments.
On older FYSA pages the tool recognises the single GitHub **Full Changelog**
line. If the boundary is unclear it stops without publishing.

### Updates

An installed copy updates itself through Velopack:

| File | Role |
|------|------|
| `fysa/updates.py` | The channels, the check, the download and the hand-over to Velopack. `REPOSITORY` is the only source; no setting, argument or environment variable changes it |
| `fysa/update_guard.py` | Finds every other process of this install |
| `fysa/viewer/update_ui.py` | The automatic check, *Help > Check for updates*, the prompt and the *Settings* tab's Updates |
| `packaging/release_version.py` | Version numbers for release and latest-commit builds |

`updates.is_installed()` is true only for a packaged build in Velopack's
`current` folder beside its `Update.exe`. Everything else, such as a source
checkout or the zip, never contacts anything.

The check isn't signed in, so it works only while the repository is public.
GitHub answers 404 for a private one, and FYSA then says its releases aren't
publicly available. Never put a GitHub token in the program to get round that:
anyone with a copy could read it.

Velopack force-closes **every** process running from the install folder when it
applies an update. So FYSA hands over only when it is the only process of its
install, nothing is running in it and its windows are saved and closed. It
checks before the download, after it, and again right before the hand-over.
Another window or a command-line run holds the update back even when it is
idle: FYSA can't see from outside whether that one has changes that were not
applied. A process or thread it can't identify counts as one too. A window
that refuses to close stops the update. New background work needs nothing
added, unless it is a thread that may be stopped at any time
(`_HARMLESS` in `update_ui.py`).

Velopack can't stop a download once it has started, so the download runs in a
process of its own, which Cancel ends. Its own progress is coarse (steps of 5 %,
and for deltas nothing until each one is complete), so `updates._Meter` reads the
size of the `.partial` file it writes in the install's `packages` folder. That
gives the amount, speed and time left in the window. The window says *Preparing*
once everything has arrived and Velopack rebuilds the package from the deltas.

### Continuous integration

[`.github/workflows/ci.yml`](../.github/workflows/ci.yml) runs the same lint,
type check and tests on every push to `main` and every pull request, with the
test files spread over four processes (`uv run pytest -n 4 --dist loadfile`).
There the test files are also shared out over five jobs that run at the same
time ([`packaging/ci_part.py`](../packaging/ci_part.py)). A new test file is
picked up by itself, and every test runs once. Each job prints how long its
files took, for the table in `ci_part.py` that keeps the jobs about equally long.
Tests marked `private` need a design that is not in the repository and skip
themselves there. The tests draw their windows off screen and keep the
settings they change in a temporary file, away from yours. To see the board
view's real OpenGL picture tested as well, run them on a computer with a
display.

### Customising the build

All PyInstaller settings live in **`packaging\FYSA.spec`**. Notable options:

| Setting | Default | Notes |
|---|---|---|
| `console` | `False` | No terminal window. CLI subcommands still run, but their output is not shown when launched from Explorer. Set to `True` for a build whose console shows errors on a crash. |
| `datas` | `assets/icon.ico`, `assets/logo/fysa_*` and `copperhead_*.svg` | Named file by file so working folders under `assets/logo` never ship. Add extra data files here if needed. |
| `hiddenimports` | PyOpenGL, PySide6 GL, cascadio, scipy, matplotlib, pyclipr, pynavlib, the KiCad and Allegro readers, velopack | Extend if the app crashes on launch with `ModuleNotFoundError` - add the missing module name here. |
| `excludes` | `tkinter`, `cadquery`/`OCP`/`vtk`/`casadi`, unused PySide6 modules | Trims ~400 MB by dropping the `altium_monkey` STEP-bounds 3D stack (never used by FYSA, which reads STEP models with the much smaller `cascadio`) and QML/PDF Qt modules. |

After editing the spec, re-run `packaging\build_dist.bat` to rebuild.
