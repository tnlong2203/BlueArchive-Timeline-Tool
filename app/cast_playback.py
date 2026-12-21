"""Stream muted local video for Timeline review without running analysis."""
from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict

import math
from pathlib import Path
import queue
import subprocess
import threading

from PIL import Image

import timeline as engine

PRE_ROLL = 5
FPS = 20
MAX_SIZE = (640, 360)


def valid_time(value):
    return type(value) in (float, int) and math.isfinite(value) and value >= 0


def clip_bounds(at, scan_start=None, scan_end=None):
    """Seek five seconds before the cast, then stream to scan end or EOF."""
    if not valid_time(at):
        return None
    start=scan_start if valid_time(scan_start) else 0
    end=scan_end if valid_time(scan_end) and scan_end>start else None
    if at<start or (end is not None and at>end):
        return None
    return max(start,at-PRE_ROLL),end


def row_markers(rows):
    """Index actual video timestamps while retaining the visible row numbers."""
    groups=defaultdict(list)
    for i,row in enumerate(rows,1):
        at=row.get('video_seconds')
        if valid_time(at):
            groups[at].append(i)
    times=tuple(sorted(groups))
    return times,tuple(tuple(groups[at]) for at in times)


def playhead_rows(markers,at):
    times,groups=markers
    i=bisect_right(times,at+1e-9)-1
    return groups[i] if i>=0 else ()


def playhead_caption(markers,at):
    active=playhead_rows(markers,at)
    if not active:
        title='Before first cast'
    elif len(active)==1:
        title=f'Row {active[0]}'
    else:
        title='Rows '+', '.join(map(str,active))
    return f'{title} · {engine.display_time(at)}'


class LocalClip:
    """Own one FFmpeg process and at most two decoded frames waiting for Tk."""

    def __init__(self, path, cfg, start, end):
        self.frames = queue.Queue(maxsize=2)
        self.cancelled = threading.Event()
        self._lock = threading.Lock()
        self._proc = None
        self._thread = threading.Thread(target=self._decode, args=(path,cfg,start,end), daemon=True)

    def start(self):
        self._thread.start()

    @staticmethod
    def _kill(proc):
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass  # The decoder may already have exited.

    def stop(self):
        self.cancelled.set()
        with self._lock:
            proc = self._proc
        self._kill(proc)

    def _send(self, event):
        while not self.cancelled.is_set():
            try:
                self.frames.put(event, timeout=.05)
                return True
            except queue.Full:
                pass
        return False

    def _decode(self, path, cfg, start, end):
        proc = None
        try:
            # A playback click must not import a link or read a remote playlist.
            path = Path(path)
            if not path.is_file():
                raise ValueError('Preview needs a local copy of the original video.')
            width, height = cfg['analysis_size']
            scale = min(1,MAX_SIZE[0]/width,MAX_SIZE[1]/height)
            width, height = max(1,round(width*scale)),max(1,round(height*scale))
            cmd, filt = engine.frame_read_command(str(path.resolve()),{
                **cfg,'analysis_size':(width,height),'sample_fps':FPS},start)
            input_flag = cmd.index('-i')
            cmd[input_flag:input_flag] = ['-protocol_whitelist','file,pipe']
            if end is not None:
                duration=end-start
                cmd += ['-t',str(duration),'-frames:v',str(math.ceil(duration*FPS))]
            cmd += ['-map','0:V:0','-an','-sn','-vf',filt,
                    '-pix_fmt','rgb24','-threads','1','-f','rawvideo','pipe:1']
            if self.cancelled.is_set():
                return
            proc = subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                                    creationflags=engine.NO_WINDOW)
            with self._lock:
                self._proc = proc
            size = width*height*3
            index = 0
            while not self.cancelled.is_set():
                pixels = proc.stdout.read(size)
                if not pixels:
                    break
                if len(pixels) != size:
                    raise ValueError('Preview decoding returned an incomplete frame.')
                if not self._send(('frame',start+index/FPS,Image.frombytes('RGB',(width,height),pixels))):
                    return
                index += 1
            if self.cancelled.is_set():
                return
            if proc.wait() or not index:
                raise ValueError('No preview frames could be read here. Check the local video and timestamp.')
            self._send(('end',None,None))
        except (OSError,ValueError,KeyError,subprocess.SubprocessError) as exc:
            self._send(('error',None,str(exc)))
        finally:
            if proc is not None:
                if proc.poll() is None:
                    self._kill(proc)
                    proc.wait()
                proc.stdout.close()
            with self._lock:
                self._proc = None
