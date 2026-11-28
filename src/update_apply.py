"""Finishes Update Now in a process of its own, once the app has quit (selfupdate.start copies this file
into the update folder and runs it there; it imports nothing of the app, whose files it replaces):

    python -I -S -B update_apply.py <pid> <app folder> <update folder> <app command...>

Waits for process <pid> (the app) to end, then puts each new file (<update folder>/new/<path>, listed in
<update folder>/plan.json with the old files to remove) into the app folder, keeping every file it
replaces or removes in <update folder>/old/ until all are done. Any failure puts every file back
(nothing half-updated). Then the app is started again with <app command> (the new version, or the old
one after a failure), and the update folder is deleted (after a failure "failed.txt" stays in it: why).
"""
import json
import os
import sys

WAIT_MS = 120_000  # the app's exit (DisplayDesktop shows every hidden window first)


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


def main(argv) -> int:
    pid, folder, stage, cmd = int(argv[1]), argv[2], argv[3], argv[4:]
    wait_for(pid)
    failed = None
    try:
        apply(folder, stage)
    except Exception as exc:  # noqa: BLE001 - every failure leaves the old version in place, and says why
        failed = f"{type(exc).__name__}: {exc}"
    if failed is None:
        import shutil
        shutil.rmtree(stage, ignore_errors=True)
    else:
        try:
            with open(os.path.join(stage, "failed.txt"), "w", encoding="utf-8") as fh:
                fh.write(failed + "\n")
        except OSError:
            pass
    if cmd:
        import subprocess
        subprocess.Popen(cmd, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True,
                         creationflags=0x00000008 | 0x00000200)  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    return 0 if failed is None else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
