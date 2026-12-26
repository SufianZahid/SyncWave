"""Run the client: python -m client [--config config.json]"""

from client.cli import CommandLine
from common.config import load_config


def main():
    CommandLine(load_config("SyncWave client")).run()


if __name__ == "__main__":
    main()
