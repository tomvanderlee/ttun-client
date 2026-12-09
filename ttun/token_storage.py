import configparser
import os
from pathlib import Path
from typing import NamedTuple
from typing import Optional

import appdirs

TOKEN_FILE = (
    Path(appdirs.user_config_dir("ttun-client", "ttun", roaming=True))
    / "authentication.ini"
)


class StoredToken(NamedTuple):
    token_type: str
    access_token: str
    refresh_token: Optional[str] = None


def load_token(server: str) -> Optional[StoredToken]:
    if not TOKEN_FILE.exists():
        return None

    config = configparser.ConfigParser()
    config.read(TOKEN_FILE)

    if server not in config:
        return None

    token_type = config[server].get("token_type")
    access_token = config[server].get("access_token")
    refresh_token = config[server].get("refresh_token") or None

    if not token_type or not access_token:
        return None

    return StoredToken(token_type, access_token, refresh_token)


def save_token(
    server: str,
    token_type: str,
    access_token: str,
    refresh_token: Optional[str] = None,
) -> None:
    config = configparser.ConfigParser()
    if TOKEN_FILE.exists():
        config.read(TOKEN_FILE)

    section = {"token_type": token_type, "access_token": access_token}
    if refresh_token:
        section["refresh_token"] = refresh_token
    config[server] = section

    write_config(config)


def delete_token(server: str) -> None:
    if not TOKEN_FILE.exists():
        return

    config = configparser.ConfigParser()
    config.read(TOKEN_FILE)

    if config.remove_section(server):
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
