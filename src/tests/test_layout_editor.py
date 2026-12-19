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
        self.assertEqual(self.win.windows[self.a1].rect, (2020, 100, 2420, 500), "the edited position, its own size")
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

    def test_a_deleted_window_leaves_the_save_and_load_no_longer_places_it(self):
        md = self.model()
        md.delete_window(self.key(md, "alpha.exe", 0))
        self.assertEqual(sorted(w["Exe"].lower().rsplit("\\", 1)[1] for w in self.saved()["Windows"]),
                         ["alpha.exe", "beta.exe"], "one alpha left")
        self.assertEqual([[len(d.windows) for d in m.desktops] for m in md.get_layout()], [[1], [1]])
        self.assertEqual(self.model().count(), 2, "read again: still gone")
        self.assertEqual(len(self.m._layout.saved()[0]), 2, "the manager's save too")
        self.win.windows[self.a1].rect = (400, 400, 800, 800)
        self.win.windows[self.a2].rect = (500, 500, 900, 900)
        self.m.load_desktops()
        self.m.sync()
        # (the windows Save saved are still open: each its own place; the deleted one's window has none and stays)
        self.assertEqual(self.win.windows[self.a2].rect, (300, 200, 700, 600), "its own saved place")
        self.assertEqual(self.win.windows[self.a1].rect, (400, 400, 800, 800), "its place deleted: left where it is")

    def test_a_delete_that_cant_be_written_keeps_the_window(self):
        md = self.model()
        with mock.patch.object(LY, "write_json", return_value=False),                 mock.patch.object(ED.G, "message_box") as box:
            md.delete_window(self.key(md, "beta.exe"))
        box.assert_called_once()
        self.assertEqual(len(self.saved()["Windows"]), 3)
        self.assertEqual([[len(d.windows) for d in m.desktops] for m in md.get_layout()], [[2], [1]])
        self.assertEqual(md.removed, [])

    def test_the_window_menu_deletes_in_the_editor_only(self):
        from src import overview as OV
        self.assertTrue(ED.LayoutEditor.CAN_DELETE)
        self.assertFalse(OV.Overview.CAN_DELETE, "the Overview's windows are live: no delete")
        for cls, want in ((ED.LayoutEditor, True), (OV.Overview, False)):
            ov = cls.__new__(cls)
            ov._mgr = mock.Mock()
            ov._mgr.get_layout.return_value = []
            ov.hwnd, ov._scroll = 0, 0
            ov.act = lambda change: change()
            tile = SimpleNamespace(rect=(0, 0, 10, 10), win=SimpleNamespace(handle=7))
            items = []
            with mock.patch.object(OV.G, "AppendMenuW", side_effect=lambda m, f, i, t: items.append((i, t))),                     mock.patch.object(OV.G, "TrackPopupMenu", return_value=1001),                     mock.patch.object(OV.G, "client_to_screen", return_value=(0, 0)),                     mock.patch.object(OV.G, "CreatePopupMenu", return_value=1),                     mock.patch.object(OV.G, "DestroyMenu"), mock.patch.object(cls, "close"):
                cls._show_window_menu(ov, tile)
            self.assertEqual((1001, "Delete from the saved layout") in items, want)
            self.assertEqual(ov._mgr.delete_window.call_args_list, [mock.call(7)] if want else [])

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
        self.assertEqual(self.m.write_saved({}, {}, [stale]), LY.CHANGED)

    def test_a_removed_entry_goes_only_once_written_and_its_window_is_unbound(self):
        self.m.load_desktops()
        entries, showing = self.m._layout.saved()
        e = entries[0]
        bound = [h for h, x in self.m._layout._bound.items() if x is e]
        self.assertEqual(len(bound), 1)
        with mock.patch.object(LY, "write_json", return_value=False):
            self.assertEqual(self.m.write_saved({}, showing, [e]), -1)
        self.assertIn(e, self.m._layout.saved()[0])
        self.assertEqual(self.m.write_saved({}, showing, [e]), 0)
        self.assertNotIn(e, self.m._layout.saved()[0])
        self.assertFalse(self.m._layout.is_bound(bound[0]))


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
            monitors = [lb.text for lb in ed.labels if lb.text.startswith("\U0001F5A5")]
            self.assertEqual(monitors, ["\U0001F5A5  Monitor 1  —  MON-A", "\U0001F5A5  Monitor 2  —  MON-B"],
                             "each display's number and name")
        finally:
            ED.LayoutEditor.close_open()
        self.assertIsNone(ED.LayoutEditor.current())


class Layouts(Base):
    # Edit's Layout picker: every saved display layout, the one attached now first; a layout whose
    # displays aren't attached is drawn where they were when saved, and its edits go to its own save
    def setUp(self):
        super().setUp()  # (A + B saved: alpha twice on A, beta on B)
        self.b_screen = self.win.screen_list.pop(1)
        self.m.sync()
        self.win.advance(3000)
        self.m.sync()
        self.assertEqual(self.m.save_desktops(), 3)  # (A alone: every window on it)
        self.both, self.one = ("MON-A", "MON-B"), ("MON-A",)

    def setups(self) -> dict:
        with open(os.path.join(self.dir, LAYOUT_FILE), encoding="utf-8") as fh:
            return {tuple(s["Displays"]): s for s in json.load(fh)["Setups"]}

    def test_every_saved_layout_is_listed_the_attached_one_first(self):
        self.assertEqual(self.m.saved_setups(), [self.one, self.both])
        self.assertEqual(ED.LayoutEditor.layout_name(self.one, True), "MON-A  (attached now)")
        self.assertEqual(ED.LayoutEditor.layout_name(self.both, False), "MON-A + MON-B")

    def test_a_layout_not_attached_is_drawn_where_its_displays_were_and_edited_in_its_own_save(self):
        saved = self.m.saved_layout(self.both)
        self.assertFalse(saved.attached)
        self.assertEqual([(m.device, m.ordinal, m.name, m.work) for m in saved.monitors],
                         [("saved:MON-A", 1, "MON-A", (0, 0, 1920, 1040)),
                          ("saved:MON-B", 2, "MON-B", (1920, 0, 3840, 1040))])
        md = ED.SavedDesktops(self.m, saved)
        self.assertEqual([m.name for m in md.get_layout()], ["MON-A", "MON-B"])
        md.move_window_to_desktop(self.key(md, "beta.exe"), "saved:MON-A", 0)
        both = self.setups()[self.both]
        beta = next(w for w in both["Windows"] if w["Exe"].lower().endswith("beta.exe"))
        self.assertEqual((beta["Display"], beta["WorkLeft"]), ("MON-A", 0), "moved in the A + B save")
        self.assertEqual(len(self.setups()[self.one]["Windows"]), 3, "the attached layout's save untouched")
        md.delete_window(self.key(md, "alpha.exe"))
        self.assertEqual(len(self.setups()[self.both]["Windows"]), 2)
        self.assertEqual(len(self.setups()[self.one]["Windows"]), 3)

    def test_a_save_without_work_areas_gets_them_guessed(self):
        path = os.path.join(self.dir, LAYOUT_FILE)
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        for s in data["Setups"]:
            s.pop("Work", None)
            s.pop("Shift", None)
        data["Format"] = 8  # (saved by 1.2.0)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        self.m._layout._load_file()
        saved = self.m.saved_layout(self.both)
        self.assertEqual([m.work for m in saved.monitors], [(0, 0, 1920, 1040), (1920, 0, 3840, 1040)],
                         "where its windows say; the size of the attached display of that name, else 1920 x 1040")

    def test_the_picker_switches_the_editor_to_another_layout(self):
        with mock.patch.object(ED.G, "SetForegroundWindow"):
            self.assertEqual(ED.LayoutEditor.open(self.m), 0)
        ed = ED.LayoutEditor.current()
        try:
            self.assertEqual(ed._mgr.setup, self.one)
            px, py, pw, ph = ed._picker
            self.assertEqual(ed.hit(px + 2, py + 2), ("picker", ed))
            items, rows = ed.picker_rows()
            self.assertEqual([(it.label, it.check, it.trash) if it else None for it in items],
                             [("Default  (in use)", None, False), ("MON-A  (attached now)", True, True),
                              ("MON-A + MON-B", False, True)], "the one shown ticked, a bin after each layout")
            self.assertEqual(rows, [("", None), ("", self.one), ("", self.both)])
            with mock.patch.object(ED.G, "TrackPopupMenu", return_value=ED.ID_ROW + 2), \
                    mock.patch.object(ED.TM, "build_menu", return_value=1), \
                    mock.patch.object(ED.G, "DestroyMenu"):
                ed._clicked("picker", ed)
            self.assertIsNone(ed._menu_painter, "its painter closed with the menu")
            self.assertEqual(ed._mgr.setup, self.both)
            self.assertIn("Layout:  Default:  MON-A + MON-B", ed._picker_text())
            with mock.patch.object(ed._mgr, "monitors", list(reversed(ed._mgr.monitors))):
                self.assertIn("Layout:  Default:  MON-B + MON-A", ed._picker_text(), "in screen order")
            self.assertEqual(sum(len(c.tiles) for c in ed.cards), 3)
            self.assertIn("Monitor 2  —  MON-B", [lb.text.split("  ", 1)[1] for lb in ed.labels
                                                  if lb.text.startswith("\U0001F5A5")])
        finally:
            ED.LayoutEditor.close_open()


class EveryProfile(Base):
    # Edit's pulldown: every profile with its layouts, each with a bin (deleted after a Yes); another profile's layout is
    # edited in its own save
    def setUp(self):
        super().setUp()  # (A + B saved; then A alone: Layouts' setup; not inheriting it: its tests would run here)
        self.b_screen = self.win.screen_list.pop(1)
        self.m.sync()
        self.win.advance(3000)
        self.m.sync()
        self.assertEqual(self.m.save_desktops(), 3)
        self.both, self.one = ("MON-A", "MON-B"), ("MON-A",)
        self.assertGreater(self.m.create_profile("Work"), 0)  # (Work: A alone, in use)
        self.m.create_desktop_and_switch(self.win.screen_list[0].device)
        self.assertEqual(self.m.select_profile(""), 3)  # (Default in use again)

    def open_editor(self):
        with mock.patch.object(ED.G, "SetForegroundWindow"):
            self.assertEqual(ED.LayoutEditor.open(self.m), 0)
        self.addCleanup(ED.LayoutEditor.close_open)
        return ED.LayoutEditor.current()

    def pick(self, ed, row, trash=False, answer=7):
        with mock.patch.object(ED.G, "TrackPopupMenu", return_value=ED.ID_ROW + row), \
                mock.patch.object(ED.TM, "build_menu", return_value=1), mock.patch.object(ED.G, "DestroyMenu"), \
                mock.patch.object(ED.TM.MenuPainter, "trash_at", return_value=trash), \
                mock.patch.object(ED.G, "message_box", return_value=answer) as box:
            ed._clicked("picker", ed)
        return box

    def profile_setups(self, name) -> list:
        with open(os.path.join(self.dir, LAYOUT_FILE), encoding="utf-8") as fh:
            data = json.load(fh)
        setups = data["Setups"] if not name else next(p["Setups"] for p in data["Profiles"] if p["Name"] == name)
        return [tuple(s["Displays"]) for s in setups]

    def test_every_profile_with_its_layouts(self):
        ed = self.open_editor()
        items, rows = ed.picker_rows()
        self.assertEqual([(it.label, it.check, it.trash) if it else None for it in items],
                         [("Default  (in use)", None, False), ("MON-A  (attached now)", True, True),
                          ("MON-A + MON-B", False, True), None, ("Work", None, True),
                          ("MON-A  (attached now)", False, True)],
                         "Default first; a line; Work with a bin (a profile can be deleted), its layouts indented")
        self.assertEqual(rows, [("", None), ("", self.one), ("", self.both), ("Work", None), ("Work", self.one)])

    def test_another_profile_s_layout_is_edited_in_its_own_save(self):
        ed = self.open_editor()
        self.pick(ed, 4)  # (Work's MON-A)
        md = ed._mgr
        self.assertEqual((md.profile, md.setup), ("Work", self.one))
        self.assertIn("Layout:  Work:  MON-A", ed._picker_text())
        self.assertEqual(self.m.profile, "", "the profile in use stays")
        md.create_desktop_and_switch(md.monitors[0].device)  # (the "+": Work's save has one desktop)
        md.move_window_to_desktop(self.key(md, "beta.exe"), md.monitors[0].device, 1)
        work = self.m._layout.saved(self.one, "Work")[0]
        beta = next(e for e in work if e.Exe.lower().endswith("beta.exe"))
        self.assertEqual(beta.Desktop, 1, "Work's save changed")
        default = self.m._layout.saved(self.one)[0]
        self.assertEqual(next(e for e in default if e.Exe.lower().endswith("beta.exe")).Desktop, 0, "Default's not")
        self.assertEqual(self.m.select_profile("Work"), 3)
        self.assertEqual(next(e for e in self.m._layout.saved()[0] if e.Exe.lower().endswith("beta.exe")).Desktop, 1,
                         "used by Work's Load")

    def test_the_default_profile_s_layouts_open_while_another_profile_is_in_use(self):
        # (code review: "" is no name in profile_names(): Default's layouts came back NO_PROFILE)
        self.assertEqual(self.m.select_profile("Work"), 3)
        here = self.m.saved_layout(None, "")
        self.assertNotIsInstance(here, int, "Default's layout of the displays attached now")
        self.assertEqual((here.profile, here.setup), ("", self.one))
        elsewhere = self.m.saved_layout(self.both, "")
        self.assertNotIsInstance(elsewhere, int, "Default's layout of displays not attached")
        self.assertEqual((elsewhere.profile, elsewhere.setup, elsewhere.attached), ("", self.both, False),
                         "its profile kept: edits go to Default's save, not Work's")

    def test_deleting_the_profile_in_use_while_default_is_shown_keeps_editing_working(self):
        # (code review: Default's entries shown were the parsed copy; Default in use now: every edit came back CHANGED)
        self.assertEqual(self.m.select_profile("Work"), 3)
        ed = self.open_editor()
        self.pick(ed, 1)  # (Default's MON-A)
        self.assertEqual(ed._mgr.profile, "")
        self.pick(ed, 3, trash=True, answer=6)  # (Work's bin, Yes)
        self.assertEqual(self.m.profile, "", "Default in use")
        md = ed._mgr
        with mock.patch.object(ED.G, "message_box") as box:
            md.create_desktop_and_switch(md.monitors[0].device)
            md.move_window_to_desktop(self.key(md, "beta.exe"), md.monitors[0].device, 1)
        box.assert_not_called()
        beta = next(e for e in self.m._layout.saved(self.one)[0] if e.Exe.lower().endswith("beta.exe"))
        self.assertEqual(beta.Desktop, 1, "written to Default's save")

    def test_a_profile_s_row_shows_its_first_layout(self):
        ed = self.open_editor()
        self.pick(ed, 3)
        self.assertEqual((ed._mgr.profile, ed._mgr.setup), ("Work", self.one))

    def test_a_layout_s_bin_deletes_it_after_a_yes(self):
        ed = self.open_editor()
        box = self.pick(ed, 2, trash=True, answer=7)  # (No)
        self.assertIn('Delete the saved layout "MON-A + MON-B" of Default?', box.call_args.args[0])
        self.assertTrue(box.call_args.args[1] & ED.G.MB_DEFBUTTON2, "No is the default")
        self.assertIn(self.both, self.profile_setups(""))
        self.pick(ed, 2, trash=True, answer=ED.G.IDYES)
        self.assertNotIn(self.both, self.profile_setups(""))
        self.assertEqual(self.profile_setups("Work"), [self.one], "Work's untouched")
        self.assertEqual(self.m.saved_setups(), [self.one])
        _, rows = ed.picker_rows()  # (renumbered: Default has one layout left)
        self.pick(ed, rows.index(("Work", self.one)), trash=True, answer=ED.G.IDYES)
        self.assertEqual(self.profile_setups("Work"), [], "another profile's layout deleted in its save")
        self.assertEqual(self.profile_setups(""), [self.one])

    def test_the_layout_shown_deleted_shows_the_attached_one_in_use(self):
        ed = self.open_editor()
        self.pick(ed, 4)  # (Work's MON-A shown)
        self.pick(ed, 4, trash=True, answer=ED.G.IDYES)
        self.assertEqual((ed._mgr.profile, ed._mgr.setup), (None, self.one), "the profile in use's, attached")

    def test_a_profile_s_bin_deletes_it_after_a_yes(self):
        ed = self.open_editor()
        box = self.pick(ed, 3, trash=True, answer=7)
        self.assertIn('Delete profile "Work"?', box.call_args.args[0])
        self.assertNotIn("in use", box.call_args.args[0])
        self.assertEqual(self.m.profile_names(), ["Work"])
        self.pick(ed, 3, trash=True, answer=ED.G.IDYES)
        self.assertEqual(self.m.profile_names(), [])
        items, _ = ed.picker_rows()
        self.assertEqual([it.label if it else None for it in items],
                         ["Default  (in use)", "MON-A  (attached now)", "MON-A + MON-B"])

    def test_the_profile_in_use_deleted_says_so_and_default_is_used(self):
        self.assertEqual(self.m.select_profile("Work"), 3)
        ed = self.open_editor()
        self.assertEqual(ed._shown_profile(), "Work")
        _, rows = ed.picker_rows()
        work_row = rows.index(("Work", None))
        box = self.pick(ed, work_row, trash=True, answer=ED.G.IDYES)
        self.assertIn('in use: "Default" is used from now on', box.call_args.args[0])
        self.assertEqual(self.m.profile, "")
        self.assertEqual(ed._shown_profile(), "", "the editor shows Default's now")

    def test_default_has_no_bin_and_a_failed_delete_is_told(self):
        ed = self.open_editor()
        items, _ = ed.picker_rows()
        self.assertFalse(items[0].trash)
        with mock.patch.object(LY, "write_json", return_value=False):
            box = self.pick(ed, 2, trash=True, answer=ED.G.IDYES)
        self.assertEqual(box.call_args.args[0], ED.L.t("ed.deleteFailed"))
        self.assertIn(self.both, self.profile_setups(""))

    def test_the_menu_is_drawn_by_the_tray_s_painter(self):
        ed = self.open_editor()
        seen = {}
        with mock.patch.object(ED.G, "TrackPopupMenu", side_effect=lambda *a: seen.setdefault(
                "painter", ed._menu_painter) and 0), \
                mock.patch.object(ED.TM, "build_menu", return_value=1), mock.patch.object(ED.G, "DestroyMenu"):
            ed._clicked("picker", ed)
        self.assertIsInstance(seen["painter"], ED.TM.MenuPainter, "owner-drawn: bins and ticks")
        p = mock.Mock()
        p.measure.return_value = p.draw.return_value = True
        ed._menu_painter = p
        self.assertEqual(ed.on_message(ED.TM.WM_DRAWITEM, 0, 5), 1)
        p.draw.assert_called_once_with(5)
        ed._menu_painter = None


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
