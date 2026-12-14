import os
from configparser import ConfigParser
from pathlib import Path

import appdirs

config_file = (
    Path(appdirs.user_config_dir("ttun-client", "ttun", roaming=True)) / "config.ini"
)

config = ConfigParser()
config["server"] = {
    "hostname": "",
    "using_ssl": "yes",
}
# Skips a missing or unreadable file, so a read-only or absent config dir is fine
config.read(filenames=config_file)

SERVER_HOSTNAME = os.environ.get(
    "TTUN_SERVER_HOSTNAME", config["server"].get("hostname")
)
SERVER_USING_SSL = os.environ.get(
    "TTUN_SERVER_USING_SSL", config["server"].get("using_ssl", "")
).lower() in ["yes", "true", "1"]


def save_server(hostname: str, using_ssl: bool) -> None:
    """Write the server to config.ini, keeping its other settings."""
    config["server"]["hostname"] = hostname
    config["server"]["using_ssl"] = "yes" if using_ssl else "no"

    config_file.parent.mkdir(parents=True, exist_ok=True)
    with open(config_file, "w") as f:
        config.write(f)
