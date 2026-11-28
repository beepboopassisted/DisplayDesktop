"""Update Now: what a copy refuses, how a release zip is checked and unpacked, and the swap after the
app quits (all or nothing). Temp folders only: never the repo, never the network."""
from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

from src import selfupdate, update, update_apply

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


class WhyNot(Base):
    def test_a_normal_copy_can(self):
        self.assertIsNone(selfupdate.why_not(self.app))
        self.assertFalse(os.path.exists(os.path.join(self.app, ".update-write-test")), "its probe removed")

    def test_a_git_clone_never_updates_itself(self):
        os.makedirs(os.path.join(self.app, ".git"))
        self.assertEqual(selfupdate.why_not(self.app), "this copy is a git clone")

    def test_files_not_where_expected(self):
        os.remove(os.path.join(self.app, f"{P}.pyw"))
        self.assertEqual(selfupdate.why_not(self.app), "its files are not where they should be")

    def test_a_folder_it_can_t_write(self):
        with mock.patch("builtins.open", side_effect=PermissionError("denied")):
            self.assertEqual(selfupdate.why_not(self.app), "its folder can't be written")

    def test_this_repo_is_a_git_clone(self):
        self.assertEqual(selfupdate.why_not(), "this copy is a git clone", "the developer's copy is never replaced")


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
        self.assertEqual(stage, os.path.join(self.app, ".update"))
        self.assertEqual({k: v for k, v in self.tree().items() if not k.startswith(".update/")}, before,
                         "the app folder is untouched until the app has quit")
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
                       update.Latest("1.0.9", "https://github.com/beepboopassisted/DisplayDesktop/releases/latest")):
            with self.assertRaises(OSError):
                selfupdate.prepare(latest, self.app, fetch_zip=lambda url: body)

    def test_an_incomplete_download_leaves_nothing(self):
        body = make_zip()
        with self.assertRaisesRegex(OSError, "incomplete"):
            selfupdate.prepare(self.latest(body, size=len(body) + 1), self.app, fetch_zip=lambda url: body)
        self.assertFalse(os.path.exists(os.path.join(self.app, ".update")))

    def test_a_bad_zip_leaves_nothing(self):
        body = make_zip(version="1.0.8")
        with self.assertRaises(ValueError):
            selfupdate.prepare(self.latest(body), self.app, fetch_zip=lambda url: body)
        self.assertFalse(os.path.exists(os.path.join(self.app, ".update")))

    def test_a_git_clone_is_refused_before_anything_is_downloaded(self):
        os.makedirs(os.path.join(self.app, ".git"))
        fetch = mock.Mock()
        with self.assertRaisesRegex(OSError, "git clone"):
            selfupdate.prepare(self.latest(b"x"), self.app, fetch_zip=fetch)
        fetch.assert_not_called()

    def test_an_old_update_folder_is_cleared_first(self):
        self.write({".update/new/stale.py": b"x", ".update/failed.txt": b"x"})
        body = make_zip()
        stage = selfupdate.prepare(self.latest(body), self.app, fetch_zip=lambda url: body)
        self.assertNotIn("new/stale.py", self.tree(stage))
        self.assertNotIn("failed.txt", self.tree(stage))

    def test_the_helper_command(self):
        from src import startup
        cmd = selfupdate.helper_command(r"C:\App\.update", pid=4321)
        self.assertEqual(cmd[1:5], ["-I", "-S", "-B", os.path.join(r"C:\App\.update", "update_apply.py")])
        self.assertEqual(cmd[5:8], ["4321", selfupdate.app_folder(), r"C:\App\.update"])
        self.assertEqual(cmd[8:], startup.app_command(), "started again the way it is always started")

    def test_start_runs_the_helper_then_quits_the_app(self):
        from src import app
        order = []
        with mock.patch("subprocess.Popen", side_effect=lambda *a, **k: order.append("helper")), \
                mock.patch.object(app, "signal_quit", side_effect=lambda: order.append("quit")):
            selfupdate.start(r"C:\App\.update")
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
        with open(os.path.join(stage, "failed.txt"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "PermissionError: in use\n")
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
        self.assertLessEqual(names, {"json", "os", "sys", "ctypes", "shutil", "subprocess"}, names)


if __name__ == "__main__":
    unittest.main()
