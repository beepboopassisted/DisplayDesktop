# Profiles (tray menu: the item above Load, its submenu on the left): independent saves in layout.json (file format
# 11: "Profiles" + "Profile"; the file's own "Setups" = the default profile, shown as "Default"). Save, Load, Edit
# and Clear work on the profile in use; clicking one in the submenu loads it at once, its delete glyph deletes it
# (asked first), Add Profile saves where every window is now as a new one (a name asked: names that read as the
# default profile are refused). Allow Resize is one list for every profile; Clear All takes the profiles too.
from __future__ import annotations

import winlogon_guard  # noqa: F401 (never Windows' real "restart apps" option)

import json
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from src import layout as LY
from src import paths
from src import profile_window as PW
from src import profiles as P
from src import tray as T
from src.settings_window import _IsWindowEnabled
from src.desktop_manager import STARTUP_GRACE_MS
from src.paths import LAYOUT_FILE

from test_desktop_manager import Base

D1, D2 = r"\\.\DISPLAY1", r"\\.\DISPLAY2"
BROWSER = dict(exe=r"C:\Program Files\Web Browser\browser.exe", cls="BrowserWindowClass")
EDITOR = dict(exe=r"C:\Apps\Code Editor\editor.exe", cls="EditorWindow")

# The user's rule: never ".default", "default", "Profile: default", "default profile" or anything like them, in any
# case, spelling or leetspeak; "New Default", "Default backup", "default.old" are fine
REFUSED = [
    ".default", "default", "Default", "DEFAULT", "dEfAuLt", "  default  ", "Default.", "default-", "DEFAULT_PROFILE",
    "Profile: default", "default profile", "Default Profile", "profile default", "profile.default",
    "Profile - Default", "default (profile)", "the default profile", "The Default", "my default", "current default",
    "default layout", "Default Settings", "default mode", "defaultprofile", "MyDefaultProfile",
    "d3f4ul7", "D3F4U17", "|)3|=@|_|£+", "dephault", "deefault", "dee fawlt",
    "defualt", "deafult", "defaul", "efault", "dfault", "deault", "defaults", "Default2", "default1",
    "default!", "default!!!!", "¡default!", "~*default*~", "[default]", "(default)", "<default>",
    "d e f a u l t", "d.e.f.a.u.l.t", "d-e-f-a-u-l-t", "de fault", "defa ult",
    "default default", "defaultdefault", "default, default", "d3fault!d3fault",
    "dflt", "DFLT", "deflt", "défault", "dęfault", "DefauIt",
    "dеfault",  # (Cyrillic е)
    "defaulτ",  # (Greek tau)
    "ｄｅｆａｕｌｔ", "𝐝𝐞𝐟𝐚𝐮𝐥𝐭", "ⓓⓔⓕⓐⓤⓛⓣ", "ᴅᴇꜰᴀᴜʟᴛ", "🅳🅴🅵🅰🆄🅻🆃",
    "ʇlnɐɟǝp",  # (upside down)
    "ƚluɒꟻɘb",  # (mirrored)
]
ALLOWED = [
    "New Default", "Default backup", "default.old", "Default 2", "Default (2)", "Default #2", "default v2",
    "Default copy", "default-ish", "Old default", "Default Work", "Defaulter",
    "Work", "Gaming", "Dual monitors", "Laptop only", "Coding", "Movies", "Office", "Home", "Night", "Presentation",
    "Fault", "Faulty", "Defa", "Defile", "Detail", "Def Jam", "Profile", "Layout 1", "Desk",
]


class NameFilter(unittest.TestCase):
    def test_names_that_read_as_the_default_profile_are_refused(self):
        for name in REFUSED:
            with self.subTest(name=name):
                self.assertTrue(P.reads_as_default(name))
                self.assertEqual(P.name_problem(name), "prof.nameDefault")

    def test_another_word_makes_it_another_name(self):
        for name in ALLOWED:
            with self.subTest(name=name):
                self.assertFalse(P.reads_as_default(name))
                self.assertEqual(P.name_problem(name), "")

    def test_the_other_reasons(self):
        self.assertEqual(P.name_problem(""), "prof.nameEmpty")
        self.assertEqual(P.name_problem("   "), "prof.nameEmpty")
        self.assertEqual(P.name_problem("x" * P.NAME_MAX), "")
        self.assertEqual(P.name_problem("x" * (P.NAME_MAX + 1)), "prof.nameLong")
        for bad in ("Work\t", "Wo\u200brk", "\u202etluafed", "Work\n", "Wo\ue000rk"):  # (tab, zero-width, override)
            self.assertEqual(P.name_problem(bad), "prof.nameChars", repr(bad))
        self.assertEqual(P.name_problem("work", ["Work"]), "prof.nameTaken", "letter case aside")
        self.assertEqual(P.name_problem("  Work  ", ["Work"]), "prof.nameTaken")
        self.assertEqual(P.name_problem("ＷＯＲＫ", ["Work"]), "prof.nameTaken", "compatibility forms aside")
        self.assertEqual(P.name_problem("Work 2", ["Work"]), "")

    def test_names_are_kept_clean(self):
        self.assertEqual(P.clean("  Work \u00a0  space  "), "Work space")
        self.assertEqual(P.name_key("Work  Space"), P.name_key("work space"))

    def test_every_reason_has_its_text(self):
        from src import strings as L
        for key in ("prof.nameEmpty", "prof.nameLong", "prof.nameChars", "prof.nameDefault", "prof.nameTaken"):
            self.assertNotEqual(L.t(key), key)
        self.assertIn(str(P.NAME_MAX), L.f("prof.nameLong", P.NAME_MAX))

    def test_fast_enough_to_check_as_it_is_typed(self):
        import time
        start = time.perf_counter()
        for name in ("x" * P.NAME_MAX, "|" * P.NAME_MAX, "\ufdfa" * P.NAME_MAX, "d e f a u l t " * 2):
            P.reads_as_default(name)
        self.assertLess(time.perf_counter() - start, 0.5)


class Profiles(Base):
    def setUp(self):
        super().setUp()
        self.b = self.win.add("Page", 0, rect=(100, 100, 900, 700), **BROWSER)
        self.e = self.win.add("Notes", 0, rect=(200, 150, 1000, 750), **EDITOR)
        self.m = self.running()

    def running(self):
        m = self.manager()
        m.sync()
        self.win.advance(STARTUP_GRACE_MS + 1)  # (past the startup grace)
        m.sync()
        return m

    def data(self) -> dict:
        with open(os.path.join(self.dir, LAYOUT_FILE), encoding="utf-8") as fh:
            return json.load(fh)

    def write(self, data: dict) -> None:
        # (a file written by hand: the running manager ends first, a new one reads it)
        self.m.end()
        with open(os.path.join(self.dir, LAYOUT_FILE), "w", encoding="utf-8") as fh:
            json.dump(dict(data, Format=paths.FORMAT), fh)

    def rect(self, h):
        return self.win.windows[h].rect

    def move(self, h, rect):
        self.win.windows[h].rect = rect
        self.m.sync()

    def lefts(self, setups) -> list:
        return sorted(w["Left"] for s in setups for w in s["Windows"])

    def test_no_profile_made_the_file_is_as_before(self):
        self.assertEqual(self.m.save_desktops(), 2)
        self.assertEqual(set(self.data()), {"Setups", "Format"})
        self.assertEqual((self.m.profile, self.m.profile_names()), ("", []))

    def test_create_saves_where_every_window_is_as_the_profile_in_use(self):
        self.assertEqual(self.m.save_desktops(), 2)  # (the default profile's save)
        self.move(self.b, (300, 300, 1100, 900))
        self.assertEqual(self.m.create_profile("  Work  "), 2)
        self.assertEqual((self.m.profile, self.m.profile_names()), ("Work", ["Work"]), "kept clean")
        d = self.data()
        self.assertEqual(d["Profile"], "Work")
        self.assertEqual([p["Name"] for p in d["Profiles"]], ["Work"])
        self.assertEqual(self.lefts(d["Profiles"][0]["Setups"]), [200, 300], "where the windows are now")
        self.assertEqual(self.lefts(d["Setups"]), [100, 200], "the default profile's save kept")

    def test_save_and_load_use_the_profile_in_use(self):
        self.m.save_desktops()
        self.m.create_profile("Work")
        self.move(self.b, (500, 500, 1300, 1100))
        self.assertEqual(self.m.save_desktops(), 2)
        d = self.data()
        self.assertEqual(self.lefts(d["Profiles"][0]["Setups"]), [200, 500], "Save: into Work")
        self.assertEqual(self.lefts(d["Setups"]), [100, 200], "default untouched")
        self.move(self.b, (10, 10, 810, 610))
        self.m.load_desktops()
        self.m.sync()
        self.assertEqual(self.rect(self.b), (500, 500, 1300, 1100), "Load: Work's place")

    def test_selecting_a_profile_loads_it(self):
        self.m.save_desktops()  # (default: the browser at 100)
        self.move(self.b, (400, 400, 1200, 1000))
        self.m.create_profile("Work")  # (Work: at 400)
        self.assertEqual(self.m.select_profile(""), 2)
        self.m.sync()
        self.assertEqual(self.m.profile, "")
        self.assertEqual(self.rect(self.b), (100, 100, 900, 700), "default's place")
        self.assertNotIn("Profile", self.data(), "the default one in use: no Profile key")
        self.assertEqual(self.m.select_profile("Work"), 2)
        self.m.sync()
        self.assertEqual(self.rect(self.b), (400, 400, 1200, 1000), "Work's place")
        self.assertEqual(self.data()["Profile"], "Work")
        self.assertEqual(self.m.select_profile("Gone"), LY.NO_PROFILE)
        self.assertEqual(self.m.profile, "Work")

    def test_a_profile_picked_starts_apps_as_load_s_checkbox_says(self):
        # (Load's Auto-Restore Applications checkbox: a profile picked loads as Load does)
        self.m.save_desktops()
        self.m.create_profile("Work")
        for start in (False, True):
            with mock.patch.object(self.m, "_start_saved_apps") as started:
                self.assertEqual(self.m.select_profile("" if start else "Work", start_apps=start), 2)
            self.assertEqual(started.call_count, int(start), start)

    def test_a_profile_saved_nothing_for_these_displays_loads_nothing(self):
        self.m.create_profile("Work")
        self.assertEqual(self.m.select_profile(""), 0, "default has no save: 0 windows")
        self.assertEqual(self.m.profile, "")

    def test_profiles_are_kept_across_a_restart(self):
        self.m.save_desktops()
        self.m.create_profile("Work")
        self.m.create_profile("Gaming")
        self.m.end()
        m = self.manager()
        self.assertEqual((m.profile, m.profile_names()), ("Gaming", ["Work", "Gaming"]))
        self.assertEqual(m.select_profile("Work"), 2)

    def test_delete_another_profile(self):
        self.m.create_profile("Work")
        self.m.create_profile("Gaming")
        self.assertEqual(self.m.delete_profile("Work"), 0)
        self.assertEqual((self.m.profile, self.m.profile_names()), ("Gaming", ["Gaming"]))
        self.assertEqual([p["Name"] for p in self.data()["Profiles"]], ["Gaming"])
        self.assertEqual(self.m.delete_profile("Work"), LY.NO_PROFILE)
        self.assertEqual(self.m.delete_profile(""), LY.NO_PROFILE, "default can't be deleted")

    def test_deleting_the_profile_in_use_goes_back_to_the_default_one_without_loading(self):
        self.m.save_desktops()  # (default: the browser at 100)
        self.move(self.b, (400, 400, 1200, 1000))
        self.m.create_profile("Work")
        self.move(self.b, (600, 600, 1400, 1200))
        self.assertEqual(self.m.delete_profile("Work"), 0)
        self.m.sync()
        self.assertEqual((self.m.profile, self.m.profile_names()), ("", []))
        self.assertEqual(self.rect(self.b), (600, 600, 1400, 1200), "nothing loaded")
        self.assertEqual(set(self.data()), {"Setups", "Format"}, "the file as before profiles")
        self.assertEqual(self.lefts(self.data()["Setups"]), [100, 200], "default's save is back in use")
        self.m.load_desktops()
        self.m.sync()
        self.assertEqual(self.rect(self.b), (100, 100, 900, 700))

    def test_create_refuses_names_and_too_many(self):
        self.assertEqual(self.m.create_profile(".default"), LY.BAD_NAME)
        self.assertEqual(self.m.create_profile("Profile: d3fault"), LY.BAD_NAME)
        self.assertEqual(self.m.create_profile(""), LY.BAD_NAME)
        for i in range(LY.MAX_PROFILES):
            self.assertGreaterEqual(self.m.create_profile(f"P{i}"), 0)
        self.assertEqual(self.m.create_profile("p0"), LY.BAD_NAME, "taken")
        self.assertEqual(self.m.create_profile("One more"), LY.TOO_MANY)
        self.assertEqual(len(self.m.profile_names()), LY.MAX_PROFILES)

    def test_a_failed_write_changes_nothing(self):
        self.m.save_desktops()
        before = self.data()
        with mock.patch.object(LY, "write_json", return_value=False):
            self.assertEqual(self.m.create_profile("Work"), -1)
            self.assertEqual((self.m.profile, self.m.profile_names()), ("", []))
        self.m.create_profile("Work")
        with mock.patch.object(LY, "write_json", return_value=False):
            self.assertEqual(self.m.select_profile(""), -1)
            self.assertEqual(self.m.delete_profile("Work"), -1)
        self.assertEqual((self.m.profile, self.m.profile_names()), ("Work", ["Work"]))
        self.assertNotEqual(before, self.data())

    def test_a_save_that_can_t_be_read_now_is_never_written_over(self):
        self.m.create_profile("Work")
        with mock.patch.object(self.m._layout, "read_problem", return_value=LY.NOT_READ_YET):
            self.assertEqual(self.m.create_profile("Gaming"), LY.NOT_READ_YET)
            self.assertEqual(self.m.select_profile(""), LY.NOT_READ_YET)
            self.assertEqual(self.m.delete_profile("Work"), LY.NOT_READ_YET)
            self.assertEqual(self.m.profiles_problem(), LY.NOT_READ_YET)
        self.assertEqual(self.m.profile_names(), ["Work"])

    def test_edit_changes_the_profile_in_use_only(self):
        self.m.save_desktops()
        self.m.create_profile("Work")
        saved = self.m.saved_layout()
        entry = next(e for e in saved.entries if e.Exe == BROWSER["exe"])
        self.assertEqual(self.m.write_saved({entry: {"Desktop": 1}}, {}), 0)
        d = self.data()
        self.assertEqual(sorted(w["Desktop"] for s in d["Profiles"][0]["Setups"] for w in s["Windows"]), [0, 1])
        self.assertEqual(sorted(w["Desktop"] for s in d["Setups"] for w in s["Windows"]), [0, 0])

    def test_allow_resize_is_one_list_for_every_profile(self):
        self.m.save_desktops()
        self.m.create_profile("Work")
        key = LY.resize_key(BROWSER["exe"], "")
        self.assertEqual(self.m.set_resize(key, True), 0)
        self.m.select_profile("")
        self.assertIn(key, self.m.resize_apps())
        self.assertEqual(self.data()["Resize"], [{"Exe": BROWSER["exe"].lower()}])

    def test_clear_current_displays_clears_the_profile_in_use_only(self):
        self.m.save_desktops()
        self.m.create_profile("Work")
        self.m.clear_desktops()
        d = self.data()
        self.assertEqual(d["Profiles"][0]["Setups"], [], "Work's save of these displays gone")
        self.assertEqual(self.lefts(d["Setups"]), [100, 200], "default's kept")
        self.assertEqual(self.m.profile, "Work")

    def test_clear_all_takes_every_profile(self):
        self.m.save_desktops()
        self.m.create_profile("Work")
        self.m.set_resize(LY.resize_key(BROWSER["exe"], ""), True)
        self.m.clear_desktops(every_setup=True)
        self.assertEqual(self.data(), {"Setups": [], "Format": paths.FORMAT})
        self.assertEqual((self.m.profile, self.m.profile_names()), ("", []))

    def test_other_displays_saves_stay_in_each_profile(self):
        self.m.save_desktops()
        self.m.create_profile("Work")
        other = {"Displays": ["MON-X"], "Windows": [dict(Exe="x.exe", Class="X", Display="MON-X", Order=1)]}
        d = self.data()
        d.pop("Format")
        d["Profiles"][0]["Setups"].append(other)
        self.write(d)
        m = self.manager()
        m.sync()
        self.assertEqual(m.select_profile(""), 2)
        self.assertEqual(m.select_profile("Work"), 2)
        kept = [s for s in self.data()["Profiles"][0]["Setups"] if s["Displays"] == ["MON-X"]]
        self.assertEqual([w["Exe"] for s in kept for w in s["Windows"]], ["x.exe"], "kept through both switches")

    def test_odd_profiles_in_the_file_are_skipped(self):
        setups = [{"Displays": ["MON-A"], "Windows": []}]
        self.write({"Setups": setups, "Profile": "Nowhere",
                    "Profiles": [{"Name": "Work", "Setups": setups}, {"Name": "WORK", "Setups": setups}, "junk",
                                 {"Name": "", "Setups": []}, {"Name": "Wo​rk", "Setups": []},
                                 {"Name": "x" * 40, "Setups": []}, {"Setups": []}, {"Name": " Gaming ", "Setups": 5},
                                 {"Name": "Tab\there", "Setups": []}]})
        m = self.manager()
        self.assertEqual((m.profile, m.profile_names()), ("", ["Work", "Gaming", "Tab here"]),
                         "unknown Profile: the default one; names read clean")
        self.assertEqual(m.select_profile("Gaming"), 0, "its odd Setups: nothing saved")

    def test_a_bad_window_in_any_profile_makes_the_file_damaged(self):
        self.write({"Setups": [], "Profiles": [{"Name": "Work", "Setups": [
            {"Displays": ["MON-A"], "Windows": [{"Exe": 5}]}]}]})
        m = self.manager()
        self.assertEqual((m.profile, m.profile_names()), ("", []), "as a bad window in the default profile's")

    def test_a_format_10_file_reads_as_the_default_profile(self):
        setups = [{"Displays": ["MON-A"], "Windows": [dict(Exe=BROWSER["exe"], Class=BROWSER["cls"],
                                                          Display="MON-A", Left=50, Top=50, Right=850, Bottom=650)]}]
        self.m.end()
        with open(os.path.join(self.dir, LAYOUT_FILE), "w", encoding="utf-8") as fh:
            json.dump({"Setups": setups, "Format": 10}, fh)
        m = self.manager()
        self.assertEqual((m.profile, m.profile_names()), ("", []))
        self.assertEqual(len(m._layout.saved(("MON-A",))[0]), 1)
        self.assertGreaterEqual(paths.FORMAT, 11)

    def test_a_folder_move_with_the_same_profiles_reads_nothing_again(self):
        self.m.save_desktops()
        self.m.create_profile("Work")
        with mock.patch.object(self.m._layout, "_load_file") as load:
            self.m._layout.adopt_file()
        load.assert_not_called()


class FakeManager:
    # The tray's view of the manager's profiles
    def __init__(self, names=(), profile="", result=2, problem=0):
        self.names, self.profile, self.result, self.problem = list(names), profile, result, problem
        self.calls = []

    def profile_names(self):
        return list(self.names)

    def profiles_problem(self):
        return self.problem

    def select_profile(self, name, start_apps=True):
        self.calls.append(("select", name))
        self.start_apps = start_apps
        if self.result >= 0:
            self.profile = name
        return self.result

    def delete_profile(self, name):
        self.calls.append(("delete", name))
        if self.result >= 0:
            self.names.remove(name)
            if self.profile == name:
                self.profile = ""
        return min(self.result, 0)

    def create_profile(self, name):
        self.calls.append(("create", name))
        if self.result >= 0:
            self.names.append(name)
            self.profile = name
        return self.result


class TrayStandIn:
    # TrayApp's profile actions on a stand-in (no tray window): balloons and the key question recorded
    profile_clicked = T.TrayApp.profile_clicked
    select_profile = T.TrayApp.select_profile
    delete_profile = T.TrayApp.delete_profile
    add_profile = T.TrayApp.add_profile
    run_command = T.TrayApp.run_command
    _ask = T.TrayApp._ask
    _confirm = T.TrayApp._confirm
    _profile_failed = T.TrayApp._profile_failed

    def __init__(self, mgr):
        self.mgr, self.exiting, self._asking_unreadable = mgr, False, False
        self.balloon, self.ask_key = mock.Mock(), mock.Mock()



class PickedLikeLoad(unittest.TestCase):
    def test_a_profile_clicked_starts_apps_only_while_load_s_checkbox_is_ticked(self):
        for stored in (True, False):
            mgr = FakeManager(names=["Work"])
            app = TrayStandIn(mgr)
            with mock.patch.object(T.settings, "get", side_effect={"LoadApps": stored}.get), \
                    mock.patch.object(T.console, "log"), mock.patch.object(T, "_close_open"):
                app.profile_clicked("Work", False)
            self.assertEqual((mgr.calls, mgr.start_apps), ([("select", "Work")], stored))


class DeleteWhileEditShowsIt(unittest.TestCase):
    # (code review: Edit showing a profile that isn't in use stayed open on it once deleted from the tray)
    def test_edit_showing_the_deleted_profile_closes(self):
        mgr = mock.Mock()
        mgr.profile = "A"
        mgr.delete_profile.return_value = 0
        app = TrayStandIn(mgr)
        app._ask = lambda text: True
        shown = mock.Mock()
        shown._shown_profile.return_value = "B"
        editor = mock.Mock()
        editor.current.return_value = shown
        with mock.patch.object(T, "_loaded", return_value=editor), mock.patch.object(T, "_close_open") as close:
            app.delete_profile("B")
            close.assert_called_once_with("LayoutEditor")
            close.reset_mock()
            shown._shown_profile.return_value = "C"
            app.delete_profile("B")
            close.assert_not_called()

class ProfileMenu(unittest.TestCase):
    def sub(self, profile="", names=()):
        item = next(it for it in T.TrayApp.menu_items(profile, names) if it and it.id == T.ID_PROFILE)
        return item.sub

    def test_the_profile_in_use_sits_between_two_lines_above_load(self):
        items = T.TrayApp.menu_items("Work", ["Work"])
        i = next(i for i, it in enumerate(items) if it and it.id == T.ID_PROFILE)
        self.assertEqual(items[i].label, "Work")
        self.assertIsNone(items[i - 1])
        self.assertIsNone(items[i + 1])
        self.assertEqual(items[i + 2].id, T.ID_LOAD)
        self.assertEqual(next(it.label for it in T.TrayApp.menu_items() if it and it.id == T.ID_PROFILE), "Default")

    def test_its_submenu_default_on_top_then_the_others_a_to_z_then_add_profile(self):
        sub = self.sub("work 2", ["work 10", "Beta", "work 2", "alpha"])
        self.assertEqual([it.label if it else None for it in sub],
                         ["Default", None, "alpha", "Beta", "work 2", "work 10", None, "Add Profile"],
                         "A-Z, letter case aside, numbers by value")
        rows = [it for it in sub if it and it.id != T.ID_ADD_PROFILE]
        self.assertEqual([it.id for it in rows], [T.ID_PROFILE_ROW + i for i in range(5)])
        self.assertEqual([it.check for it in rows], [False, False, False, True, False], "the one in use ticked")
        self.assertEqual([it.trash for it in rows], [False, True, True, True, True], "Default can't be deleted")
        add = sub[-1]
        self.assertEqual((add.check, add.trash, add.grey), (False, False, False), "in the check column, like the rows")
        self.assertEqual(T.TrayApp.profile_rows(["work 10", "Beta", "work 2", "alpha"]),
                         ["", "alpha", "Beta", "work 2", "work 10"])

    def test_no_line_under_default_without_profiles(self):
        sub = self.sub()
        self.assertEqual([it.label if it else None for it in sub], ["Default", None, "Add Profile"])
        self.assertTrue(sub[0].check)

    def test_add_profile_is_greyed_with_every_profile_made(self):
        names = [f"P{i}" for i in range(LY.MAX_PROFILES)]
        self.assertTrue(self.sub("", names)[-1].grey)
        self.assertFalse(self.sub("", names[1:])[-1].grey)
        self.assertEqual(LY.MAX_PROFILES, 10, "user's rule")

    def show(self, mgr, chosen=0, on_trash=False):
        # TrayApp.show_menu on a stand-in: (what the painter was given, TrackPopupMenu's flags, the row clicked)
        seen, clicked, ran = {}, [], []
        painter = mock.Mock()
        painter.trash_at.return_value = on_trash
        app = SimpleNamespace(hwnd=0, _menu_painter=None, mgr=mgr, run_command=ran.append,
                              profile_clicked=lambda name, trash: clicked.append((name, trash)))
        with mock.patch.object(T.TM, "build_menu", return_value=1), \
                mock.patch.object(T.G, "TrackPopupMenu", return_value=chosen) as track, \
                mock.patch.object(T.G, "SetForegroundWindow"), mock.patch.object(T.G, "PostMessageW"), \
                mock.patch.object(T.G, "DestroyMenu"), mock.patch.object(T.N, "cursor_pos", return_value=(5, 6)), \
                mock.patch.object(T.TM, "MenuPainter", side_effect=lambda h, items, dpi: seen.setdefault(
                    "items", items) and painter):
            T.TrayApp.show_menu(app)
        return seen["items"], track.call_args[0][1], clicked, ran, painter

    def test_show_menu_asks_the_manager_and_opens_the_submenu_on_the_left(self):
        items, flags, _, _, _ = self.show(FakeManager(["Work", "Gaming"], "Gaming"))
        labels = [it.label for it in items]
        self.assertIn("Gaming", labels)
        self.assertEqual(labels.count("Gaming"), 2, "the item and its row, both drawn by the painter")
        self.assertIn("Add Profile", labels)
        self.assertTrue(flags & T.TM.TPM_LAYOUTRTL, "right to left: its submenu opens on the left")

    def test_a_manager_without_profiles_shows_default(self):
        items, _, _, _, _ = self.show(SimpleNamespace(profile=5))
        self.assertIn("Default", [it.label for it in items])

    def test_a_row_chosen_is_the_profile_of_that_row(self):
        mgr = FakeManager(["Work", "Gaming"], "")
        _, _, clicked, ran, painter = self.show(mgr, T.ID_PROFILE_ROW + 1)
        self.assertEqual((clicked, ran), ([("Gaming", False)], []), "rows A-Z: Default, Gaming, Work")
        painter.trash_at.assert_called_once_with(T.ID_PROFILE_ROW + 1, (5, 6))
        _, _, clicked, _, _ = self.show(mgr, T.ID_PROFILE_ROW + 2, on_trash=True)
        self.assertEqual(clicked, [("Work", True)], "clicked on its delete glyph")
        _, _, clicked, ran, _ = self.show(mgr, T.ID_ADD_PROFILE)
        self.assertEqual((clicked, ran), ([], [T.ID_ADD_PROFILE]))
        _, _, clicked, ran, _ = self.show(mgr, T.ID_PROFILE_ROW + 3)
        self.assertEqual((clicked, ran), ([], []), "no such row")

    def click(self, app, name, trash=False, answer=7):
        with mock.patch.object(T.G, "message_box", return_value=answer) as box, mock.patch.object(T.console, "log"), \
                mock.patch.object(T, "_close_open") as close:
            app.profile_clicked(name, trash)
        return box, close

    def test_clicking_a_profile_loads_it_at_once(self):
        mgr = FakeManager(["Work"], "")
        app = TrayStandIn(mgr)
        box, close = self.click(app, "Work")
        box.assert_not_called()
        self.assertEqual(mgr.calls, [("select", "Work")])
        close.assert_called_once_with("LayoutEditor")
        app.balloon.assert_not_called()
        box, close = self.click(app, "Work")
        self.assertEqual(mgr.calls, [("select", "Work")], "the one in use: nothing to do")
        self.click(app, "")
        self.assertEqual(mgr.calls, [("select", "Work"), ("select", "")])

    def test_loading_a_profile_with_nothing_saved_says_so(self):
        app = TrayStandIn(FakeManager(["Work"], "", result=0))
        self.click(app, "Work")
        self.assertIn('Nothing is saved in "Work"', app.balloon.call_args[0][0])

    def test_a_failed_load_says_why(self):
        mgr = FakeManager(["Work"], "", result=LY.NOT_READ_YET)
        app = TrayStandIn(mgr)
        _, close = self.click(app, "Work")
        self.assertEqual(app.balloon.call_args[0][0],
                         "Profile not loaded: the saved desktops are in use. Try again shortly.")
        self.assertTrue(app.balloon.call_args.kwargs["warning"])
        close.assert_not_called()
        app.ask_key.assert_not_called()
        mgr.result = LY.LOCKED
        self.click(app, "Work")
        app.ask_key.assert_called_once()

    def test_the_delete_glyph_asks_first(self):
        mgr = FakeManager(["Work", "Gaming"], "Gaming")
        app = TrayStandIn(mgr)
        box, _ = self.click(app, "Work", trash=True)  # (No)
        self.assertIn('Delete profile "Work"?', box.call_args[0][0])
        self.assertNotIn("in use", box.call_args[0][0])
        self.assertTrue(box.call_args[0][1] & T.G.MB_DEFBUTTON2, "No is the default")
        self.assertEqual(mgr.calls, [])
        _, close = self.click(app, "Work", trash=True, answer=T.G.IDYES)
        self.assertEqual(mgr.calls, [("delete", "Work")])
        close.assert_not_called()
        box, close = self.click(app, "Gaming", trash=True, answer=T.G.IDYES)
        self.assertIn('in use: "Default" is used from now on', box.call_args[0][0])
        self.assertEqual((mgr.profile, mgr.names), ("", []))
        close.assert_called_once_with("LayoutEditor")

    def test_default_is_never_deleted(self):
        mgr = FakeManager(["Work"], "Work")
        box, _ = self.click(TrayStandIn(mgr), "", trash=True)
        box.assert_not_called()
        self.assertEqual(mgr.calls, [("select", "")])

    def test_a_failed_delete_says_why(self):
        mgr = FakeManager(["Work"], "", result=-1)
        app = TrayStandIn(mgr)
        self.click(app, "Work", trash=True, answer=T.G.IDYES)
        self.assertEqual(app.balloon.call_args[0][0],
                         "Profile not deleted: the settings folder can't be reached or written.")

    def add(self, app, name):
        with mock.patch.object(PW, "ask_name", return_value=name) as ask, mock.patch.object(T.console, "log"), \
                mock.patch.object(T, "_close_open") as close:
            app.run_command(T.ID_ADD_PROFILE)
        return ask, close

    def test_add_profile_asks_a_name(self):
        mgr = FakeManager(["Work"], "")
        app = TrayStandIn(mgr)
        ask, close = self.add(app, None)
        self.assertEqual(ask.call_args[0][1], ["Work"], "the names taken")
        self.assertEqual(mgr.calls, [])
        close.assert_not_called()
        _, close = self.add(app, "Gaming")
        self.assertEqual(mgr.calls, [("create", "Gaming")])
        self.assertEqual(mgr.profile, "Gaming")
        close.assert_called_once_with("LayoutEditor")

    def test_add_profile_asks_nothing_while_the_saves_can_t_be_read(self):
        for problem, words in ((LY.NOT_READ_YET, "in use"), (LY.NOT_READABLE, "can't be read"),
                               (LY.LOCKED, "another key"), (-1, "can't be reached")):
            app = TrayStandIn(FakeManager(problem=problem))
            ask, _ = self.add(app, "Gaming")
            ask.assert_not_called()
            self.assertTrue(app.balloon.call_args[0][0].startswith("Profile not created: "))
            self.assertIn(words, app.balloon.call_args[0][0])
            self.assertEqual(app.ask_key.called, problem == LY.LOCKED)

    def test_a_name_refused_after_all_says_why(self):
        app = TrayStandIn(FakeManager(["Work"], result=LY.BAD_NAME))
        self.add(app, "work")
        self.assertEqual(app.balloon.call_args[0][0], "Profile not created: A profile has that name already.")
        app = TrayStandIn(FakeManager(result=LY.TOO_MANY))
        self.add(app, "Gaming")
        self.assertEqual(app.balloon.call_args[0][0], "Profile not created: there are 10 profiles already.")

    def test_nothing_while_recovery_waits_for_an_answer(self):
        mgr = FakeManager(["Work"], "")
        app = TrayStandIn(mgr)
        app._asking_unreadable = True
        self.click(app, "Work")
        self.click(app, "Work", trash=True, answer=T.G.IDYES)
        ask, _ = self.add(app, "Gaming")
        ask.assert_not_called()
        self.assertEqual(mgr.calls, [])
        self.assertEqual(app.balloon.call_count, 3)
        self.assertIn("Recovery", app.balloon.call_args[0][0])

    def test_nothing_while_exiting(self):
        mgr = FakeManager(["Work"], "")
        app = TrayStandIn(mgr)
        app.exiting = True
        self.click(app, "Work")
        self.add(app, "Gaming")
        self.assertEqual(mgr.calls, [])

    def test_the_name_question_closes_at_exit(self):
        import inspect
        self.assertIn('_close_open("NameWindow")', inspect.getsource(T.TrayApp._stop_and_restore))


class NameQuestion(unittest.TestCase):
    def open(self, taken=()):
        with mock.patch.object(PW.G, "SetForegroundWindow"):
            win = PW.NameWindow(taken)
        self.addCleanup(lambda: win.hwnd and win.destroy())
        return win

    def type(self, win, text):
        PW._SetWindowTextW(win._controls[PW.ID_NAME], text)  # (EN_CHANGE: checked as typed)

    def state(self, win):
        return _IsWindowEnabled(win._controls[PW.IDOK]), PW.N.get_title(win._controls[PW.ID_NAME_STATUS])

    def test_why_a_name_can_t_be_used_shows_as_it_is_typed(self):
        win = self.open(["Work"])
        self.assertEqual(self.state(win), (False, ""), "empty: OK greyed, nothing said")
        self.type(win, "Profile: .d3fault")
        self.assertEqual(self.state(win), (False, "That name reads as the default profile: choose another."))
        self.type(win, "work")
        self.assertEqual(self.state(win), (False, "A profile has that name already."))
        self.type(win, "x" * 40)
        self.assertEqual(self.state(win), (False, f"At most {P.NAME_MAX} characters."))
        self.type(win, "  Default backup ")
        self.assertEqual(self.state(win), (True, ""))
        win.on_message(PW.G.WM_COMMAND, PW.IDOK, 0)
        self.assertEqual(win.name, "Default backup", "kept clean")
        self.assertFalse(win.hwnd)

    def test_enter_on_a_name_that_can_t_be_used_does_nothing(self):
        win = self.open()
        self.type(win, "DEFAULT")
        with mock.patch.object(PW, "_MessageBeep") as beep:
            win.on_message(PW.G.WM_COMMAND, PW.IDOK, 0)
        beep.assert_called_once()
        self.assertTrue(win.hwnd)
        self.assertIsNone(win.name)

    def test_cancel_and_closing_make_none(self):
        for how in ("cancel", "close"):
            win = self.open()
            self.type(win, "Work")
            if how == "cancel":
                win.on_message(PW.G.WM_COMMAND, PW.IDCANCEL, 0)
            else:
                win.on_message(PW.G.WM_CLOSE, 0, 0)
            self.assertIsNone(win.name)
            self.assertFalse(win.hwnd)

    def test_its_title_is_add_profile(self):
        win = self.open()
        self.assertEqual(PW.N.get_title(win.hwnd), "Add Profile")

    def test_one_question_at_a_time(self):
        win = self.open(["Work"])
        self.assertIs(PW.NameWindow.current, win)
        with mock.patch.object(PW.G, "SetForegroundWindow") as front, mock.patch.object(PW, "NameWindow",
                                                                                        wraps=PW.NameWindow) as made:
            made.current = win
            self.assertIsNone(PW.ask_name(0, ["Work"]))
        front.assert_called_once_with(win.hwnd)
        made.assert_not_called()
        self.assertTrue(win.hwnd, "the open one stays, for its own answer")
        PW.NameWindow.close_open()
        self.assertFalse(win.hwnd)
        self.assertIsNone(win.name, "closed at exit: no name")
        self.assertIsNone(PW.NameWindow.current)

    def test_ask_name_gives_the_name_typed(self):
        def answer():
            win = PW.NameWindow.current
            win.on_message(PW.G.WM_COMMAND, PW.IDOK, 0)  # (OK greyed: nothing yet)
            PW._SetWindowTextW(win._controls[PW.ID_NAME], " Gaming ")
            win.on_message(PW.G.WM_COMMAND, PW.IDOK, 0)
            return True
        with mock.patch.object(PW.G, "SetForegroundWindow"), mock.patch.object(PW, "_MessageBeep"), \
                mock.patch.object(PW.G, "run_until", side_effect=lambda done: answer() and done()):
            self.assertEqual(PW.ask_name(0, ["Work"]), "Gaming")
        self.assertIsNone(PW.NameWindow.current)


if __name__ == "__main__":
    unittest.main()
