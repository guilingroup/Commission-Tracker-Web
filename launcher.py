"""Điểm vào cho file .exe: mở Streamlit trên máy cục bộ rồi tự bật trình duyệt."""
import os
import socket
import sys
import tempfile
import webbrowser

# built with --noconsole there is no stdout/stderr: give Streamlit a log file instead of letting it crash
if sys.stdout is None or sys.stderr is None or sys.stdin is None:
    _log = open(os.path.join(tempfile.gettempdir(), "CommissionTracker.log"), "a", buffering=1, encoding="utf-8")
    sys.stdout = sys.stdout or _log
    sys.stderr = sys.stderr or _log
    if sys.stdin is None:
        sys.stdin = open(os.devnull)

# để PyInstaller thấy các thư viện mà app.py dùng (app.py được Streamlit chạy động nên không tự phát hiện)
import commission.core, commission.finaltable, commission.exporter, commission.boxapi  # noqa: F401,E401
import openpyxl, pandas  # noqa: F401,E401

from streamlit.web import cli as stcli


def base_dir() -> str:
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def selftest() -> int:
    """CT_SELFTEST=1 CommissionTracker.exe  -> chạy thử app trong bản đóng gói, in ra lỗi nếu có."""
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(os.path.join(base_dir(), "app.py"), default_timeout=60).run()
    errs = [str(e.value) for e in at.exception]
    msg = "SELFTEST " + ("OK" if not errs else "FAIL " + "; ".join(errs))
    print(msg)
    with open(os.path.join(tempfile.gettempdir(), "CommissionTracker_selftest.txt"), "w", encoding="utf-8") as f:   # visible even without a console
        f.write(msg)
    return 1 if errs else 0


if __name__ == "__main__":
    if os.environ.get("CT_SELFTEST"):
        sys.exit(selftest())
    port = os.environ.get("CT_PORT", "8501")
    with socket.socket() as _s:                      # already running (no console window to show it): just open the browser on it
        if _s.connect_ex(("127.0.0.1", int(port))) == 0:
            webbrowser.open(f"http://localhost:{port}")
            sys.exit(0)
    os.chdir(base_dir())
    sys.argv = ["streamlit", "run", os.path.join(base_dir(), "app.py"),
                "--global.developmentMode=false", "--server.port=" + port,
                "--server.headless=" + os.environ.get("CT_HEADLESS", "false"),
                "--browser.gatherUsageStats=false", "--server.fileWatcherType=none"]
    sys.exit(stcli.main())
