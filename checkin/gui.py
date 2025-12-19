from __future__ import annotations

import logging
import threading
import sys
import os
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext
import pathlib
import yaml
import webbrowser
import io
import time
import datetime
import winreg

# Optional Pillow for better PNG handling; fall back to Tk PhotoImage
try:
    from PIL import Image, ImageTk  # type: ignore
    try:
        from PIL import ImageGrab  # type: ignore
        _HAS_IMAGEGRAB = True
    except Exception:
        ImageGrab = None  # type: ignore
        _HAS_IMAGEGRAB = False
    _HAS_PIL = True
except Exception as e:
    print(f"DEBUG: PIL import failed: {e}")
    Image = None  # type: ignore
    ImageTk = None  # type: ignore
    _HAS_PIL = False
    ImageGrab = None  # type: ignore
    _HAS_IMAGEGRAB = False

from checkin.config import ConfigError, load_config, SMTPConfig, AppConfig
from checkin.workflow import run_workflow
from checkin.mailer import send_email
from checkin import adb_client
import subprocess
import os

try:
    import pystray
    from pystray import MenuItem as item
    _HAS_PYSTRAY = True
except ImportError:
    _HAS_PYSTRAY = False

# Windows specific: prevent console window from popping up
_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class TextHandler(logging.Handler):
    """Logging handler that streams logs into a Tk Text widget."""

    def __init__(self, widget: tk.Text) -> None:
        super().__init__()
        self.widget = widget
        self.widget.configure(state="disabled")

    def emit(self, record: logging.LogRecord) -> None:  # pragma: no cover - GUI only
        msg = self.format(record)
        def append() -> None:
            self.widget.configure(state="normal")
            self.widget.insert(tk.END, msg + "\n")
            self.widget.see(tk.END)
            self.widget.configure(state="disabled")
        self.widget.after(0, append)


def _build_logger(text_widget: tk.Text, verbose: bool) -> logging.Logger:
    logger = logging.getLogger("checkin.gui")
    logger.handlers.clear()
    level = logging.DEBUG if verbose else logging.INFO
    logger.setLevel(level)

    handler = TextHandler(text_widget)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    return logger


class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Check-in Automation GUI")
        self.root.geometry("820x640")
        self.tray_icon = None

        # Main split: left for editor/log, right for preview+adb status
        main_pane = tk.PanedWindow(root, orient=tk.HORIZONTAL)
        main_pane.pack(fill="both", expand=True)

        left_frame = tk.Frame(main_pane)
        right_frame = tk.Frame(main_pane, width=320)
        main_pane.add(left_frame)
        main_pane.add(right_frame)

        # Left: Config path and controls
        path_frame = tk.Frame(left_frame)
        path_frame.pack(fill="x", padx=8, pady=6)
        tk.Label(path_frame, text="Config path:").pack(side="left")
        
        # Use absolute path for default config to avoid issues when running from different locations
        if getattr(sys, 'frozen', False):
            # If running as a bundle, look for config in the same folder as the EXE
            base_path = pathlib.Path(sys.executable).parent
        else:
            base_path = pathlib.Path(__file__).parent.parent
            
        default_config = base_path / "config" / "config.yaml"
        self.path_var = tk.StringVar(value=str(default_config.absolute()))
        
        self.path_entry = tk.Entry(path_frame, textvariable=self.path_var)
        self.path_entry.pack(side="left", fill="x", expand=True, padx=4)
        tk.Button(path_frame, text="Browse", command=self.browse_path).pack(side="left", padx=4)
        tk.Button(path_frame, text="Load", command=self.load_config_text).pack(side="left", padx=4)
        tk.Button(path_frame, text="Save", command=self.save_config_text).pack(side="left", padx=4)

        # Dry-run and run button
        options_frame = tk.Frame(left_frame)
        options_frame.pack(fill="x", padx=8, pady=2)
        self.dry_var = tk.BooleanVar(value=False)
        self.verbose_var = tk.BooleanVar(value=False)
        self.startup_var = tk.BooleanVar(value=self._is_startup_enabled())
        tk.Checkbutton(options_frame, text="Dry-run", variable=self.dry_var).pack(side="left", padx=4)
        tk.Checkbutton(options_frame, text="Verbose", variable=self.verbose_var).pack(side="left", padx=4)
        tk.Checkbutton(options_frame, text="Run at Startup", variable=self.startup_var, command=self._toggle_startup).pack(side="left", padx=4)
        tk.Button(options_frame, text="Exit Completely", command=self.exit_completely, fg="red").pack(side="right", padx=4)
        tk.Button(options_frame, text="Run workflow", command=self.run_workflow_async).pack(side="right", padx=4)

        # Config editor
        tk.Label(left_frame, text="Config editor:").pack(anchor="w", padx=8)
        self.config_text = scrolledtext.ScrolledText(left_frame, height=15)
        self.config_text.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.config_text.bind("<Key>", self._record_activity)

        # Logs
        tk.Label(left_frame, text="Logs:").pack(anchor="w", padx=8)
        self.log_text = scrolledtext.ScrolledText(left_frame, height=14, state="disabled", bg="#111", fg="#e6e6e6")
        self.log_text.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        # Right: ADB status and Preview
        adb_frame = tk.Frame(right_frame)
        adb_frame.pack(fill="x", padx=8, pady=4)
        tk.Label(adb_frame, text="ADB status:").pack(side="left")
        self.adb_status_var = tk.StringVar(value="Unknown")
        self.adb_status_label = tk.Label(adb_frame, textvariable=self.adb_status_var)
        self.adb_status_label.pack(side="left", padx=6)
        tk.Button(adb_frame, text="Get App", command=self.get_current_app_async).pack(side="right", padx=2)
        tk.Button(adb_frame, text="Refresh ADB", command=self.check_adb_status_async).pack(side="right", padx=2)
        # Schedule status (separate line)
        self.schedule_var = tk.StringVar(value="Schedule: disabled")
        self.next_run_var = tk.StringVar(value="Next: -")
        self.countdown_var = tk.StringVar(value="Countdown: -")
        self.unattended_var = tk.StringVar(value="Unattended: off")
        schedule_frame = tk.Frame(right_frame)
        schedule_frame.pack(fill="x", padx=8, pady=(4,2))
        tk.Label(schedule_frame, textvariable=self.schedule_var).pack(side="left")
        tk.Label(schedule_frame, textvariable=self.unattended_var, fg="blue").pack(side="right")
        next_frame = tk.Frame(right_frame)
        next_frame.pack(fill="x", padx=8, pady=(0,6))
        tk.Label(next_frame, textvariable=self.next_run_var).pack(side="left", padx=6)
        tk.Label(next_frame, textvariable=self.countdown_var).pack(side="left", padx=6)

        preview_controls = tk.Frame(right_frame)
        preview_controls.pack(fill="x", padx=8, pady=6)
        tk.Label(preview_controls, text="Live preview:").pack(side="left")
        tk.Button(preview_controls, text="Open folder", command=self.open_screenshots_folder).pack(side="right")
        # Live preview interval control
        tk.Label(preview_controls, text="Interval(ms):").pack(side="right")
        self.interval_var = tk.StringVar(value="500")
        tk.Entry(preview_controls, width=6, textvariable=self.interval_var).pack(side="right", padx=4)

        self.image_label = tk.Label(right_frame, bd=1, relief="sunken", width=40, height=12)
        self.image_label.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.image_label.bind("<Button-1>", self.on_image_click)
        
        self._photo_ref = None
        self._last_orig_size = (0, 0)  # Store (width, height) of original screen
        self._live_stop = threading.Event()
        self._live_thread: threading.Thread | None = None
        self._sched_stop = threading.Event()
        self._sched_thread: threading.Thread | None = None
        self._last_activity = time.time()
        self._is_unattended = False
        self._unattended_alert_sent = False

        self.logger = _build_logger(self.log_text, verbose=self.verbose_var.get())
        self.verbose_var.trace_add("write", self._update_logger_level)
        # start periodic countdown updater so the UI shows time to next run
        try:
            self.update_countdown()
        except Exception:
            pass
        # start unattended monitor
        try:
            self.monitor_unattended()
        except Exception:
            pass
        # start live preview automatically
        try:
            self.start_live()
        except Exception:
            pass
        # start periodic adb status check
        try:
            self.update_adb_status_periodic()
        except Exception:
            pass
        # start watchdog monitor
        try:
            self.ensure_watchdog_running()
        except Exception:
            pass

    def _record_activity(self, *args: object) -> None:
        self._last_activity = time.time()
        if self._is_unattended:
            self._is_unattended = False
            self._unattended_alert_sent = False
            self.unattended_var.set("Unattended: off")
            self.logger.info("Exited unattended mode due to activity")

    def _is_startup_enabled(self) -> bool:
        """Check if the application is set to run at startup in the registry."""
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        app_name = "CheckInAuto"
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ)
            value, _ = winreg.QueryValueEx(key, app_name)
            winreg.CloseKey(key)
            return True
        except FileNotFoundError:
            return False
        except Exception:
            return False

    def _toggle_startup(self) -> None:
        """Add or remove the application from the Windows startup registry."""
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        app_name = "CheckInAuto"
        enabled = self.startup_var.get()
        
        # Get the absolute path to the current executable
        if getattr(sys, 'frozen', False):
            exe_path = sys.executable
        else:
            exe_path = os.path.abspath(sys.argv[0])

        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_ALL_ACCESS)
            if enabled:
                winreg.SetValueEx(key, app_name, 0, winreg.REG_SZ, exe_path)
                self.logger.info("Enabled run at startup.")
            else:
                try:
                    winreg.DeleteValue(key, app_name)
                    self.logger.info("Disabled run at startup.")
                except FileNotFoundError:
                    pass
            winreg.CloseKey(key)
        except Exception as e:
            self.logger.error("Failed to toggle startup: %s", e)
            messagebox.showerror("Error", f"Failed to change startup setting: {e}")
            # Revert checkbox state
            self.startup_var.set(not enabled)

    def browse_path(self) -> None:
        self._record_activity()
        path = filedialog.askopenfilename(filetypes=[("YAML", "*.yaml *.yml"), ("All", "*.*")])
        if path:
            self.path_var.set(path)

    def load_config_text(self) -> None:
        self._record_activity()
        path = pathlib.Path(self.path_var.get())
        if not path.exists():
            messagebox.showerror("Error", f"Config not found: {path}")
            return
        content = path.read_text(encoding="utf-8")
        self.config_text.delete("1.0", tk.END)
        self.config_text.insert(tk.END, content)
        self.logger.info("Loaded config from %s", path)
        # apply preview defaults from config if present
        try:
            data = yaml.safe_load(content) or {}
            preview_cfg = data.get("preview", {}) or {}
            interval_default = preview_cfg.get("interval_ms", None)
            if interval_default is not None:
                try:
                    self.interval_var.set(str(int(interval_default)))
                except Exception:
                    pass
        except Exception:
            pass
        # refresh adb status
        try:
            self.check_adb_status_async()
        except Exception:
            pass
        # restart scheduler according to config
        try:
            self.stop_scheduler()
            cfg = load_config(self.path_var.get())
            if getattr(cfg, "schedule", None) and cfg.schedule.enabled:
                times_display = ", ".join(cfg.schedule.times)
                self.schedule_var.set(f"Schedule: enabled @ {times_display}")
                self.start_scheduler()
            else:
                self.schedule_var.set("Schedule: disabled")
                self.next_run_var.set("Next: -")
        except Exception:
            pass
    def save_config_text(self) -> None:
        self._record_activity()
        path = pathlib.Path(self.path_var.get())
        try:
            path.write_text(self.config_text.get("1.0", tk.END), encoding="utf-8")
        except Exception as exc:  # pragma: no cover - IO error
            messagebox.showerror("Error", f"Failed to save config: {exc}")
            return
        self.logger.info("Saved config to %s", path)
        
        try:
            self.check_adb_status_async()
        except Exception:
            pass
        # also restart scheduler on save
        try:
            self.stop_scheduler()
            cfg = load_config(self.path_var.get())
            if getattr(cfg, "schedule", None) and cfg.schedule.enabled:
                times_display = ", ".join(cfg.schedule.times)
                self.schedule_var.set(f"Schedule: enabled @ {times_display}")
                self.start_scheduler()
            else:
                self.schedule_var.set("Schedule: disabled")
                self.next_run_var.set("Next: -")
        except Exception:
            pass

    def _update_logger_level(self, *_: object) -> None:
        self.logger = _build_logger(self.log_text, verbose=self.verbose_var.get())

    def check_adb_status_async(self) -> None:
        thread = threading.Thread(target=self.check_adb_status, daemon=True)
        thread.start()

    def get_current_app_async(self) -> None:
        """Get current app package name in a background thread."""
        self._record_activity()
        def _task():
            try:
                serial = ""
                try:
                    cfg = load_config(self.path_var.get())
                    serial = cfg.device.serial or ""
                except Exception:
                    pass
                
                pkg = adb_client.adb_get_current_package(serial)
                self.logger.info("Current focused app: %s", pkg)
                # Also copy to clipboard
                if pkg and pkg != "Unknown":
                    self.root.clipboard_clear()
                    self.root.clipboard_append(pkg)
                    self.logger.info("Package name copied to clipboard.")
            except Exception as e:
                self.logger.error("Failed to get current app: %s", e)
        
        threading.Thread(target=_task, daemon=True).start()

    def update_adb_status_periodic(self) -> None:
        """Periodically refresh ADB status in the background."""
        try:
            self.check_adb_status_async()
        except Exception:
            pass
        finally:
            try:
                # Refresh every 5 seconds
                self.root.after(5000, self.update_adb_status_periodic)
            except Exception:
                pass

    def ensure_watchdog_running(self) -> None:
        """Check if Watchdog_CheckInAuto.exe is running, if not, start it."""
        def _check():
            watchdog_exe = "Watchdog_CheckInAuto.exe"
            try:
                # Check if running
                output = subprocess.check_output(
                    ['tasklist', '/FI', f'IMAGENAME eq {watchdog_exe}'], 
                    creationflags=_CREATE_NO_WINDOW, 
                    text=True
                )
                if watchdog_exe.lower() not in output.lower():
                    # Not running, try to start it
                    if getattr(sys, 'frozen', False):
                        base_dir = pathlib.Path(sys.executable).parent
                    else:
                        base_dir = pathlib.Path(__file__).parent.parent
                    
                    watchdog_path = base_dir / watchdog_exe
                    if watchdog_path.exists():
                        subprocess.Popen([str(watchdog_path)], cwd=str(base_dir), creationflags=_CREATE_NO_WINDOW)
            except Exception:
                pass
            finally:
                # Check again in 30 seconds
                try:
                    self.root.after(30000, self.ensure_watchdog_running)
                except Exception:
                    pass
        
        thread = threading.Thread(target=_check, daemon=True)
        thread.start()

    def check_adb_status(self) -> None:
        try:
            adb_client.adb_check_available()
        except Exception:
            self.adb_status_var.set("adb not found")
            return

        try:
            proc = subprocess.run(
                ["adb", "devices"],
                capture_output=True,
                text=True,
                timeout=5,
                creationflags=_CREATE_NO_WINDOW,
            )
            lines = proc.stdout.splitlines()
            online = [ln for ln in lines if "\tdevice" in ln]
            if online:
                self.adb_status_var.set(f"Online: {len(online)} device(s)")
            else:
                self.adb_status_var.set("No device")
        except Exception as exc:
            self.adb_status_var.set(f"Error: {exc}")

    def run_workflow_async(self) -> None:
        self._record_activity()
        thread = threading.Thread(target=self._run_workflow, daemon=True)
        thread.start()

    def start_live(self) -> None:
        if self._live_thread and self._live_thread.is_alive():
            return
        self._live_stop.clear()
        self._live_thread = threading.Thread(target=self._live_loop, daemon=True)
        self._live_thread.start()

    def stop_live(self) -> None:
        self._live_stop.set()
        if self._live_thread:
            self._live_thread.join(timeout=1)

    def _live_loop(self) -> None:
        # Periodically capture device screen and update preview
        while not self._live_stop.is_set():
            try:
                # try to get serial from config, fallback to empty
                serial = ""
                try:
                    cfg = load_config(self.path_var.get())
                    serial = cfg.device.serial or ""
                except Exception:
                    pass

                data = adb_client.adb_screencap_bytes(serial)
                if data and _HAS_PIL:
                    try:
                        img = Image.open(io.BytesIO(data))
                        self._last_orig_size = img.size  # Save original resolution
                        img.thumbnail((800, 400))
                        
                        def update(image_to_show=img):
                            try:
                                photo = ImageTk.PhotoImage(image_to_show)
                                self._photo_ref = photo
                                self.image_label.configure(image=photo)
                            except Exception as e:
                                self.logger.error("Update UI error: %s", e)
                        
                        self.root.after(0, update)
                    except Exception as img_err:
                        self.logger.error("Image processing error: %s", img_err)
                elif not _HAS_PIL:
                    self.logger.error("Pillow (PIL) not available for live preview")
                    break
                
                # sleep interval
                try:
                    interval = int(self.interval_var.get()) / 1000.0
                except Exception:
                    interval = 0.5
                # small sleep but responsive to stop
                slept = 0.0
                while slept < interval and not self._live_stop.is_set():
                    time.sleep(0.05)
                    slept += 0.05
            except Exception as exc:
                # log and continue
                self.logger.error("Live preview loop error: %s", exc)
                if self._is_unattended and not self._unattended_alert_sent:
                    try:
                        cfg = load_config(self.path_var.get())
                        self._send_unattended_alert(cfg, f"Live preview failed (ADB disconnected?): {exc}")
                        self._unattended_alert_sent = True
                    except Exception:
                        pass
                time.sleep(2)

    # Scheduler
    def start_scheduler(self) -> None:
        if self._sched_thread and self._sched_thread.is_alive():
            return
        self._sched_stop.clear()
        self._sched_thread = threading.Thread(target=self._scheduler_loop, daemon=True)
        self._sched_thread.start()

    def stop_scheduler(self) -> None:
        self._sched_stop.set()
        if self._sched_thread:
            self._sched_thread.join(timeout=1)

    def _seconds_to_next(self, hhmm: list[str] | str) -> float:
        # accept a single HH:MM string or a list of them; return seconds to nearest next occurrence
        now = datetime.datetime.now()
        times: list[str]
        if isinstance(hhmm, str):
            times = [hhmm]
        else:
            times = hhmm

        best = 24 * 3600
        for t in times:
            try:
                h, m = t.split(":")
                h = int(h); m = int(m)
            except Exception:
                continue
            today_target = now.replace(hour=h, minute=m, second=0, microsecond=0)
            if today_target <= now:
                today_target += datetime.timedelta(days=1)
            secs = (today_target - now).total_seconds()
            if secs < best:
                best = secs
        return best

    def _scheduler_loop(self) -> None:
        while not self._sched_stop.is_set():
            try:
                cfg = load_config(self.path_var.get())
                sched = getattr(cfg, "schedule", None)
                if not sched or not getattr(sched, "enabled", False):
                    self.schedule_var.set("Schedule: disabled")
                    self.next_run_var.set("Next: -")
                    return
                # sched.times is a list of HH:MM strings
                times_display = ", ".join(getattr(sched, "times", []))
                self.schedule_var.set(f"Schedule: enabled @ {times_display}")
                secs = self._seconds_to_next(getattr(sched, "times", []))
                next_dt = datetime.datetime.now() + datetime.timedelta(seconds=secs)
                self.next_run_var.set(f"Next: {next_dt.strftime('%Y-%m-%d %H:%M:%S')}")
                # wait until next run or stop event
                waited = 0.0
                while waited < secs and not self._sched_stop.is_set():
                    to_sleep = min(1.0, secs - waited)
                    time.sleep(to_sleep)
                    waited += to_sleep
                if self._sched_stop.is_set():
                    break
                # time to run
                self.logger.info("Scheduled run starting (%s)", times_display)
                try:
                    cfg = load_config(self.path_var.get())
                    run_workflow(
                        cfg,
                        dry_run=False,
                        logger=self.logger,
                        capture_gui_fn=self.capture_window_screenshot,
                    )
                    self.logger.info("Scheduled run finished")
                except Exception as exc:
                    self.logger.exception("Scheduled run failed: %s", exc)
                    if self._is_unattended:
                        try:
                            self._send_unattended_alert(cfg, f"Scheduled run failed: {exc}")
                        except Exception:
                            pass
                # small pause before computing next
                time.sleep(1)
            except Exception as exc:
                self.logger.exception("Scheduler loop error: %s", exc)
                time.sleep(5)

    def update_countdown(self) -> None:
        try:
            cfg = load_config(self.path_var.get())
            sched = getattr(cfg, "schedule", None)
            if not sched or not getattr(sched, "enabled", False):
                self.countdown_var.set("Countdown: -")
                self.next_run_var.set("Next: -")
            else:
                secs = self._seconds_to_next(getattr(sched, "times", []))
                # update next run time label
                next_dt = datetime.datetime.now() + datetime.timedelta(seconds=secs)
                self.next_run_var.set(f"Next: {next_dt.strftime('%Y-%m-%d %H:%M:%S')}")
                # format hh:mm:ss
                h = int(secs // 3600)
                m = int((secs % 3600) // 60)
                s = int(secs % 60)
                self.countdown_var.set(f"Countdown: {h:02d}:{m:02d}:{s:02d}")
        except Exception:
            self.countdown_var.set("Countdown: -")
        finally:
            # schedule next update in 1s
            try:
                self.root.after(1000, self.update_countdown)
            except Exception:
                pass

    def monitor_unattended(self) -> None:
        cfg = None
        try:
            cfg = load_config(self.path_var.get())
            unattended = getattr(cfg, "unattended", None)
            if unattended and unattended.enabled:
                idle_time = time.time() - self._last_activity
                threshold = unattended.idle_minutes * 60
                
                if not self._is_unattended:
                    if idle_time > threshold:
                        self._is_unattended = True
                        self.unattended_var.set("Unattended: ON")
                        self.logger.info("Entered unattended mode (idle for %d min)", unattended.idle_minutes)
                    else:
                        self.unattended_var.set("Unattended: Standby")
                
                if self._is_unattended:
                    # Check ADB status (refreshed by update_adb_status_periodic)
                    status = self.adb_status_var.get()
                    if "No device" in status or "not found" in status or "Error" in status:
                        if not self._unattended_alert_sent:
                            self.logger.error(f"Unattended Alert: {status}")
                            self._send_unattended_alert(cfg, f"ADB Status Error: {status}")
                            self._unattended_alert_sent = True
                    else:
                        # If it comes back online, reset alert flag so it can alert again if it drops
                        if self._unattended_alert_sent:
                            self.logger.info("Unattended: ADB reconnected")
                            self._unattended_alert_sent = False
            else:
                self.unattended_var.set("Unattended: off")
                self._is_unattended = False
        except Exception as exc:
            if self._is_unattended and not self._unattended_alert_sent:
                self.logger.error(f"Unattended Loop Error: {exc}")
                if cfg:
                    self._send_unattended_alert(cfg, f"Internal Loop Error: {exc}")
                    self._unattended_alert_sent = True
        finally:
            try:
                self.root.after(5000, self.monitor_unattended)
            except Exception:
                pass

    def _send_unattended_alert(self, cfg: AppConfig, reason: str) -> None:
        try:
            ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            alert_smtp = SMTPConfig(
                host=cfg.smtp.host,
                port=cfg.smtp.port,
                user=cfg.smtp.user,
                password=cfg.smtp.password,
                to=cfg.smtp.to,
                subject=f"[ALERT] Unattended Mode Error - {ts}",
                body=f"Unattended mode alert at {ts}:\n\nReason: {reason}\n\nPlease check the application status.",
            )
            # Send without attachment
            send_email(alert_smtp, None)
            self.logger.info("Unattended alert email sent to %s", cfg.smtp.to)
        except Exception as e:
            self.logger.error("Failed to send unattended alert email: %s", e)

    def exit_completely(self) -> None:
        """Create stop signal for watchdog and exit."""
        if not messagebox.askyesno("Confirm", "This will stop the watchdog and exit the application. Continue?"):
            return
        
        try:
            if getattr(sys, 'frozen', False):
                base_dir = pathlib.Path(sys.executable).parent
            else:
                base_dir = pathlib.Path(__file__).parent.parent
            
            stop_file = base_dir / "stop_watchdog.txt"
            stop_file.write_text("STOP", encoding="utf-8")
            self.logger.info("Stop signal created for watchdog.")
        except Exception as e:
            self.logger.error("Failed to create stop signal: %s", e)
        
        self.quit_app()

    def on_close(self) -> None:
        """Minimize to tray instead of closing."""
        if _HAS_PYSTRAY:
            self.root.withdraw()
            self.show_tray_icon()
        else:
            self.quit_app()

    def show_tray_icon(self) -> None:
        if self.tray_icon:
            return
        
        # Create a simple icon if PIL is available
        if _HAS_PIL:
            # Create a simple blue square with a white 'C' for Check-in
            image = Image.new('RGB', (64, 64), color=(73, 109, 137))
            # If you want to load from file:
            # try: image = Image.open("icon.png") except: pass
        else:
            self.quit_app()
            return

        menu = (
            item('Restore', self.restore_window),
            item('Exit', self.quit_app)
        )
        self.tray_icon = pystray.Icon("CheckInAuto", image, "Check-in Automation", menu)
        # Double click to restore
        self.tray_icon.run_detached()

    def restore_window(self, icon=None, item=None) -> None:
        if self.tray_icon:
            self.tray_icon.stop()
            self.tray_icon = None
        
        def _restore():
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        
        self.root.after(0, _restore)

    def quit_app(self, icon=None, item=None) -> None:
        """Cleanup and destroy root."""
        if self.tray_icon:
            self.tray_icon.stop()
        
        def _cleanup():
            try:
                self.stop_live()
            except Exception:
                pass
            try:
                self.stop_scheduler()
            except Exception:
                pass
            self.root.destroy()
            # Force exit if necessary
            os._exit(0)

        self.root.after(0, _cleanup)

    def _run_workflow(self) -> None:
        path = pathlib.Path(self.path_var.get())
        try:
            cfg = load_config(path)
        except ConfigError as exc:
            self.logger.error("Config error: %s", exc)
            return
        except Exception as exc:  # pragma: no cover - defensive
            self.logger.exception("Failed to load config: %s", exc)
            return

        try:
            self.logger.info("Starting workflow (dry_run=%s)", self.dry_var.get())
            run_workflow(
                cfg,
                dry_run=self.dry_var.get(),
                logger=self.logger,
                capture_gui_fn=self.capture_window_screenshot,
            )
            self.logger.info("Workflow finished")
        except Exception as exc:  # pragma: no cover - runtime safety
            self.logger.exception("Workflow failed: %s", exc)
            if self._is_unattended:
                try:
                    self._send_unattended_alert(cfg, f"Manual workflow failed: {exc}")
                except Exception:
                    pass

    def open_screenshots_folder(self) -> None:
        # open the directory containing screenshots
        cfg_path = pathlib.Path(self.path_var.get())
        try:
            data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
            shot = data.get("screenshot", {}).get("path", "screenshots")
        except Exception:
            shot = "screenshots"
        folder = pathlib.Path(shot).parent if pathlib.Path(shot).suffix else pathlib.Path(shot)
        if not folder.exists():
            messagebox.showinfo("Info", f"Folder not found: {folder}")
            return
        webbrowser.open(str(folder.resolve()))

    def on_image_click(self, event: tk.Event) -> None:
        """Handle click on preview image to show device coordinates."""
        self._record_activity()
        if not self._photo_ref or self._last_orig_size == (0, 0):
            return

        # Get label dimensions
        lw = self.image_label.winfo_width()
        lh = self.image_label.winfo_height()
        
        # Get image dimensions as displayed (after thumbnail)
        iw = self._photo_ref.width()
        ih = self._photo_ref.height()
        
        # Calculate image offset within label (center alignment)
        ox = (lw - iw) / 2
        oy = (lh - ih) / 2
        
        # Click relative to image top-left
        ix = event.x - ox
        iy = event.y - oy
        
        if 0 <= ix <= iw and 0 <= iy <= ih:
            # Scale back to original resolution
            orig_w, orig_h = self._last_orig_size
            rx = int(ix * orig_w / iw)
            ry = int(iy * orig_h / ih)
            
            self.logger.info("Clicked coordinates: [ %d, %d ] (Device resolution: %dx%d)", rx, ry, orig_w, orig_h)
            # Also copy to clipboard for convenience
            self.root.clipboard_clear()
            self.root.clipboard_append(f"{rx}, {ry}")
            messagebox.showinfo("Coordinates", f"Device Coordinates: {rx}, {ry}\n(Copied to clipboard)")

    def capture_window_screenshot(self, out_path: pathlib.Path) -> None:
        """Capture the GUI window area and save to out_path.

        Raises if ImageGrab not available.
        """
        if not _HAS_IMAGEGRAB:
            raise RuntimeError("ImageGrab not available")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        # ensure geometry and rendering are up-to-date
        try:
            self.root.update()
        except Exception:
            try:
                self.root.update_idletasks()
            except Exception:
                pass

        x = self.root.winfo_rootx()
        y = self.root.winfo_rooty()
        w = self.root.winfo_width()
        h = self.root.winfo_height()

        # Grab full screen then crop using scaling factor to handle DPI
        img = ImageGrab.grab()
        try:
            screen_w = self.root.winfo_screenwidth()
            screen_h = self.root.winfo_screenheight()
            scale_x = img.width / float(screen_w) if screen_w else 1.0
            scale_y = img.height / float(screen_h) if screen_h else 1.0
        except Exception:
            scale_x = scale_y = 1.0

        left = int(x * scale_x)
        top = int(y * scale_y)
        right = int((x + w) * scale_x)
        bottom = int((y + h) * scale_y)

        # ensure bounds are within the image
        left = max(0, min(left, img.width - 1))
        top = max(0, min(top, img.height - 1))
        right = max(left + 1, min(right, img.width))
        bottom = max(top + 1, min(bottom, img.height))

        cropped = img.crop((left, top, right, bottom))
        cropped.save(out_path)


def main() -> None:  # pragma: no cover - GUI entry
    root = tk.Tk()
    app = App(root)
    try:
        app.load_config_text()
    except Exception:
        pass
    # initial adb status check
    try:
        app.check_adb_status_async()
    except Exception:
        pass
    
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()


if __name__ == "__main__":  # pragma: no cover - module run
    main()
