import sys

import uvicorn

from email_labeler.app import create_app
from email_labeler.rules import RulesError
from email_labeler.settings import SettingsError, load_settings


def main() -> None:
    try:
        app = create_app(load_settings())
    except (SettingsError, RulesError) as error:
        sys.exit(f"Invalid configuration:\n{error}")

    # The container is only reachable through the cluster ingress.
    uvicorn.run(app, host="0.0.0.0", port=8000)  # noqa: S104
