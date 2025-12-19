from __future__ import annotations

import argparse
import logging
import sys

from .config import ConfigError, load_config
from .workflow import run_workflow


def _build_logger(verbose: bool) -> logging.Logger:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    return logging.getLogger("checkin")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Daily Android check-in via adb")
    parser.add_argument(
        "--config",
        default="config/config.yaml",
        help="Path to YAML config (default: config/config.yaml)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print planned actions without touching device",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable debug logging",
    )

    args = parser.parse_args(argv)
    logger = _build_logger(args.verbose)

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        logger.error("Config error: %s", exc)
        return 2

    try:
        run_workflow(cfg, dry_run=args.dry_run, logger=logger)
    except Exception as exc:  # pragma: no cover - runtime safety
        logger.exception("Workflow failed: %s", exc)
        return 1

    return 0


if __name__ == "__main__":  # pragma: no cover - script entry
    sys.exit(main())
