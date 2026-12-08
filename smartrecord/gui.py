"""SmartRecord window: schedule meetings, start/stop recordings, check the setup, and share the meeting list."""
from __future__ import annotations

import ctypes
import functools
import json
import logging
import math
import os
import queue
import subprocess
import threading
import tkinter as tk
from datetime import datetime, timedelta
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from . import __version__, browser, config, links, scheduler, winutil

log = logging.getLogger(__name__)
REPEAT_KEYS = {label: key for key, label in scheduler.REPEATS.items()}
ICON = Path(__file__).with_name("smartrecord.ico")
ERRORS = (ValueError, scheduler.SchedulerError, config.ListError)  # shown to the user as they are
CHECK_EVERY_MS = 60_000  # the window looks at the meeting list every minute
# The dot in front of each meeting: has the computer it is assigned to got it?
DOT_COLORS = {"received": "#2e9e4f", "waiting": "#f08c00", "done": "#a0a4a8", "unknown": "#a0a4a8"}
# The dot in front of each computer: what it is doing now. Red and amber are the colours of the icon next to the clock.
ACTIVITY_COLORS = {"recording": "#e5383b", "waiting": "#ffb020", "stale": "#a0a4a8", "idle": "#a0a4a8",
                   "unknown": "#a0a4a8"}
# How a meeting is opened (setting "meeting_browser"): the value, what the user reads, and what it means.
BROWSER_CHOICES = (
    (browser.DEFAULT, "As before",
     "Zoom and Teams links open in their app, other links in your usual browser."),
    (browser.CHROME, "Google Chrome, as a new user who is not signed in",
     "A new empty Chrome profile (deleted afterwards), full screen with no bars. A Zoom link opens in Zoom's web "
     "page. Joining may need a click: your name, then Join."),
    (browser.INAPP, "SmartRecord's own browser",
     "A browser window inside SmartRecord (it uses the Microsoft Edge engine), not signed in, full screen with no "
     "bars. Nothing else to install. Joining may need a click: your name, then Join."),
)


def launch(*args: str) -> None:
    """Runs `smartrecord <args>` in the background; it keeps going if this window is closed."""
    scheduler.launch(*args)


def when_text(meeting: config.Meeting) -> str:
    upcoming = scheduler.next_start(meeting)
    return f"{upcoming:%a %Y-%m-%d %H:%M}" if upcoming else "(past)"


def _start_list_from(old_cfg: dict, new_cfg: dict) -> int:
    try:
        return config.start_list_from(old_cfg, new_cfg)
    except config.ListError as exc:
        raise config.ListError("The meeting list cannot be put in that file, so the setting is not changed:\n\n"
                               f"{exc}") from None


def keep_on_desktop(window: tk.Tk) -> None:
    """Puts the whole window on the desktop: inside the desktop area of its screen, which is the screen without the
    taskbar. Some PCs open it with its bottom (the buttons) under the taskbar. A window bigger than that area is made
    smaller, and its minimum size with it."""
    window.update_idletasks()  # the window is on the screen, placed by Windows
    frame = int(window.wm_frame(), 16)  # the outer window: with the title bar and the borders
    area = winutil.work_area(frame)
    if area is None:
        return
    left, top, right, bottom = area
    x0, y0, x1, y1 = winutil.window_rect(frame)
    border_w = (x1 - x0) - window.winfo_width()  # the title bar and the borders are not part of the size
    border_h = (y1 - y0) - window.winfo_height()
    max_w, max_h = right - left - border_w, bottom - top - border_h
    min_w, min_h = window.minsize()
    width, height = min(window.winfo_width(), max_w), min(window.winfo_height(), max_h)
    window.minsize(min(min_w, max_w), min(min_h, max_h))
    x = min(max(x0, left), right - width - border_w)
    y = min(max(y0, top), bottom - height - border_h)
    window.geometry(f"{width}x{height}+{x}+{y}")


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"SmartRecord {__version__}")  # tray.py finds this window by its title: keep the format
        if ICON.exists():
            self.iconbitmap(default=str(ICON))  # also used by the other windows
        self.ui_scale = self.winfo_fpixels("1i") / 96  # 1.25 on a display scaled to 125 %
        self.geometry(f"{self.px(1100)}x{self.px(680)}")
        self.minsize(self.px(940), self.px(580))
        style = ttk.Style(self)
        try:
            style.theme_use("vista")
        except tk.TclError:
            pass
        style.configure("Treeview", rowheight=self.px(22))
        self.cfg = config.load_config()
        self.me = config.computer_name()
        self.meetings: dict[str, config.Meeting] = {}  # what the list shows, by id
        self.list_problem = ""  # what is wrong with the meeting list right now ("" = nothing)
        self._checking = False  # a look at the meeting list is queued or running
        self._dots = {state: self._make_dot(color) for state, color in DOT_COLORS.items()}
        self._activity_dots = {kind: self._make_dot(color) for kind, color in ACTIVITY_COLORS.items()}
        self._build_form()
        self._build_status()  # before the list: if the window is short, the list gives way, not the buttons below
        self._build_list()
        keep_on_desktop(self)
        # Jobs that touch the meeting list or Task Scheduler (both can be slow) run one after another in one
        # background thread. The window only draws what they report back, from its own thread.
        self._jobs: queue.Queue = queue.Queue()
        self._to_window: queue.Queue = queue.Queue()
        threading.Thread(target=self._work_in_background, daemon=True).start()
        self._run_window_callbacks()
        self.after(300, self._poll_status)
        self.refresh()  # the list as it is, at once; then the look at it (which can be slow)
        self.check_list()
        self.after(CHECK_EVERY_MS, self._every_minute)

    def px(self, pixels: int) -> int:
        return round(pixels * self.ui_scale)

    def _make_dot(self, color: str) -> tk.PhotoImage:
        size = self.px(14)
        image = tk.PhotoImage(width=size, height=size)
        radius = size / 2
        for y in range(size):
            half = math.sqrt(max(radius * radius - (y + 0.5 - radius) ** 2, 0))
            left, right = round(radius - half), round(radius + half)
            if right > left:
                image.put(color, to=(left, y, right, y + 1))
        return image

    # -- background jobs ----------------------------------------------------------------------------
    def in_background(self, job, then=None, on_error=None) -> None:
        """Queues job() for the background thread. Afterwards then(result) runs in the window's thread. An error
        raised by the job is passed to on_error(text), or shown to the user (ERRORS) or logged (anything else)."""
        self._jobs.put((job, then, on_error or self._show_error))

    def _work_in_background(self) -> None:  # no tkinter calls here
        while True:
            job, then, on_error = self._jobs.get()
            try:
                result = job()
            except ERRORS as exc:
                self._to_window.put(functools.partial(on_error, str(exc)))
            except Exception:  # noqa: BLE001 - the window keeps working whatever goes wrong here
                log.exception("Unexpected error")
                self._to_window.put(functools.partial(on_error, "Unexpected error (see the logs)."))
            else:
                if then is not None:
                    self._to_window.put(functools.partial(then, result))
            finally:
                self._jobs.task_done()

    def _run_window_callbacks(self) -> None:  # every 100 ms, in the window's thread
        while True:
            try:
                callback = self._to_window.get_nowait()
            except queue.Empty:
                break
            try:
                callback()
            except Exception:  # noqa: BLE001 - one failing update must not stop the others
                log.exception("Could not update the window")
        self.after(100, self._run_window_callbacks)

    def _show_error(self, text: str) -> None:
        messagebox.showerror("SmartRecord", text, parent=self)

    # -- layout -------------------------------------------------------------------------------------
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
        ttk.Label(row, text="Recorded by").pack(side="left", padx=(18, 6))
        self.computer_var = tk.StringVar(value=self.me)  # the computer that records the new meeting
        self.computer_box = ttk.Combobox(row, textvariable=self.computer_var, values=[self.me], state="readonly",
                                         width=18)
        self.computer_box.pack(side="left")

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
        # What the computer does once a recording is saved. The box is kept in config.WHEN_DONE_FILE: the recording
        # session reads it when it saves, then clears it. The box follows the file (see _follow_when_done_file).
        self.when_done_var = tk.StringVar(value=config.read_when_done())
        self.when_done_box = ttk.Combobox(row, textvariable=self.when_done_var, width=12, state="readonly",
                                          values=list(config.WHEN_DONE_CHOICES))
        self.when_done_box.pack(side="left", padx=(12, 0))
        self.when_done_box.bind("<<ComboboxSelected>>", self._on_when_done_chosen)
        self.when_done_label = tk.StringVar()
        ttk.Label(row, textvariable=self.when_done_label, foreground="gray").pack(side="left", padx=(6, 0))
        self._show_when_done()

    def _on_when_done_chosen(self, _event=None) -> None:
        """The box was changed: the choice goes into the file that the recording session reads when it saves."""
        try:
            config.write_when_done(self.when_done_var.get())
        except OSError as exc:
            log.warning("Could not keep the choice of what to do when done: %s", exc)
        self._show_when_done()

    def _show_when_done(self) -> None:
        choice = self.when_done_var.get()
        if choice == "nothing":
            text = "(what the computer does once a recording is saved; the choice is cleared after that)"
        else:
            text = f"the computer will {choice} once a recording is saved; the choice is cleared after that"
        self.when_done_label.set(text)

    def _follow_when_done_file(self) -> None:
        """A recording session clears the choice once it has done it: the box then shows nothing too."""
        choice = config.read_when_done()
        if choice != self.when_done_var.get():
            self.when_done_var.set(choice)
            self._show_when_done()

    def _build_list(self) -> None:
        box = ttk.LabelFrame(self, text=" Scheduled meetings ", padding=10)
        box.pack(fill="both", expand=True, padx=12, pady=6)
        columns = {"title": ("Title", 160), "next": ("Next start", 130), "repeat": ("Repeat", 85),
                   "silence": ("Stop after", 75), "computer": ("Recorded by", 110), "status": ("Status", 230),
                   "link": ("Link", 200)}
        self.shared_var, self.news_var = tk.StringVar(), tk.StringVar()
        ttk.Label(box, textvariable=self.shared_var, foreground="gray").pack(side="top", anchor="w", pady=(0, 6))
        buttons = ttk.Frame(box)
        buttons.pack(side="bottom", fill="x", pady=(8, 0))
        change = ttk.Frame(box)
        change.pack(side="bottom", fill="x", pady=(8, 0))
        # The computers that use the list, each with what it is doing now (the dot: red = recording, amber = waiting
        # for the start). One row each, up to six; more are reached with the mouse wheel.
        self.computer_tree = ttk.Treeview(box, columns=("doing",), show="tree headings", height=1, selectmode="none")
        self.computer_tree.heading("#0", text="Computers using this list", anchor="w")
        self.computer_tree.heading("doing", text="Right now", anchor="w")
        self.computer_tree.column("#0", width=self.px(230), minwidth=self.px(230), stretch=False)
        self.computer_tree.column("doing", stretch=True)
        self.computer_tree.pack(side="bottom", fill="x", pady=(6, 0))
        ttk.Label(box, textvariable=self.news_var, foreground="#b45f06").pack(side="bottom", anchor="w", pady=(6, 0))
        self.tree = ttk.Treeview(box, columns=list(columns), show="tree headings", height=7, selectmode="browse")
        self.tree.heading("#0", text="")
        self.tree.column("#0", width=self.px(30), minwidth=self.px(30), stretch=False)
        for key, (label, width) in columns.items():
            self.tree.heading(key, text=label)
            self.tree.column(key, width=self.px(width), stretch=key == "link")
        scroll = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="left", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        ttk.Label(change, text="Selected meeting is recorded by").pack(side="left")
        self.assign_var = tk.StringVar()
        self.assign_box = ttk.Combobox(change, textvariable=self.assign_var, values=[self.me], state="readonly",
                                       width=20)
        self.assign_box.pack(side="left", padx=6)
        ttk.Button(change, text="Change", command=self.assign_selected).pack(side="left")
        ttk.Label(change, text="(orange: that computer does not have it yet; green: it has it)",
                  foreground="gray").pack(side="left", padx=10)
        ttk.Button(buttons, text="Record selected now (this PC)", command=self.record_selected_now).pack(side="left")
        ttk.Button(buttons, text="Remove selected", command=self.remove_selected).pack(side="left", padx=(6, 0))
        ttk.Button(buttons, text="Repair schedule", command=self.repair).pack(side="right")
        ttk.Button(buttons, text="Refresh", command=self.check_list).pack(side="right", padx=(0, 6))

    def _build_status(self) -> None:
        bar = ttk.Frame(self, padding=(12, 4, 12, 12))
        bar.pack(side="bottom", fill="x")
        self.status_var = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.status_var, font=("Segoe UI", 10, "bold")).pack(side="left")
        for text, action in (("Settings", self.open_settings), ("Check setup", self.check_setup),
                             ("Logs", self.open_logs), ("Recordings", self.open_recordings)):
            ttk.Button(bar, text=text, command=action).pack(side="right", padx=(6, 0))
        self.stop_button = ttk.Button(bar, text="Stop recording", command=self.stop_session, state="disabled")
        self.stop_button.pack(side="right", padx=(6, 0))

    # -- the list -----------------------------------------------------------------------------------
    def refresh(self) -> None:
        """Redraws the list from the meeting list file as it is now (read in the background)."""
        self.in_background(functools.partial(scheduler.view, self.cfg), self._show)

    def _show(self, shown: scheduler.View) -> None:
        self.list_problem = shown.problem
        self.meetings = {m.id: m for m in shown.meetings}
        selected, top = self.tree.selection(), self.tree.yview()[0]
        self.tree.delete(*self.tree.get_children())
        for m in sorted(shown.meetings, key=lambda m: scheduler.next_start(m) or datetime.max):
            silence = m.split_after_silence_minutes
            silence = self._default_silence() if silence is None else silence
            state, text = shown.state(m)
            self.tree.insert("", "end", iid=m.id, image=self._dots[state], values=(
                m.title, when_text(m), scheduler.REPEATS[m.repeat], f"{silence:g} min", m.computer or "-", text,
                links.redact(m.link)))
        still = [iid for iid in selected if self.tree.exists(iid)]
        if still:
            self.tree.selection_set(still)
        self.tree.yview_moveto(top)
        names = sorted(set(shown.computers) | {self.me}, key=str.casefold)
        for box, variable in ((self.computer_box, self.computer_var), (self.assign_box, self.assign_var)):
            box.configure(values=names)
            if variable.get() not in names:
                variable.set(self.me)
        self._on_select()
        self._show_location(shown)

    def _on_select(self, _event=None) -> None:
        """Shows the computer the selected meeting is assigned to, ready to be changed."""
        meeting = self.meetings.get(self.tree.selection()[0]) if self.tree.selection() else None
        if meeting is not None and meeting.computer:
            self.assign_var.set(meeting.computer)

    def _show_location(self, shown: scheduler.View) -> None:
        path = config.list_file(self.cfg)
        if shown.problem:
            self.shared_var.set(f"Problem with the meeting list {path}: {shown.problem}.")
        elif config.is_shared(self.cfg):
            self.shared_var.set(f"Meeting list: {path}   (looked at every minute)")
        else:
            self.shared_var.set(f"Meeting list kept on this PC: {path}   (Settings: choose a file the other "
                                "computers can reach)")
        self.computer_tree.delete(*self.computer_tree.get_children())
        for name in shown.computers:
            kind, doing = shown.doing(name)
            label = f"{name} (this PC)" if config.same_computer(name, self.me) else name
            self.computer_tree.insert("", "end", text=label, image=self._activity_dots[kind], values=(doing,))
        self.computer_tree.configure(height=max(1, min(len(shown.computers), 6)))

    def check_list(self, quiet: bool = False) -> None:
        """Looks at the meeting list: schedules what is assigned to this PC, drops what was given to another computer
        or removed, and writes into the list what it did (the dots turn green). Runs when the window opens, on Refresh
        and every minute. The every-minute look (quiet) reports in the line above the list, not in dialogs."""
        if self._checking:
            return
        self._checking = True
        self.in_background(functools.partial(self._check, self.cfg, not quiet),
                           functools.partial(self._after_check, quiet),
                           functools.partial(self._check_failed, quiet))

    def _check(self, cfg: dict, verify: bool):
        return scheduler.refresh(cfg, verify), scheduler.view(cfg)

    def _check_failed(self, quiet: bool, text: str) -> None:
        self._checking = False
        if quiet:
            self._news(f"Problem: {text}")
        else:
            self._show_error(text)

    def _every_minute(self) -> None:
        self.check_list(quiet=True)
        self.after(CHECK_EVERY_MS, self._every_minute)

    def _news(self, text: str) -> None:
        self.news_var.set(f"{datetime.now():%H:%M}  {text}")

    def _after_check(self, quiet: bool, checked) -> None:
        self._checking = False
        result, shown = checked
        self._show(shown)
        news = []
        if result.new:
            news.append("scheduled on this PC (assigned to it): " + ", ".join(result.new))
        if result.fixed:
            news.append("registered again with Windows: " + ", ".join(result.fixed))
        if result.dropped:
            news.append("no longer recorded on this PC (given to another computer or removed): "
                        + ", ".join(result.dropped))
        if result.problems:
            news.append("problem: " + " / ".join(result.problems))
        if news:
            self._news("; ".join(news))
        if result.problems and not quiet:
            messagebox.showerror("SmartRecord", "\n".join(result.problems), parent=self)

    def _poll_status(self) -> None:
        self._follow_when_done_file()  # a recording session clears the choice once it has done it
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
            upcoming = sorted((when, m.title) for m in self.meetings.values()
                              if config.same_computer(m.computer, self.me) and scheduler.delivery(m)[0] == "received"
                              for when in [scheduler.next_start(m)] if when)
            if self.list_problem:
                text = "Idle. The meeting list has a problem (see above the list)."
            elif upcoming:
                text = f"Idle. Next here: {upcoming[0][1]} on {upcoming[0][0]:%a %d %b %H:%M}"
            else:
                text = "Idle. Nothing scheduled on this PC."
            self.status_var.set(text)
            self.stop_button.configure(state="disabled")
        self.after(2000, self._poll_status)

    # -- actions ------------------------------------------------------------------------------------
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
        except ValueError as exc:
            messagebox.showerror("SmartRecord", str(exc), parent=self)
            return
        # A value equal to the general setting is not stored: that meeting keeps following config.json.
        own_silence = None if silence == self._default_silence() else silence
        repeat = REPEAT_KEYS[self.repeat_var.get()]
        self.in_background(
            functools.partial(scheduler.add_meeting, values[0], values[1], start, repeat, self.computer_var.get(),
                              self.cfg, own_silence),
            functools.partial(self._scheduled, start, silence))

    def _scheduled(self, start: datetime, silence: float, meeting: config.Meeting) -> None:
        self.link_var.set("")
        self.title_var.set("")
        self.silence_var.set(f"{self._default_silence():g}")  # the next meeting starts from the default again
        self.refresh()
        if config.same_computer(meeting.computer, self.me):
            where = (f"It is scheduled on this PC: SmartRecord will join {self.cfg['join_early_minutes']:g} minutes "
                     f"early and record while people talk. The recording is saved and stopped after {silence:g} "
                     "minutes without sound. This window does not need to stay open.")
        else:
            where = (f"It is in the meeting list for {meeting.computer}. The dot is orange until {meeting.computer} "
                     "has it, then it turns green: it looks at the list every minute while SmartRecord is open "
                     "there.")
        messagebox.showinfo("SmartRecord", f"'{meeting.title}' is set for {start:%A %d %B %Y at %H:%M}.\n\n{where}",
                            parent=self)
        self._warn_about(meeting.link)

    def record_link_now(self) -> None:
        """Joins the link and records it. Without a link the conference is already open (in your own browser or app):
        nothing is opened, whatever "Open meetings with" says, and the sound of any app starts the recording."""
        link, title = self.link_var.get().strip(), self.title_var.get().strip()
        silence = self._silence_minutes()
        if silence is None:
            return
        if link:
            self._warn_about(link)
        launch("record", *([link] if link else []), "--title", title or ("Meeting" if link else "Recording"),
               "--silence", f"{silence:g}")
        self.status_var.set("● Starting...")
        if not link:
            self.iconify()  # the video shows the screen: this window must not hide the conference

    def record_selected_now(self) -> None:
        meeting = self._selected()
        if meeting:
            args = ["record", meeting.link, "--title", meeting.title]
            if meeting.split_after_silence_minutes is not None:
                args += ["--silence", f"{meeting.split_after_silence_minutes:g}"]
            launch(*args)
            self.status_var.set("● Starting...")

    def _selected(self) -> config.Meeting | None:
        selection = self.tree.selection()
        if not selection:
            messagebox.showinfo("SmartRecord", "Select a meeting in the list first.", parent=self)
            return None
        return self.meetings.get(selection[0])

    def assign_selected(self) -> None:
        """Changes the computer that records the selected meeting: orange until that computer has it."""
        meeting = self._selected()
        if meeting is not None:
            self.in_background(functools.partial(scheduler.assign, meeting.id, self.assign_var.get(), self.cfg),
                               lambda _: self.refresh(), lambda text: (self._show_error(text), self.refresh()))

    def remove_selected(self) -> None:
        meeting = self._selected()
        if meeting is None:
            return
        if not messagebox.askyesno(
                "SmartRecord",
                f"Remove '{meeting.title}' from the meeting list?\n\nNo computer records it after that. The other "
                "computers drop their entry the next time they look at the list.", parent=self):
            return
        self.in_background(functools.partial(scheduler.remove_meeting, meeting.id, self.cfg),
                           lambda _: self.refresh(), lambda text: (self._show_error(text), self.refresh()))

    def repair(self) -> None:
        """Registers the meetings scheduled here with Windows again (after moving SmartRecord or changing
        join_early_minutes)."""
        self.in_background(functools.partial(scheduler.sync, self.cfg), self._after_repair)

    def _after_repair(self, problems: list[str]) -> None:
        if problems:
            messagebox.showerror("SmartRecord", "\n".join(problems), parent=self)
        else:
            messagebox.showinfo("SmartRecord", "The meetings scheduled on this PC are registered in the Task Scheduler.",
                                parent=self)
        self.check_list()

    def stop_session(self) -> None:
        closes = browser.mode(self.cfg) != browser.DEFAULT  # a browser window of SmartRecord closes with the session
        after = "(The browser window closes.)" if closes else "(You stay in the meeting.)"
        if messagebox.askyesno("SmartRecord", f"Stop the recording now? {after}", parent=self):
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
        SettingsWindow(self)

    def open_config_file(self) -> None:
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


class SettingsWindow(tk.Toplevel):
    """Which file holds the meeting list (one file every computer can reach, or this PC only), and how meetings open."""

    def __init__(self, app: App) -> None:
        super().__init__(app)
        self.app = app
        self.title("SmartRecord - settings")
        if ICON.exists():
            self.iconbitmap(default=str(ICON))
        self.transient(app)
        self.file = tk.StringVar(value=app.cfg.get("meeting_file", ""))
        box = ttk.LabelFrame(self, text=" Meeting list file ", padding=10)
        box.pack(fill="both", expand=True, padx=12, pady=(12, 6))
        box.columnconfigure(1, weight=1)
        ttk.Label(box, text="File").grid(row=0, column=0, sticky="w", padx=(0, 8))
        entry = ttk.Entry(box, textvariable=self.file, width=64)
        entry.grid(row=0, column=1, sticky="ew")
        entry.focus_set()
        buttons = ttk.Frame(box)
        buttons.grid(row=1, column=1, sticky="w", pady=(6, 0))
        ttk.Button(buttons, text="Choose a file...", command=self.choose_file).pack(side="left")
        ttk.Button(buttons, text="Keep on this PC only", command=lambda: self.file.set("")).pack(side="left", padx=6)
        explanation = (
            "Choose the file that holds the meeting list, for example \\\\NAS\\Share\\meeting-list.json (it may not "
            "exist yet: it is created). Choose the same file on each computer.\n\n"
            "The file holds the computers that use it and the meetings. When you schedule a meeting you choose which "
            "computer records it, and you can change that in the list. The dot in front of a meeting is orange until "
            "that computer has scheduled it, then green. Each computer looks at the file every minute while "
            "SmartRecord is open, and when you click Refresh.\n\n"
            "While a computer records, however the recording was started, it also writes in the file what it is "
            "doing, and the list of computers shows it: a red dot while it records, an amber dot while it waits for "
            "the start."
        )
        ttk.Label(box, text=explanation, wraplength=self.app.px(620), justify="left").grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(12, 0))
        ttk.Label(box, text=f"This computer's name in the list: {config.computer_name()}").grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(10, 0))

        self.browser = tk.StringVar(value=browser.mode(app.cfg))
        choices = ttk.LabelFrame(self, text=" Open meetings with ", padding=10)
        choices.pack(fill="x", padx=12, pady=6)
        for value, label, detail in BROWSER_CHOICES:
            ttk.Radiobutton(choices, text=label, value=value, variable=self.browser).pack(anchor="w")
            ttk.Label(choices, text=detail, foreground="gray", wraplength=self.app.px(600), justify="left").pack(
                anchor="w", padx=(self.app.px(24), 0), pady=(0, 6))
        unusable = self._unusable_here()
        if unusable:
            ttk.Label(choices, text=unusable, foreground="#b45f06", wraplength=self.app.px(620),
                      justify="left").pack(anchor="w")
        footer = ttk.Frame(self, padding=(12, 0, 12, 12))
        footer.pack(fill="x")
        ttk.Button(footer, text="Other settings (config.json)", command=app.open_config_file).pack(side="left")
        ttk.Button(footer, text="Save", command=self.save).pack(side="right")
        ttk.Button(footer, text="Cancel", command=self.destroy).pack(side="right", padx=6)

    @staticmethod
    def _unusable_here() -> str:
        """What cannot be used on this PC among the browsers above ("" = all can)."""
        notes = []
        if not browser.find_chrome():
            notes.append("Google Chrome was not found on this PC.")
        problem = browser.inapp_problem()
        if problem:
            notes.append(f"SmartRecord's own browser cannot be used here: {problem}.")
        return "\n".join(notes)

    def choose_file(self) -> None:
        path = filedialog.asksaveasfilename(
            parent=self, title="Meeting list file", defaultextension=".json", initialfile="meeting-list.json",
            filetypes=[("Meeting list", "*.json"), ("All files", "*.*")], confirmoverwrite=False)
        if path:
            self.file.set(os.path.normpath(path))

    def save(self) -> None:
        text = self.file.get().strip().strip('"').strip()
        cfg = config.load_config()
        new_cfg = {**cfg, "meeting_file": text, "meeting_browser": self.browser.get()}
        try:
            is_folder = config.list_file(new_cfg).is_dir()
        except OSError:
            is_folder = False
        if is_folder:
            messagebox.showerror("SmartRecord", "Choose a file, not a folder: the meetings are kept in that file.",
                                 parent=self)
            return
        if config.list_file(new_cfg) == config.list_file(cfg):
            self._finish(new_cfg, 0)
        else:  # copying can be slow (a shared folder): this window stays open until it is done
            self.app.in_background(functools.partial(_start_list_from, cfg, new_cfg),
                                   functools.partial(self._finish, new_cfg), self._failed)

    def _failed(self, text: str) -> None:
        messagebox.showerror("SmartRecord", text, parent=self)

    def _finish(self, new_cfg: dict, copied: int) -> None:
        try:
            config.save_config(new_cfg)
        except OSError as exc:
            messagebox.showerror("SmartRecord", f"The setting could not be saved: {exc}", parent=self)
            return
        self.app.cfg = new_cfg
        self.app.check_list()
        if copied:
            messagebox.showinfo("SmartRecord",
                                f"{copied} meeting(s) were copied to the new file:\n{config.list_file(new_cfg)}",
                                parent=self)
        problem = browser.choose(new_cfg)[1]  # the browser chosen cannot be used on this PC: say so now, not at 14:00
        if problem:
            messagebox.showwarning("SmartRecord", problem, parent=self)
        if self.winfo_exists():
            self.destroy()


def run() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # crisp text on scaled displays
    except (AttributeError, OSError):
        pass
    App().mainloop()
