"""Persistent kiosk policy shared by the Kodi window and background monitor."""
import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


class StateError(RuntimeError):
    """Kiosk policy could not be loaded or updated. Keep the UI closed."""


def valid_root(root):
    return (isinstance(root, dict) and set(root) == {"kind", "id", "label"}
            and root.get("kind") in ("set", "show")
            and type(root.get("id")) is int and root["id"] > 0
            and isinstance(root.get("label"), str) and bool(root["label"]))


class StateStore:
    def __init__(self, profile_directory):
        self.directory = Path(profile_directory)
        self.path = self.directory / "kiosk.json"

    def _read(self):
        try:
            with self.path.open(encoding="utf-8") as handle:
                state = json.load(handle)
        except FileNotFoundError:
            return None
        except (ValueError, OSError, RecursionError) as error:
            raise StateError("Kiosk-Daten sind nicht lesbar.") from error
        if not (isinstance(state, dict) and type(state.get("version")) is int
                and state["version"] == 1 and valid_root(state.get("root"))
                and isinstance(state.get("salt"), str) and re.fullmatch("[0-9a-f]{32}", state["salt"])
                and isinstance(state.get("digest"), str) and re.fullmatch("[0-9a-f]{64}", state["digest"])
                and type(state.get("failures")) is int and 0 <= state["failures"] < 5
                and type(state.get("retry_at")) is int and state["retry_at"] >= 0):
            raise StateError("Kiosk-Daten sind beschädigt oder stammen aus einer unbekannten Version.")
        return state

    def root(self):
        state = self._read()
        return state["root"] if state else None

    @contextmanager
    def _transaction(self):
        # Independent Kodi Python interpreters cannot share a threading.Lock.
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            with (self.directory / "kiosk.lock").open("a+b") as handle:
                if os.name == "nt":
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX)
                yield  # closing the descriptor releases the OS lock on both platforms
        except OSError as error:
            raise StateError("Kiosk-Daten konnten nicht sicher gespeichert werden.") from error

    @contextmanager
    def selection(self):
        """Serialise a selection with concurrent lock and unlock requests."""
        with self._transaction():
            yield self.root()

    def _sync_directory(self):
        if os.name == "posix":
            fd = os.open(self.directory, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def _write(self, state):
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.directory,
                                         prefix="kiosk-", suffix=".tmp", delete=False) as handle:
            temp = Path(handle.name)
            try:
                json.dump(state, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            except BaseException:
                handle.close()
                temp.unlink()
                raise
        try:
            os.replace(temp, self.path)
            self._sync_directory()
        finally:
            if temp.exists():
                temp.unlink()

    @staticmethod
    def _digest(pin, salt):
        return hashlib.pbkdf2_hmac("sha256", pin.encode("ascii"), bytes.fromhex(salt), 300000).hex()

    def lock(self, root, pin):
        if not valid_root(root):
            raise ValueError("Ein Filmset oder eine Serie auswählen.")
        if not isinstance(pin, str) or not re.fullmatch("[0-9]{4,12}", pin):
            raise ValueError("Eine PIN mit 4 bis 12 Ziffern eingeben.")
        with self._transaction():
            if self._read() is not None:
                raise StateError("Der Kiosk ist bereits gesperrt.")
            salt = secrets.token_hex(16)
            self._write({"version": 1, "root": dict(root), "salt": salt,
                         "digest": self._digest(pin, salt), "failures": 0, "retry_at": 0})

    def unlock(self, pin):
        with self._transaction():
            state = self._read()
            now = int(time.time())
            if not state or state["retry_at"] > now:
                return False
            matches_format = isinstance(pin, str) and re.fullmatch("[0-9]{4,12}", pin)
            if matches_format and hmac.compare_digest(state["digest"], self._digest(pin, state["salt"])):
                self.path.unlink()
                self._sync_directory()
                return True
            state["failures"] += 1
            if state["failures"] == 5:
                state.update(failures=0, retry_at=now + 30)
            self._write(state)
            return False
