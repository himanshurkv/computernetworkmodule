"""
Configuration management.

Settings are loaded in three layers, each one overriding the previous:
    1. DEFAULTS defined in this file
    2. config.json in the project folder (or a file given with --config)
    3. command-line arguments such as --host and --port

Relative paths (database, logs, downloads) are resolved against the
project folder, so the programs work no matter which folder they are
started from.
"""

import argparse
import json
import logging
import os

# Project root = the folder that contains src/, docs/, config.json
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CONFIG_FILE = os.path.join(PROJECT_ROOT, "config.json")

DEFAULTS = {
    "server_host": "0.0.0.0",          # interface the server listens on
    "client_host": "127.0.0.1",        # server address the client connects to
    "port": 5000,
    "max_connections": 50,
    "max_message_bytes": 256 * 1024,   # largest single protocol frame
    "max_file_bytes": 20 * 1024 * 1024,
    "file_chunk_bytes": 32 * 1024,     # raw bytes per file chunk (before base64)
    "default_rooms": ["general", "random"],
    "database_file": "data/chat.db",
    "download_dir": "downloads",
    "log_dir": "logs",
    "log_level": "INFO",
    "socket_timeout_seconds": 300,
}

PATH_KEYS = ("database_file", "download_dir", "log_dir")


def load_config(config_file=None, overrides=None):
    """Return a dict with the final settings."""
    settings = dict(DEFAULTS)
    path = config_file or DEFAULT_CONFIG_FILE

    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                file_values = json.load(handle)
            unknown = set(file_values) - set(DEFAULTS)
            if unknown:
                print(f"[config] Ignoring unknown keys: {', '.join(sorted(unknown))}")
            for key in DEFAULTS:
                if key in file_values:
                    settings[key] = file_values[key]
        except (OSError, json.JSONDecodeError) as error:
            print(f"[config] Could not read {path}: {error}. Using defaults.")
    elif config_file:
        print(f"[config] {path} not found. Using defaults.")

    for key, value in (overrides or {}).items():
        if value is not None:
            settings[key] = value

    for key in PATH_KEYS:
        if not os.path.isabs(settings[key]):
            settings[key] = os.path.join(PROJECT_ROOT, settings[key])

    return settings


def parse_args(role):
    """Command-line options shared by server.py and client.py."""
    parser = argparse.ArgumentParser(description=f"B205 chat {role}")
    parser.add_argument("--config", help="path to a JSON config file")
    parser.add_argument("--host", help="host/IP to listen on (server) or connect to (client)")
    parser.add_argument("--port", type=int, help="TCP port")
    parser.add_argument("--log-level", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    args = parser.parse_args()

    host_key = "server_host" if role == "server" else "client_host"
    overrides = {host_key: args.host, "port": args.port, "log_level": args.log_level}
    return load_config(args.config, overrides)


def setup_logging(settings, log_name):
    """Write log lines to logs/<log_name>.log. Returns a named logger."""
    os.makedirs(settings["log_dir"], exist_ok=True)
    logger = logging.getLogger(log_name)
    logger.setLevel(getattr(logging, settings["log_level"], logging.INFO))

    if not logger.handlers:
        handler = logging.FileHandler(
            os.path.join(settings["log_dir"], f"{log_name}.log"), encoding="utf-8"
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s - %(levelname)s - %(threadName)s - %(message)s")
        )
        logger.addHandler(handler)
    return logger
