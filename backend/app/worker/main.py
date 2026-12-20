"""Standalone CLI entrypoint for the Andaaz Se background worker.

Run from backend/:
    python -m app.worker.main
"""

import argparse
from collections.abc import Sequence
import logging
import signal
import sys
from types import FrameType

from app.config import Settings, get_settings, validate_ai_provider_policy
from app.worker.runner import WorkerRunner, build_worker_runner


def configure_worker_logging(level: int = logging.INFO) -> None:
    """Configure root logging for standalone worker execution."""
    logging.basicConfig(
        level=level,
        format="%(message)s",
        stream=sys.stdout,
        force=True,
    )


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse command-line options for the worker process."""
    parser = argparse.ArgumentParser(
        prog="python -m app.worker.main",
        description="Andaaz Se SQLite background job processing worker.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single recovery + claim/process pass and exit.",
    )
    return parser.parse_args(argv)


def _install_signal_handlers(runner: WorkerRunner) -> None:
    """Register SIGINT and SIGTERM handlers for graceful worker shutdown."""

    def _handle_signal(_signum: int, _frame: FrameType | None) -> None:
        runner.request_shutdown()

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)


def main(
    argv: Sequence[str] | None = None,
    *,
    settings: Settings | None = None,
) -> int:
    """Start the worker loop and exit 0 on graceful shutdown."""
    args = parse_args(argv)
    configure_worker_logging()
    cfg = settings or get_settings()
    validate_ai_provider_policy(cfg)
    runner = build_worker_runner(cfg)
    _install_signal_handlers(runner)

    if args.once:
        runner.run_once()
        return 0

    runner.run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
