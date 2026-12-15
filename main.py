"""
main.py
Entry point for GsMusicLyre Studio (Liquid Glass Pro Edition).
Launches Edge WebView2 with ultra-fast non-blocking bootstrap and guaranteed resource cleanup.
"""

import ctypes
import os
import sys
import webview

# Force UTF-8 encoding & explicit Windows Taskbar AppUserModelID for custom Genshin icon
if sys.platform.startswith('win'):
    try:
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    except Exception:
        pass
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("GsMusicLyre.ProStudio.2.6")
    except Exception:
        pass

# Ensure current directory and exe directory are in sys.path
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)
if getattr(sys, 'frozen', False):
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    sys.path.insert(0, exe_dir)

from core.library_manager import LibraryManager
from core.player_worker import PlayerWorker
from core.webview_api import JsApi


def get_html_path() -> str:
    if getattr(sys, 'frozen', False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        local_web = os.path.join(exe_dir, 'web', 'index.html')
        if os.path.exists(local_web):
            return local_web
        if hasattr(sys, '_MEIPASS'):
            return os.path.join(sys._MEIPASS, 'web', 'index.html')
    return os.path.join(BASE_DIR, 'web', 'index.html')


def get_icon_path() -> str:
    if getattr(sys, 'frozen', False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        local_ico = os.path.join(exe_dir, 'GsMusicLyre.ico')
        if os.path.exists(local_ico):
            return local_ico
        if hasattr(sys, '_MEIPASS'):
            bundled_ico = os.path.join(sys._MEIPASS, 'GsMusicLyre.ico')
            if os.path.exists(bundled_ico):
                return bundled_ico
    return os.path.join(BASE_DIR, 'GsMusicLyre.ico')


def main():
    library_mgr = LibraryManager()
    player_worker = PlayerWorker()
    api = JsApi(library_mgr, player_worker, defer_bootstrap=True)

    html_file = get_html_path()

    window = webview.create_window(
        title="GsMusicLyre Pro Studio",
        url=f"file:///{os.path.abspath(html_file).replace(os.sep, '/')}",
        js_api=api,
        width=1280,
        height=820,
        min_size=(1024, 680),
        frameless=True,
        easy_drag=False,
        background_color="#08090D",
        text_select=False
    )
    api.set_window(window)

    def on_closed():
        try:
            api.shutdown_resources()
        except Exception:
            pass
        try:
            os._exit(0)
        except Exception:
            pass

    window.events.closed += on_closed

    # Start WebView2 engine on Windows with explicit window/taskbar icon
    ico_file = get_icon_path()
    webview.start(
        gui='edgechromium',
        debug=False,
        icon=ico_file if os.path.exists(ico_file) else None
    )


if __name__ == '__main__':
    main()
