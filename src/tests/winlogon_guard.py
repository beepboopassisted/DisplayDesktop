# Imported by every test module that can reach Windows' "restart apps" option (startup.follow_auto_restore:
# the tray's start and folder moves, the Settings dialog): for the whole test process startup.WINLOGON is a
# throw-away HKCU key (deleted at exit), so no test ever writes the real Winlogon RestartApps value
import atexit
import winreg

from src import startup

REAL = r"Software\Microsoft\Windows NT\CurrentVersion\Winlogon"
KEY = r"Software\DisplayDesktop (unit test winlogon guard)"
startup.WINLOGON = KEY


def _drop() -> None:
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, KEY)
    except OSError:
        pass


atexit.register(_drop)
