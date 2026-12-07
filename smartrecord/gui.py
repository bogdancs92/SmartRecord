"""SmartRecord window: schedule meetings, start/stop recordings, check the setup."""
from __future__ import annotations

import ctypes
import json
import logging
import os
import subprocess
import threading
import tkinter as tk
from datetime import datetime, timedelta
from pathlib import Path
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from . import __version__, config, links, scheduler, winutil

log = logging.getLogger(__name__)
REPEAT_KEYS = {label: key for key, label in scheduler.REPEATS.items()}
ICON = Path(__file__).with_name("smartrecord.ico")


def launch(*args: str) -> None:
    """Runs `smartrecord <args>` in the background; it keeps going if this window is closed."""
    scheduler.launch(*args)


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"SmartRecord {__version__}")  # tray.py finds this window by its title: keep the format
        if ICON.exists():
            self.iconbitmap(default=str(ICON))  # also used by the "setup check" window
        self.ui_scale = self.winfo_fpixels("1i") / 96  # 1.25 on a display scaled to 125 %
        self.geometry(f"{self.px(900)}x{self.px(580)}")
        self.minsize(self.px(780), self.px(500))
        style = ttk.Style(self)
        try:
            style.theme_use("vista")
        except tk.TclError:
            pass
        style.configure("Treeview", rowheight=self.px(22))
        self.cfg = config.load_config()
        self.meetings: dict[str, config.Meeting] = {}
        self._build_form()
        self._build_list()
        self._build_status()
        self.refresh()
        self.after(300, self._poll_status)
        self._repaired: list[tuple[list[str], list[str]]] = []
        threading.Thread(target=self._repair_schedule, daemon=True).start()
        self.after(500, self._show_repair_result)

    def px(self, pixels: int) -> int:
        return round(pixels * self.ui_scale)

    # -- layout -----------------------------------------------------------------
    def _build_form(self) -> None:
        box = ttk.LabelFrame(self, text=" New meeting ", padding=10)
        box.pack(fill="x", padx=12, pady=(12, 6))
        box.columnconfigure(1, weight=1)
        self.link_var, self.title_var = tk.StringVar(), tk.StringVar()
        ttk.Label(box, text="Link").grid(row=0, column=0, sticky="w", padx=(0, 8))
        link_entry = ttk.Entry(box, textvariable=self.link_var)
        link_entry.grid(row=0, column=1, sticky="ew", pady=3)
        link_entry.focus_set()
        ttk.Label(box, text="Title").grid(row=1, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(box, textvariable=self.title_var).grid(row=1, column=1, sticky="ew", pady=3)

        start = (datetime.now() + timedelta(minutes=30)).replace(second=0, microsecond=0)
        start = start.replace(minute=0 if start.minute < 30 else 30)
        self.date_var = tk.StringVar(value=f"{start:%Y-%m-%d}")
        self.time_var = tk.StringVar(value=f"{start:%H:%M}")
        self.repeat_var = tk.StringVar(value=scheduler.REPEATS["once"])
        row = ttk.Frame(box)
        row.grid(row=2, column=1, sticky="ew", pady=(6, 0))
        ttk.Label(box, text="When").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=(6, 0))
        ttk.Entry(row, textvariable=self.date_var, width=12).pack(side="left")
        ttk.Entry(row, textvariable=self.time_var, width=7).pack(side="left", padx=(6, 0))
        ttk.Label(row, text="(YYYY-MM-DD  HH:MM)", foreground="gray").pack(side="left", padx=6)
        ttk.Combobox(row, textvariable=self.repeat_var, values=list(REPEAT_KEYS), state="readonly",
                     width=14).pack(side="left", padx=(12, 0))

        # How long without sound ends the recording. It starts at the general setting (config.json) and
        # applies to this recording or meeting only.
        self.silence_var = tk.StringVar(value=f"{self._default_silence():g}")
        row = ttk.Frame(box)
        row.grid(row=3, column=1, sticky="ew", pady=(6, 0))
        ttk.Label(box, text="Stop after").grid(row=3, column=0, sticky="w", padx=(0, 8), pady=(6, 0))
        # The buttons are packed first so that they are never the ones cut off in a narrow window.
        ttk.Button(row, text="Join & record now", command=self.record_link_now).pack(side="right")
        ttk.Button(row, text="Schedule", command=self.schedule).pack(side="right", padx=6)
        ttk.Spinbox(row, from_=1, to=180, increment=1, width=5, textvariable=self.silence_var).pack(side="left")
        ttk.Label(row, text="min without sound").pack(side="left", padx=(6, 0))
        ttk.Label(row, text="(for this recording or meeting)", foreground="gray").pack(side="left", padx=6)

    def _build_list(self) -> None:
        box = ttk.LabelFrame(self, text=" Scheduled meetings ", padding=10)
        box.pack(fill="both", expand=True, padx=12, pady=6)
        columns = {"title": ("Title", 200), "next": ("Next start", 150), "repeat": ("Repeat", 100),
                   "silence": ("Stop after", 90), "link": ("Link", 320)}
        self.tree = ttk.Treeview(box, columns=list(columns), show="headings", height=8, selectmode="browse")
        for key, (label, width) in columns.items():
            self.tree.heading(key, text=label)
            self.tree.column(key, width=self.px(width), stretch=key == "link")
        scroll = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        buttons = ttk.Frame(box)
        buttons.pack(side="bottom", fill="x", pady=(8, 0))
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="left", fill="y")
        ttk.Button(buttons, text="Record selected now", command=self.record_selected_now).pack(side="left")
        ttk.Button(buttons, text="Remove selected", command=self.remove_selected).pack(side="left", padx=6)
        ttk.Button(buttons, text="Repair schedule", command=self.repair).pack(side="right")

    def _build_status(self) -> None:
        bar = ttk.Frame(self, padding=(12, 4, 12, 12))
        bar.pack(fill="x")
        self.status_var = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.status_var, font=("Segoe UI", 10, "bold")).pack(side="left")
        for text, action in (("Settings", self.open_settings), ("Check setup", self.check_setup),
                             ("Logs", self.open_logs), ("Recordings", self.open_recordings)):
            ttk.Button(bar, text=text, command=action).pack(side="right", padx=(6, 0))
        self.stop_button = ttk.Button(bar, text="Stop recording", command=self.stop_session, state="disabled")
        self.stop_button.pack(side="right", padx=(6, 0))

    # -- data -------------------------------------------------------------------
    def refresh(self) -> None:
        self.tree.delete(*self.tree.get_children())
        meetings = config.load_meetings()
        self.meetings = {m.id: m for m in meetings}
        for m in sorted(meetings, key=lambda m: scheduler.next_start(m) or datetime.max):
            upcoming = scheduler.next_start(m)
            when = f"{upcoming:%a %Y-%m-%d %H:%M}" if upcoming else "(past)"
            silence = m.split_after_silence_minutes
            silence = self._default_silence() if silence is None else silence
            self.tree.insert("", "end", iid=m.id, values=(m.title, when, scheduler.REPEATS[m.repeat],
                                                          f"{silence:g} min", links.redact(m.link)))

    def _repair_schedule(self) -> None:
        """At start-up: register again the meetings whose Windows task is missing or starts another copy of
        SmartRecord (after a reinstall or a move). Background thread: no tkinter calls here."""
        try:
            self._repaired.append(scheduler.repair(self.cfg))
        except Exception:  # noqa: BLE001 - never get in the way of the window; "Repair schedule" shows details
            log.exception("Could not check the Task Scheduler entries")
            self._repaired.append(([], []))

    def _show_repair_result(self, tries: int = 0) -> None:
        if not self._repaired:
            if tries < 120:  # the check takes a few seconds; stop waiting after a minute
                self.after(500, self._show_repair_result, tries + 1)
            return
        fixed, problems = self._repaired.pop()
        if fixed:
            messagebox.showinfo(
                "SmartRecord",
                "These meetings were not registered with Windows any more (after a reinstall, or because "
                "SmartRecord was moved). They are registered again:\n\n" + "\n".join(f"  • {t}" for t in fixed),
                parent=self,
            )
        if problems:
            messagebox.showerror("SmartRecord", "Could not register:\n\n" + "\n".join(problems), parent=self)

    def _selected(self) -> config.Meeting | None:
        selection = self.tree.selection()
        if not selection:
            messagebox.showinfo("SmartRecord", "Select a meeting in the list first.", parent=self)
            return None
        return self.meetings.get(selection[0])

    def _poll_status(self) -> None:
        if winutil.session_running():
            text = "● Recording session running"
            try:
                status = json.loads(config.STATUS_FILE.read_text(encoding="utf-8"))
                since = datetime.fromtimestamp(status["since"]).strftime("%H:%M")
                text = f"● {status['title']}: {status['state']} (since {since})"
            except (OSError, ValueError, KeyError):
                pass
            self.status_var.set(text)
            self.stop_button.configure(state="normal")
        else:
            upcoming = [(scheduler.next_start(m), m) for m in self.meetings.values()]
            upcoming = sorted((when, m.title) for when, m in upcoming if when)
            self.status_var.set(f"Idle. Next: {upcoming[0][1]} on {upcoming[0][0]:%a %d %b %H:%M}"
                                if upcoming else "Idle. Nothing scheduled.")
            self.stop_button.configure(state="disabled")
        self.after(2000, self._poll_status)

    # -- actions ----------------------------------------------------------------
    def _link_and_title(self) -> tuple[str, str] | None:
        link, title = self.link_var.get().strip(), self.title_var.get().strip()
        if not link:
            messagebox.showwarning("SmartRecord", "Paste the meeting link first.", parent=self)
            return None
        return link, title or "Meeting"

    def _default_silence(self) -> float:
        """Minutes without sound after which a recording stops, as set in config.json."""
        return float(self.cfg["split_after_silence_minutes"])

    def _silence_minutes(self) -> float | None:
        """The "Stop after" value, or None (after telling the user) when it is not a valid number of minutes."""
        try:
            return config.parse_minutes(self.silence_var.get())
        except ValueError as exc:
            messagebox.showwarning("SmartRecord", str(exc), parent=self)
            return None

    def _warn_about(self, link: str) -> None:
        note = links.resolve(link, self.cfg).note
        if note:
            messagebox.showwarning("SmartRecord", note, parent=self)

    def schedule(self) -> None:
        self.cfg = config.load_config()
        values = self._link_and_title()
        if not values:
            return
        silence = self._silence_minutes()
        if silence is None:
            return
        try:
            start = scheduler.parse_when(f"{self.date_var.get()} {self.time_var.get()}")
            # A value equal to the general setting is not stored: that meeting keeps following config.json.
            own_silence = None if silence == self._default_silence() else silence
            meeting = scheduler.add_meeting(values[0], values[1], start, REPEAT_KEYS[self.repeat_var.get()],
                                            self.cfg, own_silence)
        except (ValueError, scheduler.SchedulerError) as exc:
            messagebox.showerror("SmartRecord", str(exc), parent=self)
            return
        self.refresh()
        self.link_var.set("")
        self.title_var.set("")
        self.silence_var.set(f"{self._default_silence():g}")  # the next meeting starts from the default again
        messagebox.showinfo(
            "SmartRecord",
            f"'{meeting.title}' is scheduled for {start:%A %d %B %Y at %H:%M}.\n\n"
            f"SmartRecord will join {self.cfg['join_early_minutes']:g} minutes early and record while "
            f"people talk. The recording is saved and stopped after {silence:g} minutes without sound. "
            "This window does not need to stay open.",
            parent=self,
        )
        self._warn_about(meeting.link)

    def record_link_now(self) -> None:
        values = self._link_and_title()
        silence = self._silence_minutes() if values else None
        if values and silence is not None:
            self._warn_about(values[0])
            launch("record", values[0], "--title", values[1], "--silence", f"{silence:g}")
            self.status_var.set("● Starting...")

    def record_selected_now(self) -> None:
        meeting = self._selected()
        if meeting:
            launch("join", meeting.id)
            self.status_var.set("● Starting...")

    def remove_selected(self) -> None:
        meeting = self._selected()
        if meeting and messagebox.askyesno("SmartRecord", f"Remove '{meeting.title}'?", parent=self):
            scheduler.remove_meeting(meeting.id)
            self.refresh()

    def repair(self) -> None:
        problems = scheduler.sync(config.load_config())
        if problems:
            messagebox.showerror("SmartRecord", "\n".join(problems), parent=self)
        else:
            messagebox.showinfo("SmartRecord", "All meetings are registered in the Task Scheduler.", parent=self)

    def stop_session(self) -> None:
        if messagebox.askyesno("SmartRecord", "Stop the recording now? (You stay in the meeting.)", parent=self):
            winutil.request_stop()
            self.status_var.set("● Stopping, saving the file...")

    def open_recordings(self) -> None:
        folder = config.recordings_dir(config.load_config())
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(folder)  # noqa: S606

    def open_logs(self) -> None:
        config.LOG_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(config.LOG_DIR)  # noqa: S606

    def open_settings(self) -> None:
        config.load_config()  # makes sure the file exists with every setting
        subprocess.Popen(["notepad.exe", str(config.CONFIG_FILE)])

    def check_setup(self) -> None:
        window = tk.Toplevel(self)
        window.title("SmartRecord - setup check")
        window.geometry("820x460")
        text = ScrolledText(window, wrap="word", font=("Consolas", 10))
        text.pack(fill="both", expand=True, padx=8, pady=8)
        text.insert("end", "Checking... (takes a few seconds)\n")

        result: list[str] = []

        def work() -> None:  # background thread: no tkinter calls here
            import comtypes

            from .doctor import format_report, run_checks

            comtypes.CoInitializeEx(comtypes.COINIT_APARTMENTTHREADED)
            try:
                result.append(format_report(run_checks(config.load_config())))
            except Exception as exc:  # noqa: BLE001
                result.append(f"The check failed: {exc}")
            finally:
                comtypes.CoUninitialize()

        def show_when_done() -> None:
            if not window.winfo_exists():  # closed before the check finished
                return
            if not result:
                self.after(200, show_when_done)
                return
            text.delete("1.0", "end")
            text.insert("end", result[0])

        threading.Thread(target=work, daemon=True).start()
        show_when_done()


def run() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # crisp text on scaled displays
    except (AttributeError, OSError):
        pass
    App().mainloop()
