"""`cuttlefish-api` (or `python -m cuttlefish.api`): run the API with uvicorn.

The host and port come from CUTTLEFISH_API_HOST and CUTTLEFISH_API_PORT.
"""

import uvicorn

from cuttlefish.api.app import create_app
from cuttlefish.config import get_settings


def main() -> None:
    settings = get_settings()
    uvicorn.run(create_app(settings), host=settings.api_host, port=settings.api_port)


if __name__ == "__main__":
    main()
