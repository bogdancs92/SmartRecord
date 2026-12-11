"""The Settings window on a screen that is too small for it. The real window is opened, on a stand-in for the app and
with the size of the desktop made up, and it is put far outside every screen: nothing shows while the tests run.
Run: python -m unittest discover -s tests -t ."""
import tempfile
import tkinter as tk
import types
import unittest
from pathlib import Path
from unittest import mock

from smartrecord import config, gui, winutil

FAR = -30000  # the made-up desktops start there


def has_screen() -> bool:
    try:
        tk.Tk().destroy()
    except tk.TclError:
        return False
    return True


def rect(widget: tk.Misc) -> tuple[int, int, int, int]:
    """Where the widget is on the screen: left, top, right, bottom."""
    left, top = widget.winfo_rootx(), widget.winfo_rooty()
    return left, top, left + widget.winfo_width(), top + widget.winfo_height()


def within(inner: tuple[int, int, int, int], outer: tuple[int, int, int, int]) -> bool:
    return inner[0] >= outer[0] and inner[1] >= outer[1] and inner[2] <= outer[2] and inner[3] <= outer[3]


def descendants(widget: tk.Misc):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


@unittest.skipUnless(has_screen(), "there is no screen to open a window on")
class SettingsWindowSizeTests(unittest.TestCase):
    def setUp(self):
        self.app = tk.Tk()
        self.addCleanup(self.app.destroy)
        self.app.geometry(f"1x1+{FAR}+{FAR}")  # it has to be shown, or its windows are not: there nobody sees it
        scale = self.app.winfo_fpixels("1i") / 96
        self.app.px = lambda pixels: round(pixels * scale)
        self.app.cfg = dict(config.DEFAULT_CONFIG)
        self.app.open_config_file = self.app.check_list = self.app.in_background = mock.Mock()
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(config, "YOUTUBE_TOKEN_FILE", folder / "youtube_token.json"))
        self.enterContext(mock.patch.object(gui.SettingsWindow, "_unusable_here",
                                            return_value="Google Chrome was not found on this PC."))
        self.app.update()

    def open_window(self, desktop_height: int):
        """The window as it opens on a desktop (the screen without the taskbar) this high."""
        area = (FAR, FAR, FAR + 3000, FAR + desktop_height)
        with mock.patch.object(gui.winutil, "work_area", return_value=area):
            window = gui.SettingsWindow(self.app)
        self.addCleanup(window.destroy)
        for _ in range(3):  # the scrollbar and the size of the contents settle
            window.update()
        scroll = next(child for child in window.winfo_children() if isinstance(child, gui.ScrollFrame))
        footer = next(child for child in window.winfo_children() if child is not scroll)
        buttons = {button.cget("text"): button for button in footer.winfo_children()}
        return window, area, scroll, buttons

    def test_on_a_small_screen_the_window_keeps_to_the_desktop_and_the_buttons_are_in_reach(self):
        window, area, _scroll, buttons = self.open_window(desktop_height=600)
        self.assertTrue(within(winutil.window_rect(int(window.wm_frame(), 16)), area))  # title bar and borders too
        for text, button in buttons.items():
            self.assertTrue(within(rect(button), rect(window)), f"{text} is outside the window")
        self.assertIn("Save", buttons)

    def test_what_does_not_fit_is_reached_with_the_scrollbar(self):
        _window, _area, scroll, _buttons = self.open_window(desktop_height=600)
        window = scroll.winfo_toplevel()
        self.assertTrue(scroll.scrollbar.winfo_ismapped())
        last = scroll.body.winfo_children()[-1]  # the YouTube box, the lowest one
        view = rect(scroll.canvas)
        self.assertGreater(rect(last)[3], view[3])  # at first its bottom is out of sight
        scroll.canvas.yview_moveto(1.0)
        window.update()
        self.assertLessEqual(rect(last)[3], view[3])  # and it comes into view
        self.assertEqual(scroll.canvas.yview()[1], 1.0)

    def test_the_buttons_stay_when_the_window_is_made_shorter_by_hand(self):
        window, _area, _scroll, buttons = self.open_window(desktop_height=4000)
        window.geometry("700x320")
        for _ in range(3):
            window.update()
        for text in ("Save", "Cancel"):
            self.assertTrue(within(rect(buttons[text]), rect(window)), f"{text} is outside the window")

    def test_on_a_tall_screen_the_window_is_as_big_as_its_contents_and_nothing_scrolls(self):
        window, _area, scroll, _buttons = self.open_window(desktop_height=4000)
        self.assertFalse(scroll.scrollbar.winfo_ismapped())
        self.assertEqual(scroll.canvas.yview(), (0.0, 1.0))
        self.assertEqual(scroll.canvas.winfo_height(), scroll.body.winfo_reqheight())
        scroll.scroll_with_wheel(types.SimpleNamespace(delta=-120))
        window.update()
        self.assertEqual(scroll.canvas.canvasy(0), 0)  # the wheel has nothing to scroll

    def test_the_mouse_wheel_scrolls_by_steps_and_does_not_change_the_privacy(self):
        window, _area, scroll, _buttons = self.open_window(desktop_height=600)
        step = self.app.px(20)
        self.assertTrue(window.bind("<MouseWheel>"))  # anywhere in the window...
        privacy = next(widget for widget in descendants(window) if widget.winfo_class() == "TCombobox")
        self.assertTrue(privacy.bind("<MouseWheel>"))  # ...and over the box, which would use the wheel itself otherwise
        self.assertTrue(scroll.scrollbar.bind("<MouseWheel>"))
        click_down, click_up = types.SimpleNamespace(delta=-120), types.SimpleNamespace(delta=120)
        self.assertEqual(scroll.scroll_with_wheel(click_down), "break")  # the widget's own use of the wheel is stopped
        self.assertEqual(scroll.canvas.canvasy(0), 3 * step)  # one click of the wheel: three steps
        scroll.scroll_with_wheel(click_up)
        self.assertEqual(scroll.canvas.canvasy(0), 0)
        scroll.scroll_with_wheel(click_up)
        self.assertEqual(scroll.canvas.canvasy(0), 0)  # not above the top
        scroll.scroll_with_wheel(types.SimpleNamespace(delta=-15))
        self.assertEqual(scroll.canvas.canvasy(0), step)  # a touchpad's small number still moves
        for _ in range(100):
            scroll.scroll_with_wheel(click_down)
        self.assertEqual(scroll.canvas.yview()[1], 1.0)  # and the end is the end


if __name__ == "__main__":
    unittest.main()
