import configparser
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator
from typing import NamedTuple
from typing import Optional

import appdirs

try:
    import fcntl
except ImportError:  # Windows
    import msvcrt

    fcntl = None

TOKEN_FILE = (
    Path(appdirs.user_config_dir("ttun-client", "ttun", roaming=True))
    / "authentication.ini"
)
LOCK_FILE = TOKEN_FILE.with_suffix(".lock")


class StoredToken(NamedTuple):
    access_token: str
    refresh_token: Optional[str] = None


def load_token(server: str) -> Optional[StoredToken]:
    if not TOKEN_FILE.exists():
        return None

    config = configparser.ConfigParser()
    config.read(TOKEN_FILE)

    if server not in config:
        return None

    # Tokens issued by a v2 server carry a token_type
    if config[server].get("token_type"):
        return None

    access_token = config[server].get("access_token")
    refresh_token = config[server].get("refresh_token") or None

    if not access_token:
        return None

    return StoredToken(access_token, refresh_token)


def save_token(
    server: str,
    access_token: str,
    refresh_token: Optional[str] = None,
) -> None:
    config = configparser.ConfigParser()
    if TOKEN_FILE.exists():
        config.read(TOKEN_FILE)

    section = {"access_token": access_token}
    if refresh_token:
        section["refresh_token"] = refresh_token
    config[server] = section

    write_config(config)


def write_config(config: configparser.ConfigParser) -> None:
    TOKEN_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(TOKEN_FILE.parent, 0o700)

    # The file holds secrets: create it 0600 and tighten an existing one
    fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as f:
            fd = -1
            config.write(f)
    finally:
        if fd != -1:
            os.close(fd)


@contextmanager
def lock() -> Iterator[None]:
    """Serialize token refreshes across ttun processes.

    Refresh tokens rotate, so a second process refreshing with the old token
    would be refused.
    """
    LOCK_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if fcntl is None:
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX)

        try:
            yield
        finally:
            if fcntl is None:
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
