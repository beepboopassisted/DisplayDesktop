# Update Now (Check For Updates): replaces this copy with the latest release by itself, one of three ways
# (`mode()`, worked out off the UI thread: the git checks take a moment):
#
# - FILES (a copy it can write): `prepare` downloads the release zip (only this project's zip for that version,
#   update.zip_url; its size as GitHub lists it), checks it (an intact zip, every file inside a DisplayDesktop/
#   folder, safe paths, the launcher there, its version the one wanted), unpacks it into <data folder>/.update/new/
#   and writes the plan (files to put in; files the release no longer has in the folders it owns, to remove).
# - GIT (a git clone on main, no local changes, an origin): `prepare` fetches origin's tags and checks the
#   release's tag holds that version and fast-forwards this clone; the plan is that commit. Another branch,
#   local changes, no git or no fast-forward: the manual download (a developer's copy is never overwritten).
# - ELEVATE (a folder it can't write, e.g. Program Files): only the checked zip in <data folder>/.update; the
#   swap is made by the helper started as administrator (Windows asks once: UAC), which reads the zip once into
#   memory, checks it and unpacks it from there (a user program can change the update folder); the app is
#   started again NOT elevated (a second helper, not elevated, waits for it and tells a failure).
# The update folder is <data folder>/.update (the settings folder), never in the app folder; a failed update
# leaves updateFailed.txt there, told once at the next start (take_failure), which first puts back any old file the
# helper couldn't (put_back: the app reverted from them).
# Nothing in the app folder changes until the app has quit: `start` runs update_apply.py (copied into the
# update folder) in a process of its own and the app quits through its normal exit (every hidden window
# shown); the helper waits for it, swaps the files or fast-forwards (all or nothing) and starts the app again
# (startup.app_command: the same launch command). Settings live in the data folder: never touched.
# A copy whose launcher is missing gets the manual download only.
from __future__ import annotations

import os

from . import update

PRODUCT = "DisplayDesktop"
STAGE = ".update"  # in the data folder: the zip, new/ (unpacked), plan.json, update_apply.py, old/, updateFailed.txt
OWN_DIRS = ("src", "README.images")  # folders the release owns whole: a file it no longer has there is removed
MAX_FILES, MAX_UNPACKED = 2000, 64 << 20
FILES, GIT, ELEVATE = "files", "git", "elevate"
GIT_TIMEOUT_S = 120
CREATE_NO_WINDOW, DETACHED = 0x08000000, 0x00000008 | 0x00000200  # (DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP)


LOG = "update.log"  # in the update folder: Update Now's log (prepare's lines, then start's and the helper's)
WAYS = {FILES: "its files, swapped by a helper once it has quit (its folder can be written)",
        GIT: "a fast-forward of this git clone once it has quit (a clean clone on main)",
        ELEVATE: "a helper running as administrator once it has quit (its folder needs that: Windows asks once)"}


class _Log:
    # Update Now's log (user's: a scrollable log of exactly what the update does, so a failed one can be debugged):
    # each line timed, to `show` (the dialog's log box) and kept; once the update folder is ready (`save`) written to
    # its update.log, and each later line added there; the helper adds its own (kept after a failure)
    def __init__(self, show=None, path: str | None = None):
        self.show, self.path, self.lines = show, path, []

    def __call__(self, text: str) -> None:
        import time
        line = f"{time.strftime('%H:%M:%S')}  {text}"
        self.lines.append(line)
        if self.path:
            try:
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError:
                pass
        if self.show is not None:
            self.show(line)

    def save(self, stage: str) -> None:
        self.path = os.path.join(stage, LOG)
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("".join(line + "\n" for line in self.lines))


def app_folder() -> str:
    from . import startup
    return startup.REPO_DIR


def data_folder() -> str:
    from . import paths
    return paths.data_dir()


def git(folder: str, *args: str, timeout: float = 30):
    # Runs git in `folder` (no console window); the CompletedProcess. OSError: no git, or it hung.
    import shutil
    import subprocess
    exe = shutil.which("git")
    if not exe:
        raise OSError("git can't be found")
    try:
        return subprocess.run([exe, "-C", folder, *args], capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise OSError(f"git took too long ({' '.join(args[:2])})") from exc


def _writable(folder: str) -> str:
    # "yes"; "denied" (access denied on a local fixed drive: administrator rights fix it); "no" (anything else:
    # a read-only share or medium, a locked file...).
    probe = os.path.join(folder, f".update-write-test-{os.getpid()}")
    try:
        with open(probe, "wb"):
            pass
        os.remove(probe)
        return "yes"
    except PermissionError:
        return "denied" if _local_fixed(folder) else "no"
    except OSError:
        return "no"


def _local_fixed(folder: str) -> bool:
    from . import native as N
    root = os.path.splitdrive(os.path.abspath(folder))[0]
    return bool(root) and not root.startswith("\\\\") and N.is_fixed_drive(root + "\\")


def mode(folder: str | None = None) -> tuple[str | None, str | None]:
    # How this copy updates itself: (FILES / GIT / ELEVATE, None), or (None, why it can't: the manual download).
    folder = folder or app_folder()
    if not os.path.isfile(os.path.join(folder, f"{PRODUCT}.pyw")):
        return None, "its files are not where they should be"
    writable = _writable(folder)
    if os.path.exists(os.path.join(folder, ".git")):
        try:
            branch = git(folder, "rev-parse", "--abbrev-ref", "HEAD")
            if branch.returncode or branch.stdout.strip() != "main":
                return None, f"this git clone is on {branch.stdout.strip() or 'no branch'}, not main"
            status = git(folder, "status", "--porcelain", "--untracked-files=no")
            if status.returncode:
                return None, f"git can't tell whether this clone has local changes ({_last_line(status)})"
            if status.stdout.strip():
                return None, "this git clone has local changes"
            if git(folder, "remote", "get-url", "origin").returncode:
                return None, "this git clone has no origin"
        except OSError as exc:
            return None, f"this copy is a git clone and {exc}"
        return (GIT, None) if writable == "yes" else (None, "its folder can't be written")
    if writable == "denied":
        return ELEVATE, None
    return (FILES, None) if writable == "yes" else (None, "its folder can't be written")


def why_not(folder: str | None = None) -> str | None:
    # Why this copy can't update itself (None: it can, one way or another).
    return mode(folder)[1]


def _clear(stage: str) -> None:
    import shutil
    shutil.rmtree(stage, ignore_errors=True)
    if os.path.exists(stage):
        raise OSError(f"the old update folder can't be removed: {stage}")


def _version_in(init_text: str) -> str | None:
    for line in init_text.splitlines():
        if line.startswith("__version__ = "):
            return line.split("=", 1)[1].split("#", 1)[0].strip().strip("\"'")
    return None


def check_zip(path: str, version: str) -> list[str]:
    # The release zip's files (paths inside its DisplayDesktop/ folder, "/" separated). ValueError
    # when it isn't this project's release `version` or isn't safe to unpack.
    import zipfile
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError(f"the download is not a zip ({exc})") from exc
    with z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        if not infos or len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_UNPACKED:
            raise ValueError("the zip's size is wrong")
        rels = []
        for i in infos:
            name = i.filename
            rel = name[len(PRODUCT) + 1:] if name.startswith(PRODUCT + "/") else ""
            parts = rel.split("/")
            if not rel or any(p in ("", ".", "..") or ":" in p or "\\" in p for p in parts):
                raise ValueError(f"unexpected file in the zip: {name!r}")
            rels.append(rel)
        if f"{PRODUCT}.pyw" not in rels or "src/__init__.py" not in rels:
            raise ValueError("the zip is not a DisplayDesktop release")
        bad = z.testzip()
        if bad is not None:
            raise ValueError(f"the zip is damaged ({bad})")
        found = _version_in(z.read(f"{PRODUCT}/src/__init__.py").decode("utf-8", "replace"))
    if update.parse(found) is None or update.parse(found) != update.parse(version):
        raise ValueError(f"the zip holds version {found}, not {version}")
    return rels


def plan(folder: str, rels: list[str]) -> dict:
    # What the swap does: every file of the release in, and the files of the folders the release owns
    # (OWN_DIRS) that it no longer has out (old code must not stay behind). Other files stay.
    have = set(rels)
    remove = []
    for top in OWN_DIRS:
        root = os.path.join(folder, top)
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for f in filenames:
                rel = os.path.relpath(os.path.join(dirpath, f), folder).replace(os.sep, "/")
                if rel not in have:
                    remove.append(rel)
    return {"mode": FILES, "files": sorted(rels), "remove": sorted(remove)}


def stage_folder() -> str:
    # The update folder: <data folder>/.update (never in the app folder).
    return os.path.join(data_folder(), STAGE)


def take_failure():
    # The last update's failure, once (told at the start after it): (why, the folder still holding files that
    # couldn't be put back or None, the update's log or None). Its updateFailed.txt is removed and the files the
    # helper couldn't put back go back into the app folder now (put_back; user's: a failed update reverts the app from
    # them); of the update folder only the log stays (user's: to debug the failure; the next Update Now clears it)
    # and files still left. None: no failed update.
    import shutil
    stage = stage_folder()
    note = os.path.join(stage, "updateFailed.txt")
    try:
        with open(note, encoding="utf-8", errors="replace") as fh:
            why = fh.read().strip() or "?"
    except OSError:
        return None
    try:
        os.remove(note)
    except OSError:
        pass
    log = os.path.join(stage, LOG)
    left = put_back(log=_Log(path=log) if os.path.isfile(log) else None)
    try:
        names = os.listdir(stage)
    except OSError:
        names = []
    for name in names:
        path = os.path.join(stage, name)
        if name == LOG or path == left:
            continue
        if os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
        else:
            try:
                os.remove(path)
            except OSError:
                pass
    try:
        os.rmdir(stage)  # (only when empty: no log, nothing left)
    except OSError:
        pass
    return why, left, log if os.path.isfile(log) else None


def _move(src: str, dst: str) -> None:
    # os.replace, or a copy then a delete when the folders are on different drives (as update_apply._move)
    try:
        os.replace(src, dst)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 17:  # ERROR_NOT_SAME_DEVICE
            raise
        import shutil
        shutil.copy2(src, dst)
        os.remove(src)


def put_back(folder: str | None = None, log=None) -> str | None:
    # The old files a failed update couldn't put back (kept in <data folder>/.update/old, or by the elevated helper
    # in <app folder>/.update/old), each back to its place in the app folder; a kept folder emptied is removed.
    # Returns the kept folder still holding files that can't go back (None: all back, or none kept). Never deletes a
    # kept file (Update Now's clearing of the update folder deleted them). `log(text)`: each one
    import shutil
    folder = folder or app_folder()
    left = None
    for old in (os.path.join(stage_folder(), "old"), os.path.join(folder, STAGE, "old")):
        stuck = False
        for dirpath, _, files in os.walk(old):
            for f in files:
                src = os.path.join(dirpath, f)
                rel = os.path.relpath(src, old)
                dst = os.path.join(folder, rel)
                try:
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    _move(src, dst)
                    if log:
                        log(f"put back {rel} (kept by the failed update in {old})")
                except OSError as exc:
                    stuck = True
                    if log:
                        log(f"couldn't put back {rel}: {getattr(exc, 'strerror', None) or exc} (still in {old})")
        if stuck:
            left = left or old
        elif os.path.isdir(old):
            shutil.rmtree(old, ignore_errors=True)
            if os.path.dirname(old) == os.path.join(folder, STAGE):
                try:
                    os.rmdir(os.path.dirname(old))  # (the app folder's .update, when empty)
                except OSError:
                    pass
    return left


def _write_plan(stage: str, p: dict) -> None:
    import json
    import shutil
    with open(os.path.join(stage, "plan.json"), "w", encoding="utf-8") as fh:
        json.dump(p, fh)
    shutil.copyfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), "update_apply.py"),
                    os.path.join(stage, "update_apply.py"))


def _last_line(r) -> str:
    lines = (r.stderr or r.stdout or "").strip().splitlines()
    return lines[-1] if lines else "?"


def prepare(latest, folder: str | None = None, fetch_zip=None, how: str | None = None, log=None) -> str:
    # Gets `latest` (an update.Latest) ready to install the way `mode()` says; returns the update folder (its
    # plan.json says how). Nothing in the app folder changes. OSError / ValueError when it can't be done (the
    # update folder is removed again). `log(line)`: each step as it happens (the dialog's log box), also written to
    # <update folder>/update.log once it is ready
    from . import __version__
    say = _Log(log)
    folder = folder or app_folder()
    say(f"Update Now: {PRODUCT} {__version__} to {latest.version}")
    say(f"this copy: {folder}")
    if how is None:
        how, reason = mode(folder)
        if how is None:
            raise OSError(f"this copy can't update itself: {reason}")
    say(f"the way: {WAYS.get(how, how)}")
    # (a failed update's kept files back first: clearing the update folder would delete them)
    left = put_back(folder, say)
    if left is not None:
        raise OSError(f"the last update's old files couldn't be put back: they are in {left}")
    if how == GIT:
        return _prepare_git(latest, folder, say)
    if latest.url != update.zip_url(latest.version):
        raise OSError("the release has no zip to update from")
    if how == ELEVATE:
        return _prepare_elevated(latest, fetch_zip, say)
    return _prepare_files(latest, folder, stage_folder(), fetch_zip, say)


def _download(latest, fetch_zip) -> bytes:
    body = (fetch_zip or update.download)(latest.url)
    if latest.size and len(body) != latest.size:
        raise OSError(f"the download is incomplete ({len(body)} of {latest.size} bytes)")
    return body


def _prepare_files(latest, folder: str, stage: str, fetch_zip, say=None) -> str:
    import shutil
    import zipfile
    say = say or _Log()
    say(f"the update folder: {stage} (cleared first)")
    _clear(stage)
    try:
        body = _fetch(latest, fetch_zip, say)
        os.makedirs(os.path.join(stage, "new"))
        zpath = os.path.join(stage, f"{PRODUCT}-{latest.version}.zip")
        with open(zpath, "wb") as fh:
            fh.write(body)
        say(f"saved it: {zpath}; checking it")
        rels = check_zip(zpath, latest.version)
        say(f"the zip is {PRODUCT} {latest.version}: {len(rels)} files, all in {PRODUCT}/, safe paths, intact")
        new = os.path.join(stage, "new")
        say(f"unpacking into {new}")
        with zipfile.ZipFile(zpath) as z:
            for rel in rels:
                dest = os.path.join(new, *rel.split("/"))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with z.open(f"{PRODUCT}/{rel}") as src, open(dest, "wb") as out:
                    shutil.copyfileobj(src, out)
                say(f"  unpacked {rel} ({z.getinfo(f'{PRODUCT}/{rel}').file_size:,} bytes)")
        p = plan(folder, rels)
        say(f"the plan: {len(p['files'])} files put in, {len(p['remove'])} removed (not in the release any more)")
        for rel in p["remove"]:
            say(f"  to remove: {rel}")
        _write_plan(stage, p)
        say(f"the helper copied to {os.path.join(stage, 'update_apply.py')}; its log: {os.path.join(stage, LOG)}")
        say.save(stage)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return stage


def _fetch(latest, fetch_zip, say) -> bytes:
    say(f"downloading {latest.url}")
    body = _download(latest, fetch_zip)
    say(f"downloaded {len(body):,} bytes" + (f" (GitHub lists {latest.size:,})" if latest.size else ""))
    return body


def _prepare_elevated(latest, fetch_zip, say=None) -> str:
    # (ELEVATE) Only the checked zip, in the update folder, and its SHA-256 (taken from the downloaded bytes).
    # The elevated helper (the app's own update_apply.py, in the protected app folder) reads it once into memory,
    # refuses it unless those bytes have this hash (given on its command line: a user program can change the
    # update folder), then unpacks it from memory.
    import hashlib
    import json
    import shutil
    say = say or _Log()
    stage = stage_folder()
    say(f"the update folder: {stage} (cleared first)")
    _clear(stage)
    try:
        body = _fetch(latest, fetch_zip, say)
        os.makedirs(stage)
        zpath = os.path.join(stage, f"{PRODUCT}-{latest.version}.zip")
        with open(zpath, "wb") as fh:
            fh.write(body)
        say(f"saved it: {zpath}; checking it")
        rels = check_zip(zpath, latest.version)
        digest = hashlib.sha256(body).hexdigest()
        say(f"the zip is {PRODUCT} {latest.version}: {len(rels)} files, intact; SHA-256 {digest}")
        with open(os.path.join(stage, "plan.json"), "w", encoding="utf-8") as fh:
            json.dump({"mode": ELEVATE, "zip": zpath, "sha256": digest}, fh)
        say("the helper running as administrator reads the zip once, checks that hash and swaps the files in "
            "memory (it writes no log: its exit code is logged)")
        say.save(stage)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return stage


def _prepare_git(latest, folder: str, say=None) -> str:
    # Fetches only the release's tag from origin, into a ref of its own (the clone's own tags never change); it
    # must hold that version, fast-forward this clone and not overwrite an untracked file of it.
    import shutil
    say = say or _Log()
    tag = latest.version
    ref = f"refs/update-check/{tag}"
    say(f"git fetch --no-tags origin +refs/tags/{tag}:{ref}")
    r = git(folder, "fetch", "--no-tags", "origin", f"+refs/tags/{tag}:{ref}", timeout=GIT_TIMEOUT_S)
    try:
        if r.returncode:
            if "couldn't find remote ref" in (r.stderr or ""):
                raise OSError(f"this clone's origin has no release {tag}")
            raise OSError(f"git fetch failed: {_last_line(r)}")
        r = git(folder, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
        target = r.stdout.strip()
        if r.returncode or not target:
            raise OSError(f"this clone's origin has no release {tag}")
    finally:
        git(folder, "update-ref", "-d", ref)
    say(f"the release's commit: {target}")
    if git(folder, "merge-base", "--is-ancestor", "HEAD", target).returncode:
        raise OSError(f"this git clone can't be fast-forwarded to {tag}")
    say("this clone fast-forwards to it")
    found = _version_in(git(folder, "show", f"{target}:src/__init__.py").stdout)
    if update.parse(found) != update.parse(tag):
        raise OSError(f"the release {tag} holds version {found}")
    say(f"its version: {found}")
    added = set(git(folder, "diff", "-z", "--name-only", "--diff-filter=A", "HEAD", target).stdout.split("\0"))
    untracked = set(git(folder, "ls-files", "-z", "--others", "--exclude-standard").stdout.split("\0"))
    clash = sorted((added & untracked) - {""})
    if clash:
        raise OSError(f"this git clone has files the release adds: {', '.join(clash[:3])}")
    say("no untracked file of this clone is in the way")
    stage = stage_folder()
    say(f"the update folder: {stage} (cleared first)")
    _clear(stage)
    try:
        os.makedirs(stage)
        _write_plan(stage, {"mode": GIT, "target": target})
        say(f"the plan: git merge --ff-only {target}; the helper copied to {os.path.join(stage, 'update_apply.py')}")
        say.save(stage)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return stage


def _own_script() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "update_apply.py")


def helper_command(stage: str, pid: int | None = None) -> list[str]:
    # (FILES / GIT) The process that finishes the update: update_apply.py from the update folder (never the
    # app's own copy, which it replaces), told this process, the app folder and how to start the app again.
    from . import startup
    return [startup.pythonw_command(), "-I", "-S", "-B", os.path.join(stage, "update_apply.py"),
            str(os.getpid() if pid is None else pid), app_folder(), stage, *startup.app_command()]


def elevated_command(stage: str, pid: int | None = None) -> list[str]:
    # (ELEVATE) Run as administrator: the app's own update_apply.py (in the protected app folder, read before
    # it is replaced), the zip in the update folder and its hash (the command line can't be changed
    # afterwards).
    import json
    from . import startup
    with open(os.path.join(stage, "plan.json"), encoding="utf-8") as fh:
        p = json.load(fh)
    return [startup.pythonw_command(), "-I", "-S", "-B", _own_script(), "--elevated",
            str(os.getpid() if pid is None else pid), app_folder(), p["zip"], p["sha256"]]


def restarter_command(stage: str, pid: int | None = None) -> list[str]:
    # (ELEVATE) Not elevated: reads the elevated helper's process handle from its stdin, waits for it to end,
    # deletes `stage` (the zip), passes on the helper's failure, then starts the app (never as administrator, never
    # while this process `pid` still runs).
    from . import startup
    return [startup.pythonw_command(), "-I", "-S", "-B", _own_script(), "--restart-after",
            str(os.getpid() if pid is None else pid), app_folder(), stage,
            *startup.app_command()]


def _plan_mode(stage: str) -> str:
    import json
    with open(os.path.join(stage, "plan.json"), encoding="utf-8") as fh:
        return json.load(fh).get("mode", FILES)


def start(stage: str, run_elevated=None, hwnd: int = 0, log=None) -> None:
    # Starts the helper, then quits the app (app.signal_quit: its normal exit; the helper waits for it). ELEVATE: the
    # restarter first (not elevated; a failure here: OSError, nothing started), then the helper as administrator
    # (Windows asks, over `hwnd`; a "no": OSError, the restarter ends, nothing changed), whose process handle goes to
    # the restarter (a handle: a process id of an elevated process may not be openable; SYNCHRONIZE and its exit code
    # only, so the restarter can't be used to reach into the elevated process). That hand-over failing: OSError and
    # the app keeps running (the restarter ends and removes the zip; the helper gives up when the app doesn't quit).
    # `log(line)`: each step (the dialog's log box; update.log too)
    import subprocess
    from . import app
    say = _Log(log, os.path.join(stage, LOG))
    if _plan_mode(stage) != ELEVATE:
        cmd = helper_command(stage)
        say(f"starting the helper: {subprocess.list2cmdline(cmd)}")
        subprocess.Popen(cmd, cwd=app_folder(), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
                         creationflags=DETACHED)
        say(f"{PRODUCT} quits now; the helper swaps the files once it has quit, then starts it again")
        app.signal_quit()
        return
    cmd = restarter_command(stage)
    say(f"starting the restarter (not elevated): {subprocess.list2cmdline(cmd)}")
    restarter = subprocess.Popen(cmd, cwd=app_folder(), stdin=subprocess.PIPE,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
                                 creationflags=DETACHED)
    cmd = elevated_command(stage)
    say(f"asking Windows for administrator rights for the helper: {subprocess.list2cmdline(cmd)}")
    try:
        helper = (run_elevated or _run_elevated)(cmd, hwnd)
    except BaseException:
        restarter.stdin.close()  # (it reads nothing and ends)
        raise
    try:
        restarter.stdin.write(b"%d\n" % _give_handle(helper, restarter.pid))
    finally:
        try:
            restarter.stdin.close()
        finally:
            _close(helper)
    say(f"the helper runs as administrator; {PRODUCT} quits now, the restarter starts it again once it is done")
    app.signal_quit()


_DUP = None  # DuplicateHandle, declared on first use


def _give_handle(handle: int, pid: int) -> int:
    # `handle` duplicated into process `pid` able only to wait for it and read its exit code; its value there.
    # OSError when it can't be done.
    global _DUP
    import ctypes
    from ctypes import wintypes as w
    from . import native as N
    if _DUP is None:
        _DUP = N._f(N.kernel32, "DuplicateHandle", w.BOOL, w.HANDLE, w.HANDLE, w.HANDLE, ctypes.POINTER(w.HANDLE),
                    w.DWORD, w.BOOL, w.DWORD)
    target = N._OpenProcess(0x0040, False, pid)  # PROCESS_DUP_HANDLE
    if not target:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        out = w.HANDLE()
        # (source process = this one: the -1 pseudo-handle; SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION,
        # never DUPLICATE_SAME_ACCESS)
        if not _DUP(-1, handle, target, ctypes.byref(out), 0x00101000, False, 0) or not out.value:
            raise ctypes.WinError(ctypes.get_last_error())
        return out.value
    finally:
        _close(target)


def _close(handle) -> None:
    from . import native as N
    if handle:
        N.CloseHandle(handle)


_SEI = None  # (SHELLEXECUTEINFOW, ShellExecuteExW), declared on first use


def _declare():
    # ShellExecuteExW, declared once (its SHELLEXECUTEINFOW type: `.argtypes[0]._type_`).
    global _SEI
    if _SEI is None:
        import ctypes
        from ctypes import wintypes as w
        from . import native as N

        class SHELLEXECUTEINFOW(ctypes.Structure):
            _fields_ = [("cbSize", w.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", w.HWND), ("lpVerb", w.LPCWSTR),
                        ("lpFile", w.LPCWSTR), ("lpParameters", w.LPCWSTR), ("lpDirectory", w.LPCWSTR),
                        ("nShow", ctypes.c_int), ("hInstApp", w.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                        ("lpClass", w.LPCWSTR), ("hkeyClass", w.HKEY), ("dwHotKey", w.DWORD), ("hIcon", w.HANDLE),
                        ("hProcess", w.HANDLE)]
        _SEI = N._f(N.shell32, "ShellExecuteExW", w.BOOL, ctypes.POINTER(SHELLEXECUTEINFOW))
    return _SEI


def _shell_execute_ex():  # (tests replace the call, never the declaration)
    return _declare()


def _sei_type():
    return _declare().argtypes[0]._type_


def _run_elevated(cmd: list[str], hwnd: int = 0) -> int:
    # Starts `cmd` as administrator (ShellExecuteEx "runas": the UAC prompt, over `hwnd`, its answer awaited);
    # its process handle (the caller closes it). OSError when it can't start or the user says no.
    import ctypes
    import subprocess
    info = _sei_type()()
    shell = _shell_execute_ex()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000040 | 0x00000100  # SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC
    info.hwnd = hwnd or None
    info.lpVerb, info.lpFile = "runas", cmd[0]
    info.lpParameters = subprocess.list2cmdline(cmd[1:])
    info.lpDirectory = app_folder()
    info.nShow = 0  # SW_HIDE
    if not shell(ctypes.byref(info)) or not info.hProcess:
        err = ctypes.get_last_error()
        raise OSError("permission to update was not given" if err == 1223 else f"the update couldn't start ({err})")
    return info.hProcess
