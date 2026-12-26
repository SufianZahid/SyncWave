"""Settings from config.json, which command-line arguments can override."""

import argparse
import json
from dataclasses import dataclass, fields


@dataclass
class Config:
    # Addresses and ports have no built-in values: they must be configured.
    tcp_port: int
    file_port: int
    udp_port: int
    server_host: str = ""        # empty: find the server by UDP broadcast
    bind_host: str = "0.0.0.0"
    p2p_port: int = 0            # 0: let the OS choose a free port
    database: str = "data/syncwave.db"
    storage_dir: str = "data/files"
    download_dir: str = "downloads"
    max_clients: int = 64
    max_file_mb: int = 100
    heartbeat_interval: float = 5.0
    presence_timeout: float = 15.0
    p2p_timeout: float = 5.0


def load_config(description, argv=None):
    """Read the JSON file, then apply any command-line overrides."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--config", default="config.json", help="JSON settings file")
    for field in fields(Config):
        option = "--" + field.name.replace("_", "-")
        parser.add_argument(option, type=field.type)
    args = vars(parser.parse_args(argv))

    path = args.pop("config")
    try:
        with open(path, encoding="utf-8") as file:
            values = json.load(file)
    except FileNotFoundError:
        values = {}
    except ValueError as error:
        parser.error(f"{path} is not valid JSON: {error}")

    values.update({name: value for name, value in args.items() if value is not None})
    try:
        return Config(**values)
    except TypeError as error:
        parser.error(f"{error}. Copy config.example.json to {path} and edit it.")
