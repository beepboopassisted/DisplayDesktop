# Tray "Edit": the saved desktops (layout.json) edited in an Overview-like window: moves between desktops
# and displays, swaps, deletes, the shown desktop; each change written at once; Load then uses them.
from __future__ import annotations

import winlogon_guard  # noqa: F401 (never Windows' real "restart apps" option)

import json
import os
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from src import layout as LY
from src import layout_editor as ED
from src import tray as T
from src.desktop_manager import STARTUP_GRACE_MS, DesktopManager
from src.paths import LAYOUT_FILE

from fakes import FakeSnapshots, FakeWin, setup_of

D1, D2 = r"\\.\DISPLAY1", r"\\.\DISPLAY2"


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ws-test-")
        from src import datafolder
        for name, value in (("left_working", True), ("kept_new", False),
                            ("KEY", r"Software\DisplayDesktop (unit test)")):
            p = mock.patch.object(datafolder, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.win = FakeWin()
        self.a1 = self.win.add("Alpha one", 0, exe=r"C:\Apps\alpha.exe", pid=11)
        self.a2 = self.win.add("Alpha two", 0, exe=r"C:\Apps\alpha.exe", pid=11, rect=(300, 200, 1100, 800))
        self.b = self.win.add("Beta", 1, exe=r"C:\Apps\beta.exe", pid=12)
        self.m = DesktopManager(win=self.win, snapshots=FakeSnapshots(), directory=self.dir)
        self.m.sync()
        self.win.advance(STARTUP_GRACE_MS + 1)
        self.m.sync()
        self.assertEqual(self.m.save_desktops(), 3)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def saved(self) -> dict:
        with open(os.path.join(self.dir, LAYOUT_FILE), encoding="utf-8") as fh:
            return setup_of(json.load(fh))

    def model(self) -> ED.SavedDesktops:
        return ED.SavedDesktops(self.m, self.m.saved_layout())

    def key(self, model, exe, nth=0):
        # the nth saved window of a program, by when it first appeared (Order)
        return sorted((e.Order, k) for k, e in model.entries.items() if e.Exe.lower().endswith(exe))[nth][1]

    def saved_of(self, exe, nth=0):
        return sorted((w for w in self.saved()["Windows"] if w["Exe"].lower().endswith(exe)),
                      key=lambda w: w["Order"])[nth]


class AppName(unittest.TestCase):
    # shortcut.app_name: Windows' own name for a packaged app id (the real shell)
    def test_an_unknown_id_has_no_name_and_is_asked_once(self):
        from src import shortcut
        app = "DisplayDesktop.Unit.Test.NotThere_0000000000000!App"
        shortcut._app_names.pop(app, None)
        self.assertEqual(shortcut.app_name(app), "")
        with mock.patch.object(shortcut, "_SHCreateItemFromParsingName") as ask:
            self.assertEqual(shortcut.app_name(app), "")
        ask.assert_not_called()

    def test_calculator_is_named_as_in_the_start_menu(self):
        from src import shortcut
        calc = "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"
        shortcut._app_names.pop(calc, None)
        name = shortcut.app_name(calc)
        if not name:
            self.skipTest("Calculator is not installed here")
        self.assertEqual(name, "Calculator")

    def test_the_cache_is_capped(self):
        from src import shortcut
        with mock.patch.object(shortcut, "_app_names", {f"x{i}": "" for i in range(shortcut.APP_NAMES_MAX)}), \
                mock.patch.object(shortcut, "_SHCreateItemFromParsingName", return_value=-1):
            shortcut.app_name("new!App")
            self.assertEqual(shortcut._app_names, {"new!App": ""})


class Model(Base):
    def test_the_saved_desktops_are_shown_per_display_and_desktop(self):
        mons = self.model().get_layout()
        self.assertEqual([m.device for m in mons], [D1, D2])
        self.assertEqual([[len(d.windows) for d in m.desktops] for m in mons], [[2], [1]])
        self.assertEqual([w.title for w in mons[0].desktops[0].windows], ["alpha", "alpha"],
                         "no titles are saved: the program's name")
        self.assertTrue(all(m.desktops[0].is_current for m in mons), "the desktop shown when saved")

    def test_a_store_app_is_saved_with_its_app_id_and_shown_by_its_name(self):
        store = dict(exe=r"C:\Windows\System32\ApplicationFrameHost.exe", cls="ApplicationFrameWindow")
        calc = self.win.add("Calculator", 0, pid=31, **store)
        photos = self.win.add("Photos - IMG_1.jpg", 0, pid=31, **store)
        old = self.win.add("Settings", 1, pid=31, **store)
        self.win.app_ids = {calc: "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App",
                            photos: "Microsoft.Windows.Photos_8wekyb3d8bbwe!App"}
        self.m.sync()
        self.assertEqual(self.m.save_desktops(), 6)
        apps = {w["TitleHash"]: w.get("App") for w in self.saved()["Windows"]}
        self.assertEqual(apps[LY.title_hash("Calculator")], "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App")
        self.assertIsNone(apps[LY.title_hash("Settings")], "no app id read: none written")
        self.assertTrue(all("App" not in w for w in self.saved()["Windows"] if "alpha" in w["Exe"]),
                        "other programs' windows: the file as before")
        names = {"Microsoft.WindowsCalculator_8wekyb3d8bbwe!App": "Calculator"}
        with mock.patch("src.shortcut.app_name", side_effect=lambda a: names.get(a, "")):
            labels = sorted(w.title for m in self.model().get_layout() for d in m.desktops for w in d.windows)
        self.assertEqual(labels, ["Calculator", "Photos", "Store app", "alpha", "alpha", "beta"],
                         "its name; unknown to Windows: its package name; saved without an id: Store app")
        self.assertNotIn("Photos - IMG_1.jpg", labels, "never a title")

    def test_the_app_id_survives_an_edit(self):
        store = dict(exe=r"C:\Windows\System32\ApplicationFrameHost.exe", cls="ApplicationFrameWindow")
        calc = self.win.add("Calculator", 0, pid=31, **store)
        self.win.app_ids = {calc: "Calc!App"}
        self.m.sync()
        self.m.save_desktops()
        md = self.model()
        md.move_window_to_desktop(self.key(md, "applicationframehost.exe"), D2, 0)
        self.assertEqual(self.saved_of("applicationframehost.exe")["App"], "Calc!App")
        self.assertEqual(self.saved_of("applicationframehost.exe")["Display"], "MON-B")

    def test_a_window_moved_to_another_display_keeps_its_relative_place(self):
        md = self.model()
        md.move_window_to_desktop(self.key(md, "alpha.exe"), D2, 0)
        w = self.saved_of("alpha.exe", 0)
        self.assertEqual((w["Display"], w["Desktop"], w["WorkLeft"]), ("MON-B", 0, 1920))
        self.assertEqual((w["Left"], w["Top"], w["Right"], w["Bottom"]), (2020, 100, 2820, 700))
        self.assertEqual([[len(d.windows) for d in m.desktops] for m in md.get_layout()], [[1], [2]])

    def test_a_new_desktop_is_kept_once_a_window_is_on_it(self):
        md = self.model()
        md.create_desktop_and_switch(D1)
        self.assertEqual(self.saved_of("alpha.exe", 1)["Desktop"], 0, "an empty desktop writes nothing")
        md.move_window_to_desktop(self.key(md, "alpha.exe", 1), D1, 1)
        self.assertEqual(self.saved_of("alpha.exe", 1)["Desktop"], 1)
        self.assertEqual([len(d.windows) for d in self.model().get_layout()[0].desktops], [1, 1])

    def test_swapping_desktops_takes_the_shown_one_along(self):
        md = self.model()
        md.create_desktop_and_switch(D1)
        md.move_window_to_desktop(self.key(md, "alpha.exe", 1), D1, 1)
        md.swap_desktops(D1, 0, 1)
        self.assertEqual((self.saved_of("alpha.exe", 0)["Desktop"], self.saved_of("alpha.exe", 1)["Desktop"]), (1, 0))
        self.assertEqual(self.saved()["Showing"]["MON-A"], 1, "the shown desktop moved with its windows")

    def test_deleting_a_desktop_puts_its_windows_on_the_one_left_of_it(self):
        md = self.model()
        md.create_desktop_and_switch(D1)
        md.move_window_to_desktop(self.key(md, "alpha.exe", 1), D1, 1)
        md.set_shown(D1, 1)
        md.delete_desktop(D1, 1)
        self.assertEqual([w["Desktop"] for w in self.saved()["Windows"] if w["Display"] == "MON-A"], [0, 0])
        self.assertEqual(self.saved()["Showing"]["MON-A"], 0)

    def test_a_desktop_moved_to_another_display_takes_its_windows(self):
        md = self.model()
        md.move_desktop_to_monitor(D1, 0, D2)
        self.assertEqual(sorted((w["Display"], w["Desktop"]) for w in self.saved()["Windows"]),
                         [("MON-B", 0), ("MON-B", 1), ("MON-B", 1)])
        self.assertEqual([len(m.desktops) for m in md.get_layout()], [1, 2], "the display keeps one desktop")

    def test_a_click_on_a_card_sets_the_desktop_shown_after_load(self):
        md = self.model()
        md.create_desktop_and_switch(D2)
        md.move_window_to_desktop(self.key(md, "beta.exe"), D2, 1)
        md.set_shown(D2, 1)
        self.assertEqual(self.saved()["Showing"]["MON-B"], 1)

    def test_load_puts_the_windows_where_they_were_edited_to(self):
        md = self.model()
        md.create_desktop_and_switch(D2)
        md.move_window_to_desktop(self.key(md, "alpha.exe"), D2, 1)
        self.win.windows[self.a1].rect = (500, 500, 900, 900)  # moved since: Load puts it back
        self.m.load_desktops()
        self.m.sync()
        self.assertEqual(self.win.windows[self.a1].rect, (2020, 100, 2820, 700))
        self.assertEqual(self.win.monitor_device_of_window(self.a1), D2)
        self.assertEqual(self.m.saved_layout().showing["MON-B"], 0)
        self.assertFalse(self.win.is_window_visible(self.a1), "on display 2's second desktop (not shown)")

    def test_a_failed_write_tells_the_user_and_shows_what_is_saved(self):
        md = self.model()
        before = self.saved()
        with mock.patch.object(LY, "write_json", return_value=False), \
                mock.patch.object(ED.G, "message_box") as box:
            md.move_window_to_desktop(self.key(md, "alpha.exe"), D2, 0)
        box.assert_called_once()
        self.assertEqual(self.saved(), before)
        self.assertEqual([[len(d.windows) for d in m.desktops] for m in md.get_layout()], [[2], [1]])

    def test_nothing_saved_says_so(self):
        os.remove(os.path.join(self.dir, LAYOUT_FILE))
        m = DesktopManager(win=self.win, snapshots=FakeSnapshots(), directory=self.dir)
        md = ED.SavedDesktops(m, m.saved_layout())
        self.assertEqual(md.count(), 0)
        self.assertEqual([len(x.desktops) for x in md.get_layout()], [1, 1])


class WriteEdit(Base):
    def test_entries_change_in_place_only_once_written(self):
        entries, showing = self.m._layout.saved()
        e = entries[0]
        with mock.patch.object(LY, "write_json", return_value=False):
            self.assertEqual(self.m.write_saved({e: {"Desktop": 3}}, showing), -1)
        self.assertEqual(e.Desktop, 0)
        self.assertEqual(self.m.write_saved({e: {"Desktop": 3}}, showing), 0)
        self.assertEqual(e.Desktop, 3)

    def test_entries_of_a_save_read_again_meanwhile_are_refused(self):
        stale = LY.Entry(Exe="x.exe")
        self.assertEqual(self.m.write_saved({stale: {"Desktop": 1}}, {}), LY.CHANGED)


class Window(Base):
    def test_the_editor_says_edit_saved_layout_on_a_dark_blue_background(self):
        with mock.patch.object(ED.G, "SetForegroundWindow"):
            self.assertEqual(ED.LayoutEditor.open(self.m), 0)
        ed = ED.LayoutEditor.current()
        try:
            self.assertIsNotNone(ed)
            self.assertIn("Edit Saved Layout", ed.labels[0].text)
            self.assertNotEqual(ED.LayoutEditor.BG_COLOR, T._ui("Overview").BG_COLOR)
            b, g, r = ED.LayoutEditor.BG_COLOR[2], ED.LayoutEditor.BG_COLOR[1], ED.LayoutEditor.BG_COLOR[0]
            self.assertTrue(b > r and b > g and b < 64, "very dark blue")
            self.assertEqual(ed.live_thumb_count(), 0, "saved places, no live previews")
            self.assertEqual(sum(len(c.tiles) for c in ed.cards), 3)
            self.assertIsNone(T._loaded("Overview").current(), "not the Overview")
        finally:
            ED.LayoutEditor.close_open()
        self.assertIsNone(ED.LayoutEditor.current())


class Tray(unittest.TestCase):
    def test_edit_is_between_load_and_save(self):
        ids = [it.id if it else None for it in T.TrayApp.menu_items()]
        self.assertEqual(ids[ids.index(T.ID_LOAD):ids.index(T.ID_SAVE) + 1], [T.ID_LOAD, T.ID_EDIT, T.ID_SAVE])
        self.assertEqual(next(it.label for it in T.TrayApp.menu_items() if it and it.id == T.ID_EDIT), "Edit")

    def test_a_save_that_cant_be_read_is_told(self):
        for code, key in ((LY.NOT_READ_YET, "msg.editBusy"), (LY.NOT_READABLE, "msg.editUnreadable"),
                          (-1, "msg.editFailed")):
            app = SimpleNamespace(exiting=False, mgr=mock.Mock(), balloon=mock.Mock())
            with mock.patch.object(ED.LayoutEditor, "open", return_value=code):
                T.TrayApp.run_command(app, T.ID_EDIT)
            app.balloon.assert_called_once_with(T.L.t(key), warning=True)

    def test_opened_it_tells_nothing(self):
        app = SimpleNamespace(exiting=False, mgr=mock.Mock(), balloon=mock.Mock())
        with mock.patch.object(ED.LayoutEditor, "open", return_value=0) as op:
            T.TrayApp.run_command(app, T.ID_EDIT)
        op.assert_called_once_with(app.mgr)
        app.balloon.assert_not_called()


if __name__ == "__main__":
    unittest.main()
