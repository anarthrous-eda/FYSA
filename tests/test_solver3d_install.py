"""Finding and downloading openEMS, without the network."""
from __future__ import annotations

import hashlib
import io
import sys
import threading
import zipfile

import pytest

from fysa.solver3d import install
from fysa.solver3d.install import Package
from fysa.solver3d.openems import Cancelled, SolverError


@pytest.fixture(autouse=True)
def own_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(install, "user_data_dir", lambda: tmp_path / "data")
    monkeypatch.delenv(install.ENV, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    return tmp_path


def package(monkeypatch, files: dict[str, str], **wrong) -> Package:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    data = buf.getvalue()
    monkeypatch.setattr(install.urllib.request, "urlopen", lambda *_a, **_k: io.BytesIO(data))
    return Package("9.9", "https://example.invalid/x.zip", wrong.get("size", len(data)),
                   wrong.get("sha256", hashlib.sha256(data).hexdigest()), "openEMS/openEMS.exe")


GOOD = {"openEMS/openEMS.exe": "program", "openEMS/a.dll": "lib"}


def test_download_checks_unpacks_and_leaves_nothing_else(own_folder, monkeypatch):
    p = package(monkeypatch, GOOD)
    told = []
    exe = install.download(lambda x, s: told.append(x), package=p)
    assert exe.read_text() == "program" and (exe.parent / "a.dll").exists()
    assert told == sorted(told) and told[-1] == 1.0
    assert [q.name for q in (own_folder / "data" / "openEMS").iterdir()] == ["v9.9"]


@pytest.mark.parametrize("wrong", [{"sha256": "0" * 64}, {"size": 10}, {"size": 10 ** 9}])
def test_a_file_that_is_not_the_package_is_refused(own_folder, monkeypatch, wrong):
    p = package(monkeypatch, GOOD, **wrong)
    with pytest.raises(SolverError, match="not the openEMS package"):
        install.download(package=p)
    assert list((own_folder / "data" / "openEMS").iterdir()) == []


def test_paths_out_of_the_folder_and_a_missing_program_are_refused(own_folder, monkeypatch):
    with pytest.raises(SolverError, match="outside its folder"):
        install.download(package=package(monkeypatch, {**GOOD, "../../evil.txt": "x"}))
    with pytest.raises(SolverError, match="has no"):
        install.download(package=package(monkeypatch, {"readme.txt": "x"}))
    assert not list(own_folder.rglob("evil.txt"))


def test_download_can_be_stopped(own_folder, monkeypatch):
    stop = threading.Event()
    stop.set()
    with pytest.raises(Cancelled):
        install.download(cancel=stop, package=package(monkeypatch, GOOD))


def test_the_order_in_which_programs_are_found(own_folder, monkeypatch):
    assert install.find_solver() is None
    ours = install.install_dir() / install.PACKAGE.exe
    ours.parent.mkdir(parents=True)
    ours.write_text("x")
    assert install.find_solver() == ours
    mine, env = own_folder / "mine.exe", own_folder / "env.exe"
    mine.write_text("x")
    env.write_text("x")
    install.choose(mine)
    install.remember_speed(80.0)
    assert install.find_solver() == mine and install.seen_speed() == 80.0
    monkeypatch.setenv(install.ENV, str(env))
    assert install.find_solver() == env
    monkeypatch.delenv(install.ENV)
    mine.unlink()                                       # a chosen program that has gone
    assert install.find_solver() == ours


def test_another_program_is_not_taken_for_openems(own_folder, monkeypatch):
    from pathlib import Path
    # On a busy computer Python itself can take over a minute to start.
    monkeypatch.setattr(install, "ANSWER_S", 600.0)
    with pytest.raises(SolverError, match="does not"):
        install.solver_version(own_folder / "nothing.exe")
    with pytest.raises(SolverError, match="does not answer as openEMS"):
        install.solver_version(Path(sys.executable))
