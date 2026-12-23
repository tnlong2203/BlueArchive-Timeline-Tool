"""Opt-in installation of verified GitHub release assets; no third-party dependencies."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4
import zipfile

REPO = 'tnlong2203/BlueArchive-Timeline-Tool'
API = f'https://api.github.com/repos/{REPO}/releases/latest'
DEPOT = '.ba-updates'
MAX_ZIP = 32 * 1024 * 1024
MAX_FILES = 1500
MAX_EXPANDED = 96 * 1024 * 1024
VERSION = r'(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})'
PACKAGE = re.compile(rf'v({VERSION})-[0-9a-f]{{32}}\Z')
PART = re.compile(r'[a-zA-Z0-9._ -]{1,180}\Z')
DEVICES = {'CON','PRN','AUX','NUL'} | {f'{s}{n}' for s in ('COM','LPT') for n in range(1,10)}
REQUIRED = ('launch_blue_archive_timeline.pyw','blue_archive_timeline.py','app_updates.py',
            'timeline.py','config.json','requirements.txt','tessdata/eng.traineddata')


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    digest: str
    size: int


@dataclass(frozen=True)
class Staged:
    package: Path
    version: str


def version_key(text):
    if not isinstance(text,str) or not re.fullmatch(VERSION,text):
        raise ValueError('Invalid release version.')
    return tuple(map(int,text.split('.')))


def asset_name(version):
    version_key(version)
    return f'BlueArchive-Timeline-Tool-v{version}.zip'


def release_info(data,current):
    if not isinstance(data,dict) or data.get('draft') is not False or data.get('prerelease') is not False:
        return None
    tag=data.get('tag_name')
    if not isinstance(tag,str) or not re.fullmatch(r'v'+VERSION,tag):
        return None
    version=tag[1:]
    if version_key(version)<=version_key(current):
        return None
    name=asset_name(version)
    url=f'https://github.com/{REPO}/releases/download/{tag}/{name}'
    assets=data.get('assets')
    if not isinstance(assets,list):
        return None
    for asset in assets:
        if not isinstance(asset,dict) or asset.get('name')!=name or asset.get('state')!='uploaded':
            continue
        digest=asset.get('digest')
        size=asset.get('size')
        if (asset.get('browser_download_url')==url and isinstance(digest,str)
            and re.fullmatch(r'sha256:[a-fA-F0-9]{64}',digest)
            and type(size) is int and 0<size<=MAX_ZIP):
            return Release(version,url,digest[7:].lower(),size)
    return None


class ReleaseRedirects(HTTPRedirectHandler):
    def __init__(self,hosts):
        self.hosts=hosts

    def redirect_request(self,req,fp,code,msg,headers,newurl):
        target=urlsplit(newurl)
        if target.scheme!='https' or target.netloc not in self.hosts:
            raise ValueError('Unexpected update download location.')
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def _open(url,hosts,accept):
    req=Request(url,headers={'User-Agent':'BlueArchiveTimeline-Updater','Accept':accept})
    return build_opener(ReleaseRedirects(hosts)).open(req,timeout=8)


def _chunks(response,limit,seconds):
    end=time.monotonic()+seconds
    read=getattr(response,'read1',response.read)
    count=0
    while True:
        if time.monotonic()>end:
            raise TimeoutError('The update download timed out.')
        block=read(min(128*1024,limit-count+1))
        if not block:
            return
        count+=len(block)
        if count>limit:
            raise ValueError('The update download is larger than expected.')
        yield block


def check(current):
    with _open(API,{'api.github.com'},'application/vnd.github+json') as response:
        data=json.loads(b''.join(_chunks(response,1024*1024,20)))
    return release_info(data,current)


def _valid_part(part):
    return (PART.fullmatch(part) and part not in ('.','..') and not part.endswith(('.', ' '))
            and part.split('.',1)[0].rstrip().upper() not in DEVICES)


def _unpack(archive,package,version):
    prefix=asset_name(version)[:-4]
    with zipfile.ZipFile(archive) as zipped:
        members=zipped.infolist()
        if len(members)>MAX_FILES or sum(item.file_size for item in members)>MAX_EXPANDED:
            raise ValueError('The update archive exceeds the allowed size.')
        seen=set()
        for item in members:
            parts=item.filename.rstrip('/').split('/')
            mode=stat.S_IFMT(item.external_attr >> 16)
            if (not all(map(_valid_part,parts)) or parts[0]!=prefix
                or mode not in (0,stat.S_IFDIR if item.is_dir() else stat.S_IFREG)):
                raise ValueError('The update archive contains an unsafe path.')
            key='/'.join(p.lower() for p in parts)
            if key in seen:
                raise ValueError('The update archive contains duplicate paths.')
            seen.add(key)
            if parts[1:2]!=['app'] or len(parts)<3:
                continue
            # Nothing is extracted over the running installation or user's profile.
            target=package.joinpath(*parts[1:])
            if item.is_dir():
                target.mkdir(parents=True,exist_ok=True)
            else:
                target.parent.mkdir(parents=True,exist_ok=True)
                with zipped.open(item) as source,target.open('xb') as dest:
                    shutil.copyfileobj(source,dest,128*1024)
    app=package/'app'
    if not all((app/name).is_file() for name in REQUIRED):
        raise ValueError('The update archive is missing required app files.')
    source=(app/'blue_archive_timeline.py').read_text(encoding='utf-8')
    if not re.search(rf"^APP_VERSION = ['\"]{re.escape(version)}['\"]\r?$",source,re.MULTILINE):
        raise ValueError('The update package and release versions do not match.')


def install_root(base):
    root=base.resolve().parent
    if PACKAGE.fullmatch(root.name) and root.parent.name==DEPOT:
        return root.parent.parent
    return root


def load_active(root):
    depot=root/DEPOT
    try:
        if depot.resolve()!=depot or depot.is_symlink():
            return None
        with (depot/'active.txt').open(encoding='ascii') as f:
            name=f.read(160).strip()
        match=PACKAGE.fullmatch(name)
        if match and (depot/name).resolve()==depot/name:
            candidate=depot/name/'app'/'launch_blue_archive_timeline.pyw'
            if candidate.is_file() and candidate.resolve()==candidate:
                return Staged(depot/name,match[1])
    except (OSError,ValueError):
        pass
    return None


def _depot(root):
    depot=root.resolve()/DEPOT
    depot.mkdir(exist_ok=True)
    if depot.resolve()!=depot or depot.is_symlink():
        raise ValueError('The update folder must be inside the app installation.')
    return depot


def stage(root,release):
    depot=_depot(root)
    package=depot/f'v{release.version}-{uuid4().hex}'
    package.mkdir()
    archive=package/'download.zip'
    try:
        sha=hashlib.sha256()
        size=0
        with _open(release.url,{'github.com','release-assets.githubusercontent.com',
                               'objects.githubusercontent.com'},'application/octet-stream') as response, archive.open('xb') as out:
            for block in _chunks(response,release.size,120):
                size+=len(block)
                sha.update(block)
                out.write(block)
        if size!=release.size or not hmac.compare_digest(sha.hexdigest(),release.digest):
            raise ValueError('The update download did not pass verification.')
        _unpack(archive,package,release.version)
        archive.unlink()
        return Staged(package,release.version)
    except Exception:
        shutil.rmtree(package,ignore_errors=True)
        raise


@contextmanager
def activation_lock(root):
    # An OS lock is released even if the updater is interrupted.
    with (_depot(root)/'install.lock').open('a+b') as f:
        f.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError('An update is already being installed.') from exc
        yield


def launch_args(script,*args):
    return [sys.executable,'-E','-s',str(script),*map(str,args)]


def activate(root,staged,timeout=20):
    """Try the new GUI before selecting it for future launches."""
    script=staged.package/'app'/'launch_blue_archive_timeline.pyw'
    ready=staged.package/'startup.ready'
    with activation_lock(root):
        active=load_active(root)
        if active and version_key(active.version)>=version_key(staged.version):
            raise ValueError('This version or a newer one has already been installed.')
        child=subprocess.Popen(launch_args(script,'--update-trial'),cwd=script.parent)
        started=False
        marker=staged.package.parent/f'active-{uuid4().hex}.part'
        try:
            deadline=time.monotonic()+timeout
            while not ready.is_file():
                if child.poll() is not None or time.monotonic()>=deadline:
                    raise ValueError('The new version did not start. The previous version is still installed.')
                time.sleep(.075)
            if child.poll() is not None:
                raise ValueError('The new version closed during startup.')
            marker.write_text(staged.package.name+'\n',encoding='ascii')
            os.replace(marker,staged.package.parent/'active.txt')
            started=True
        finally:
            marker.unlink(missing_ok=True)
            if not started and child.poll() is None:
                child.terminate()
                child.wait(timeout=5)
