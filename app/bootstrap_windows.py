"""One-click Windows dependency setup. No third-party imports until setup is done."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from uuid import uuid4

BASE = Path(__file__).resolve().parent
PYTEST = ("import struct,sys,_tkinter,venv; "
          "sys.exit(not ((3,11)<=sys.version_info[:2]<=(3,14) and struct.calcsize('P')==8))")
IMPORTS = "import tkinter, numpy, scipy, PIL, yt_dlp, gdown"
FFMPEG = "Gyan.FFmpeg.Essentials"
TESSERACT = "tesseract-ocr.tesseract"
PACKAGE_ALREADY_INSTALLED = 0x8A150061
ENGLISH_SHA256 = "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"


class SetupError(RuntimeError):
    pass


def announce(message):
    print(f"[Setup] {message}", flush=True)


def win_paths():
    """Read the installed PATH even when this cmd window predates an install."""
    import winreg
    paths = []
    for hive, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, r"Environment")):
        try:
            with winreg.OpenKey(hive, key) as handle:
                paths.extend(os.path.expandvars(winreg.QueryValueEx(handle, "Path")[0]).split(os.pathsep))
        except (OSError, TypeError, AttributeError):
            continue
    return [str(Path(path.strip('"'))) for path in paths if path.strip().strip('"')]


@contextmanager
def setup_lock(home):
    import msvcrt
    with (home / "setup.lock").open("a+b") as file:
        file.seek(0, os.SEEK_END)
        if file.tell()==0:
            file.write(b"0")
            file.flush()
        file.seek(0)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise SetupError("Setup is already running in another window. Wait for it to finish.") from exc
        try:
            yield
        finally:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)


def quiet(argv, flags=0):
    try:
        return subprocess.run([str(v) for v in argv], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=15, check=False,
                              creationflags=flags)
    except (OSError, subprocess.TimeoutExpired):
        return None


def invoke(argv):
    return subprocess.run([str(v) for v in argv], check=False).returncode


def tesseract_registry_paths():
    """Read registered executable/install locations, never run uninstall commands."""
    import winreg

    def registry_value(key,name):
        try:
            value,_=winreg.QueryValueEx(key,name)
            return value.strip() if isinstance(value,str) else ''
        except OSError:
            return ''

    def candidate(value):
        if not value:
            return None
        value=os.path.expandvars(value.strip())
        match=re.match(r'^"([^"]+)"',value)
        if match:
            value=match.group(1)
        else:
            value=re.sub(r',-?\d+$','',value).strip('"')
        p=Path(value)
        if not p.is_absolute():
            return None
        if p.suffix.lower() in ('.exe','.ico','.dll'):
            return p if p.name.lower()=='tesseract.exe' else p.parent/'tesseract.exe'
        return p/'tesseract.exe'

    for hive in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY,winreg.KEY_WOW64_32KEY):
            mask=winreg.KEY_READ|view
            for registry_path in (r'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\tesseract.exe',
                                  r'SOFTWARE\Tesseract-OCR',r'SOFTWARE\UB-Mannheim\Tesseract-OCR'):
                try:
                    with winreg.OpenKey(hive,registry_path,0,mask) as key:
                        for name in ('','InstallDir','InstallLocation','Path'):
                            p=candidate(registry_value(key,name))
                            if p:
                                yield p
                except OSError:
                    continue
            try:
                with winreg.OpenKey(hive,r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall',0,mask) as parent:
                    count=winreg.QueryInfoKey(parent)[0]
                    for i in range(count):
                        try:
                            name=winreg.EnumKey(parent,i)
                            with winreg.OpenKey(parent,name,0,mask) as key:
                                if 'tesseract' not in (name+' '+registry_value(key,'DisplayName')).lower():
                                    continue
                                for field in ('InstallLocation','DisplayIcon'):
                                    p=candidate(registry_value(key,field))
                                    if p:
                                        yield p
                        except OSError:
                            continue
            except OSError:
                continue


def tesseract_version(path):
    if not Path(path).is_file():
        return None
    output=quiet([path,'--version'],getattr(subprocess,'CREATE_NO_WINDOW',0))
    if not output or output.returncode!=0:
        return None
    match=re.search(r'(?im)^\s*tesseract\s+v?(\d+)\.',output.stdout+'\n'+output.stderr)
    return int(match.group(1)) if match else None


def digit_test_image():
    # A small PGM; no Pillow dependency while bootstrapping.
    glyph=('01110','11011','11011','01110','11011','11011','01110')
    zoom=6
    width,height=50,62
    pixels=bytearray([255])*(width*height)
    for y,line in enumerate(glyph):
        for x,bit in enumerate(line):
            if bit=='1':
                for j in range(zoom):
                    offset=(10+y*zoom+j)*width+10+x*zoom
                    pixels[offset:offset+zoom]=b'\x00'*zoom
    return f'P5\n{width} {height}\n255\n'.encode('ascii')+bytes(pixels)


def ocr_probe(path,data=None):
    cmd=[str(path),'stdin','stdout','-l','eng','--psm','10']
    if data:
        cmd+=['--tessdata-dir',str(data)]
    try:
        result=subprocess.run(cmd,input=digit_test_image(),capture_output=True,
                              timeout=15,check=False,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    except (OSError,subprocess.TimeoutExpired):
        return False
    return result.returncode==0 and bool(result.stdout.strip())


def choose_tesseract_exe():
    import tkinter as tk
    from tkinter import filedialog, messagebox
    root=None
    try:
        root=tk.Tk()
        root.withdraw()
        messagebox.showinfo('Use installed Tesseract',
                            'Select the tesseract.exe you already installed. Cancel to open the Studio without OCR.',
                            parent=root)
        path=filedialog.askopenfilename(parent=root,title='Locate installed tesseract.exe',
                                        filetypes=[('Executable files','*.exe')])
        return Path(path) if path else None
    except tk.TclError:
        return None
    finally:
        if root is not None:
            root.destroy()


def package_command(winget, package):
    return [winget, "install", "--id", package, "--exact", "--source", "winget", "--silent",
            "--accept-source-agreements", "--accept-package-agreements",
            "--disable-interactivity", "--no-upgrade"]


def read_profile(home):
    try:
        value=json.loads((home / "config.json").read_text(encoding="utf-8-sig"))
        return value if isinstance(value,dict) else {}
    except (OSError, ValueError):
        return {}


# Windows resolves the actual Desktop folder (including OneDrive redirection).
# Paths are passed via environment variables, never interpolated into script code.
SHORTCUT_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
$desktop = $shell.SpecialFolders.Item('Desktop')
$marker = 'Blue Archive Timeline (console-free launcher)'
$choices = @()
if ($desktop -and [System.IO.Directory]::Exists($desktop)) {
    $choices += @{ Path = (Join-Path $desktop 'Blue Archive Timeline.lnk'); Tag = 'desktop' }
    $choices += @{ Path = (Join-Path $desktop 'Blue Archive Timeline (App).lnk'); Tag = 'desktop-alt' }
}
$choices += @{ Path = (Join-Path $env:BA_LINK_FOLDER 'Open Blue Archive Timeline.lnk'); Tag = 'folder' }
foreach ($item in $choices) {
    try {
        $link = $shell.CreateShortcut([string]$item.Path)
        if ([System.IO.File]::Exists($item.Path) -and $link.Description -ne $marker) {
            continue
        }
        $link.Description = $marker
        $link.TargetPath = $env:BA_LINK_PYTHON
        $link.Arguments = $env:BA_LINK_ARGS
        $link.WorkingDirectory = $env:BA_LINK_WORKDIR
        $link.Save()
        if ([System.IO.File]::Exists($item.Path)) {
            [Console]::WriteLine($item.Tag)
            exit 0
        }
    } catch {
        # A redirected desktop, for example, may be read-only. Try the app folder.
    }
}
exit 1
"""


def create_windowed_shortcut(pythonw, launcher, env):
    root=Path(env.get("SystemRoot",r"C:\Windows"))
    powershell=root/"System32"/"WindowsPowerShell"/"v1.0"/"powershell.exe"
    if not powershell.is_file():
        return None
    args=subprocess.list2cmdline(["-E","-s",str(launcher)])
    app_folder=launcher.parent
    outer=app_folder.parent
    # In the split package, keep the fallback link beside the top-level BAT.
    link_folder=outer if app_folder.name=="app" and (outer/"Start Blue Archive Timeline.bat").is_file() else app_folder
    link_env={**env,"BA_LINK_PYTHON":str(pythonw),"BA_LINK_ARGS":args,
              "BA_LINK_FOLDER":str(link_folder),"BA_LINK_WORKDIR":str(app_folder)}
    try:
        result=subprocess.run([str(powershell),"-NoLogo","-NoProfile","-NonInteractive","-Command",SHORTCUT_SCRIPT],
                              env=link_env,stdin=subprocess.DEVNULL,capture_output=True,
                              encoding="utf-8",errors="replace",timeout=12,check=False,
                              creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    except (OSError,subprocess.TimeoutExpired):
        return None
    tag=result.stdout.strip()
    return tag if result.returncode==0 and tag in ("desktop","desktop-alt","folder") else None


def start_windowed(pythonw,launcher,env):
    # A GUI interpreter plus a detached process keeps cmd.exe unrelated to the app.
    flags=getattr(subprocess,"DETACHED_PROCESS",0)
    subprocess.Popen([str(pythonw),"-E","-s",str(launcher)],
                     cwd=launcher.parent,env=env,creationflags=flags,close_fds=True,
                     stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)


class WindowsSetup:
    def __init__(self, base, home, env=None):
        self.base=Path(base)
        self.home=Path(home)
        self.settings=read_profile(home)
        self.env=dict(os.environ if env is None else env)
        self.local=Path(self.env["LOCALAPPDATA"])
        self.programs=[Path(self.env[key]) for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)")
                       if self.env.get(key)]
        self.search_path=""
        self.refresh_path()

    def refresh_path(self):
        self.search_path=os.pathsep.join([self.env.get("PATH",""),*win_paths(),
                                         str(self.local / "Microsoft" / "WinGet" / "Links")])

    def candidate_paths(self, tool):
        configured=self.settings.get(tool)
        if isinstance(configured,str) and configured:
            configured=os.path.expandvars(configured)
            if Path(configured).is_absolute():
                yield Path(configured)
            else:
                found=shutil.which(configured,path=self.search_path)
                if found:
                    yield Path(found)
        found=shutil.which(tool+".exe",path=self.search_path)
        if found:
            yield Path(found)
        if tool=="tesseract":
            for root in [*self.programs,self.local/"Programs"]:
                yield root/"Tesseract-OCR"/"tesseract.exe"
            yield self.local/"Tesseract-OCR"/"tesseract.exe"
            yield self.local/"Microsoft"/"WinGet"/"Links"/"tesseract.exe"
            try:
                saved=json.loads((self.home/'launcher-tools.json').read_text(encoding='utf-8'))['tesseract']
                if isinstance(saved,str) and Path(saved).is_absolute():
                    yield Path(saved)
            except (OSError,ValueError,TypeError,KeyError):
                pass
            yield from tesseract_registry_paths()
        else:
            # WinGet's portable alias can be missing from an already open shell.
            yield self.local/"Microsoft"/"WinGet"/"Links"/"ffmpeg.exe"
            for folder in [self.local/"Microsoft"/"WinGet"/"Packages",
                           *(root/"WinGet"/"Packages" for root in self.programs)]:
                for pattern in ("Gyan.FFmpeg*_*/*/bin/ffmpeg.exe", "Gyan.FFmpeg*_*/bin/ffmpeg.exe"):
                    yield from folder.glob(pattern)

    def find_tool(self,tool):
        seen=set()
        for candidate in self.candidate_paths(tool):
            key=os.path.normcase(str(candidate))
            if key in seen or not candidate.is_file():
                continue
            seen.add(key)
            if tool=='tesseract':
                if tesseract_version(candidate) is not None:
                    return candidate
                continue
            result=quiet([candidate,'-version'],getattr(subprocess,'CREATE_NO_WINDOW',0))
            if result and result.returncode==0 and 'ffmpeg version' in result.stdout.lower():
                return candidate
        return None

    def find_winget(self):
        alias=self.local/"Microsoft"/"WindowsApps"/"winget.exe"
        found=shutil.which("winget.exe",path=self.search_path)
        for p in (alias,Path(found) if found else None):
            if p is None or not p.is_file():
                continue
            result=quiet([p,"--version"])
            if result and result.returncode==0:
                return p
        raise SetupError("Windows Package Manager is unavailable. Install or update Microsoft App Installer, then retry. See README.")

    def ensure_tool(self, tool, package):
        existing=self.find_tool(tool)
        if existing:
            announce(f"Using installed {tool}.")
            return existing
        winget=self.find_winget()
        announce(f"Installing {tool} via WinGet. Windows may ask for permission.")
        code=invoke(package_command(winget,package))
        self.refresh_path()
        # Recheck even if WinGet said 'already installed' or PATH was refreshed late.
        result=self.find_tool(tool)
        if result:
            return result
        raise SetupError(f"Could not verify {tool} after setup (WinGet exit 0x{code & 0xffffffff:08X}). See README.")

    def tesseract_data(self,path):
        major=tesseract_version(path)
        if major is None:
            raise SetupError('That file is not a working tesseract.exe. Check Setup paths.')
        if ocr_probe(path):
            return None
        candidates=[]
        prefix=self.env.get('TESSDATA_PREFIX')
        if prefix:
            directory=Path(os.path.expandvars(prefix.strip('"')))
            candidates.extend((directory,directory/'tessdata'))
        candidates.extend((path.parent/'tessdata',path.parent.parent/'tessdata'))
        for directory in dict.fromkeys(candidates):
            if (directory/'eng.traineddata').is_file() and ocr_probe(path,directory):
                return directory
        bundled=self.base/'tessdata'
        english=bundled/'eng.traineddata'
        if (major>=4 and english.is_file() and english.stat().st_size==4113088
            and hashlib.sha256(english.read_bytes()).hexdigest()==ENGLISH_SHA256 and ocr_probe(path,bundled)):
            announce("Using the Studio's bundled English OCR data with your existing Tesseract.")
            return bundled
        raise SetupError("Tesseract starts, but couldn't read the English test image. "
                         "Check its English language data or select another Tesseract installation in Setup paths.")

    def ensure_tesseract(self):
        path=self.find_tool('tesseract')
        problem=None
        if path:
            announce('Using installed Tesseract.')
            try:
                return path,self.tesseract_data(path)
            except SetupError as exc:
                # A working binary with bad data is not a reason to reinstall.
                problem=exc
                announce(str(exc))
        else:
            try:
                winget=self.find_winget()
            except SetupError:
                winget=None
            if winget:
                announce('Checking Tesseract through WinGet.')
                code=invoke(package_command(winget,TESSERACT))
                if (code & 0xffffffff)==PACKAGE_ALREADY_INSTALLED:
                    announce('WinGet reports Tesseract is already installed; setup will not reinstall it.')
                self.refresh_path()
                path=self.find_tool('tesseract')
                if path:
                    try:
                        return path,self.tesseract_data(path)
                    except SetupError as exc:
                        problem=exc
                        announce(str(exc))
        picked=choose_tesseract_exe()
        if picked:
            if picked.name.lower()!='tesseract.exe':
                raise SetupError('Select the actual tesseract.exe file, not an installer or shortcut.')
            data=self.tesseract_data(picked)
            state=self.home/'launcher-tools.json'
            state.write_text(json.dumps({'tesseract':str(picked)})+'\n',encoding='utf-8')
            return picked,data
        if problem:
            raise problem
        raise SetupError("Couldn't locate tesseract.exe. Choose it in Calibrate → Setup paths to use OCR.")

    def ensure_runtime(self):
        req=self.base/"requirements.txt"
        shared=self.home/"runtime-v1"
        old=self.base/".venv"
        venv=shared
        for candidate in (shared,old):
            exe=candidate/"Scripts"/"python.exe"
            if exe.is_file():
                checked=quiet([exe,"-I","-c",PYTEST])
                if checked and checked.returncode==0:
                    venv=candidate
                    break
        exe=venv/"Scripts"/"python.exe"
        checked=quiet([exe,"-I","-c",PYTEST]) if exe.is_file() else None
        if not checked or checked.returncode:
            announce("Creating the reusable Studio Python environment.")
            if invoke([sys.executable,"-I","-m","venv",venv]):
                raise SetupError("Could not create the app's Python environment. Check free space and permissions.")
            checked=quiet([exe,"-I","-c",PYTEST])
            if not checked or checked.returncode:
                raise SetupError("The app's Python environment could not be verified.")
        stamp=venv/".studio-requirements.sha256"
        fingerprint=hashlib.sha256(req.read_bytes()).hexdigest()
        current=stamp.read_text(encoding="ascii").strip() if stamp.is_file() else ""
        if current!=fingerprint or not self.check_imports(exe):
            announce("Installing the Studio's Python packages.")
            if invoke([exe,"-I","-m","pip","--disable-pip-version-check","--no-input","install","-r",req]):
                raise SetupError("Python package setup failed. Check your internet connection and try again.")
            if not self.check_imports(exe):
                raise SetupError("Python packages installed, but the Studio could not import them.")
            stamp.write_text(fingerprint+"\n",encoding="ascii")
        return exe

    @staticmethod
    def check_imports(exe):
        result=quiet([exe,"-I","-c",IMPORTS])
        return result is not None and result.returncode==0

    def start(self,setup_only=False):
        self.home.mkdir(parents=True,exist_ok=True)
        with setup_lock(self.home):
            # Do not download or update applications that are already usable.
            ffmpeg=self.ensure_tool("ffmpeg",FFMPEG)
            python=self.ensure_runtime()
            try:
                tesseract,tesdata=self.ensure_tesseract()
            except SetupError as exc:
                if setup_only:
                    raise
                announce(str(exc))
                announce('Opening Blue Archive Timeline; setup is needed for OCR scans, not for saved timelines.')
                tesseract,tesdata=None,None
        if setup_only:
            announce("Python, FFmpeg, and Tesseract are ready.")
            return 0
        pythonw=python.with_name("pythonw.exe")
        launcher=self.base/"launch_blue_archive_timeline.pyw"
        if not pythonw.is_file() or not launcher.is_file():
            raise SetupError("The console-free Python launcher is missing. Extract all files and check the Python installation.")
        data={"ffmpeg":str(ffmpeg),"tesseract":str(tesseract) if tesseract else None}
        if tesdata==self.base/"tessdata":
            data["bundled_english"]=True
        elif tesdata:
            data["tessdata"]=str(tesdata)
        target=self.home/"windowed-tools.json"
        temp=target.with_suffix("."+uuid4().hex+".tmp")
        try:
            temp.write_text(json.dumps(data,ensure_ascii=False)+"\n",encoding="utf-8")
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)

        shortcut=create_windowed_shortcut(pythonw,launcher,self.env)
        if shortcut in ("desktop","desktop-alt"):
            label="Blue Archive Timeline" if shortcut=="desktop" else "Blue Archive Timeline (App)"
            announce(f"Created the {label} shortcut on your desktop.")
        elif shortcut=="folder":
            announce("Created Open Blue Archive Timeline in the extracted folder.")
        else:
            announce("Windows did not allow a shortcut. This batch file will still launch the app without keeping a terminal open.")
        announce("Opening Blue Archive Timeline. You can close this terminal.")
        start_windowed(pythonw,launcher,self.env)
        return 0


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--setup-only",action="store_true")
    args=cli.parse_args()
    if sys.platform!="win32":
        announce("The one-click installer is for Windows. On Linux/macOS, use the README.")
        return 1
    try:
        home=Path(os.environ["LOCALAPPDATA"])/"BlueArchiveTimeline"
        return WindowsSetup(BASE,home).start(args.setup_only)
    except (SetupError, OSError, KeyError, ValueError) as exc:
        announce(str(exc))
        return 1


if __name__=="__main__":
    sys.exit(main())
