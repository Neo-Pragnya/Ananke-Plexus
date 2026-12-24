"""Configuration read from the environment and from a settings mapping."""

import os

DEFAULTS = {"batch_size": 50, "markdown_days": 2}


def database_url() -> str:
    """The SQL database to connect to."""
    return os.environ["LARDER_DB_URL"]


def alert_webhook() -> str | None:
    """Where low-stock alerts are posted, if anywhere."""
    return os.getenv("LARDER_ALERT_WEBHOOK")


def reorder_threshold() -> int:
    """Stock level at or below which an item is reordered."""
    return int(os.environ.get("LARDER_REORDER_AT", "5"))


def batch_size(settings: dict[str, int]) -> int:
    """How many stock moves are written per batch."""
    return settings.get("batch_size", DEFAULTS["batch_size"])


def markdown_window(app_config: dict[str, int]) -> int:
    """Days before the use-by date when perishable items are marked down."""
    return app_config.get("markdown_days", DEFAULTS["markdown_days"])
