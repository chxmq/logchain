"""ASGI entry point: ``uvicorn main:app``.

Importing this module reads the environment and builds the app; it does not
open any connection.  Tests use ``app.application.create_app`` directly.
"""

from __future__ import annotations

import os

from app.application import create_app
from app.logging_setup import configure_logging
from app.settings import Settings

settings = Settings.from_env()
configure_logging(settings.log_json, settings.log_level)
app = create_app(settings)

if __name__ == "__main__":
    import uvicorn

    # Loopback by default: reaching this from another machine should be a
    # decision (HOST=0.0.0.0, behind a proxy that terminates TLS), not an accident.
    uvicorn.run(
        app,
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8010")),
        server_header=False,
        log_config=None,
    )
