"""Update Now (Check For Updates): replaces this copy with the latest release by itself, one of three ways
(`mode()`, worked out off the UI thread: the git checks take a moment):

- FILES (a copy it can write): `prepare` downloads the release zip (only this project's zip for that version,
  update.zip_url; its size as GitHub lists it), checks it (an intact zip, every file inside a DisplayDesktop/
  folder, safe paths, the launcher there, its version the one wanted), unpacks it into <app>/.update/new/
  and writes the plan (files to put in; files the release no longer has in the folders it owns, to remove).
- GIT (a git clone on main, no local changes, an origin): `prepare` fetches origin's tags and checks the
  release's tag holds that version and fast-forwards this clone; the plan is that commit. Another branch,
  local changes, no git or no fast-forward: the manual download (a developer's copy is never overwritten).
- ELEVATE (a folder it can't write, e.g. Program Files): as FILES, unpacked into a folder in %TEMP%; the swap
  is made by the helper started as administrator (Windows asks once: UAC), which first copies the new files
  into <app>/.update; the app is started again NOT elevated (a second helper, not elevated, waits for it).
Nothing in the app folder changes until the app has quit: `start` runs update_apply.py (copied into the
update folder) in a process of its own and the app quits through its normal exit (every hidden window
shown); the helper waits for it, swaps the files or fast-forwards (all or nothing) and starts the app again
(startup.app_command: the same launch command). Settings live in the data folder: never touched.
A copy whose launcher is missing gets the manual download only.
"""
from __future__ import annotations

import os

from . import update

PRODUCT = "DisplayDesktop"
STAGE = ".update"  # in the app folder: the zip, new/ (unpacked), plan.json, update_apply.py, old/ while applying
OWN_DIRS = ("src", "README.images")  # folders the release owns whole: a file it no longer has there is removed
MAX_FILES, MAX_UNPACKED = 2000, 64 << 20
FILES, GIT, ELEVATE = "files", "git", "elevate"
GIT_TIMEOUT_S = 120
CREATE_NO_WINDOW, DETACHED = 0x08000000, 0x00000008 | 0x00000200  # (DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP)


def app_folder() -> str:
    from . import startup
    return startup.REPO_DIR


def git(folder: str, *args: str, timeout: float = 30):
    """Runs git in `folder` (no console window); the CompletedProcess. OSError: no git, or it hung."""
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


def mode(folder: str | None = None) -> tuple[str | None, str | None]:
    """How this copy updates itself: (FILES / GIT / ELEVATE, None), or (None, why it can't: the manual download)."""
    folder = folder or app_folder()
    if not os.path.isfile(os.path.join(folder, f"{PRODUCT}.pyw")):
        return None, "its files are not where they should be"
    if os.path.exists(os.path.join(folder, ".git")):
        try:
            branch = git(folder, "rev-parse", "--abbrev-ref", "HEAD")
            if branch.returncode or branch.stdout.strip() != "main":
                return None, f"this git clone is on {branch.stdout.strip() or 'no branch'}, not main"
            if git(folder, "status", "--porcelain", "--untracked-files=no").stdout.strip():
                return None, "this git clone has local changes"
            if git(folder, "remote", "get-url", "origin").returncode:
                return None, "this git clone has no origin"
        except OSError as exc:
            return None, f"this copy is a git clone and {exc}"
        return GIT, None
    probe = os.path.join(folder, ".update-write-test")
    try:
        with open(probe, "wb"):
            pass
        os.remove(probe)
    except OSError:
        return ELEVATE, None
    return FILES, None


def why_not(folder: str | None = None) -> str | None:
    """Why this copy can't update itself (None: it can, one way or another)."""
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
    """The release zip's files (paths inside its DisplayDesktop/ folder, "/" separated). ValueError
    when it isn't this project's release `version` or isn't safe to unpack."""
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
    """What the swap does: every file of the release in, and the files of the folders the release owns
    (OWN_DIRS) that it no longer has out (old code must not stay behind). Other files stay."""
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


def _temp_stage() -> str:
    import tempfile
    return os.path.join(tempfile.gettempdir(), f"{PRODUCT}-update-{os.getpid()}")


def _write_plan(stage: str, p: dict) -> None:
    import json
    import shutil
    with open(os.path.join(stage, "plan.json"), "w", encoding="utf-8") as fh:
        json.dump(p, fh)
    shutil.copyfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), "update_apply.py"),
                    os.path.join(stage, "update_apply.py"))


def prepare(latest, folder: str | None = None, fetch_zip=None, how: str | None = None) -> str:
    """Gets `latest` (an update.Latest) ready to install the way `mode()` says; returns the update folder (its
    plan.json says how). Nothing in the app folder changes. OSError / ValueError when it can't be done (the
    update folder is removed again)."""
    folder = folder or app_folder()
    if how is None:
        how, reason = mode(folder)
        if how is None:
            raise OSError(f"this copy can't update itself: {reason}")
    if how == GIT:
        return _prepare_git(latest, folder)
    if latest.url != update.zip_url(latest.version):
        raise OSError("the release has no zip to update from")
    stage = os.path.join(folder, STAGE) if how == FILES else _temp_stage()
    return _prepare_files(latest, folder, stage, fetch_zip, how)


def _prepare_files(latest, folder: str, stage: str, fetch_zip, how: str) -> str:
    import shutil
    import zipfile
    _clear(stage)
    try:
        body = (fetch_zip or update.download)(latest.url)
        if latest.size and len(body) != latest.size:
            raise OSError(f"the download is incomplete ({len(body)} of {latest.size} bytes)")
        os.makedirs(os.path.join(stage, "new"))
        zpath = os.path.join(stage, f"{PRODUCT}-{latest.version}.zip")
        with open(zpath, "wb") as fh:
            fh.write(body)
        rels = check_zip(zpath, latest.version)
        new = os.path.join(stage, "new")
        with zipfile.ZipFile(zpath) as z:
            for rel in rels:
                dest = os.path.join(new, *rel.split("/"))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with z.open(f"{PRODUCT}/{rel}") as src, open(dest, "wb") as out:
                    shutil.copyfileobj(src, out)
        p = plan(folder, rels)
        p["mode"] = how
        _write_plan(stage, p)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return stage


def _prepare_git(latest, folder: str) -> str:
    """Fetches origin's tags; the release's tag must hold that version and fast-forward this clone."""
    import shutil
    tag = latest.version
    r = git(folder, "fetch", "--tags", "--force", "origin", timeout=GIT_TIMEOUT_S)
    if r.returncode:
        raise OSError(f"git fetch failed: {(r.stderr or r.stdout).strip().splitlines()[-1:] or ['?']}")
    r = git(folder, "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}^{{commit}}")
    target = r.stdout.strip()
    if r.returncode or not target:
        raise OSError(f"this clone's origin has no release {tag}")
    if git(folder, "merge-base", "--is-ancestor", "HEAD", target).returncode:
        raise OSError(f"this git clone can't be fast-forwarded to {tag}")
    found = _version_in(git(folder, "show", f"{target}:src/__init__.py").stdout)
    if update.parse(found) != update.parse(tag):
        raise OSError(f"the release {tag} holds version {found}")
    stage = _temp_stage()
    _clear(stage)
    try:
        os.makedirs(stage)
        _write_plan(stage, {"mode": GIT, "target": target})
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return stage


def helper_command(stage: str, pid: int | None = None, start_app: bool = True) -> list[str]:
    """The process that finishes the update: update_apply.py from the update folder (never the app's own copy,
    which it replaces), told this process, the app folder and how to start the app again."""
    from . import startup
    args = [startup.pythonw_command(), "-I", "-S", "-B", os.path.join(stage, "update_apply.py"),
            str(os.getpid() if pid is None else pid), app_folder(), stage]
    return args + (startup.app_command() if start_app else ["--no-start"])


def restarter_command(helper_pid: int) -> list[str]:
    """(ELEVATE) Not elevated: waits for the elevated helper, then starts the app (never as administrator)."""
    from . import startup
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "update_apply.py")
    return [startup.pythonw_command(), "-I", "-S", "-B", script, "--restart-after", str(helper_pid),
            app_folder(), *startup.app_command()]


def _plan_mode(stage: str) -> str:
    import json
    with open(os.path.join(stage, "plan.json"), encoding="utf-8") as fh:
        return json.load(fh).get("mode", FILES)


def start(stage: str, run_elevated=None) -> None:
    """Starts the helper (as administrator for ELEVATE: Windows asks; a refusal raises OSError, nothing
    changed), then quits the app (its normal exit; the helper waits for it)."""
    import subprocess
    from . import app
    if _plan_mode(stage) == ELEVATE:
        cmd = helper_command(stage, start_app=False)
        helper_pid = (run_elevated or _run_elevated)(cmd)
        restarter = restarter_command(helper_pid)
        # (the restarter runs this copy's update_apply.py: the helper replaces it only after the app is gone,
        # and the restarter has read it by then)
        subprocess.Popen(restarter, cwd=app_folder(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True, creationflags=DETACHED)
    else:
        subprocess.Popen(helper_command(stage), cwd=app_folder(), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
                         creationflags=DETACHED)
    app.signal_quit()


def _run_elevated(cmd: list[str]) -> int:
    """Starts `cmd` as administrator (ShellExecuteEx "runas": the UAC prompt); its process id. OSError when it
    can't start or the user says no."""
    import ctypes
    import subprocess
    from ctypes import wintypes as w

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [("cbSize", w.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", w.HWND), ("lpVerb", w.LPCWSTR),
                    ("lpFile", w.LPCWSTR), ("lpParameters", w.LPCWSTR), ("lpDirectory", w.LPCWSTR),
                    ("nShow", ctypes.c_int), ("hInstApp", w.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                    ("lpClass", w.LPCWSTR), ("hkeyClass", w.HKEY), ("dwHotKey", w.DWORD), ("hIcon", w.HANDLE),
                    ("hProcess", w.HANDLE)]
    from . import native as N
    shell = N._f(N.shell32, "ShellExecuteExW", w.BOOL, ctypes.POINTER(SHELLEXECUTEINFOW))
    get_pid = N._f(N.kernel32, "GetProcessId", w.DWORD, w.HANDLE)
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000040  # SEE_MASK_NOCLOSEPROCESS
    info.lpVerb, info.lpFile = "runas", cmd[0]
    info.lpParameters = subprocess.list2cmdline(cmd[1:])
    info.lpDirectory = app_folder()
    info.nShow = 0  # SW_HIDE
    if not shell(ctypes.byref(info)) or not info.hProcess:
        err = ctypes.get_last_error()
        raise OSError("permission to update was not given" if err == 1223 else f"the update couldn't start ({err})")
    try:
        return get_pid(info.hProcess)
    finally:
        N.CloseHandle(info.hProcess)
