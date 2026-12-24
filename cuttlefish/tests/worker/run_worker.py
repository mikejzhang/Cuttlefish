"""Run the real worker with the fake sandbox, for the kill-and-restart test.

    python -m tests.worker.run_worker      (from cuttlefish/, settings from the environment)

Everything but the sandbox is the production code: settings, the gateway with a fake
model loaded from `CUTTLEFISH_MODEL=fake:<path>`, the checkpointer and both loops.
"""

import asyncio
import logging

from cuttlefish.config import get_settings
from cuttlefish.worker.__main__ import LOG_FORMAT, serve
from tests.harness.fakes import FakeBackend


def main() -> None:
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
    asyncio.run(serve(get_settings(), backend=FakeBackend()))


if __name__ == "__main__":
    main()
