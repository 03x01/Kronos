"""Trusted host bindings. Identity comes from the harness, never the model."""

import hashlib
import os
from pathlib import Path

from .store import Store


def _key(value):
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 256
        or value != value.strip()
        or not value.isprintable()
    ):
        raise ValueError("Expected a stable, nonempty application or account ID.")
    return hashlib.sha256(value.encode()).hexdigest()


class MemoryHub:
    """Use a private service-owned root. Never expose this factory to an agent."""

    def __init__(self, root, app_id, *, model=None):
        if not root or not str(root).strip():
            raise ValueError("A private storage root is required.")
        self.root = Path(root).expanduser().resolve()
        self.app = _key(app_id)
        self.model = model

    def _open(self, name):
        folder = self.root / self.app
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if folder.resolve() != folder:
            raise ValueError("Unexpected application directory link.")
        path = folder / (name + ".sqlite")
        for suffix in ("", "-wal", "-shm", "-journal"):
            candidate = Path(str(path) + suffix)
            if candidate.is_symlink() or (
                candidate.exists()
                and (not candidate.is_file() or candidate.stat().st_nlink != 1)
            ):
                raise ValueError("Unexpected database link or file type.")
        # Never close a second file descriptor for an active SQLite file.
        # On POSIX that can release other connections' process-wide locks.
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        return Store(path, model=self.model, persistent=True)

    def account(self, account_id):
        return self._open("account-" + _key(account_id))

    def owner(self):
        return self._open("owner")

    def harness(self):
        return self._open("harness")


def add_storage(parser, source):
    source.add_argument("--root", help="Private storage directory for account mode")
    parser.add_argument("--app", help="Stable application ID")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--account", help="Verified account ID supplied by the host")
    group.add_argument("--owner", action="store_true")
    group.add_argument("--harness", action="store_true")


def open_storage(parser, args):
    selected = args.account is not None or args.owner or args.harness
    if args.root is None:
        if selected or args.app is not None:
            parser.error("Account options require --root and --app.")
        return None
    if not selected or not args.app:
        parser.error("Provide --app and exactly one of --account, --owner, --harness.")
    try:
        hub = MemoryHub(args.root, args.app, model=args.model)
        if args.owner:
            return hub.owner()
        if args.harness:
            return hub.harness()
        return hub.account(args.account)
    except ValueError as exc:
        parser.error(str(exc))
