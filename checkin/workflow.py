from __future__ import annotations

import datetime
import logging
import pathlib
import time
import traceback

from . import adb_client
from .config import AppConfig, SleepAction, TapAction, SMTPConfig
from .mailer import send_email
from typing import Callable, Optional

try:
    # Optional runtime import for screen capture fallback
    from PIL import ImageGrab  # type: ignore
    _HAS_IMAGEGRAB = True
except Exception:
    ImageGrab = None  # type: ignore
    _HAS_IMAGEGRAB = False


def _timestamped_path(base: pathlib.Path) -> pathlib.Path:
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    if base.suffix:
        return base.with_stem(f"{base.stem}_{ts}")
    return base.with_name(f"{base.name}_{ts}")


def run_workflow(
    cfg: AppConfig,
    dry_run: bool,
    logger: logging.Logger,
    capture_gui_fn: Optional[Callable[[pathlib.Path], None]] = None,
) -> None:
    logger.info("Starting workflow (dry_run=%s)", dry_run)

    try:
        adb_client.adb_check_available()
        adb_client.adb_wait_for_device(cfg.device.serial)
        adb_client.adb_restart_app(cfg.device.serial, cfg.device.package)
    except Exception as exc:  # adb failed -> fallback to sending logs
        logger.exception("ADB error, falling back to saving logs: %s", exc)
        # prepare path for fallback log file
        base = cfg.screenshot.path
        try:
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            fallback_dir = base.parent if base.suffix else base
            fallback_dir.mkdir(parents=True, exist_ok=True)
            log_name = f"{base.stem}_fallback_log_{ts}.txt" if base.suffix else f"{base.name}_fallback_log_{ts}.txt"
            log_path = fallback_dir / log_name
        except Exception:
            log_path = pathlib.Path(f"fallback_log_{ts}.txt")

        try:
            # write traceback and some context to the log file
            with log_path.open("w", encoding="utf-8") as fh:
                fh.write(f"Time: {datetime.datetime.now().isoformat()}\n")
                fh.write(f"Reason: ADB error during workflow startup\n")
                fh.write("\n--- Exception Traceback ---\n")
                fh.write(traceback.format_exc())
                fh.write("\n--- Config Summary ---\n")
                try:
                    fh.write(f"Device serial: {cfg.device.serial}\n")
                    fh.write(f"Device package: {cfg.device.package}\n")
                except Exception:
                    pass
            logger.info("Saved fallback log to %s", log_path)

            if not dry_run:
                # construct temporary SMTPConfig with modified subject
                try:
                    fallback_subject = f"[ADB fallback logs] {cfg.smtp.subject} ({ts})"
                except Exception:
                    fallback_subject = f"[ADB fallback logs] {getattr(cfg.smtp, 'subject', 'log')}"
                temp_smtp = SMTPConfig(
                    host=cfg.smtp.host,
                    port=cfg.smtp.port,
                    user=cfg.smtp.user,
                    password=cfg.smtp.password,
                    to=cfg.smtp.to,
                    subject=fallback_subject,
                    body=(cfg.smtp.body or "") + "\n\nSee attached fallback log.",
                )
                try:
                    send_email(temp_smtp, log_path)
                    logger.info("Fallback log email sent to %s", cfg.smtp.to)
                except Exception:
                    logger.exception("Failed to send fallback log email")
            else:
                logger.info("[dry-run] Skipping fallback email")
        except Exception:
            logger.exception("Failed to write or send fallback log")
        return

    if cfg.device.pre_wait_ms > 0:
        logger.info("Waiting %sms before actions", cfg.device.pre_wait_ms)
        time.sleep(cfg.device.pre_wait_ms / 1000)

    for idx, action in enumerate(cfg.actions):
        if isinstance(action, TapAction):
            logger.info("Action %s: tap (%s, %s)", idx, action.x, action.y)
            adb_client.adb_tap(cfg.device.serial, action.x, action.y)
            if action.wait_ms > 0:
                time.sleep(action.wait_ms / 1000)
        elif isinstance(action, SleepAction):
            logger.info("Action %s: sleep %sms", idx, action.ms)
            time.sleep(action.ms / 1000)
        else:  # pragma: no cover - defensive
            logger.warning("Unknown action type at %s, skipping", idx)

    if cfg.device.post_wait_ms > 0:
        logger.info("Waiting %sms before screenshot", cfg.device.post_wait_ms)
        time.sleep(cfg.device.post_wait_ms / 1000)

    shot_path = cfg.screenshot.path
    if cfg.screenshot.use_timestamp:
        shot_path = _timestamped_path(shot_path)

    adb_client.adb_screenshot(cfg.device.serial, shot_path)
    logger.info("Saved screenshot to %s", shot_path)

    if not dry_run:
        send_email(cfg.smtp, shot_path)
        logger.info("Email sent to %s", cfg.smtp.to)
    else:
        logger.info("[dry-run] Skipping email report")

    logger.info("Workflow complete")
