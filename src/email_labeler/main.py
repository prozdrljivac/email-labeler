import sys

import uvicorn

from email_labeler.app import create_app
from email_labeler.settings import SettingsError, load_settings


def main() -> None:
    try:
        load_settings()
    except SettingsError as error:
        sys.exit(f"Invalid configuration:\n{error}")

    # The container is only reachable through the cluster ingress.
    uvicorn.run(create_app(), host="0.0.0.0", port=8000)  # noqa: S104
