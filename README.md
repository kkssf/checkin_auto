# Daily Android Check-in Automation

This project runs a daily Android app check-in via adb (with optional Appium/uiautomator later), takes a screenshot, and emails it as an attachment. Targeted at Windows + Android.

## What you get
- Config-driven workflow (package name, taps, waits, screenshot path, SMTP settings).
- Plain adb implementation; easy to swap to uiautomator2/Appium if needed.
- CLI entrypoint with `--config` and `--dry-run`.
- Basic logging to console.

## Prerequisites
1) Python 3.9+
2) Android platform-tools (adb) in PATH. Verify with:
   ```powershell
   adb version
   ```
3) Android device with Developer Options → USB/Wireless debugging enabled.
4) An email SMTP account (e.g., QQ/163/Gmail/Outlook) and an app-specific password.

## Setup
```powershell
cd <project-root>
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
```

Copy the sample config and edit it:
```powershell
copy config\config.example.yaml config\config.yaml
```

Edit `config/config.yaml` to match your device/package/SMTP. Key fields:
- `device.serial`: optional adb serial (empty = first device).
- `device.package`: the app package to launch.
- `workflow.actions`: list of taps/sleeps in order.
- `screenshot.path`: where to save; `use_timestamp` to avoid overwrite.
- `smtp`: host/port/user/password/recipient.

## Run manually
```powershell
.\.venv\Scripts\activate
python -m checkin --config config\config.yaml
```
Add `--dry-run` to print the planned steps without touching the device.

## GUI mode (edit config, view logs, run)
```powershell
.\.venv\Scripts\activate
python -m checkin.gui
```
功能：可视化编辑 config.yaml、查看实时日志、按钮运行工作流（支持 dry-run 与 verbose 切换）。
支持在 `config/config.yaml` 中配置定时任务：
```yaml
schedule:
   enabled: true
   time: "08:30"  # 每天触发时间，24 小时制 HH:MM
```
GUI 会在启动后读取该配置并在后台长期运行，按每天指定时间自动执行工作流。

## Schedule on Windows Task Scheduler (outline)
1) Open Task Scheduler → Create Basic Task.
2) Trigger: Daily at your desired time.
3) Action: Start a program.
   - Program: `C:\path\to\python.exe`
   - Arguments: `-m checkin --config C:\path\to\config.yaml`
   - Start in: `C:\path\to\project` (so relative paths work)
4) Run whether user is logged on or not (optional) and save.

## Extending
- Element-level automation: swap `workflow` executor to use `uiautomator2` or Appium for stable locators instead of coordinates.
- Reliability: add retries/backoff per action; add log file handler.
- Notifications: add a fallback channel (e.g., webhook/Slack) on failure.
