"""Run the server: python -m server [--config config.json]"""

import logging
import time

from common.config import load_config
from server.app import SyncWaveServer


def main():
    config = load_config("SyncWave server")
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    server = SyncWaveServer(config)
    server.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("Stopping the server ...")
    finally:
        server.stop()


if __name__ == "__main__":
    main()
