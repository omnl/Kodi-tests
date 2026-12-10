"""Typed media hierarchy. The history starts at the selected root in kiosk mode."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Node:
    kind: str
    id: int
    label: str
    art: str = ""
    subtitle: str = ""
    show_id: int = 0


HOME = Node("home", 0, "Mediathek")
SECTIONS = (Node("movies", 0, "Filme"), Node("sets", 0, "Filmsets"), Node("shows", 0, "Serien"))


class Navigator:
    def __init__(self, library, store):
        self.library = library
        self.store = store
        self._root = None
        self._stack = [HOME]
        self._rows = ()
        self._sync()

    def _sync(self):
        self._apply_root(self.store.root())

    def _apply_root(self, root):
        if root != self._root:
            self._root = root
            self._stack = [Node(**root) if root else HOME]
            self._rows = ()

    @property
    def current(self):
        self._sync()
        return self._stack[-1]

    @property
    def locked(self):
        self._sync()
        return self._root is not None

    @property
    def can_lock(self):
        return self.current.kind in ("set", "show") and not self.locked

    @property
    def can_back(self):
        self._sync()
        return len(self._stack) > 1

    def children(self):
        parent = self.current
        self._rows = ()
        if parent == HOME:
            self._rows = SECTIONS
        else:
            self._rows = self.library.children(parent, self._root)
        return list(self._rows)

    def activate(self, node):
        with self.store.selection() as root:
            self._apply_root(root)
            return self._activate(node)

    def _activate(self, node):
        parent = self._stack[-1]
        # Use the rendered Kodi record, never a caller-supplied path or parent.
        row = next((item for item in self._rows if item == node), None)
        if row is None:
            raise ValueError("Auswahl ist nicht mehr verfügbar.")
        if row.kind in ("movie", "episode"):
            self.library.play(row, parent, self._root)
            return "play"
        self._stack.append(row)
        self._rows = ()
        return "navigate"

    def back(self):
        if not self.can_back:
            return False
        self._stack.pop()
        self._rows = ()
        return True

    def lock(self, pin):
        if not self.can_lock:
            raise ValueError("Ein Filmset oder eine Serie auswählen.")
        row = self.current
        root = {"kind": row.kind, "id": row.id, "label": row.label}
        self.library.check_root(root)
        self.store.lock(root, pin)
        self._sync()

    def unlock(self, pin):
        result = self.store.unlock(pin)
        self._sync()
        return result
