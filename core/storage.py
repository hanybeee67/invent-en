"""
Safe storage layer for the Everest Inventory System.
==================================================

Everything that touches a CSV on disk goes through this module. It exists to
fix three classes of data loss that the previous direct ``df.to_csv(path)``
approach was exposed to:

1. **Torn writes.** ``to_csv`` truncates the target file and then streams rows
   into it. If the process is killed mid-write (a Render restart, an OOM kill,
   a deploy) the file is left half-written and the inventory is gone. Every
   write here goes to a temp file in the same directory, is fsynced, and is
   then moved into place with ``os.replace`` -- an atomic rename on POSIX.

2. **Lost updates.** The app reads a whole CSV, edits a row, and writes the
   whole CSV back. Two writers doing that at the same time (two branches on
   two phones, or the Streamlit UI and the POS API) means whoever saves last
   silently erases the other's change. ``locked_table`` takes a cross-process
   advisory lock (``fcntl.flock``) for the whole read-modify-write cycle.

3. **Silent type corruption.** Values read back from CSV can be strings, empty
   strings, or NaN. Arithmetic on those either raises or concatenates strings.
   ``coerce_numeric`` and ``ensure_schema`` normalise a frame before use.

The lock file lives next to the data file as ``<name>.lock`` so it survives
the atomic replace of the data file itself.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from contextlib import contextmanager
from typing import Iterable, Iterator, Sequence

import pandas as pd

try:  # POSIX (Linux/macOS -- production and dev)
    import fcntl

    _HAS_FCNTL = True
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]
    _HAS_FCNTL = False


# Encodings tried in order when reading an unknown CSV. utf-8-sig first because
# Excel on Korean Windows writes a BOM; cp949 covers legacy Excel exports.
_READ_ENCODINGS = ("utf-8-sig", "utf-8", "cp949", "utf-16", "latin-1")

# Encoding used for every file we write. utf-8-sig keeps Excel happy with
# Korean/Nepali text.
WRITE_ENCODING = "utf-8-sig"

# How long to wait for another process to release a table lock.
LOCK_TIMEOUT_SECONDS = 15


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------
def read_csv_safe(file_path: str, **kwargs) -> pd.DataFrame:
    """Read a CSV, trying several encodings, and never raise.

    Returns an empty DataFrame if the file is missing, empty, or unreadable.

    Note on separators: the previous implementation passed ``sep=None`` with
    the python engine, which sniffs the delimiter. Sniffing misfires on files
    with a single column or with commas inside Korean item names, producing a
    silently wrong frame. We try a plain comma parse first (what this app
    always writes) and only fall back to sniffing if that yields one column.
    """
    if not file_path or not os.path.exists(file_path):
        return pd.DataFrame()

    if os.path.getsize(file_path) == 0:
        return pd.DataFrame()

    for encoding in _READ_ENCODINGS:
        try:
            df = pd.read_csv(file_path, encoding=encoding, **kwargs)
        except (UnicodeDecodeError, UnicodeError):
            continue
        except pd.errors.EmptyDataError:
            return pd.DataFrame()
        except Exception:
            # Not an encoding problem -- most likely a delimiter problem.
            df = _read_with_sniffing(file_path, encoding, **kwargs)
            if df is None:
                continue
            return df

        # One column *containing* another delimiter means the file is not
        # comma-separated (an Excel "paste as text" export, typically tabs).
        # A file that is genuinely one column is left alone.
        if len(df.columns) == 1 and _looks_misparsed(str(df.columns[0])):
            sniffed = _read_with_sniffing(file_path, encoding, **kwargs)
            if sniffed is not None and len(sniffed.columns) > 1:
                return sniffed
        return df

    # Last resort: decode with replacement characters rather than lose the file.
    try:
        return pd.read_csv(
            file_path, encoding="utf-8", encoding_errors="replace", **kwargs
        )
    except Exception:
        return pd.DataFrame()


def _looks_misparsed(header: str) -> bool:
    """True if a lone column header still has a delimiter embedded in it."""
    return any(sep in header for sep in ("\t", ";", "|"))


def _read_with_sniffing(file_path: str, encoding: str, **kwargs):
    """Try a delimiter-sniffing parse. Returns None on failure."""
    try:
        return pd.read_csv(
            file_path, sep=None, engine="python", encoding=encoding, **kwargs
        )
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------
def atomic_write_csv(df: pd.DataFrame, file_path: str) -> None:
    """Write ``df`` to ``file_path`` atomically.

    Either the previous file survives untouched or the new one is fully in
    place -- a reader can never observe a half-written table.
    """
    directory = os.path.dirname(os.path.abspath(file_path))
    os.makedirs(directory, exist_ok=True)

    fd, tmp_path = tempfile.mkstemp(
        prefix=f".{os.path.basename(file_path)}.", suffix=".tmp", dir=directory
    )
    try:
        with os.fdopen(fd, "w", encoding=WRITE_ENCODING, newline="") as handle:
            df.to_csv(handle, index=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, file_path)
    except Exception:
        # Never leave a stray temp file behind on failure.
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise

    _fsync_directory(directory)


def _fsync_directory(directory: str) -> None:
    """Persist the rename itself, so the file survives a hard power loss."""
    try:
        dir_fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)


# ---------------------------------------------------------------------------
# Locking
# ---------------------------------------------------------------------------
@contextmanager
def file_lock(file_path: str, timeout: int = LOCK_TIMEOUT_SECONDS) -> Iterator[None]:
    """Hold an exclusive advisory lock covering ``file_path``.

    Used to make a read-modify-write cycle safe against concurrent writers in
    other processes (the POS API server and the Streamlit app are separate
    processes sharing the same disk).

    On platforms without ``fcntl`` this degrades to a no-op rather than
    failing -- single-user local use stays functional.
    """
    if not _HAS_FCNTL:
        yield
        return

    lock_path = f"{file_path}.lock"
    os.makedirs(os.path.dirname(os.path.abspath(lock_path)), exist_ok=True)

    handle = open(lock_path, "w")
    try:
        _acquire_with_timeout(handle, timeout)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def _acquire_with_timeout(handle, timeout: int) -> None:
    """Block for up to ``timeout`` seconds waiting for the lock."""
    import time

    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"Could not acquire data lock within {timeout}s. "
                    "Another save is still in progress -- please retry."
                )
            time.sleep(0.05)


@contextmanager
def locked_table(file_path: str, columns: Sequence[str]) -> Iterator[list]:
    """Read-modify-write a CSV table under an exclusive lock.

    Yields a single-element list holding the DataFrame. Replace element 0 with
    the modified frame; it is written back atomically on a clean exit. Raising
    inside the block leaves the file untouched.

        with locked_table(INVENTORY_FILE, INVENTORY_COLUMNS) as box:
            df = box[0]
            df.loc[mask, "CurrentQty"] = 5
            box[0] = df
    """
    with file_lock(file_path):
        box = [ensure_schema(read_csv_safe(file_path), columns)]
        yield box
        atomic_write_csv(ensure_schema(box[0], columns), file_path)


# ---------------------------------------------------------------------------
# Schema / type normalisation
# ---------------------------------------------------------------------------
def ensure_schema(df: pd.DataFrame, columns: Sequence[str]) -> pd.DataFrame:
    """Return ``df`` with exactly ``columns``, in order, adding missing ones.

    Extra columns present in the file are dropped so downstream positional
    assumptions hold. An empty/missing frame becomes a correctly-typed empty
    frame rather than a bare ``DataFrame()`` that raises KeyError on access.
    """
    if df is None or df.empty:
        return pd.DataFrame(columns=list(columns))

    out = df.copy()
    # Strip whitespace/BOM remnants from headers before matching.
    out.columns = [str(c).strip().lstrip("﻿") for c in out.columns]

    for col in columns:
        if col not in out.columns:
            out[col] = ""
    return out[list(columns)]


def coerce_numeric(
    df: pd.DataFrame, columns: Iterable[str], fill: float = 0.0
) -> pd.DataFrame:
    """Force ``columns`` to float, turning blanks/text/NaN into ``fill``.

    CSV round-trips turn numbers into strings and missing cells into NaN or
    "". Without this, ``qty + 1`` either raises TypeError or concatenates
    strings, and ``current <= minimum`` compares silently wrong.
    """
    out = df.copy()
    for col in columns:
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce").fillna(fill)
        else:
            out[col] = fill
    return out


def coerce_text(df: pd.DataFrame, columns: Iterable[str]) -> pd.DataFrame:
    """Force ``columns`` to string dtype with null-ish values as ''.

    Needed because pandas infers ``float64`` for a column that is entirely
    empty in the CSV. A Note or Unit column that happens to be blank for every
    row then rejects any string written into it:
    ``Invalid value '' for dtype 'float64'``. Normalising on load makes the
    dtype match what the column actually holds.
    """
    out = df.copy()
    for col in columns:
        if col not in out.columns:
            out[col] = ""
        out[col] = out[col].map(clean_text).astype("object")
    return out


def normalize_table(
    df: pd.DataFrame, columns: Sequence[str], numeric: Sequence[str] = ()
) -> pd.DataFrame:
    """Apply the schema and fix every column's dtype in one step.

    Columns listed in ``numeric`` become floats; all others become strings.
    """
    out = ensure_schema(df, columns)
    out = coerce_numeric(out, numeric)
    return coerce_text(out, [c for c in columns if c not in set(numeric)])


def clean_text(value) -> str:
    """Normalise a cell to a trimmed string, mapping null-ish values to ''."""
    if value is None:
        return ""
    text = str(value).strip()
    if text.lower() in ("nan", "none", "nat", "<na>"):
        return ""
    return text


# ---------------------------------------------------------------------------
# Snapshots
# ---------------------------------------------------------------------------
def snapshot_file(file_path: str, snapshot_dir: str, keep: int = 10) -> str | None:
    """Copy ``file_path`` into ``snapshot_dir`` before a destructive change.

    Keeps the ``keep`` most recent snapshots per file. Returns the snapshot
    path, or None if there was nothing to copy. Failures are swallowed: a
    snapshot problem must never block the operation the user asked for.
    """
    if not os.path.exists(file_path):
        return None

    try:
        from datetime import datetime

        os.makedirs(snapshot_dir, exist_ok=True)
        base = os.path.basename(file_path)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = os.path.join(snapshot_dir, f"{base}.{stamp}.bak")
        shutil.copy2(file_path, dest)

        siblings = sorted(
            (f for f in os.listdir(snapshot_dir) if f.startswith(f"{base}.")),
            reverse=True,
        )
        for stale in siblings[keep:]:
            try:
                os.remove(os.path.join(snapshot_dir, stale))
            except OSError:
                pass
        return dest
    except Exception:
        return None
