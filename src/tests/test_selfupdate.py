# Update Now: what a copy refuses, how a release zip is checked and unpacked, and the swap after the
# app quits (all or nothing). Temp folders only: never the repo, never the network.
from __future__ import annotations

import winlogon_guard  # noqa: F401 (never Windows' real "restart apps" option)

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

from src import selfupdate, update, update_apply

REAL_DATA_FOLDER = selfupdate.data_folder  # (before any test patches it)
P = "DisplayDesktop"


def make_zip(version="1.0.9", files=None, prefix=P, init=None) -> bytes:
    files = dict(files if files is not None else {
        f"{P}.pyw": b"launcher", "run.cmd": b"run", "src/app.py": b"new app", "src/tests/test_a.py": b"t",
        "README.images/settings.png": b"png"})
    files.setdefault("src/__init__.py", (init or f'__version__ = "{version}"  # major.minor.patch\n').encode())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel, data in files.items():
            z.writestr(f"{prefix}/{rel}" if prefix else rel, data)
    return buf.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dd-selfupdate-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = os.path.join(self.tmp, P)
        self.data = os.path.join(self.tmp, "data")  # (the settings folder: never the real one)
        self.stage = os.path.join(self.data, ".update")
        patcher = mock.patch.object(selfupdate, "data_folder", return_value=self.data)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.write({f"{P}.pyw": b"launcher", "run.cmd": b"run", "src/__init__.py": b'__version__ = "1.0.5"\n',
                    "src/app.py": b"old app", "src/gone.py": b"old module", "src/tests/test_gone.py": b"t",
                    "README.images/old.png": b"old png", "LICENSE": b"mit", "notes.txt": b"the user's own"})

    def write(self, files, root=None):
        for rel, data in files.items():
            path = os.path.join(root or self.app, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(data)

    def tree(self, root=None) -> dict:
        root = root or self.app
        out = {}
        for dp, dn, fn in os.walk(root):
            for f in fn:
                p = os.path.join(dp, f)
                with open(p, "rb") as fh:
                    out[os.path.relpath(p, root).replace(os.sep, "/")] = fh.read()
        return out

    def latest(self, body, version="1.0.9", size=None):
        return update.Latest(version, update.zip_url(version), len(body) if size is None else size)

    def note(self, folder=None):
        with open(os.path.join(folder or self.stage, "updateFailed.txt"), encoding="utf-8") as fh:
            return fh.read()


class WhyNot(Base):
    def test_a_normal_copy_updates_its_files(self):
        self.assertEqual(selfupdate.mode(self.app), (selfupdate.FILES, None))
        self.assertIsNone(selfupdate.why_not(self.app))
        self.assertFalse(os.path.exists(os.path.join(self.app, ".update-write-test")), "its probe removed")

    def test_files_not_where_expected(self):
        os.remove(os.path.join(self.app, f"{P}.pyw"))
        self.assertEqual(selfupdate.mode(self.app), (None, "its files are not where they should be"))

    def test_a_folder_it_can_t_write_updates_as_administrator(self):
        with mock.patch("builtins.open", side_effect=PermissionError("denied")):
            self.assertEqual(selfupdate.mode(self.app), (selfupdate.ELEVATE, None))

    def test_another_write_failure_gets_the_manual_download(self):
        with mock.patch("builtins.open", side_effect=OSError(30, "read-only")):
            self.assertEqual(selfupdate.mode(self.app), (None, "its folder can't be written"))

    def test_access_denied_off_a_local_fixed_drive_gets_the_manual_download(self):
        with mock.patch("builtins.open", side_effect=PermissionError("denied")), \
                mock.patch.object(selfupdate, "_local_fixed", return_value=False):
            self.assertEqual(selfupdate.mode(self.app), (None, "its folder can't be written"))

    def test_this_repo_is_never_replaced_file_by_file(self):
        if not os.path.isdir(os.path.join(selfupdate.app_folder(), ".git")):
            self.skipTest("this copy is no git clone (a dep load or a release zip)")
        self.assertNotEqual(selfupdate.mode()[0], selfupdate.FILES, "a git clone: git or the manual download")


def git(folder, *args):
    r = subprocess.run(["git", "-C", folder, *args], capture_output=True, text=True, creationflags=0x08000000)
    assert r.returncode == 0, (args, r.stderr)
    return r.stdout.strip()


@unittest.skipUnless(shutil.which("git"), "git")
class GitClone(Base):
    # A git clone updates by fast-forwarding to the release's tag from its origin (a local bare repo here).

    def setUp(self):
        super().setUp()
        self.origin = os.path.join(self.tmp, "origin.git")
        work = os.path.join(self.tmp, "work")
        os.makedirs(work)
        git(work, "init", "-q", "-b", "main")
        git(work, "config", "user.name", "t")
        git(work, "config", "user.email", "t")
        self.write({f"{P}.pyw": b"launcher", "src/__init__.py": b'__version__ = "1.0.8"\n'}, work)
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "old")
        self.old = git(work, "rev-parse", "HEAD")
        self.write({"src/__init__.py": b'__version__ = "1.0.9"\n', "src/new.py": b"new"}, work)
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "new")
        git(work, "tag", "1.0.9")
        self.new = git(work, "rev-parse", "HEAD")
        subprocess.run(["git", "clone", "-q", "--bare", work, self.origin], check=True, creationflags=0x08000000)
        shutil.rmtree(self.app)
        subprocess.run(["git", "clone", "-q", self.origin, self.app], check=True, creationflags=0x08000000)
        git(self.app, "reset", "-q", "--hard", self.old)
        git(self.app, "tag", "-d", "1.0.9")  # (as a clone made before the release)

    def latest(self, version="1.0.9"):
        return update.Latest(version, update.zip_url(version), 0)

    def test_a_clean_clone_on_main_updates_with_git(self):
        self.assertEqual(selfupdate.mode(self.app), (selfupdate.GIT, None))

    def test_local_changes_another_branch_or_no_origin_mean_the_manual_download(self):
        with open(os.path.join(self.app, f"{P}.pyw"), "ab") as fh:
            fh.write(b"edit")
        self.assertEqual(selfupdate.mode(self.app), (None, "this git clone has local changes"))
        git(self.app, "checkout", "-q", "--", f"{P}.pyw")
        git(self.app, "checkout", "-q", "-b", "dev")
        self.assertEqual(selfupdate.mode(self.app), (None, "this git clone is on dev, not main"))
        git(self.app, "checkout", "-q", "main")
        git(self.app, "remote", "remove", "origin")
        self.assertEqual(selfupdate.mode(self.app), (None, "this git clone has no origin"))

    def test_no_git_means_the_manual_download(self):
        with mock.patch("shutil.which", return_value=None):
            how, why = selfupdate.mode(self.app)
        self.assertIsNone(how)
        self.assertIn("git can't be found", why)

    def test_prepare_then_the_helper_fast_forwards(self):
        stage = selfupdate.prepare(self.latest(), self.app)
        self.addCleanup(shutil.rmtree, stage, True)
        self.assertNotIn(os.path.join(self.app, ""), os.path.join(stage, ""), "never inside the clone")
        self.assertEqual(git(self.app, "rev-parse", "HEAD"), self.old, "nothing changes before the app quits")
        with mock.patch.object(update_apply, "wait_for"), mock.patch.object(update_apply, "start_app") as start:
            self.assertEqual(update_apply.main(["x", "1", self.app, stage, "pythonw.exe", "app.pyw"]), 0)
        self.assertEqual(git(self.app, "rev-parse", "HEAD"), self.new)
        with open(os.path.join(self.app, "src", "__init__.py"), encoding="utf-8") as fh:
            self.assertIn('"1.0.9"', fh.read())
        start.assert_called_once_with(self.app, ["pythonw.exe", "app.pyw"])
        self.assertFalse(os.path.exists(stage))

    def test_a_clone_it_can_t_write_gets_the_manual_download(self):
        with mock.patch.object(selfupdate, "_writable", return_value="denied"):
            self.assertEqual(selfupdate.mode(self.app), (None, "its folder can't be written"))

    def test_the_clone_s_own_tags_never_change(self):
        git(self.app, "tag", "1.0.9", self.old)  # (a local tag differing from origin's)
        stage = selfupdate.prepare(self.latest(), self.app)
        self.addCleanup(shutil.rmtree, stage, True)
        self.assertEqual(git(self.app, "rev-parse", "1.0.9^{commit}"), self.old)
        self.assertEqual(git(self.app, "for-each-ref", "refs/update-check"), "", "its own ref removed")

    def test_an_untracked_file_the_release_adds_is_refused_before_the_app_quits(self):
        self.write({"src/new.py": b"mine"})
        with self.assertRaisesRegex(OSError, "files the release adds: src/new.py"):
            selfupdate.prepare(self.latest(), self.app)

    def test_a_failed_fetch_says_why_in_words(self):
        git(self.app, "remote", "set-url", "origin", os.path.join(self.tmp, "nowhere.git"))
        with self.assertRaises(OSError) as caught:
            selfupdate.prepare(self.latest(), self.app)
        self.assertRegex(str(caught.exception), r"^git fetch failed: [^\[]")

    def test_a_release_origin_doesn_t_have_is_refused(self):
        with self.assertRaisesRegex(OSError, "has no release 1.1.0"):
            selfupdate.prepare(self.latest("1.1.0"), self.app)

    def test_a_clone_that_can_t_fast_forward_is_refused(self):
        self.write({"src/mine.py": b"mine"})
        git(self.app, "add", "-A")
        git(self.app, "-c", "user.name=t", "-c", "user.email=t", "commit", "-q", "-m", "mine")
        with self.assertRaisesRegex(OSError, "can't be fast-forwarded"):
            selfupdate.prepare(self.latest(), self.app)

    def test_a_tag_holding_another_version_is_refused(self):
        git(self.origin, "tag", "1.1.0", self.new)  # (a 1.1.0 tag on the commit that says 1.0.9)
        with self.assertRaisesRegex(OSError, "the release 1.1.0 holds version 1.0.9"):
            selfupdate.prepare(self.latest("1.1.0"), self.app)
        self.assertEqual(git(self.app, "rev-parse", "HEAD"), self.old)

    def test_a_failed_fast_forward_keeps_the_old_version(self):
        stage = selfupdate.prepare(self.latest(), self.app)
        self.addCleanup(shutil.rmtree, stage, True)
        with open(os.path.join(stage, "plan.json"), "w", encoding="utf-8") as fh:
            json.dump({"mode": "git", "target": "0" * 40}, fh)
        with mock.patch.object(update_apply, "wait_for"), mock.patch.object(update_apply, "start_app") as start:
            self.assertEqual(update_apply.main(["x", "1", self.app, stage, "pythonw.exe", "app.pyw"]), 1)
        self.assertEqual(git(self.app, "rev-parse", "HEAD"), self.old)
        self.assertEqual(stage, self.stage)
        self.assertIn("ff-only", self.note(), "told in the data folder, at the next start")
        self.assertEqual(sorted(os.listdir(stage)), ["update.log", "updateFailed.txt"], "nothing else kept but the log")
        self.assertFalse(os.path.exists(os.path.join(self.app, ".update")), "nothing in the app folder")
        start.assert_called_once()

    def test_a_failing_git_status_never_counts_as_clean(self):
        real = selfupdate.git

        def fake(folder, *args, **kw):
            r = real(folder, *args, **kw)
            if args[:1] == ("status",):
                r.returncode, r.stdout, r.stderr = 128, "", "fatal: detected dubious ownership\n"
            return r
        with mock.patch.object(selfupdate, "git", side_effect=fake):
            self.assertEqual(selfupdate.mode(self.app),
                             (None, "git can't tell whether this clone has local changes (fatal: detected dubious ownership)"))


class Elevated(Base):
    # A folder it can't write: only the checked zip and its hash in %TEMP%; the app's own update_apply.py (in the
    # protected folder) runs as administrator (UAC), checks the hash, unpacks and swaps; a restarter that is NOT
    # elevated gets the helper's process handle, waits for it and starts the app.

    def prepared(self):
        body = make_zip()
        stage = selfupdate.prepare(self.latest(body), self.app, fetch_zip=lambda url: body, how=selfupdate.ELEVATE)
        self.addCleanup(shutil.rmtree, stage, True)
        with open(os.path.join(stage, "plan.json"), encoding="utf-8") as fh:
            return body, stage, json.load(fh)

    def run_elevated_helper(self, plan):
        with mock.patch.object(update_apply, "wait_for"), mock.patch.object(update_apply, "start_app") as start:
            code = update_apply.main(["x", "--elevated", "1", self.app, plan["zip"], plan["sha256"]])
        start.assert_not_called()  # (the app never starts as administrator)
        return code

    def test_prepare_keeps_only_the_checked_zip_and_its_hash_in_the_data_folder(self):
        import hashlib
        body, stage, plan = self.prepared()
        self.assertEqual(stage, self.stage)
        self.assertEqual(plan["mode"], selfupdate.ELEVATE)
        self.assertEqual(plan["sha256"], hashlib.sha256(body).hexdigest())
        self.assertEqual(sorted(os.listdir(stage)), sorted([os.path.basename(plan["zip"]), "plan.json", "update.log"]))
        self.assertFalse(os.path.exists(os.path.join(self.app, ".update")))

    def test_the_elevated_helper_is_the_app_s_own_script_given_the_hash(self):
        _, stage, plan = self.prepared()
        cmd = selfupdate.elevated_command(stage, pid=4321)
        self.assertEqual(cmd[4:], [os.path.join(os.path.dirname(os.path.abspath(selfupdate.__file__)), "update_apply.py"),
                                   "--elevated", "4321", selfupdate.app_folder(), plan["zip"], plan["sha256"]])

    def test_the_elevated_helper_installs_a_matching_zip(self):
        _, _, plan = self.prepared()
        data = self.tree(self.data)
        self.assertEqual(self.run_elevated_helper(plan), 0)
        tree = self.tree()
        self.assertEqual(tree["src/app.py"], b"new app")
        self.assertNotIn("src/gone.py", tree)
        self.assertEqual(tree["notes.txt"], b"the user's own")
        self.assertFalse(any(k.startswith(".update") for k in tree), "nothing else in the app folder")
        self.assertEqual(self.tree(self.data), data, "nothing written in the update folder (the restarter removes it)")

    def test_the_elevated_helper_reads_the_zip_once(self):
        _, _, plan = self.prepared()
        real, opened = open, []

        def counting(path, *a, **k):
            if os.path.normcase(str(path)) == os.path.normcase(plan["zip"]):
                opened.append(path)
            return real(path, *a, **k)
        with mock.patch("builtins.open", counting):
            self.assertEqual(self.run_elevated_helper(plan), 0)
        self.assertEqual(len(opened), 1, "what is checked is what is installed")

    def test_a_zip_changed_after_the_check_is_refused(self):
        _, _, plan = self.prepared()
        with open(plan["zip"], "wb") as fh:
            fh.write(make_zip(files={f"{P}.pyw": b"planted", "src/app.py": b"planted"}))
        before = self.tree()
        self.assertEqual(self.run_elevated_helper(plan), 3)
        self.assertEqual(self.tree(), before, "nothing changed, nothing written")
        self.assertEqual(update_apply.elevated_failure(3, self.app),
                         "the downloaded release was changed after it was checked")

    def test_a_failed_swap_puts_every_file_back_and_writes_nothing(self):
        _, _, plan = self.prepared()
        before = self.tree()
        real, calls = update_apply._write, []

        def write(target, data):
            calls.append(target)
            if len(calls) == 4:
                raise PermissionError(13, "in use")
            return real(target, data)
        with mock.patch.object(update_apply, "_write", write):
            self.assertEqual(self.run_elevated_helper(plan), 5)
        self.assertEqual(self.tree(), before, "all or nothing, nothing left behind")

    def test_files_that_can_t_be_put_back_are_kept_in_the_app_folder(self):
        _, _, plan = self.prepared()
        real, calls = update_apply._write, []

        def write(target, data):
            calls.append(target)
            if len(calls) >= 4 and data != b"new app":  # (the 4th fails; putting back the old app.py too)
                raise PermissionError(13, "in use")
            return real(target, data)
        with mock.patch.object(update_apply, "_write", write), mock.patch.object(update_apply, "PUT_BACK_S", 0):
            self.assertEqual(self.run_elevated_helper(plan), 6)
        kept = self.tree(os.path.join(self.app, ".update", "old"))
        self.assertTrue(kept, "the only safe place for them")
        self.assertIn(os.path.join(self.app, ".update", "old"), update_apply.elevated_failure(6, self.app))

    def test_an_app_that_doesn_t_quit_is_told_by_the_exit_code(self):
        _, _, plan = self.prepared()
        before = self.tree()
        with mock.patch.object(update_apply, "wait_for", return_value=False):
            self.assertEqual(update_apply.main(["x", "--elevated", "1", self.app, plan["zip"], plan["sha256"]]), 2)
        self.assertEqual(self.tree(), before)

    def fake_restarter(self, order, written):
        stdin = mock.Mock()
        stdin.write.side_effect = written.append
        stdin.close.side_effect = lambda: order.append("stdin closed")
        return mock.Mock(pid=999, stdin=stdin)

    def test_start_starts_the_restarter_first_then_hands_it_the_helper_s_handle(self):
        from src import app
        _, stage, plan = self.prepared()
        order, written, cmds = [], [], []

        def popen(cmd, **kw):
            order.append("restarter")
            cmds.append(cmd)
            self.assertEqual(kw["stdin"], subprocess.PIPE)
            return self.fake_restarter(order, written)

        def elevated(cmd, hwnd):
            order.append(("elevated", hwnd))
            self.assertIn("--elevated", cmd)
            return 777

        with mock.patch("subprocess.Popen", side_effect=popen), \
                mock.patch.object(selfupdate, "_give_handle", side_effect=lambda h, pid: (h, pid) == (777, 999) and 4242), \
                mock.patch.object(selfupdate, "_close") as close, \
                mock.patch.object(app, "signal_quit", side_effect=lambda: order.append("quit")):
            selfupdate.start(stage, run_elevated=elevated, hwnd=0x55)
        self.assertEqual(order, ["restarter", ("elevated", 0x55), "stdin closed", "quit"])
        self.assertEqual(written, [b"4242\n"])
        close.assert_called_once_with(777)
        self.assertEqual(cmds[0][4:9], [selfupdate._own_script(), "--restart-after", str(os.getpid()),
                                        selfupdate.app_folder(), stage])

    def test_a_restarter_that_can_t_start_means_no_elevation(self):
        from src import app
        _, stage, _ = self.prepared()
        elevated = mock.Mock()
        with mock.patch("subprocess.Popen", side_effect=OSError("no pythonw")), \
                mock.patch.object(app, "signal_quit") as quit_:
            with self.assertRaises(OSError):
                selfupdate.start(stage, run_elevated=elevated)
        elevated.assert_not_called()
        quit_.assert_not_called()

    def test_saying_no_to_windows_ends_the_restarter_and_changes_nothing(self):
        from src import app
        _, stage, _ = self.prepared()
        order, written = [], []
        with mock.patch("subprocess.Popen", side_effect=lambda *a, **k: self.fake_restarter(order, written)), \
                mock.patch.object(app, "signal_quit") as quit_:
            with self.assertRaisesRegex(OSError, "permission"):
                selfupdate.start(stage, run_elevated=mock.Mock(side_effect=OSError("permission to update was not given")))
        self.assertEqual((order, written), (["stdin closed"], []))
        quit_.assert_not_called()

    def test_run_elevated_asks_over_the_dialog_and_waits_for_the_answer(self):
        seen = {}

        def shell(p):
            info = p._obj
            seen.update(hwnd=info.hwnd, mask=info.fMask, verb=info.lpVerb)
            info.hProcess = 5
            return 1
        with mock.patch.object(selfupdate, "_shell_execute_ex", return_value=shell):
            self.assertEqual(selfupdate._run_elevated(["pythonw.exe", "-I", "x.py"], 0x55), 5)
        self.assertEqual(seen["hwnd"], 0x55)
        self.assertEqual(seen["verb"], "runas")
        self.assertTrue(seen["mask"] & 0x100 and seen["mask"] & 0x40, "SEE_MASK_NOASYNC | SEE_MASK_NOCLOSEPROCESS")

    def test_run_elevated_maps_a_refusal(self):
        with mock.patch.object(selfupdate, "_shell_execute_ex", return_value=mock.Mock(return_value=0)), \
                mock.patch("ctypes.get_last_error", return_value=1223):  # ERROR_CANCELLED: the user said no
            with self.assertRaisesRegex(OSError, "permission to update was not given"):
                selfupdate._run_elevated(["pythonw.exe", "-I", "x.py"])

    def test_the_restarter_waits_then_starts_the_app_and_removes_the_temp_zip(self):
        temp = os.path.join(self.tmp, "temp-stage")
        os.makedirs(temp)
        with mock.patch.object(update_apply, "wait_handle_from_stdin", return_value=(True, 0)) as wait, \
                mock.patch.object(update_apply, "start_app") as start:
            self.assertEqual(update_apply.main(["x", "--restart-after", "2147483632", self.app, temp, "pythonw.exe", "a.pyw"]), 0)
        wait.assert_called_once_with(4 * update_apply.WAIT_MS)
        start.assert_called_once_with(self.app, ["pythonw.exe", "a.pyw"])
        self.assertFalse(os.path.exists(temp))

    def test_a_restarter_given_nothing_just_ends(self):
        temp = os.path.join(self.tmp, "temp-stage")
        os.makedirs(temp)
        with mock.patch.object(update_apply, "wait_handle_from_stdin", return_value=(None, None)), \
                mock.patch.object(update_apply, "start_app") as start:
            update_apply.main(["x", "--restart-after", "2147483632", self.app, temp, "pythonw.exe", "a.pyw"])
        start.assert_not_called()
        self.assertFalse(os.path.exists(temp), "(UAC refused: the dialog said so; nothing to tell at start)")

    def restart_after(self, code=0, app_gone=True):
        with mock.patch.object(update_apply, "wait_handle_from_stdin", return_value=(True, code)), \
                mock.patch.object(update_apply, "wait_for", return_value=app_gone), \
                mock.patch.object(update_apply, "start_app") as start:
            update_apply.main(["x", "--restart-after", "1", self.app, self.stage, "pythonw.exe", "a.pyw"])
        return start

    def test_the_restarter_tells_the_helper_s_failure(self):
        for code in (2, 3, 4, 5, 6, 1, 99):
            self.prepared()
            self.restart_after(code).assert_called_once()
            self.assertEqual(self.note(), update_apply.elevated_failure(code, self.app) + "\n", "told at the next start")
            self.assertEqual(sorted(os.listdir(self.stage)), ["update.log", "updateFailed.txt"],
                             "the zip removed, the log kept")
            with open(os.path.join(self.stage, "update.log"), encoding="utf-8") as fh:
                self.assertIn("FAILED: " + update_apply.elevated_failure(code, self.app), fh.read())
        self.assertEqual(update_apply.elevated_failure(99, self.app), "the update failed")

    def test_a_success_leaves_nothing(self):
        self.prepared()
        self.restart_after(0).assert_called_once()
        self.assertFalse(os.path.exists(self.stage))

    def test_the_restarter_never_starts_a_second_copy(self):
        self.prepared()
        self.restart_after(app_gone=False).assert_not_called()

    def test_a_handed_over_handle_is_waited_for_for_real(self):
        src = os.path.dirname(os.path.abspath(update_apply.__file__))
        code = f"import sys; sys.path.insert(0, {src!r}); import update_apply as u; print(u.wait_handle_from_stdin(20000))"
        waiter = subprocess.Popen([sys.executable, "-I", "-S", "-B", "-c", code], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, creationflags=0x08000000)
        sleeper = subprocess.Popen([sys.executable, "-I", "-S", "-B", "-c", "import time; time.sleep(1.5); raise SystemExit(7)"],
                                   creationflags=0x08000000)
        try:
            value = selfupdate._give_handle(int(sleeper._handle), waiter.pid)
            waiter.stdin.write(b"%d\n" % value)
            waiter.stdin.close()
            out, _ = waiter.communicate(timeout=30)
            self.assertIsNotNone(sleeper.poll(), "the waiter ended only after the process it was handed")
            self.assertEqual(out.strip(), b"(True, 7)", "ended, and its exit code read")
        finally:
            sleeper.wait(10)
            waiter.wait(10)


class Round2(Base):
    # The helpers never act while the app or the elevated helper still runs; the restarter's handle is
    # SYNCHRONIZE only; a failed hand-over keeps the app running.

    def sleeper(self, seconds):
        p = subprocess.Popen([sys.executable, "-I", "-S", "-B", "-c", f"import time; time.sleep({seconds})"],
                             creationflags=0x08000000)
        self.addCleanup(p.wait, 30)
        return p

    def test_wait_for_says_whether_the_process_ended(self):
        p = self.sleeper(1.5)
        self.assertIs(update_apply.wait_for(p.pid, 100), False)
        self.assertIs(update_apply.wait_for(p.pid, 20000), True)

    def test_an_app_that_doesn_t_quit_is_never_touched_nor_started_twice(self):
        body = make_zip()
        stage = selfupdate.prepare(self.latest(body), self.app, fetch_zip=lambda url: body)
        before = self.tree(self.app)
        with mock.patch.object(update_apply, "wait_for", return_value=False), \
                mock.patch.object(update_apply, "start_app") as start:
            self.assertEqual(update_apply.main(["x", "1", self.app, stage, "pythonw.exe", "app.pyw"]), 1)
        start.assert_not_called()
        self.assertEqual(self.tree(self.app), before)
        self.assertEqual(self.note(), "the app did not quit\n")
        self.assertEqual(sorted(os.listdir(self.stage)), ["update.log", "updateFailed.txt"])

    def test_the_restarter_never_starts_the_app_while_the_helper_runs(self):
        temp = os.path.join(self.tmp, "temp-stage")
        os.makedirs(temp)
        with mock.patch.object(update_apply, "wait_handle_from_stdin", return_value=(False, None)), \
                mock.patch.object(update_apply, "start_app") as start:
            update_apply.main(["x", "--restart-after", "2147483632", self.app, temp, "pythonw.exe", "a.pyw"])
        start.assert_not_called()
        self.assertEqual(self.note(temp), "the update did not finish in time\n")

    def waiter(self, ms):
        src = os.path.dirname(os.path.abspath(update_apply.__file__))
        code = f"import sys; sys.path.insert(0, {src!r}); import update_apply as u; print(u.wait_handle_from_stdin({ms}))"
        return subprocess.Popen([sys.executable, "-I", "-S", "-B", "-c", code], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, creationflags=0x08000000)

    def test_a_handed_over_handle_that_outlives_the_wait_says_so(self):
        p, w = self.sleeper(5), self.waiter(200)
        w.stdin.write(b"%d\n" % selfupdate._give_handle(int(p._handle), w.pid))
        w.stdin.close()
        out, _ = w.communicate(timeout=30)
        self.assertEqual(out.strip(), b"(False, None)")
        p.kill()

    def test_the_handed_over_handle_can_only_wait(self):
        import ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        terminate = k["TerminateProcess"]
        terminate.restype, terminate.argtypes = ctypes.c_int, [ctypes.c_void_p, ctypes.c_uint]
        wait = k["WaitForSingleObject"]
        wait.restype, wait.argtypes = ctypes.c_ulong, [ctypes.c_void_p, ctypes.c_ulong]
        close = k["CloseHandle"]
        close.restype, close.argtypes = ctypes.c_int, [ctypes.c_void_p]
        p = self.sleeper(1.5)
        h = selfupdate._give_handle(int(p._handle), os.getpid())  # (into this process, to try it)
        try:
            self.assertFalse(terminate(h, 1), "no PROCESS_TERMINATE (nor any other right but SYNCHRONIZE)")
            self.assertEqual(ctypes.get_last_error(), 5)  # ERROR_ACCESS_DENIED
            self.assertEqual(wait(h, 20000), 0, "SYNCHRONIZE: it can be waited on")
        finally:
            close(h)

    def test_declared_once(self):
        p = self.sleeper(0.2)
        for _ in range(2):
            h = selfupdate._give_handle(int(p._handle), os.getpid())
            selfupdate._close(h)
            first = selfupdate._DUP if _ == 0 else first
        self.assertIs(selfupdate._DUP, first)
        self.assertIs(update_apply._kernel32(), update_apply._kernel32())

    def test_a_failed_hand_over_keeps_the_app_running(self):
        from src import app
        body = make_zip()
        stage = selfupdate.prepare(self.latest(body), self.app, fetch_zip=lambda url: body, how=selfupdate.ELEVATE)
        self.addCleanup(shutil.rmtree, stage, True)
        stdin = mock.Mock()
        with mock.patch("subprocess.Popen", return_value=mock.Mock(pid=999, stdin=stdin)), \
                mock.patch.object(selfupdate, "_give_handle", side_effect=OSError(5, "Access is denied")), \
                mock.patch.object(selfupdate, "_close") as close, \
                mock.patch.object(app, "signal_quit") as quit_:
            with self.assertRaises(OSError):
                selfupdate.start(stage, run_elevated=lambda cmd, hwnd: 777)
        quit_.assert_not_called()
        stdin.write.assert_not_called()
        stdin.close.assert_called_once()
        close.assert_called_once_with(777)


class DataFolder(Base):
    # The update folder is <data folder>/.update; a failed update is told once at the next start.

    def staged(self):
        body = make_zip()
        return selfupdate.prepare(self.latest(body), self.app, fetch_zip=lambda url: body)

    def test_the_real_data_folder(self):
        with mock.patch.dict(os.environ, {"DISPLAYDESKTOP_DATA": self.data}):
            self.assertEqual(os.path.normcase(REAL_DATA_FOLDER()),
                             os.path.normcase(self.data))

    def test_the_swap_across_drives(self):
        stage = self.staged()
        real = os.replace

        def replace(a, b):
            raise OSError(None, "The system cannot move the file to a different disk drive", None, 17)
        with mock.patch.object(update_apply.os, "replace", replace):
            update_apply.apply(self.app, stage)
        tree = self.tree()
        self.assertEqual(tree["src/app.py"], b"new app")
        self.assertNotIn("src/gone.py", tree)
        self.assertEqual(tree["notes.txt"], b"the user's own")
        self.assertEqual(self.tree(os.path.join(stage, "old"))["src/app.py"], b"old app", "kept until done")
        self.assertIs(os.replace, real)

    def test_a_failure_across_drives_puts_every_file_back(self):
        stage = self.staged()
        before = self.tree()
        real, calls = shutil.copy2, []

        def copy2(a, b):
            calls.append(a)
            if len(calls) == 6:
                raise PermissionError(13, "in use")
            return real(a, b)

        def replace(a, b):
            raise OSError(None, "not the same drive", None, 17)
        with mock.patch.object(update_apply.os, "replace", replace), mock.patch("shutil.copy2", copy2), \
                self.assertRaises(PermissionError):
            update_apply.apply(self.app, stage)
        self.assertEqual(self.tree(), before, "all or nothing")

    def test_another_move_failure_is_not_a_copy(self):
        stage = self.staged()
        with mock.patch.object(update_apply.os, "replace", side_effect=PermissionError(13, "in use")), \
                mock.patch("shutil.copy2") as copy, self.assertRaises(PermissionError):
            update_apply.apply(self.app, stage)
        copy.assert_not_called()

    def test_why_in_words(self):
        self.assertEqual(update_apply._why(FileNotFoundError(2, "The system cannot find the file specified", "C:\\x.py")),
                         "The system cannot find the file specified: C:\\x.py")
        self.assertEqual(update_apply._why(PermissionError(13, "Access is denied")), "Access is denied")
        self.assertEqual(update_apply._why(ValueError("the zip is not this app's release")),
                         "the zip is not this app's release")

    def test_a_file_that_couldn_t_be_put_back_stays(self):
        stage = self.staged()
        self.write({".update/old/src/app.py": b"old app"}, self.data)
        with mock.patch.object(update_apply, "wait_for"), mock.patch.object(update_apply, "start_app"), \
                mock.patch.object(update_apply, "apply", side_effect=OSError("locked")):
            update_apply.main(["x", "1", self.app, stage, "pythonw.exe", "app.pyw"])
        tree = self.tree(stage)
        self.assertIn("update.log", tree)
        del tree["update.log"]
        self.assertEqual(tree, {"old/src/app.py": b"old app", "updateFailed.txt": b"locked\n".replace(b"\n", os.linesep.encode())})

    def test_told_once(self):
        self.write({".update/updateFailed.txt": b"locked\n"}, self.data)
        self.assertEqual(selfupdate.take_failure(), ("locked", None, None))
        self.assertFalse(os.path.exists(self.stage), "the update folder removed")
        self.assertIsNone(selfupdate.take_failure())

    def test_the_kept_files_go_back_then_it_is_told(self):
        # (user's: a failed update reverts the app from the files it kept) the helper couldn't put these back
        self.write({"src/app.py": b"new app"})
        self.write({".update/updateFailed.txt": b"locked\n", ".update/old/src/app.py": b"old app",
                    ".update/old/src/gone.py": b"old module"}, self.data)
        os.remove(os.path.join(self.app, "src", "gone.py"))
        with mock.patch.object(selfupdate, "app_folder", return_value=self.app):
            self.assertEqual(selfupdate.take_failure(), ("locked", None, None))
            self.assertIsNone(selfupdate.take_failure(), "once")
        tree = self.tree()
        self.assertEqual((tree["src/app.py"], tree["src/gone.py"]), (b"old app", b"old module"), "the old version")
        self.assertFalse(os.path.exists(self.stage), "the update folder removed")

    def test_a_kept_file_that_can_t_go_back_stays_and_is_told(self):
        self.write({"src/app.py": b"new app"})
        self.write({".update/updateFailed.txt": b"locked\n", ".update/old/src/app.py": b"old app",
                    ".update/old/LICENSE": b"old mit"}, self.data)
        real = os.replace

        def replace(a, b):
            if a.endswith("app.py"):
                raise PermissionError(13, "in use")
            return real(a, b)
        with mock.patch.object(selfupdate, "app_folder", return_value=self.app), \
                mock.patch.object(selfupdate.os, "replace", replace):
            self.assertEqual(selfupdate.take_failure(), ("locked", os.path.join(self.stage, "old"), None))
        self.assertEqual(self.tree(self.stage), {"old/src/app.py": b"old app"}, "never deleted")
        self.assertEqual(self.tree()["LICENSE"], b"old mit", "the others went back")

    def test_the_elevated_helper_s_kept_files_go_back_too(self):
        self.write({"src/app.py": b"new app", ".update/old/src/app.py": b"old app"})
        self.write({".update/updateFailed.txt": b"a file couldn't be put back\n"}, self.data)
        with mock.patch.object(selfupdate, "app_folder", return_value=self.app):
            self.assertEqual(selfupdate.take_failure(), ("a file couldn't be put back", None, None))
        self.assertEqual(self.tree()["src/app.py"], b"old app")
        self.assertFalse(os.path.exists(os.path.join(self.app, ".update")), "nothing of it left in the app folder")

    def test_kept_files_across_drives_go_back(self):
        self.write({"src/app.py": b"new app"})
        self.write({".update/updateFailed.txt": b"locked\n", ".update/old/src/app.py": b"old app"}, self.data)
        with mock.patch.object(selfupdate, "app_folder", return_value=self.app), \
                mock.patch.object(selfupdate.os, "replace", side_effect=OSError(None, "other drive", None, 17)):
            self.assertEqual(selfupdate.take_failure(), ("locked", None, None))
        self.assertEqual(self.tree()["src/app.py"], b"old app")

    def test_the_start_looks_where_the_helper_writes(self):
        from src import tray
        stage = self.staged()
        with mock.patch.object(update_apply, "wait_for"), mock.patch.object(update_apply, "start_app"), \
                mock.patch.object(update_apply, "apply", side_effect=OSError("locked")):
            update_apply.main(["x", "1", self.app, stage, "pythonw.exe", "app.pyw"])
        self.assertTrue(os.path.isfile(os.path.join(self.data, tray.UPDATE_NOTE)))

    def test_the_message(self):
        # (at the next start: once; the kept files put back; those that can't: where they are)
        from src import tray
        said = []
        self.write({".update/updateFailed.txt": b"locked\n", ".update/old/src/app.py": b"old app"}, self.data)
        with mock.patch.object(selfupdate, "app_folder", return_value=self.app), \
                mock.patch.object(tray.G, "message_box", side_effect=lambda text, flags: said.append((text, flags))):
            tray.TrayApp.tell_update_failed(None)
            tray.TrayApp.tell_update_failed(None)
            self.write({".update/updateFailed.txt": b"locked\n", ".update/old/src/app.py": b"old app"}, self.data)
            with mock.patch.object(selfupdate.os, "replace", side_effect=PermissionError(13, "in use")):
                tray.TrayApp.tell_update_failed(None)
        flags = tray.G.MB_OK | tray.G.MB_ICONWARNING
        self.assertEqual(said, [("The last update failed: locked", flags),
                                ("The last update failed: locked\n\nFiles that couldn't be put back are in:\n"
                                 + os.path.join(self.stage, "old"), flags)],
                         "once each; the old app.py back the first time")
        self.assertEqual(self.tree()["src/app.py"], b"old app")

class Log(Base):
    # (user's: a scrollable log of exactly what the update does, so a failed one can be debugged)
    def test_prepare_logs_each_step_and_writes_it_to_the_update_folder(self):
        body = make_zip()
        lines = []
        stage = selfupdate.prepare(self.latest(body), self.app, fetch_zip=lambda url: body, how="files",
                                   log=lines.append)
        text = "\n".join(lines)
        for want in (f"Update Now: {P} ", "this copy: " + self.app, "the way: its files", "the update folder: " +
                     self.stage, "downloading " + update.zip_url("1.0.9"), f"downloaded {len(body):,} bytes",
                     "checking it", f"the zip is {P} 1.0.9: 6 files", "unpacked src/app.py (7 bytes)",
                     "the plan: 6 files put in, 3 removed", "to remove: src/gone.py", "update_apply.py"):
            self.assertIn(want, text)
        self.assertRegex(lines[0], r"^\d\d:\d\d:\d\d  Update Now")
        with open(os.path.join(stage, "update.log"), encoding="utf-8") as fh:
            self.assertEqual(fh.read().splitlines(), lines, "the same lines in update.log")

    def test_a_failed_prepare_logs_up_to_the_failure(self):
        body = make_zip(version="1.0.8")
        lines = []
        with self.assertRaises(ValueError):
            selfupdate.prepare(self.latest(body), self.app, fetch_zip=lambda url: body, how="files", log=lines.append)
        self.assertIn("checking it", lines[-1], "the dialog adds why")
        self.assertFalse(os.path.exists(self.stage), "nothing left")

    def test_the_helper_logs_each_file_and_a_failure_and_keeps_the_log(self):
        body = make_zip()
        stage = selfupdate.prepare(self.latest(body), self.app, fetch_zip=lambda url: body, how="files")
        real, calls = os.replace, []

        def replace(a, b):
            calls.append(a)
            if len(calls) == 13:  # (src/tests/test_a.py, a new one, after src/app.py)
                raise PermissionError(13, "in use")
            return real(a, b)
        with mock.patch.object(update_apply, "wait_for", return_value=True), \
                mock.patch.object(update_apply, "start_app"), mock.patch.object(update_apply.os, "replace", replace), \
                mock.patch.object(update_apply, "PUT_BACK_S", 0):
            self.assertEqual(update_apply.main(["x", "4321", self.app, stage, "pythonw.exe", "app.pyw"]), 1)
        self.assertEqual(sorted(os.listdir(stage)), ["update.log", "updateFailed.txt"])
        with open(os.path.join(stage, "update.log"), encoding="utf-8") as fh:
            text = fh.read()
        for want in (f"Update Now: {P} ", "waits for the app (pid 4321) to quit", "the app quit",
                     "swapping 6 files in, 3 out", "  removed src/gone.py", "  replaced src/app.py",
                     "  added README.images/settings.png", "failed at src/tests/test_a.py: in use; putting every file back",
                     "  put back src/app.py", "  took out the new README.images/settings.png", "FAILED: in use",
                     "keeps updateFailed.txt and this log", "starting the app again: pythonw.exe app.pyw"):
            self.assertIn(want, text)

    def test_start_adds_its_steps(self):
        body = make_zip()
        stage = selfupdate.prepare(self.latest(body), self.app, fetch_zip=lambda url: body, how="files")
        lines = []
        with mock.patch("subprocess.Popen"), mock.patch("src.app.signal_quit") as quit_app:
            selfupdate.start(stage, log=lines.append)
        quit_app.assert_called_once_with()
        self.assertIn("starting the helper: ", lines[0])
        self.assertIn("update_apply.py", lines[0])
        self.assertIn(f"{P} quits now", lines[1])
        with open(os.path.join(stage, "update.log"), encoding="utf-8") as fh:
            self.assertEqual(fh.read().splitlines()[-2:], lines, "added to update.log")

    def test_the_message_names_the_log(self):
        from src import tray
        said = []
        self.write({".update/updateFailed.txt": b"locked\n", ".update/update.log": b"12:00:00  x\n"}, self.data)
        with mock.patch.object(selfupdate, "app_folder", return_value=self.app), \
                mock.patch.object(tray.G, "message_box", side_effect=lambda text, flags: said.append(text)):
            tray.TrayApp.tell_update_failed(None)
        self.assertEqual(said, ["The last update failed: locked\n\nThe update's log:\n"
                                + os.path.join(self.stage, "update.log")])

    def test_a_success_removes_the_log_with_the_update_folder(self):
        body = make_zip()
        stage = selfupdate.prepare(self.latest(body), self.app, fetch_zip=lambda url: body, how="files")
        with mock.patch.object(update_apply, "wait_for", return_value=True), mock.patch.object(update_apply, "start_app"):
            self.assertEqual(update_apply.main(["x", "4321", self.app, stage, "pythonw.exe", "app.pyw"]), 0)
        self.assertFalse(os.path.exists(stage))

    def test_the_start_keeps_the_log_and_tells_where(self):
        self.write({"src/app.py": b"new app"})
        self.write({".update/updateFailed.txt": b"locked\n", ".update/update.log": b"12:00:00  the helper\n",
                    ".update/old/src/app.py": b"old app", ".update/new/x.py": b"x"}, self.data)
        log = os.path.join(self.stage, "update.log")
        with mock.patch.object(selfupdate, "app_folder", return_value=self.app):
            self.assertEqual(selfupdate.take_failure(), ("locked", None, log))
        self.assertEqual(list(self.tree(self.stage)), ["update.log"], "only the log stays")
        with open(log, encoding="utf-8") as fh:
            text = fh.read()
        self.assertTrue(text.startswith("12:00:00  the helper\n"))
        self.assertIn("put back " + os.path.join("src", "app.py"), text, "the put-back added to it")
        body = make_zip()
        selfupdate.prepare(self.latest(body), self.app, fetch_zip=lambda url: body, how="files")
        with open(log, encoding="utf-8") as fh:
            self.assertNotIn("the helper\n", fh.read(), "the next Update Now's log replaces it")


class CheckZip(Base):
    def check(self, body, version="1.0.9"):
        path = os.path.join(self.tmp, "r.zip")
        with open(path, "wb") as fh:
            fh.write(body)
        return selfupdate.check_zip(path, version)

    def test_a_release(self):
        self.assertEqual(sorted(self.check(make_zip())), sorted([
            f"{P}.pyw", "run.cmd", "src/app.py", "src/tests/test_a.py", "README.images/settings.png",
            "src/__init__.py"]))

    def test_refused(self):
        bad = {
            "not a zip": b"<html>not found</html>",
            "another folder": make_zip(prefix="Other"),
            "no folder": make_zip(prefix=""),
            "a path out of the folder": make_zip(files={f"{P}.pyw": b"x", "../evil.py": b"x"}),
            "a drive path": make_zip(files={f"{P}.pyw": b"x", "C:/evil.py": b"x"}),
            "no launcher": make_zip(files={"src/app.py": b"x"}),
            "another version": make_zip(version="1.0.8"),
            "no version": make_zip(init="nothing here\n"),
        }
        for what, body in bad.items():
            with self.assertRaises(ValueError, msg=what):
                self.check(body)

    def test_a_damaged_zip(self):
        body = bytearray(make_zip(files={f"{P}.pyw": b"x" * 2000}))
        at = body.find(b"x" * 50) if b"x" * 50 in body else None
        if at is None:  # (deflated: corrupt the stored data instead)
            body = bytearray(make_zip(files={f"{P}.pyw": os.urandom(4000)}))
            at = 200
        body[at] ^= 0xFF
        with self.assertRaises(ValueError):
            self.check(bytes(body))


class Prepare(Base):
    def test_unpacked_beside_the_app_and_nothing_in_it_changed(self):
        before = self.tree()
        body = make_zip()
        stage = selfupdate.prepare(self.latest(body), self.app, fetch_zip=lambda url: body)
        self.assertEqual(stage, self.stage, "in the data folder")
        self.assertEqual(self.tree(), before, "the app folder is untouched, and nothing of the update is in it")
        self.assertEqual(self.tree(os.path.join(stage, "new"))["src/app.py"], b"new app")
        with open(os.path.join(stage, "plan.json"), encoding="utf-8") as fh:
            plan = json.load(fh)
        self.assertEqual(plan["remove"], ["README.images/old.png", "src/gone.py", "src/tests/test_gone.py"],
                         "files the release no longer has, only in the folders it owns")
        self.assertIn("src/app.py", plan["files"])
        self.assertTrue(os.path.isfile(os.path.join(stage, "update_apply.py")), "the helper runs from the copy")

    def test_only_this_project_s_zip_for_that_version(self):
        body = make_zip()
        for latest in (update.Latest("1.0.9", "https://github.com/someone/else/releases/download/1.0.9/x.zip"),
                       update.Latest("1.0.9", f"https://github.com/{update.REPO}/releases/latest")):
            with self.assertRaises(OSError):
                selfupdate.prepare(latest, self.app, fetch_zip=lambda url: body)

    def test_an_incomplete_download_leaves_nothing(self):
        body = make_zip()
        with self.assertRaisesRegex(OSError, "incomplete"):
            selfupdate.prepare(self.latest(body, size=len(body) + 1), self.app, fetch_zip=lambda url: body)
        self.assertFalse(os.path.exists(self.stage))

    def test_a_bad_zip_leaves_nothing(self):
        body = make_zip(version="1.0.8")
        with self.assertRaises(ValueError):
            selfupdate.prepare(self.latest(body), self.app, fetch_zip=lambda url: body)
        self.assertFalse(os.path.exists(self.stage))

    def test_a_copy_that_can_t_update_is_refused_before_anything_is_downloaded(self):
        os.remove(os.path.join(self.app, f"{P}.pyw"))
        fetch = mock.Mock()
        with self.assertRaisesRegex(OSError, "can't update itself"):
            selfupdate.prepare(self.latest(b"x"), self.app, fetch_zip=fetch)
        fetch.assert_not_called()

    def test_an_old_update_folder_is_cleared_first(self):
        self.write({".update/new/stale.py": b"x", ".update/updateFailed.txt": b"x"}, self.data)
        body = make_zip()
        stage = selfupdate.prepare(self.latest(body), self.app, fetch_zip=lambda url: body)
        self.assertNotIn("new/stale.py", self.tree(stage))
        self.assertNotIn("updateFailed.txt", self.tree(stage))

    def test_kept_files_go_back_before_the_update_folder_is_cleared(self):
        # (code review: clearing the update folder deleted the old files a failed update had kept)
        self.write({"src/app.py": b"half"})
        self.write({".update/old/src/app.py": b"old app"}, self.data)
        body = make_zip()
        stage = selfupdate.prepare(self.latest(body), self.app, fetch_zip=lambda url: body)
        self.assertEqual(self.tree()["src/app.py"], b"old app")
        self.assertNotIn("old/src/app.py", self.tree(stage))

    def test_kept_files_that_can_t_go_back_stop_update_now(self):
        self.write({".update/old/src/app.py": b"old app"}, self.data)
        fetch = mock.Mock()
        with mock.patch.object(selfupdate.os, "replace", side_effect=PermissionError(13, "in use")), \
                self.assertRaisesRegex(OSError, "couldn't be put back"):
            selfupdate.prepare(self.latest(b"x"), self.app, fetch_zip=fetch)
        fetch.assert_not_called()
        self.assertEqual(self.tree(self.stage), {"old/src/app.py": b"old app"}, "never deleted")

    def test_the_helper_command(self):
        from src import startup
        cmd = selfupdate.helper_command(r"C:\App\.update", pid=4321)
        self.assertEqual(cmd[1:5], ["-I", "-S", "-B", os.path.join(r"C:\App\.update", "update_apply.py")])
        self.assertEqual(cmd[5:8], ["4321", selfupdate.app_folder(), r"C:\App\.update"])
        self.assertEqual(cmd[8:], startup.app_command(), "started again the way it is always started")

    def test_start_runs_the_helper_then_quits_the_app(self):
        from src import app
        body = make_zip()
        stage = selfupdate.prepare(self.latest(body), self.app, fetch_zip=lambda url: body)
        order = []
        with mock.patch("subprocess.Popen", side_effect=lambda *a, **k: order.append("helper")), \
                mock.patch.object(app, "signal_quit", side_effect=lambda: order.append("quit")):
            selfupdate.start(stage)
        self.assertEqual(order, ["helper", "quit"])


class Apply(Base):
    def staged(self):
        body = make_zip()
        return selfupdate.prepare(self.latest(body), self.app, fetch_zip=lambda url: body)

    def test_the_swap(self):
        stage = self.staged()
        update_apply.apply(self.app, stage)
        tree = {k: v for k, v in self.tree().items() if not k.startswith(".update/")}
        self.assertEqual(tree["src/app.py"], b"new app")
        self.assertEqual(tree["src/__init__.py"], b'__version__ = "1.0.9"  # major.minor.patch\n')
        for gone in ("src/gone.py", "src/tests/test_gone.py", "README.images/old.png"):
            self.assertNotIn(gone, tree)
        self.assertEqual((tree["notes.txt"], tree["LICENSE"]), (b"the user's own", b"mit"),
                         "files outside what the release owns stay")

    def test_a_failure_puts_every_file_back(self):
        stage = self.staged()
        before = {k: v for k, v in self.tree().items() if not k.startswith(".update/")}
        real, calls = os.replace, []

        def replace(a, b):
            calls.append(a)
            if len(calls) == 6:
                raise PermissionError("in use")
            return real(a, b)
        with mock.patch.object(update_apply.os, "replace", replace), self.assertRaises(PermissionError):
            update_apply.apply(self.app, stage)
        self.assertEqual({k: v for k, v in self.tree().items() if not k.startswith(".update/")}, before,
                         "all or nothing")

    def test_a_held_file_is_tried_again_while_putting_back(self):
        # (user's: a failed update reverts the app) a file held a moment (a virus scanner) goes back on a later try
        stage = self.staged()
        before = {k: v for k, v in self.tree().items() if not k.startswith(".update/")}
        real, calls, held = os.replace, [], []

        def replace(a, b):
            calls.append(a)
            if len(calls) == 6:
                raise PermissionError(13, "in use")
            if len(calls) > 6 and os.sep + "old" + os.sep in a and len(held) < 2:
                held.append(a)
                raise PermissionError(13, "held")
            return real(a, b)
        with mock.patch.object(update_apply.os, "replace", replace), mock.patch.object(update_apply, "PUT_BACK_S", 5), \
                self.assertRaises(PermissionError):
            update_apply.apply(self.app, stage)
        self.assertEqual(len(held), 2)
        self.assertEqual({k: v for k, v in self.tree().items() if not k.startswith(".update/")}, before,
                         "all back")
        self.assertEqual(self.tree(os.path.join(stage, "old")), {}, "nothing kept")

    def test_a_file_that_stays_held_is_kept_after_the_tries(self):
        import time
        stage = self.staged()
        real, calls = os.replace, []

        def replace(a, b):
            calls.append(a)
            if len(calls) == 13 or (len(calls) > 13 and a.endswith("app.py")):  # (13: after src/app.py is in)
                raise PermissionError(13, "in use")
            return real(a, b)
        t = time.monotonic()
        with mock.patch.object(update_apply.os, "replace", replace), \
                mock.patch.object(update_apply, "PUT_BACK_S", 0.6), self.assertRaises(PermissionError):
            update_apply.apply(self.app, stage)
        self.assertLess(time.monotonic() - t, 3, "tried for PUT_BACK_S, all files together")
        self.assertEqual(self.tree(os.path.join(stage, "old")), {"src/app.py": b"old app"}, "kept for the next start")

    def test_an_unsafe_plan_changes_nothing(self):
        stage = self.staged()
        before = {k: v for k, v in self.tree().items() if not k.startswith(".update/")}
        with open(os.path.join(stage, "plan.json"), "w", encoding="utf-8") as fh:
            json.dump({"remove": [], "files": ["src/app.py", "../outside.txt"]}, fh)
        with self.assertRaises(ValueError):
            update_apply.apply(self.app, stage)
        self.assertEqual({k: v for k, v in self.tree().items() if not k.startswith(".update/")}, before)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "outside.txt")))

    def test_main_swaps_cleans_up_and_starts_the_app(self):
        stage = self.staged()
        with mock.patch.object(update_apply, "wait_for") as wait, mock.patch("subprocess.Popen") as popen:
            self.assertEqual(update_apply.main(["x", "4321", self.app, stage, "pythonw.exe", "app.pyw"]), 0)
        wait.assert_called_once_with(4321)
        self.assertFalse(os.path.exists(stage), "the update folder is removed")
        self.assertEqual(popen.call_args.args[0], ["pythonw.exe", "app.pyw"])
        self.assertEqual(popen.call_args.kwargs["cwd"], self.app)

    def test_main_after_a_failure_says_why_and_starts_the_old_version(self):
        stage = self.staged()
        before = {k: v for k, v in self.tree().items() if not k.startswith(".update/")}
        with mock.patch.object(update_apply, "wait_for"), mock.patch("subprocess.Popen") as popen, \
                mock.patch.object(update_apply, "apply", side_effect=PermissionError("in use")):
            self.assertEqual(update_apply.main(["x", "1", self.app, stage, "pythonw.exe", "app.pyw"]), 1)
        self.assertEqual(self.note(), "in use\n")
        self.assertEqual(sorted(os.listdir(stage)), ["update.log", "updateFailed.txt"],
                         "new/, the zip and the plan removed, the log kept")
        popen.assert_called_once()
        self.assertEqual({k: v for k, v in self.tree().items() if not k.startswith(".update/")}, before)

    def test_waiting_for_a_process_that_is_gone_returns_at_once(self):
        import time
        t = time.monotonic()
        update_apply.wait_for(0x7FFFFFF0, 5000)
        self.assertLess(time.monotonic() - t, 2)

    def test_the_helper_imports_nothing_of_the_app(self):
        import ast
        import inspect
        tree = ast.parse(inspect.getsource(update_apply))
        names = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
        levels = [n.level for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
        self.assertFalse(any(levels), "no relative imports: it runs from the update folder, alone")
        self.assertLessEqual(names, {"json", "os", "sys", "ctypes", "shutil", "subprocess", "hashlib", "zipfile", "io",
                                     "time"}, names)


if __name__ == "__main__":
    unittest.main()
