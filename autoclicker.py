"""Auto Clicker for Windows 11 - tuned for the EverQuest game window.

Sends repeated left mouse clicks to a fixed spot you capture, aimed at a
specific target window (EverQuest by default).

Two delivery methods are provided because games are picky about synthetic input:

  * PostMessage (background)  - posts WM_LBUTTONDOWN/UP straight to the target
        window's handle at client-relative coordinates. Your real mouse does
        NOT move, and it works even when EQ is not the focused window. Best for
        clicking UI buttons in windowed/borderless EQ.

  * Real cursor (foreground)  - warps the physical cursor to the captured spot,
        sends a hardware-level SendInput click, then restores your cursor.
        Use this if PostMessage clicks don't register (e.g. 3D-world / DirectInput
        clicks). EQ must be the focused window for this to land.

Standard library only: tkinter + ctypes. No pip installs required.
"""

import ctypes
from ctypes import wintypes
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox

user32 = ctypes.windll.user32

# --- Win32 constants ----------------------------------------------------------

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
MK_LBUTTON = 0x0001

INPUT_MOUSE = 0
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004

DEFAULT_WINDOW_TITLE = "EverQuest"

# --- SendInput plumbing (real hardware click) ---------------------------------


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _INPUTunion(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTunion)]


def _send_real_click(hold_seconds=0.0):
    """Left button down, hold, then up at the cursor's current screen position."""
    extra = ctypes.c_ulong(0)
    down = INPUT(INPUT_MOUSE, _INPUTunion(
        mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTDOWN, 0, ctypes.pointer(extra))))
    up = INPUT(INPUT_MOUSE, _INPUTunion(
        mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, ctypes.pointer(extra))))
    user32.SendInput(1, ctypes.byref(down), ctypes.sizeof(INPUT))
    if hold_seconds > 0:
        time.sleep(hold_seconds)
    user32.SendInput(1, ctypes.byref(up), ctypes.sizeof(INPUT))


# --- Window lookup ------------------------------------------------------------

EnumWindowsProc = ctypes.WINFUNCTYPE(
    ctypes.c_bool, wintypes.HWND, wintypes.LPARAM
)


def find_window(title_substring):
    """Return the HWND of the first visible top-level window whose title
    contains title_substring (case-insensitive), or None."""
    needle = title_substring.lower()
    found = []

    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        if needle in buf.value.lower():
            found.append(hwnd)
            return False  # stop enumerating
        return True

    user32.EnumWindows(EnumWindowsProc(callback), 0)
    return found[0] if found else None


def window_title(hwnd):
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def screen_to_client(hwnd, x, y):
    pt = wintypes.POINT(x, y)
    user32.ScreenToClient(hwnd, ctypes.byref(pt))
    return pt.x, pt.y


def get_cursor_pos():
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def post_click(hwnd, client_x, client_y, hold_seconds=0.0):
    """Post a left click at client coordinates to the target window, holding the
    button down for hold_seconds before releasing."""
    lparam = (client_y << 16) | (client_x & 0xFFFF)
    user32.PostMessageW(hwnd, WM_MOUSEMOVE, 0, lparam)
    user32.PostMessageW(hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lparam)
    if hold_seconds > 0:
        time.sleep(hold_seconds)
    user32.PostMessageW(hwnd, WM_LBUTTONUP, 0, lparam)


# --- GUI ----------------------------------------------------------------------

class AutoClickerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("EQ Auto Clicker")
        self.root.resizable(False, False)

        self._stop_event = threading.Event()
        self._worker = None
        self._capture_thread = None
        self.captured_pos = None  # (screen_x, screen_y)

        frm = ttk.Frame(root, padding=16)
        frm.grid(sticky="nsew")
        row = 0

        # Target window title
        ttk.Label(frm, text="Target window title:").grid(
            row=row, column=0, sticky="w", pady=4)
        self.title_var = tk.StringVar(value=DEFAULT_WINDOW_TITLE)
        ttk.Entry(frm, textvariable=self.title_var, width=18).grid(
            row=row, column=1, sticky="e", pady=4)
        row += 1

        # Delivery method
        ttk.Label(frm, text="Click method:").grid(
            row=row, column=0, sticky="w", pady=4)
        self.method_var = tk.StringVar(value="post")
        method_box = ttk.Combobox(
            frm, textvariable=self.method_var, width=16, state="readonly",
            values=["post", "real"])
        method_box.grid(row=row, column=1, sticky="e", pady=4)
        row += 1
        ttk.Label(
            frm,
            text="post = background, mouse stays put\nreal = warps cursor, EQ must be focused",
            foreground="#888", justify="left", font=("Segoe UI", 8)).grid(
            row=row, column=0, columnspan=2, sticky="w")
        row += 1

        # Captured position
        ttk.Separator(frm, orient="horizontal").grid(
            row=row, column=0, columnspan=2, sticky="ew", pady=8)
        row += 1
        self.capture_btn = ttk.Button(
            frm, text="Capture spot (hover target)", command=self.start_capture)
        self.capture_btn.grid(row=row, column=0, sticky="w", pady=4)
        self.pos_var = tk.StringVar(value="No spot captured")
        ttk.Label(frm, textvariable=self.pos_var).grid(
            row=row, column=1, sticky="e", pady=4)
        row += 1
        ttk.Label(frm, text="Capture countdown (sec):").grid(
            row=row, column=0, sticky="w", pady=4)
        self.countdown_var = tk.StringVar(value="3")
        ttk.Entry(frm, textvariable=self.countdown_var, width=6).grid(
            row=row, column=1, sticky="e", pady=4)
        row += 1

        # Click settings
        ttk.Separator(frm, orient="horizontal").grid(
            row=row, column=0, columnspan=2, sticky="ew", pady=8)
        row += 1
        ttk.Label(frm, text="Number of clicks:").grid(
            row=row, column=0, sticky="w", pady=4)
        self.clicks_var = tk.StringVar(value="10")
        ttk.Entry(frm, textvariable=self.clicks_var, width=10).grid(
            row=row, column=1, sticky="e", pady=4)
        row += 1
        ttk.Label(frm, text="Seconds between clicks:").grid(
            row=row, column=0, sticky="w", pady=4)
        self.interval_var = tk.StringVar(value="1.0")
        ttk.Entry(frm, textvariable=self.interval_var, width=10).grid(
            row=row, column=1, sticky="e", pady=4)
        row += 1
        ttk.Label(frm, text="Hold per click (ms):").grid(
            row=row, column=0, sticky="w", pady=4)
        self.hold_var = tk.StringVar(value="50")
        ttk.Entry(frm, textvariable=self.hold_var, width=10).grid(
            row=row, column=1, sticky="e", pady=4)
        row += 1
        self.infinite_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            frm, text="Click forever (ignore count)",
            variable=self.infinite_var).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=4)
        row += 1

        # Start / Stop
        btns = ttk.Frame(frm)
        btns.grid(row=row, column=0, columnspan=2, pady=(8, 4))
        self.start_btn = ttk.Button(btns, text="Start", command=self.start)
        self.start_btn.grid(row=0, column=0, padx=4)
        self.stop_btn = ttk.Button(
            btns, text="Stop", command=self.stop, state="disabled")
        self.stop_btn.grid(row=0, column=1, padx=4)
        row += 1

        self.status_var = tk.StringVar(value="Idle. Capture a spot, then Start.")
        ttk.Label(frm, textvariable=self.status_var, foreground="#555",
                  wraplength=260, justify="left").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(8, 0))
        row += 1

        ttk.Label(frm, text="Press F6 anytime to stop.",
                  foreground="#888").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(8, 0))

        self.root.bind("<F6>", lambda e: self.stop())
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    # -- capture ---------------------------------------------------------------

    def start_capture(self):
        if self._capture_thread and self._capture_thread.is_alive():
            return
        try:
            secs = max(0, int(float(self.countdown_var.get())))
        except ValueError:
            secs = 3
        self.capture_btn.config(state="disabled")
        self._capture_thread = threading.Thread(
            target=self._capture_worker, args=(secs,), daemon=True)
        self._capture_thread.start()

    def _capture_worker(self, secs):
        for remaining in range(secs, 0, -1):
            self._set_status(f"Hover the target... capturing in {remaining}")
            time.sleep(1)
        x, y = get_cursor_pos()
        self.captured_pos = (x, y)
        self.root.after(0, lambda: self.pos_var.set(f"Spot: ({x}, {y})"))
        self._set_status(f"Captured spot at ({x}, {y}). Ready to Start.")
        self.root.after(0, lambda: self.capture_btn.config(state="normal"))

    # -- control ---------------------------------------------------------------

    def start(self):
        if self._worker and self._worker.is_alive():
            return
        if self.captured_pos is None:
            messagebox.showerror(
                "No spot captured",
                "Capture a click spot first (hover the EQ target, then let the "
                "countdown finish).")
            return

        try:
            interval = float(self.interval_var.get())
            if interval < 0:
                raise ValueError
        except ValueError:
            messagebox.showerror(
                "Invalid input", "Seconds between clicks must be a number >= 0.")
            return

        try:
            hold = float(self.hold_var.get()) / 1000.0  # ms -> seconds
            if hold < 0:
                raise ValueError
        except ValueError:
            messagebox.showerror(
                "Invalid input", "Hold per click must be a number >= 0 (ms).")
            return

        infinite = self.infinite_var.get()
        count = 0
        if not infinite:
            try:
                count = int(self.clicks_var.get())
                if count <= 0:
                    raise ValueError
            except ValueError:
                messagebox.showerror(
                    "Invalid input",
                    "Number of clicks must be a whole number >= 1.")
                return

        hwnd = find_window(self.title_var.get().strip())
        if not hwnd:
            messagebox.showerror(
                "Window not found",
                f"No visible window matching '{self.title_var.get()}'.\n"
                "Make sure EverQuest is running and the title is correct.")
            return

        self._stop_event.clear()
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self._worker = threading.Thread(
            target=self._run,
            args=(hwnd, count, interval, infinite, self.method_var.get(), hold),
            daemon=True)
        self._worker.start()

    def stop(self):
        self._stop_event.set()

    def _run(self, hwnd, count, interval, infinite, method, hold):
        sx, sy = self.captured_pos
        title = window_title(hwnd)
        self._set_status(f"Clicking '{title}' via {method}...")
        done = 0
        while not self._stop_event.is_set():
            try:
                if method == "post":
                    cx, cy = screen_to_client(hwnd, sx, sy)
                    post_click(hwnd, cx, cy, hold)
                else:  # real cursor
                    prev = get_cursor_pos()
                    user32.SetCursorPos(sx, sy)
                    time.sleep(0.02)
                    _send_real_click(hold)
                    user32.SetCursorPos(*prev)
            except Exception as exc:  # window closed mid-run, etc.
                self._set_status(f"Click failed: {exc}")
                break

            done += 1
            self._set_status(
                f"Clicked {done}" + ("" if infinite else f" / {count}"))
            if not infinite and done >= count:
                break

            slept = 0.0
            while slept < interval and not self._stop_event.is_set():
                step = min(0.05, interval - slept)
                time.sleep(step)
                slept += step

        finished = "Stopped" if self._stop_event.is_set() else "Finished"
        self._set_status(f"{finished}. {done} click(s) sent.")
        self.root.after(0, self._reset_buttons)

    # -- helpers ---------------------------------------------------------------

    def _set_status(self, text):
        self.root.after(0, lambda: self.status_var.set(text))

    def _reset_buttons(self):
        self.start_btn.config(state="normal")
        self.stop_btn.config(state="disabled")

    def on_close(self):
        self._stop_event.set()
        self.root.destroy()


def main():
    root = tk.Tk()
    AutoClickerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
