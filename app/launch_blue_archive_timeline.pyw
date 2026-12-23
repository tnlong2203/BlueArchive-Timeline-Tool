"""Windowed Blue Archive Timeline entry point used by the Windows desktop shortcut."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import subprocess
import time
import traceback

BASE=Path(__file__).resolve().parent


def app_home():
    return Path(os.environ.get("LOCALAPPDATA",Path.home()/".local"/"share"))/"BlueArchiveTimeline"


def load_launch_tools(home,base=BASE):
    """Restore verified tools without running the installer again."""
    try:
        state=json.loads((home/"windowed-tools.json").read_text(encoding="utf-8"))
        if not isinstance(state,dict):
            return {}
    except (OSError,ValueError):
        return {}
    result={}
    folders=[]
    for kind in ("ffmpeg","tesseract"):
        value=state.get(kind)
        if isinstance(value,str) and Path(value).is_absolute() and Path(value).is_file():
            result["BA_STUDIO_"+kind.upper()]=value
            folders.append(str(Path(value).parent))
    data=base/"tessdata" if state.get("bundled_english") is True else state.get("tessdata")
    if isinstance(data,(str,Path)) and Path(data).is_absolute() and (Path(data)/"eng.traineddata").is_file():
        result["BA_STUDIO_TESSDATA"]=str(data)
    if folders:
        result["PATH"]=os.pathsep.join([*dict.fromkeys(folders),os.environ.get("PATH","")])
    return result


def show_launch_error(exc,logpath):
    message=(f"Blue Archive Timeline could not open: {exc}\n\n"
             "Run Start Blue Archive Timeline.bat again to check setup."
             f"\n\nStartup log: {logpath}")
    if sys.platform=="win32":
        # Use a native message box even if Tk itself failed to load.
        from ctypes import windll
        windll.user32.MessageBoxW(None,message,"Blue Archive Timeline",0x10)
    elif sys.stderr is not None:
        print(message,file=sys.stderr)


def main():
    home=app_home()
    logpath=home/"startup-error.log"
    original=(sys.stdout,sys.stderr)
    log=None
    try:
        home.mkdir(parents=True,exist_ok=True)
        import app_updates
        trial=sys.argv[1:]==['--update-trial']
        install=app_updates.install_root(BASE)
        if not trial and BASE.parent==install and not (install/'.git').exists():
            selected=app_updates.load_active(install)
            if selected:
                script=selected.package/'app'/'launch_blue_archive_timeline.pyw'
                subprocess.Popen(app_updates.launch_args(script),cwd=script.parent)
                return 0
        if trial and BASE.parent==install:
            raise ValueError('Updates must be tested in their staged folder.')
        os.environ.update(load_launch_tools(home))
        # pythonw does not necessarily have Python stdin/stdout/stderr handles.
        if sys.stdout is None or sys.stderr is None:
            log=logpath.open("w",encoding="utf-8",errors="backslashreplace",buffering=1)
            if sys.stdout is None:
                sys.stdout=log
            if sys.stderr is None:
                sys.stderr=log
        import blue_archive_timeline
        def ready(root):
            package=BASE.parent
            root.withdraw()
            (package/'startup.ready').touch(exist_ok=False)
            deadline=time.monotonic()+30
            def reveal():
                selected=app_updates.load_active(install)
                if selected and selected.package==package:
                    root.deiconify()
                elif time.monotonic()<deadline:
                    root.after(100,reveal)
                else:
                    root.destroy()
            root.after(100,reveal)

        blue_archive_timeline.main(on_ready=ready if trial else None,
                                   update_root=install if sys.platform=='win32' and not (install/'.git').exists() else None)
        return 0
    except Exception as exc:
        try:
            with logpath.open("a",encoding="utf-8",errors="backslashreplace") as diagnostic:
                traceback.print_exc(file=diagnostic)
        except OSError:
            pass
        if sys.argv[1:]!=['--update-trial']:
            show_launch_error(exc,logpath)
        return 1
    finally:
        sys.stdout,sys.stderr=original
        if log is not None:
            log.close()


if __name__=="__main__":
    sys.exit(main())
