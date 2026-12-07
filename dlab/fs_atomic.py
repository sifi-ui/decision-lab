"""The one owner of destructive filesystem operations (ADR-0002).

Writes are atomic (temp file or temp dir, then rename). Recursive deletes are allowed only
for a directory strictly inside a given root, so a bad name can never remove anything else.
"""
import os
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path


def _inside(path: Path, root: Path) -> bool:
    path, root = path.resolve(), root.resolve()
    return path != root and root in path.parents


def remove_owned(path: Path, root: Path) -> None:
    """Recursively delete ``path`` only if it lies strictly inside ``root``.

    Raises
    ------
    ValueError
        If ``path`` is ``root``, outside it, or a symlink; the message names the fix.
    """
    if path.is_symlink() or not _inside(path, root):
        raise ValueError(f"Refusing to delete {path}: it is not a directory strictly inside {root}. "
                         f"Fix: pass a path created under {root}.")
    if path.exists():
        shutil.rmtree(path)


def write_text(path: Path, text: str, mode: int | None = None) -> None:
    """Write ``text`` to ``path`` atomically (readers see the old or the new file, never a partial one)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def replace_dir(final: Path, build: Callable[[Path], None]) -> None:
    """Build a directory in a sibling temp dir, then swap it into ``final``.

    ``build(tmp_dir)`` fills the temp dir. If it raises, ``final`` is untouched. If ``final``
    exists it is moved aside and removed only after the new tree is in place.
    """
    parent: Path = final.parent.resolve()
    parent.mkdir(parents=True, exist_ok=True)
    tmp: Path = Path(tempfile.mkdtemp(dir=parent, prefix=f".{final.name}.new."))
    try:
        build(tmp)
    except BaseException:
        remove_owned(tmp, parent)
        raise
    old: Path | None = None
    if final.exists():
        old = Path(tempfile.mkdtemp(dir=parent, prefix=f".{final.name}.old."))
        os.rmdir(old)
        os.replace(final, old)
    os.replace(tmp, final)
    if old is not None:
        remove_owned(old, parent)
