"""Alembic configuration for code (tests, health check). The command line uses alembic.ini."""

from pathlib import Path

from alembic.config import Config


def alembic_config(url: str | None = None) -> Config:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent))
    config.attributes["url"] = url
    return config
