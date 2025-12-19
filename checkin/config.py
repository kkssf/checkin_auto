from __future__ import annotations

import dataclasses
import pathlib
from typing import Any, Dict, List, Optional

import yaml


@dataclasses.dataclass
class SMTPConfig:
    host: str
    port: int
    user: str
    password: str
    to: str
    subject: str = "Daily check-in"
    body: str = "See attached screenshot"


@dataclasses.dataclass
class DeviceConfig:
    serial: str
    package: str
    pre_wait_ms: int = 2000
    post_wait_ms: int = 500


@dataclasses.dataclass
class ScreenshotConfig:
    path: pathlib.Path
    use_timestamp: bool = True


@dataclasses.dataclass
class ScheduleConfig:
    enabled: bool = False
    times: List[str] = dataclasses.field(default_factory=lambda: ["08:30"])  # daily times in HH:MM


@dataclasses.dataclass
class UnattendedConfig:
    enabled: bool = False
    idle_minutes: int = 10


@dataclasses.dataclass
class TapAction:
    x: int
    y: int
    wait_ms: int = 0


@dataclasses.dataclass
class SleepAction:
    ms: int


Action = TapAction | SleepAction


@dataclasses.dataclass
class AppConfig:
    device: DeviceConfig
    screenshot: ScreenshotConfig
    smtp: SMTPConfig
    actions: List[Action]
    schedule: ScheduleConfig
    unattended: UnattendedConfig


class ConfigError(Exception):
    pass


def _require(obj: Dict[str, Any], key: str) -> Any:
    if key not in obj:
        raise ConfigError(f"Missing required config key: {key}")
    return obj[key]


def _parse_actions(raw_actions: List[Dict[str, Any]]) -> List[Action]:
    actions: List[Action] = []
    for idx, item in enumerate(raw_actions):
        if not isinstance(item, dict):
            raise ConfigError(f"Action at index {idx} must be a mapping")
        if "tap" in item:
            coords = item["tap"]
            if not (isinstance(coords, list) and len(coords) == 2):
                raise ConfigError(f"Action {idx} tap must be [x, y]")
            x, y = coords
            wait_ms = int(item.get("wait_ms", 0))
            actions.append(TapAction(int(x), int(y), wait_ms))
            continue
        if "sleep_ms" in item:
            actions.append(SleepAction(int(item["sleep_ms"])))
            continue
        raise ConfigError(f"Action {idx} must define 'tap' or 'sleep_ms'")
    return actions


def load_config(path: str | pathlib.Path) -> AppConfig:
    cfg_path = pathlib.Path(path)
    if not cfg_path.exists():
        raise ConfigError(f"Config file not found: {cfg_path}")

    with cfg_path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}

    try:
        device_raw = _require(data, "device")
        workflow_raw = _require(data, "workflow")
        screenshot_raw = _require(data, "screenshot")
        smtp_raw = _require(data, "smtp")
    except ConfigError:
        raise
    except Exception as exc:  # pragma: no cover - defensive
        raise ConfigError(f"Malformed config: {exc}")

    device = DeviceConfig(
        serial=str(device_raw.get("serial", "")),
        package=str(_require(device_raw, "package")),
        pre_wait_ms=int(device_raw.get("pre_wait_ms", 2000)),
        post_wait_ms=int(device_raw.get("post_wait_ms", 500)),
    )

    actions = _parse_actions(_require(workflow_raw, "actions"))

    screenshot = ScreenshotConfig(
        path=pathlib.Path(_require(screenshot_raw, "path")),
        use_timestamp=bool(screenshot_raw.get("use_timestamp", True)),
    )

    smtp = SMTPConfig(
        host=str(_require(smtp_raw, "host")),
        port=int(_require(smtp_raw, "port")),
        user=str(_require(smtp_raw, "user")),
        password=str(_require(smtp_raw, "password")),
        to=str(_require(smtp_raw, "to")),
        subject=str(smtp_raw.get("subject", "Daily check-in")),
        body=str(smtp_raw.get("body", "See attached screenshot")),
    )

    schedule_raw = data.get("schedule", {}) or {}
    # schedule.time can be a single string or a list of strings
    raw_time = schedule_raw.get("time", "08:30")
    if isinstance(raw_time, list):
        times = [str(t) for t in raw_time]
    else:
        times = [str(raw_time)]
    schedule = ScheduleConfig(
        enabled=bool(schedule_raw.get("enabled", False)),
        times=times,
    )

    unattended_raw = data.get("unattended", {}) or {}
    unattended = UnattendedConfig(
        enabled=bool(unattended_raw.get("enabled", False)),
        idle_minutes=int(unattended_raw.get("idle_minutes", 10)),
    )

    return AppConfig(
        device=device,
        screenshot=screenshot,
        smtp=smtp,
        actions=actions,
        schedule=schedule,
        unattended=unattended,
    )
