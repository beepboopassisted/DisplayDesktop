"""Check For Updates: versions compared, GitHub's answer read, what the dialog says and offers. No test
touches the network (urlopen is replaced)."""
from __future__ import annotations

import winlogon_guard  # noqa: F401 (never Windows' real "restart apps" option)

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from src import update
from src import strings as L

ZIP = "https://github.com/beepboopassisted/DisplayDesktop/releases/download/1.0.9/DisplayDesktop-1.0.9.zip"


def release(tag="1.0.9", assets=None, page="https://github.com/beepboopassisted/DisplayDesktop/releases/tag/1.0.9"):
    if assets is None:
        assets = [{"name": "DisplayDesktop-1.0.9.zip", "browser_download_url": ZIP}]
    return {"tag_name": tag, "assets": assets, "html_url": page}


class Versions(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(update.parse("1.0.5"), (1, 0, 5))
        self.assertEqual(update.parse("v2.10.0"), (2, 10, 0))
        for bad in ("", "1..2", "1.0.x", "latest", None, 5, "1.0.５", " "):
            self.assertIsNone(update.parse(bad), bad)

    def test_compare(self):
        self.assertEqual(update.compare("1.0.5", "1.0.6"), update.NEWER)
        self.assertEqual(update.compare("1.0.9", "1.0.10"), update.NEWER, "numbers, not text")
        self.assertEqual(update.compare("1.0.5", "1.0.5"), update.SAME)
        self.assertEqual(update.compare("1.0", "1.0.0"), update.SAME)
        self.assertEqual(update.compare("1.0.5", "1.0.4"), update.OLDER)
        self.assertEqual(update.compare("2.0.0", "1.9.9"), update.OLDER)
        with self.assertRaises(ValueError):
            update.compare("1.0.5", "nightly")


class Answer(unittest.TestCase):
    def test_the_zip_of_the_release(self):
        self.assertEqual(update.from_release(release()), update.Latest("1.0.9", ZIP))

    def test_without_its_zip_the_release_page(self):
        r = update.from_release(release(assets=[{"name": "other.zip", "browser_download_url": ZIP}]))
        self.assertEqual(r.url, "https://github.com/beepboopassisted/DisplayDesktop/releases/tag/1.0.9")
        r = update.from_release(release(assets=[], page="https://elsewhere.example/x"))
        self.assertEqual(r.url, "https://github.com/beepboopassisted/DisplayDesktop/releases/latest",
                         "only ever a github.com link")

    def test_not_a_release(self):
        for bad in ([], "x", {"tag_name": "nightly"}, {"message": "Not Found"}):
            with self.assertRaises(ValueError):
                update.from_release(bad)

    def test_the_zip_s_size_is_kept(self):
        r = release()
        r["assets"][0]["size"] = 795000
        self.assertEqual(update.from_release(r).size, 795000)
        r["assets"][0]["size"] = "big"
        self.assertEqual(update.from_release(r).size, 0, "unknown")
        self.assertEqual(update.zip_url("1.0.9"), ZIP)

    def test_fetch_asks_github_once_with_a_timeout(self):
        seen = []

        def get(host, path, agent, headers, timeout, *limit):
            seen.append((host, path, agent, headers, timeout))
            return 200, json.dumps(release()).encode()
        with mock.patch.object(update, "https_get", get):
            self.assertEqual(update.fetch(), update.Latest("1.0.9", ZIP))
        from src import __version__
        self.assertEqual(seen, [("api.github.com", "/repos/beepboopassisted/DisplayDesktop/releases/latest",
                                 f"DisplayDesktop/{__version__}", "Accept: application/vnd.github+json",
                                 update.TIMEOUT_S)], "the app and its version only")

    def test_fetch_errors(self):
        with mock.patch.object(update, "https_get", side_effect=OSError("offline")):
            with self.assertRaises(OSError):
                update.fetch()
        with mock.patch.object(update, "https_get", return_value=(200, b"<html>")):
            with self.assertRaises(ValueError):
                update.fetch()
        with mock.patch.object(update, "https_get", return_value=(403, b"{}")):
            with self.assertRaisesRegex(OSError, "HTTP 403"):
                update.fetch()

    def test_download(self):
        with mock.patch.object(update, "https_get", return_value=(200, b"zip")) as get:
            self.assertEqual(update.download(ZIP, limit=10), b"zip")
        host, path = get.call_args.args[:2]
        self.assertEqual((host, path), ("github.com", ZIP[len("https://github.com"):]))
        with self.assertRaisesRegex(OSError, "https"):
            update.download("http://github.com/x.zip")
        with mock.patch.object(update, "https_get", return_value=(404, b"")), self.assertRaises(OSError):
            update.download(ZIP)
        with mock.patch.object(update, "https_get", return_value=(200, b"x" * 11)), \
                self.assertRaisesRegex(OSError, "too large"):
            update.download(ZIP, limit=10)

    def test_https_is_windows_own_never_python_s_ssl(self):
        """WinHTTP checks certificates like the browser (Windows fetches a missing root itself); Python's
        ssl failed now and then on this very request."""
        import inspect
        src = inspect.getsource(update)
        self.assertNotIn("urllib", src)
        self.assertNotIn("import ssl", src)
        self.assertIn('ctypes.WinDLL("winhttp"', src)


class Dialog(unittest.TestCase):
    def outcome(self, current, result):
        from src.update_window import outcome
        return outcome(current, result)

    def test_a_newer_release(self):
        text, download, warn = self.outcome("1.0.5", update.Latest("1.0.9", ZIP))
        self.assertEqual(text, "A newer version is available: 1.0.9\n\nYou have 1.0.5.")
        self.assertEqual((download, warn), (True, False))

    def test_the_same_version(self):
        text, download, warn = self.outcome("1.0.5", update.Latest("1.0.5", ZIP))
        self.assertEqual(text, "You are on the latest: 1.0.5")
        self.assertEqual((download, warn), (False, False), "Download Latest greyed")

    def test_a_version_newer_than_the_latest_release(self):
        text, download, warn = self.outcome("1.0.5", update.Latest("1.0.4", ZIP))
        self.assertEqual(text, "Your version (1.0.5) is newer than the latest version (1.0.4).  Your version is "
                               "corrupt.  Download the latest and replace this one.")
        self.assertEqual((download, warn), (True, True), "Download Latest enabled")

    def test_no_answer(self):
        text, download, warn = self.outcome("1.0.5", OSError(12007, "the server name can't be resolved (offline?) (send)"))
        self.assertEqual(text, "Couldn't check for updates: the server name can't be resolved (offline?) (send)")
        self.assertEqual((download, warn), (False, True))
        text, download, _ = self.outcome("1.0.5", ValueError("not a version: 'nightly'"))
        self.assertEqual((text, download), ("Couldn't check for updates: not a version: 'nightly'", False))

    def test_winhttp_errors_have_words(self):
        with mock.patch("ctypes.get_last_error", return_value=12007):
            exc = update._failed("send")
        self.assertEqual((exc.errno, exc.strerror), (12007, "the server name can't be resolved (offline?) (send)"))
        with mock.patch("ctypes.get_last_error", return_value=12345):
            self.assertEqual(update._failed("read").strerror, "network error 12345 (read)")

    def test_download_latest_opens_only_a_github_link(self):
        from src import update_window as UW
        with mock.patch.object(UW, "_ShellExecuteW") as shell:
            for url in (ZIP, "https://elsewhere.example/x.zip", ""):
                UW.UpdateWindow.download(SimpleNamespace(_latest=update.Latest("1.0.9", url)))
            UW.UpdateWindow.download(SimpleNamespace(_latest=None))
        self.assertEqual([c.args[1:3] for c in shell.call_args_list], [("open", ZIP)])

    def test_the_button_updates_where_it_can_else_downloads(self):
        from src import update_window as UW
        calls = []
        win = SimpleNamespace(_latest=update.Latest("1.0.9", ZIP), can_update=True,
                              update_now=lambda: calls.append("update"), download=lambda: calls.append("download"))
        UW.UpdateWindow.press(win)
        win.can_update = False
        UW.UpdateWindow.press(win)
        win._latest = None
        UW.UpdateWindow.press(win)
        self.assertEqual(calls, ["update", "download"], "nothing without a release found")

    def prepared_window(self, prepared):
        from src import update_window as UW
        said, enabled = [], []
        win = SimpleNamespace(_prepared=prepared, _latest=update.Latest("1.0.9", ZIP), prepared=mock.Mock(), hwnd=0x55,
                              _controls={UW.ID_DOWNLOAD: 7}, _say=lambda t, warn: said.append((t, warn)), can_update=True)
        win._failed = lambda: UW.UpdateWindow._failed(win)
        win._log_line = mock.Mock()
        return UW, win, said, enabled

    def test_a_failed_update_offers_download_now(self):
        # (user's) Update Now failing: "Download Now" (the release zip in the browser: reinstall from it), in the
        # user's words; in this dialog only (a new one sets its button from how it can update: _show_result)
        UW, win, said, _ = self.prepared_window(OSError(0, "the download is incomplete (5 of 9 bytes)"))
        with mock.patch.object(UW, "_EnableWindow") as enable, mock.patch.object(UW, "_SetWindowTextW") as text:
            UW.UpdateWindow._on_prepared(win, start=mock.Mock())
        self.assertEqual(said, [("Update failed. Something is wrong. Download Now gets a new zip: reinstall "
                                 "DisplayDesktop from it.", True)])
        text.assert_called_once_with(7, "Download Now")
        enable.assert_called_with(7, True)
        win.update_now, win.download = mock.Mock(), mock.Mock()
        UW.UpdateWindow.press(win)
        win.download.assert_called_once_with()
        win.update_now.assert_not_called()

    def test_a_prepared_update_restarts_the_app(self):
        UW, win, said, _ = self.prepared_window(r"C:\App\.update")
        start = mock.Mock()
        with mock.patch.object(UW, "_EnableWindow"):
            UW.UpdateWindow._on_prepared(win, start=start)
        start.assert_called_once_with(r"C:\App\.update", hwnd=0x55, log=win._log_line)
        self.assertEqual(said, [("Restarting to finish the update to 1.0.9...", False)])

    def test_any_failure_to_start_is_shown_never_stuck_on_restarting(self):
        UW, win, said, _ = self.prepared_window(os.path.join(tempfile.mkdtemp(), "stage"))
        os.makedirs(win._prepared)
        for exc in (ValueError("plan.json is damaged"), FileNotFoundError(2, "The system cannot find the file")):
            said.clear()
            os.makedirs(win._prepared, exist_ok=True)
            with mock.patch.object(UW, "_EnableWindow") as enable, mock.patch.object(UW, "_SetWindowTextW") as text:
                UW.UpdateWindow._on_prepared(win, start=mock.Mock(side_effect=exc))
            self.assertEqual(said[-1], ("Update failed. Something is wrong. Download Now gets a new zip: reinstall "
                                        "DisplayDesktop from it.", True))
            text.assert_called_once_with(7, "Download Now")
            enable.assert_called_with(7, True)
            self.assertIn("FAILED: ", win._log_line.call_args.args[0], "why, in the log")
        self.assertFalse(os.path.exists(win._prepared), "its update folder removed")

    def download_window(self, hwnd):
        from src import update_window as UW
        win = SimpleNamespace(_latest=update.Latest("1.0.9", ZIP), hwnd=hwnd, _controls={UW.ID_DOWNLOAD: 7, UW.ID_LOG: 8},
                              _say=lambda t, warn: None, prepared=threading.Event(), _how="files", _prepared=None,
                              _logged=0, _log_len=0, _open_log=mock.Mock(), _log_lines=mock.Mock())
        win._show_lines = lambda: UW.UpdateWindow._show_lines(win)
        return win

    def held_download(self):
        # (a prepare held until `go` is set; the update folder it returns: a real temp folder)
        from src import update_window as UW
        self.addCleanup(setattr, UW.UpdateWindow, "job", None)
        stage = tempfile.mkdtemp(prefix="update-stage-")
        self.addCleanup(shutil.rmtree, stage, True)
        go, calls = threading.Event(), []

        def prepare(latest, how, log=None):
            calls.append(how)
            go.wait(10)
            return stage
        return UW, stage, go, calls, prepare

    def until(self, cond, seconds=10):
        end = time.monotonic() + seconds
        while not cond() and time.monotonic() < end:
            time.sleep(0.01)
        self.assertTrue(cond(), "in time")

    def test_closed_during_the_download_a_new_dialog_follows_it(self):
        # (AlloCalc's code review: the download's thread went on unwatched and a reopened dialog's Update Now started
        # a second prepare on the same update folder) one download; the new dialog gets its result
        UW, stage, go, calls, prepare = self.held_download()
        posted = []
        one, two = self.download_window(0x11), self.download_window(0x22)
        with mock.patch.object(UW, "_EnableWindow"), \
                mock.patch.object(UW.G, "PostMessageW", side_effect=lambda *a: posted.append(a)):
            UW.UpdateWindow.update_now(one, prepare=prepare)
            UW._leave(one)  # (what closing it does)
            UW.UpdateWindow.update_now(two, prepare=prepare)
            go.set()
            self.until(lambda: posted)
        self.assertEqual(calls, ["files"], "one download")
        self.assertEqual(posted, [(0x22, UW.WM_APP_PREPARED, 0, 0)], "to the dialog showing it")
        self.assertFalse(UW.UpdateWindow._take_prepared(one), "not the closed one's")
        self.assertTrue(UW.UpdateWindow._take_prepared(two))
        self.assertEqual(two._prepared, stage)
        self.assertIsNone(UW.UpdateWindow.job, "the next Update Now starts anew")
        self.assertTrue(os.path.isdir(stage), "kept for the restart")

    def test_the_download_s_log_goes_to_the_dialog_showing_it(self):
        # (user's: a scrollable log of exactly what the update does) each line posted to the dialog showing it
        # (WM_APP_LOG), which adds the new ones; a dialog opened again during the download gets them all
        UW, stage, go, calls, prepare = self.held_download()

        def logging(latest, how, log=None):
            log("12:00:00  downloading")
            return prepare(latest, how)
        posted = []
        one, two = self.download_window(0x11), self.download_window(0x22)
        with mock.patch.object(UW, "_EnableWindow"), mock.patch.object(UW, "_SetWindowTextW"), \
                mock.patch.object(UW.G, "PostMessageW", side_effect=lambda *a: posted.append(a)):
            UW.UpdateWindow.update_now(one, prepare=logging)
            one._open_log.assert_called_once_with()
            self.until(lambda: posted)
            self.assertEqual(posted, [(0x11, UW.WM_APP_LOG, 0, 0)])
            UW.UpdateWindow._show_lines(one)
            one._log_lines.assert_called_with(["12:00:00  downloading"])
            UW.UpdateWindow._show_lines(one)
            one._log_lines.assert_called_with([])
            UW._leave(one)
            UW.UpdateWindow.update_now(two, prepare=logging)
            two._log_lines.assert_called_with(["12:00:00  downloading"])
            go.set()
            self.until(lambda: (0x22, UW.WM_APP_PREPARED, 0, 0) in posted)
        self.assertTrue(UW.UpdateWindow._take_prepared(two))
        self.assertEqual(calls, ["files"])

    def test_a_failed_download_logs_why(self):
        UW, stage, go, calls, prepare = self.held_download()
        posted = []
        one = self.download_window(0x11)
        with mock.patch.object(UW, "_EnableWindow"), mock.patch.object(UW, "_SetWindowTextW"), \
                mock.patch.object(UW.G, "PostMessageW", side_effect=lambda *a: posted.append(a)):
            UW.UpdateWindow.update_now(one, prepare=mock.Mock(side_effect=OSError(0, "the download is incomplete")))
            self.until(lambda: (0x11, UW.WM_APP_PREPARED, 0, 0) in posted)
        self.assertTrue(UW.UpdateWindow._take_prepared(one))
        self.assertIsInstance(one._prepared, OSError)
        self.assertTrue(one._log_lines.call_args.args[0][-1].endswith("  FAILED: the download is incomplete"))

    def test_closed_during_the_download_its_update_folder_goes(self):
        UW, stage, go, calls, prepare = self.held_download()
        one = self.download_window(0x11)
        with mock.patch.object(UW, "_EnableWindow"), mock.patch.object(UW.G, "PostMessageW") as post:
            UW.UpdateWindow.update_now(one, prepare=prepare)
            UW._leave(one)
            go.set()
            self.until(lambda: not os.path.exists(stage))
        post.assert_not_called()
        self.assertIsNone(UW.UpdateWindow.job, "nobody to restart: removed, the next Update Now starts anew")

    def test_closed_before_its_result_came_the_update_folder_goes(self):
        # (posted to the dialog, which closed before handling it)
        UW, stage, go, calls, prepare = self.held_download()
        posted = []
        one = self.download_window(0x11)
        with mock.patch.object(UW, "_EnableWindow"), \
                mock.patch.object(UW.G, "PostMessageW", side_effect=lambda *a: posted.append(a)):
            UW.UpdateWindow.update_now(one, prepare=prepare)
            go.set()
            self.until(lambda: posted)
            UW._leave(one)
        self.assertFalse(os.path.exists(stage))
        self.assertIsNone(UW.UpdateWindow.job)

    def test_the_check_runs_off_the_ui_thread_and_reports_any_failure(self):
        from src import update_window as UW
        posted = []
        win = SimpleNamespace(_fetch=mock.Mock(side_effect=RuntimeError("boom")), _result=None, _how=None)
        with mock.patch.object(UW.G, "PostMessageW", side_effect=lambda *a: posted.append(a)):
            UW.UpdateWindow._check(win, 0x1234)
        self.assertIsInstance(win._result, RuntimeError, "shown as a failure, never raised")
        self.assertEqual(posted, [(0x1234, UW.WM_APP_CHECKED, 0, 0)])

    def test_strings(self):
        self.assertEqual(L.t("settings.update"), "Check For Updates")
        self.assertEqual(L.t("update.download"), "Download Latest")
        self.assertEqual(L.t("update.downloadNow"), "Download Now")


class SettingsButton(unittest.TestCase):
    def test_on_the_bottom_row_left_of_close(self):
        import inspect
        from src import settings_window as SW
        src = inspect.getsource(SW.SettingsWindow.__init__)
        at = src.index("ID_UPDATE,")
        self.assertIn("s(16), ch - s(14 + 28)", src[at:at + 120], "left, on Close's row")
        self.assertLess(at, src.index('L.t("settings.close")'), "before Close in the tab order")
        self.assertIn("ID_UPDATE", inspect.getsource(SW.SettingsWindow._show_advanced),
                      "moved with Close when Show Advanced resizes the dialog")


class SharedFonts(unittest.TestCase):
    def test_closing_a_report_dialog_never_deletes_the_shared_bold_font(self):
        from src import gui as G
        from src import restore_window as RW
        bold = G.font(9, 96, bold=True)
        dlg = RW._ReportDialog.__new__(RW._ReportDialog)  # (no window: only its fonts)
        dlg._bold, dlg._folder_font, dlg._eye_font = bold, 0x5150, 0
        with mock.patch.object(RW.G, "DeleteObject") as delete:
            RW._ReportDialog._free_fonts(dlg)
        self.assertNotIn(mock.call(bold), delete.call_args_list,
                         "G.font's fonts are cached for the process (Settings' link, later dialogs)")
        self.assertIn(mock.call(0x5150), delete.call_args_list, "the dialog's own folder icon font is freed")


class Lazy(unittest.TestCase):
    def test_nothing_of_it_loads_until_the_button_is_clicked(self):
        code = ("import sys\n"
                "import src.tray, src.settings_window, src.restore_window\n"
                "print(sorted(m for m in ('src.update', 'src.update_window', 'src.selfupdate', 'src.update_apply',\n"
                "                         'zipfile', 'urllib.request', 'http.client', 'ssl')\n"
                "             if m in sys.modules))\n")
        repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        out = subprocess.run([sys.executable, "-B", "-c", code], cwd=repo, capture_output=True, text=True,
                             timeout=60, creationflags=0x08000000)  # CREATE_NO_WINDOW
        self.assertEqual(out.stderr, "")
        self.assertEqual(out.stdout.strip(), "[]")


if __name__ == "__main__":
    unittest.main()
