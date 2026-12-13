# Finishes Update Now in a process of its own, once the app has quit (selfupdate.start copies this file
# into the update folder and runs it there; it imports nothing of the app, whose files it replaces):
#
#     python -I -S -B update_apply.py <pid> <app folder> <update folder> <app command...>
#     python -I -S -B update_apply.py --elevated <pid> <app folder> <zip> <sha256>   (as administrator)
#     python -I -S -B update_apply.py --restart-after <pid> <app folder> <update folder> <app command...>
#                                                                     (not elevated; the helper's handle on stdin)
#
# <update folder> = <data folder>/.update (never in the app folder). Waits for process <pid> (the app) to end, then
# does what <update folder>/plan.json says ("mode"):
# - "files": puts each new file (<update folder>/new/<path>, listed with the old files to remove) into the app
#   folder, keeping every file it replaces or removes in <update folder>/old/ until all are done (moved, or copied
#   when the two folders are on different drives);
# - "git": fast-forwards the app folder's git clone to the release's commit ("target"; `git merge --ff-only`).
# --elevated (the app's own copy of this file, in the protected app folder) works in memory: it reads <zip> ONCE
# (a user program can change the update folder: what is checked is what is installed), refuses it unless its
# SHA-256 is <sha256>, unpacks it (every file inside one top folder, safe paths) and makes the same swap (files
# the release no longer has in OWN_DIRS removed), the replaced files kept in memory until done. It writes nothing
# anywhere but the swapped files (never in the update folder: a link planted there would redirect an
# administrator's writes); its failure is its exit code (ELEVATED_FAILED); only files that couldn't even be put
# back are written, to <app folder>/.update/old. It never starts the app: --restart-after (not elevated) reads the
# helper's process handle from its stdin, waits for it to end, deletes <update folder> (the zip), writes the
# helper's failure there and starts the app (never as administrator, never while the app still runs); nothing on
# stdin: it deletes <update folder> and ends.
# Any failure leaves the old version (the swap puts every file back, a held one tried again for PUT_BACK_S; a
# fast-forward is all or nothing) and the update folder with "updateFailed.txt" (why: the app tells it at its next
# start) and old/ when it holds a file that couldn't be put back (the app puts it back then: selfupdate.put_back);
# everything else in it is deleted, and after a success the whole folder. Then the app is
# started again with <app command> (the new version, or the old one after a failure). An app that doesn't quit
# within WAIT_MS: nothing is touched, no second copy is started ("the app did not quit"); a restarter whose helper
# outlives its wait doesn't start the app either.
import json
import os
import sys

WAIT_MS = 120_000  # the app's exit (DisplayDesktop shows every hidden window first)
STAGE = ".update"
OWN_DIRS = ("src", "README.images")  # (as selfupdate.OWN_DIRS)
MAX_FILES, MAX_UNPACKED = 2000, 64 << 20
PUT_BACK_S = 10  # a failed swap: how long files that can't be put back are tried again (all together; a virus
# scanner or the indexer holds a file it just saw a moment). Still not: kept, and the app puts them back at its next
# start (selfupdate.put_back)
ELEVATED_FAILED = {  # (--elevated) exit code -> why (the restarter writes it: the elevated helper writes no file)
    1: "the update failed",
    2: "the app did not quit",
    3: "the downloaded release was changed after it was checked",
    4: "the downloaded release is not this app's release",
    5: "a file in the app folder couldn't be replaced",
    6: "a file in the app folder couldn't be put back; the old files are in {kept}",
}


_K = None  # kernel32, declared once


LOG = "update.log"  # Update Now's log in the update folder (selfupdate.LOG writes its first lines, the helper adds)


def _log(stage: str, text: str) -> None:
    # a line of the update's log (the user reads it to debug a failed update: kept with updateFailed.txt)
    import time
    try:
        with open(os.path.join(stage, LOG), "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%H:%M:%S')}  {text}\n")
    except OSError:
        pass


def _kernel32():
    global _K
    if _K is None:
        import ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype, k.OpenProcess.argtypes = ctypes.c_void_p, [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        k.WaitForSingleObject.restype = ctypes.c_ulong
        k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        k.CloseHandle.restype, k.CloseHandle.argtypes = ctypes.c_int, [ctypes.c_void_p]
        k.GetStdHandle.restype, k.GetStdHandle.argtypes = ctypes.c_void_p, [ctypes.c_ulong]
        k.ReadFile.restype = ctypes.c_int
        k.ReadFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
                               ctypes.c_void_p]
        k.GetExitCodeProcess.restype = ctypes.c_int
        k.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        _K = k
    return _K


def _wait(handle, ms: int) -> bool:
    # True: it ended (WAIT_OBJECT_0); False: timed out or failed.
    return _kernel32().WaitForSingleObject(handle, ms) == 0


def wait_for(pid: int, ms: int = WAIT_MS) -> bool:
    # True once process `pid` has ended (or was gone already); False: still running after `ms`.
    k = _kernel32()
    h = k.OpenProcess(0x00100000, 0, pid)  # SYNCHRONIZE (gone already: nothing to wait for)
    if not h:
        return True
    try:
        return _wait(h, ms)
    finally:
        k.CloseHandle(h)


def _move(src: str, dst: str) -> None:
    # os.replace, or a copy then a delete when the folders are on different drives.
    try:
        os.replace(src, dst)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 17:  # ERROR_NOT_SAME_DEVICE
            raise
        import shutil
        shutil.copy2(src, dst)
        os.remove(src)


def _again(until: float, fn, *args) -> None:
    # fn(*args), tried again every 0.25 s while it raises OSError, until `until` (time.monotonic)
    import time
    while True:
        try:
            return fn(*args)
        except OSError:
            if time.monotonic() >= until:
                raise
            time.sleep(0.25)


def _deadline() -> float:
    import time
    return time.monotonic() + PUT_BACK_S


def _inside(folder: str, rel: str) -> str:
    parts = rel.split("/")
    if not rel or any(p in ("", ".", "..") or ":" in p or "\\" in p for p in parts):
        raise ValueError(f"unsafe path in the plan: {rel!r}")
    return os.path.join(folder, *parts)


def apply(folder: str, stage: str) -> None:
    # Moves the new files in (and the removed ones out), each logged; on any failure every file goes back.
    with open(os.path.join(stage, "plan.json"), encoding="utf-8") as fh:
        plan = json.load(fh)
    new, old = os.path.join(stage, "new"), os.path.join(stage, "old")
    moved = []  # (path in the app folder, its old file kept in old/ or None: there was none)
    _log(stage, f"swapping {len(plan['files'])} files in, {len(plan['remove'])} out; the old ones kept in {old} "
                f"until all are done")
    rel = ""
    try:
        for rel in plan["remove"]:
            target, keep = _inside(folder, rel), _inside(old, rel)
            if os.path.isfile(target):
                os.makedirs(os.path.dirname(keep), exist_ok=True)
                _move(target, keep)
                moved.append((target, keep))
                _log(stage, f"  removed {rel}")
        for rel in plan["files"]:
            target, keep, src = _inside(folder, rel), _inside(old, rel), _inside(new, rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if os.path.lexists(target):
                os.makedirs(os.path.dirname(keep), exist_ok=True)
                _move(target, keep)
                moved.append((target, keep))
            else:
                moved.append((target, None))
            _move(src, target)
            _log(stage, f"  {'added' if moved[-1][1] is None else 'replaced'} {rel}")
    except BaseException as exc:
        _log(stage, f"failed at {rel}: {_why(exc)}; putting every file back")
        until = _deadline()
        for target, keep in reversed(moved):
            what = os.path.relpath(target, folder).replace(os.sep, "/")
            try:
                _again(until, _undo, target, keep)
                _log(stage, f"  {'took out the new' if keep is None else 'put back'} {what}")
            except OSError as e:
                # (kept in old/: the app puts it back at its next start)
                _log(stage, f"  couldn't put back {what}: {_why(e)} (kept in {old}: put back at the next start)")
        raise


def _undo(target: str, keep: str | None) -> None:
    if keep is None:
        if os.path.lexists(target):
            os.remove(target)
    else:
        _move(keep, target)


class Changed(ValueError):
    # The zip isn't the one the app checked.
    pass


class NotPutBack(OSError):
    # A swap failed and some old files couldn't be put back: kept in <app folder>/.update/old.
    pass


def _write(target: str, data: bytes) -> None:
    tmp = target + ".update-new"  # (a moment only: a file is replaced whole or not at all)
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def read_release(zpath: str, sha256: str) -> dict:
    # {path: bytes} of the release zip at `zpath`, read ONCE: refused (Changed) unless those bytes have
    # `sha256`; ValueError when it isn't safe to unpack or isn't this app's release.
    import hashlib
    import io
    import zipfile
    with open(zpath, "rb") as fh:
        data = fh.read(MAX_UNPACKED + 1)
    if len(data) > MAX_UNPACKED or hashlib.sha256(data).hexdigest() != sha256.lower():
        raise Changed("the downloaded release was changed after it was checked")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
            if not infos or len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_UNPACKED:
                raise ValueError("the zip's size is wrong")
            top = infos[0].filename.split("/", 1)[0]
            files = {}
            for i in infos:
                if not i.filename.startswith(top + "/"):
                    raise ValueError(f"unexpected file in the zip: {i.filename!r}")
                rel = i.filename[len(top) + 1:]
                _inside(".", rel)  # (safe paths only)
                files[rel] = z.read(i)  # (CRC checked)
    except zipfile.BadZipFile as exc:
        raise ValueError(f"the zip is damaged ({exc})") from exc
    if f"{top}.pyw" not in files:
        raise ValueError("the zip is not this app's release")
    return files


def swap_in_memory(folder: str, files: dict, remove: list) -> None:
    # The swap, old files kept in memory: on any failure every file goes back; those that can't are written to
    # <folder>/.update/old (NotPutBack).
    done = []  # (path in the app folder, its old bytes or None: there was none)
    try:
        for rel in remove:
            target = _inside(folder, rel)
            if os.path.isfile(target):
                with open(target, "rb") as fh:
                    old = fh.read()
                os.remove(target)
                done.append((target, old))
        for rel in sorted(files):
            target = _inside(folder, rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            old = None
            if os.path.lexists(target):
                with open(target, "rb") as fh:
                    old = fh.read()
            done.append((target, old))
            _write(target, files[rel])
    except BaseException:
        lost, until = [], _deadline()
        for target, old in reversed(done):
            try:
                _again(until, _restore, target, old)
            except OSError:
                if old is not None:
                    lost.append((target, old))
        if lost:
            kept = os.path.join(folder, STAGE, "old")
            for target, old in lost:
                try:
                    dest = os.path.join(kept, os.path.relpath(target, folder))
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    with open(dest, "wb") as fh:
                        fh.write(old)
                except OSError:
                    pass
            raise NotPutBack(f"some old files couldn't be put back: they are in {kept}")
        raise


def _restore(target: str, old: bytes | None) -> None:
    if old is None:
        if os.path.lexists(target):
            os.remove(target)
    else:
        _write(target, old)


def apply_elevated(folder: str, zpath: str, sha256: str) -> None:
    # (As administrator) The release read once and checked against `sha256` (read_release), then swapped in
    # from memory (files the release no longer has in OWN_DIRS removed).
    files = read_release(zpath, sha256)
    remove = []
    for own in OWN_DIRS:
        for dirpath, dirnames, filenames in os.walk(os.path.join(folder, own)):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for f in filenames:
                rel = os.path.relpath(os.path.join(dirpath, f), folder).replace(os.sep, "/")
                if rel not in files:
                    remove.append(rel)
    swap_in_memory(folder, files, sorted(remove))


def elevated_exit_code(exc: BaseException) -> int:
    if isinstance(exc, Changed):
        return 3
    if isinstance(exc, NotPutBack):
        return 6
    if isinstance(exc, ValueError):
        return 4
    if isinstance(exc, OSError):
        return 5
    return 1


def elevated_failure(code: int, folder: str) -> str:
    # The elevated helper's exit code in words.
    return ELEVATED_FAILED.get(code, ELEVATED_FAILED[1]).format(kept=os.path.join(folder, STAGE, "old"))


def wait_handle_from_stdin(ms: int) -> tuple:
    # (--restart-after) The elevated helper's process handle, as a number on stdin, waited for: (True, its exit
    # code) it ended, (False, None) still running after `ms`, (None, None) no handle came (it never started).
    import ctypes
    k = _kernel32()
    stdin = k.GetStdHandle(ctypes.c_ulong(-10 & 0xFFFFFFFF))  # STD_INPUT_HANDLE
    data, buf, got = b"", ctypes.create_string_buffer(64), ctypes.c_ulong()
    while stdin and b"\n" not in data and len(data) < 64 and k.ReadFile(stdin, buf, 64, ctypes.byref(got), None) \
            and got.value:
        data += buf.raw[:got.value]
    try:
        handle = int(data.strip() or 0)
    except ValueError:
        return None, None
    if not handle:
        return None, None
    try:
        if not _wait(handle, ms):
            return False, None
        code = ctypes.c_ulong(1)
        if not k.GetExitCodeProcess(handle, ctypes.byref(code)):
            code.value = 1
        return True, code.value
    finally:
        k.CloseHandle(handle)


def apply_git(folder: str, target: str) -> None:
    # Fast-forwards the clone to `target` (all or nothing: git refuses anything but a fast-forward).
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


def _why(exc: BaseException) -> str:
    # The failure in words (an OSError's text, never "[WinError n]").
    if isinstance(exc, OSError) and exc.strerror:
        return f"{exc.strerror}: {exc.filename}" if exc.filename else exc.strerror
    return str(exc) or type(exc).__name__


def _has_files(folder: str) -> bool:
    return any(files for _, _, files in os.walk(folder))


def _report(stage: str, failed: str) -> None:
    # After a failure: `stage` keeps only updateFailed.txt (why), the update's log and old/ when it holds a file that
    # couldn't be put back.
    import shutil
    try:
        names = os.listdir(stage)
    except OSError:
        names = []
    for name in names:
        path = os.path.join(stage, name)
        if name == LOG or (name == "old" and _has_files(path)):
            continue
        if os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
        else:
            try:
                os.remove(path)
            except OSError:
                pass
    try:
        os.makedirs(stage, exist_ok=True)
        with open(os.path.join(stage, "updateFailed.txt"), "w", encoding="utf-8") as fh:
            fh.write(failed + "\n")
    except OSError:
        pass


def main(argv) -> int:
    import shutil
    import subprocess
    if argv[1] == "--restart-after":  # (not elevated: the elevated helper's end, then the app)
        pid, folder, stage, cmd = int(argv[2]), argv[3], argv[4], argv[5:]
        _log(stage, f"the restarter (pid {os.getpid()}, not elevated) waits for the helper running as administrator")
        ended, code = wait_handle_from_stdin(4 * WAIT_MS)
        failed = None
        if ended is False:
            failed = "the update did not finish in time"
        elif ended and code:
            failed = elevated_failure(code, folder)
        if ended is None:
            _log(stage, "no helper came (administrator rights not given, or it couldn't start): nothing changed")
        elif failed is None:
            _log(stage, "the helper ended: the update is done")
        else:
            _log(stage, f"FAILED: {failed}" + (f" (the helper's exit code {code})" if code else ""))
        if failed is None:
            shutil.rmtree(stage, ignore_errors=True)
        else:
            _report(stage, failed)
        if ended and wait_for(pid, 0):  # (never while the helper may still swap, nor while the app still runs)
            _log(stage, f"starting the app again: {subprocess.list2cmdline(cmd)}")
            start_app(folder, cmd)
        return 0
    if argv[1] == "--elevated":  # (writes nothing but the swap: its exit code says how it went)
        pid, folder, zpath, sha256 = int(argv[2]), argv[3], argv[4], argv[5]
        if not wait_for(pid):
            return 2
        try:
            apply_elevated(folder, zpath, sha256)
        except Exception as exc:  # noqa: BLE001 - every failure leaves the old version in place, and says why
            return elevated_exit_code(exc)
        return 0
    pid, folder, stage, cmd = int(argv[1]), argv[2], argv[3], argv[4:]
    _log(stage, f"the helper (pid {os.getpid()}) waits for the app (pid {pid}) to quit")
    failed = None
    if not wait_for(pid):  # (the app still runs: nothing is touched, and no second copy is started)
        failed, cmd = "the app did not quit", []
        _log(stage, f"FAILED: the app did not quit within {WAIT_MS // 1000} s: nothing changed, no second copy started")
    else:
        _log(stage, f"the app quit; its folder: {folder}")
        try:
            with open(os.path.join(stage, "plan.json"), encoding="utf-8") as fh:
                plan = json.load(fh)
            if plan.get("mode", "files") == "git":
                _log(stage, f"git merge --ff-only {plan['target']}")
                apply_git(folder, plan["target"])
                _log(stage, "fast-forwarded")
            else:
                apply(folder, stage)
        except Exception as exc:  # noqa: BLE001 - every failure leaves the old version in place, and says why
            failed = _why(exc)
            _log(stage, f"FAILED: {failed}")
    if failed is None:
        _log(stage, "the update is done")
        shutil.rmtree(stage, ignore_errors=True)
    else:  # (the data folder's update folder: told at the next start)
        _report(stage, failed)
        _log(stage, f"the update folder keeps updateFailed.txt and this log: {stage}")
    if cmd:
        _log(stage, f"starting the app again: {subprocess.list2cmdline(cmd)}")
        start_app(folder, cmd)
    return 0 if failed is None else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
