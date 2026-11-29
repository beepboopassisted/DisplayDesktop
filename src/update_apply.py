"""Finishes Update Now in a process of its own, once the app has quit (selfupdate.start copies this file
into the update folder and runs it there; it imports nothing of the app, whose files it replaces):

    python -I -S -B update_apply.py <pid> <app folder> <update folder> (<app command...> | --no-start)
    python -I -S -B update_apply.py --restart-after <helper pid> <app folder> <app command...>

Waits for process <pid> (the app) to end, then does what <update folder>/plan.json says ("mode"):
- "files": puts each new file (<update folder>/new/<path>, listed with the old files to remove) into the app
  folder, keeping every file it replaces or removes in <update folder>/old/ until all are done;
- "elevate" (run as administrator): copies <update folder>/new (in %TEMP%) into <app folder>/.update first,
  then the same swap;
- "git": fast-forwards the app folder's git clone to the release's commit ("target"; `git merge --ff-only`).
Any failure leaves the old version (the swap puts every file back; a fast-forward is all or nothing). Then the
app is started again with <app command> (the new version, or the old one after a failure); --no-start leaves
that to the --restart-after process (the app must never run as administrator). The update folder is deleted
(after a failure "failed.txt" stays in it: why).
"""
import json
import os
import sys

WAIT_MS = 120_000  # the app's exit (DisplayDesktop shows every hidden window first)
STAGE = ".update"


def wait_for(pid: int, ms: int = WAIT_MS) -> None:
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype, k.OpenProcess.argtypes = ctypes.c_void_p, [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    k.WaitForSingleObject.restype, k.WaitForSingleObject.argtypes = ctypes.c_ulong, [ctypes.c_void_p, ctypes.c_ulong]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k.OpenProcess(0x00100000, 0, pid)  # SYNCHRONIZE (gone already: nothing to wait for)
    if h:
        try:
            k.WaitForSingleObject(h, ms)
        finally:
            k.CloseHandle(h)


def _inside(folder: str, rel: str) -> str:
    parts = rel.split("/")
    if not rel or any(p in ("", ".", "..") or ":" in p or "\\" in p for p in parts):
        raise ValueError(f"unsafe path in the plan: {rel!r}")
    return os.path.join(folder, *parts)


def apply(folder: str, stage: str) -> None:
    """Moves the new files in (and the removed ones out); on any failure every file goes back."""
    with open(os.path.join(stage, "plan.json"), encoding="utf-8") as fh:
        plan = json.load(fh)
    new, old = os.path.join(stage, "new"), os.path.join(stage, "old")
    moved = []  # (path in the app folder, its old file kept in old/ or None: there was none)
    try:
        for rel in plan["remove"]:
            target, keep = _inside(folder, rel), _inside(old, rel)
            if os.path.isfile(target):
                os.makedirs(os.path.dirname(keep), exist_ok=True)
                os.replace(target, keep)
                moved.append((target, keep))
        for rel in plan["files"]:
            target, keep, src = _inside(folder, rel), _inside(old, rel), _inside(new, rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if os.path.lexists(target):
                os.makedirs(os.path.dirname(keep), exist_ok=True)
                os.replace(target, keep)
                moved.append((target, keep))
            else:
                moved.append((target, None))
            os.replace(src, target)
    except BaseException:
        for target, keep in reversed(moved):
            try:
                if keep is None:
                    if os.path.lexists(target):
                        os.remove(target)
                else:
                    os.replace(keep, target)
            except OSError:
                pass
        raise


def apply_elevated(folder: str, stage: str) -> str:
    """(As administrator) the new files from `stage` (in %TEMP%) copied into <folder>/.update (same drive as the
    app: the swap only moves files), then the swap. Returns that folder (removed by the caller)."""
    import shutil
    local = os.path.join(folder, STAGE)
    shutil.rmtree(local, ignore_errors=True)
    os.makedirs(local)
    shutil.copytree(os.path.join(stage, "new"), os.path.join(local, "new"))
    shutil.copyfile(os.path.join(stage, "plan.json"), os.path.join(local, "plan.json"))
    apply(folder, local)
    return local


def apply_git(folder: str, target: str) -> None:
    """Fast-forwards the clone to `target` (all or nothing: git refuses anything but a fast-forward)."""
    import shutil
    import subprocess
    exe = shutil.which("git")
    if not exe:
        raise OSError("git can't be found")
    r = subprocess.run([exe, "-C", folder, "merge", "--ff-only", target], capture_output=True, text=True,
                       timeout=120, stdin=subprocess.DEVNULL, creationflags=0x08000000)  # CREATE_NO_WINDOW
    if r.returncode:
        raise OSError(f"git merge --ff-only failed: {(r.stderr or r.stdout).strip()}")


def start_app(folder: str, cmd: list) -> None:
    import subprocess
    subprocess.Popen(cmd, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True, creationflags=0x00000008 | 0x00000200)  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def main(argv) -> int:
    if argv[1] == "--restart-after":  # (not elevated: the elevated helper's end, then the app)
        helper, folder, cmd = int(argv[2]), argv[3], argv[4:]
        wait_for(helper, 4 * WAIT_MS)
        start_app(folder, cmd)
        return 0
    pid, folder, stage, cmd = int(argv[1]), argv[2], argv[3], argv[4:]
    no_start = cmd == ["--no-start"]
    wait_for(pid)
    failed, extra = None, None
    try:
        with open(os.path.join(stage, "plan.json"), encoding="utf-8") as fh:
            how = json.load(fh).get("mode", "files")
        if how == "git":
            with open(os.path.join(stage, "plan.json"), encoding="utf-8") as fh:
                apply_git(folder, json.load(fh)["target"])
        elif how == "elevate":
            extra = os.path.join(folder, STAGE)  # (removed after, also when the copy fails half way)
            apply_elevated(folder, stage)
        else:
            apply(folder, stage)
    except Exception as exc:  # noqa: BLE001 - every failure leaves the old version in place, and says why
        failed = f"{type(exc).__name__}: {exc}"
    import shutil
    if extra:
        shutil.rmtree(extra, ignore_errors=True)
    if failed is None:
        shutil.rmtree(stage, ignore_errors=True)
    else:
        try:
            with open(os.path.join(stage, "failed.txt"), "w", encoding="utf-8") as fh:
                fh.write(failed + "\n")
        except OSError:
            pass
    if cmd and not no_start:
        start_app(folder, cmd)
    return 0 if failed is None else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
