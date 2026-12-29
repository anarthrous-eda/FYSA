"""Several field solves at once, and how far they have got.

The solves of one question (a pair's cross-sections, the gaps of a coupling
curve) don't depend on each other, and most of a solve is SciPy's sparse
factorisation, which lets other threads run. So they go to a few threads.
Each is the same calculation as on its own, and gives the same figures to the
last digit, whatever order they end in.
"""
from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

#: Threads for one batch. More gain little, as the rest of a solve is Python,
#: and would hold up the window.
WORKERS = max(1, min(4, (os.cpu_count() or 2) - 1))

#: Told how many of a batch's solves are done, and how many there are.
Count = Callable[[int, int], None]


@dataclass(frozen=True)
class SolveStep:
    """How far a piece of work has got: *done* of *total* solves of its
    *step* of *steps*."""
    text: str
    step: int
    steps: int
    done: int = 0
    total: int = 0

    @property
    def share(self) -> float:
        """Of all the work, each step counting the same."""
        within = self.done / self.total if self.total else 0.0
        return (self.step - 1 + min(within, 1.0)) / self.steps


def steps(say: Callable[[SolveStep], None] | None, texts: tuple[str, ...]) -> list[Count]:
    """For each step of a piece of work named in *texts*, the :data:`Count`
    that tells *say* about it."""
    def count(i: int, text: str) -> Count:
        def told(done: int, total: int) -> None:
            if say is not None:
                say(SolveStep(text, i, len(texts), done, total))
        return told
    return [count(i, t) for i, t in enumerate(texts, 1)]


def run_all[T](jobs: Iterable[Callable[[], T]], count: Count | None = None,
               stopped: Callable[[], bool] = lambda: False) -> list[T]:
    """The jobs' results, in their order. *count* is called on the caller's
    thread. Once *stopped* no more jobs are started, and the list is empty.
    A job's exception is raised here."""
    jobs = list(jobs)
    say = count or (lambda _done, _total: None)
    say(0, len(jobs))
    if min(WORKERS, len(jobs)) < 2:
        out = []
        for i, job in enumerate(jobs, 1):
            if stopped():
                return []
            out.append(job())
            say(i, len(jobs))
        return out
    with ThreadPoolExecutor(min(WORKERS, len(jobs)), "fysa-solve") as pool:
        futures = [pool.submit(job) for job in jobs]
        try:
            for i, f in enumerate(as_completed(futures), 1):
                f.result()
                say(i, len(jobs))
                if stopped():
                    return []
        finally:
            for f in futures:
                f.cancel()
    return [f.result() for f in futures]
