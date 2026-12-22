from __future__ import annotations

import argparse
from base64 import b64decode
from io import BytesIO
from collections import deque, OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from threading import Lock
from dataclasses import dataclass
import csv
import html
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from urllib.parse import urlparse

import numpy as np
from PIL import Image, ImageFilter, ImageOps
from scipy.signal import fftconvolve, find_peaks
from scipy.ndimage import zoom

from card_labels import empty_wordmark, has_portrait, portrait_occluded, portrait_quality
from copied_cards import copied_on_release, readable_badge, recent_copy

ROOT = Path(__file__).resolve().parent
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
CSV_HEADERS = ['Video time', 'Battle time', 'Cost before cast', 'Student', 'Cursor', 'Notes']
FIELDS = ['student','battle_time','battle_seconds','video_seconds','cost_before',
          'cursor_x','cursor_y','status','notes','manual_note','time_unclear','frame','before_frame']


def display_time(value):
    if value is None or value == '':
        return ''
    try:
        ms = int(float(value)*1000+.500001)
    except (ValueError, TypeError, OverflowError):
        return ''
    if ms < 0:
        return ''
    minutes, rem = divmod(ms,60000)
    seconds, milli = divmod(rem,1000)
    return f'{minutes}:{seconds:02}.{milli:03}'


def display_cursor(row):
    x,y = row.get('cursor_x'),row.get('cursor_y')
    return f'({x}, {y})' if x not in (None,'') and y not in (None,'') else ''


def is_time_unclear(row):
    if 'time_unclear' in row:
        return row['time_unclear'] is True
    note = str(row.get('notes') or '').lower()
    return any(phrase in note for phrase in ('timer unreadable','time unclear','clock unreadable',
                                             'timing unclear','timer from previous frame',
                                             'before-frame timer shown'))


def missing_row_fields(row):
    missing=[]
    if not display_time(row.get('video_seconds')):
        missing.append('Video time')
    if not str(row.get('battle_time') or '').strip():
        missing.append('Battle time')
    if row.get('cost_before') in (None,''):
        missing.append('Cost')
    if not str(row.get('student') or '').strip():
        missing.append('Student')
    if row.get('track_cursor',True) and not display_cursor(row):
        missing.append('Cursor')
    return missing


def display_card(row):
    slot=row.get('portrait_slot')
    return str(slot+1) if row.get('portrait_certain') and type(slot) is int and 0<=slot<3 else ''


def display_student(row):
    """Decorate the table/export label without changing the stored student name."""
    name = row.get('student') or ''
    if row.get('redraw_used'):
        redraw=row.get('redraw_icon_name') or name or 'Redraw'
        if row.get('copied_card') and not redraw.endswith(' (c)'):
            redraw += ' (c)'
        return f"{redraw} (0 cost, use {row['redraw_used']}/3)"
    if row.get('copied_card') is True:
        if not name:
            return 'Copied card'
        name += ' (c)'
    from charge_modes import mode_label
    mode=mode_label(row)
    if name and mode:
        return f'{name} ({mode})'
    if name and action_unclear(row):
        return f'{name} (Check action)'
    return name


def action_unclear(row):
    return bool(not row.get('skill_mode') and (row.get('_stance_card_seen') or row.get('mode_conflict')))


def display_notes(row):
    manual=str(row.get('manual_note') or '').strip()
    generated=('Inferred cast count; order unclear' if row.get('inferred_cast_group') else 'Time unclear') if is_time_unclear(row) else ''
    ambiguous='Cast count unclear' if row.get('cost_count_unclear') else ''
    return '; '.join(part for part in (generated,ambiguous,manual) if part)


def simple_row(row):
    return [display_time(row.get('video_seconds')),row.get('battle_time') or '',
            row.get('cost_before') if row.get('cost_before') is not None else '',display_student(row),
            display_cursor(row),display_notes(row)]


def export_csv(path,rows):
    def safe_cell(v):
        return "'" + v if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v
    with Path(path).open('w',newline='',encoding='utf-8-sig') as f:
        writer=csv.writer(f)
        writer.writerow(CSV_HEADERS)
        writer.writerows([safe_cell(x) for x in simple_row(r)] for r in rows)


TEXT_COLUMNS = ('video_seconds','battle_time','cost_before','student','cursor','notes')


def _cell_width(value):
    return sum(2 if unicodedata.east_asian_width(ch) in ('F','W') else 1
               for ch in value if unicodedata.category(ch) not in ('Mn','Me','Cf'))


def export_text(path,rows,columns):
    """Write selected CSV fields as compact, fixed-width plain text, with no header."""
    columns=tuple(dict.fromkeys(columns))
    if not columns or any(key not in TEXT_COLUMNS for key in columns):
        raise ValueError('Choose at least one valid column to export.')
    numeric={'video_seconds','battle_time','cost_before'}
    widths=[0]*len(columns)
    table=[]
    for row in rows:
        values=dict(zip(TEXT_COLUMNS,simple_row(row)))
        line=[]
        for i,key in enumerate(columns):
            value=values[key]
            if key=='video_seconds' and value:
                minute,rest=value.split(':',1)
                value=f'{minute.zfill(2)}:{rest}'
            elif key=='battle_time' and value:
                parsed=parse_timer(str(value))
                if parsed:
                    value=parsed[0]
            elif key=='cost_before' and value not in (None,''):
                try:
                    amount=float(value)
                    value=f'{amount:.2f}' if math.isfinite(amount) else ''
                except (TypeError,ValueError,OverflowError):
                    value=''
            cell=' '.join(str(value).split()) if value is not None else ''
            width=_cell_width(cell)
            widths[i]=max(widths[i],width)
            line.append((cell,width))
        table.append(line)
    with Path(path).open('w',newline='',encoding='utf-8') as f:
        for line in table:
            cells=[]
            for i,(cell,width) in enumerate(line):
                gap=' '*(widths[i]-width)
                cells.append(gap+cell if columns[i] in numeric else cell+gap)
            f.write('  '.join(cells).rstrip()+'\n')


def normalize_timing(row):
    row=dict(row)
    unclear=is_time_unclear(row)
    row['time_unclear']=unclear
    row['notes']=display_notes(row)
    row.pop('skill',None)
    row.pop('cost_spent_est',None)
    row.pop('_clock_not_from_cast',None)
    legacy=row.pop('card_slot',None)
    if 'portrait_slot' not in row and row.get('status') in ('manual','reviewed'):
        if str(legacy) in ('1','2','3'):
            row.update(portrait_slot=int(legacy)-1,portrait_certain=True)
    return row

RESAMPLE = Image.Resampling.LANCZOS


def worker_python(exe=None):
    """Windowed Python starts the UI; CLI workers need the console variant."""
    p=Path(exe or sys.executable)
    if p.name.lower()=='pythonw.exe':
        counterpart=p.with_name('python.exe')
        if counterpart.is_file():
            return str(counterpart)
    return str(p)


def executable(name):
    p = shutil.which(str(name))
    if not p and Path(name).is_file():
        p = str(Path(name).resolve())
    if not p and name.lower() == 'tesseract' and sys.platform == 'win32':
        p = next((str(f) for d in (r'C:\Program Files', r'C:\Program Files (x86)')
                  if (f := Path(d) / 'Tesseract-OCR' / 'tesseract.exe').is_file()), None)
    if not p:
        raise ValueError(f'Cannot find {name}. Install it or set its path in config.json.')
    return p


def apply_launcher_tools(cfg):
    """Use tools the launcher verified without overriding a working custom path."""
    for key in ('ffmpeg','tesseract'):
        resolved=os.environ.get('BA_STUDIO_'+key.upper())
        preferred=cfg.get(key)
        if (resolved and Path(resolved).is_file() and
            not (preferred and (Path(preferred).is_file() or shutil.which(preferred)))):
            cfg[key]=resolved
    return cfg


def profile(path):
    path = Path(path).resolve()
    cfg = json.loads(path.read_text(encoding='utf-8-sig'))
    cfg['_base'] = path.parent
    w,h = cfg['analysis_size']
    if w < 100 or h < 100 or min(cfg['output_size']) < 1:
        raise ValueError('Invalid analysis_size or output_size.')
    if not 1 <= cfg['sample_fps'] <= 60:
        raise ValueError('sample_fps must be between 1 and 60.')
    x,y,vw,vh = cfg['viewport']
    if x < 0 or y < 0 or min(vw,vh) <= 0 or x+vw > 1.00001 or y+vh > 1.00001:
        raise ValueError('viewport must be [x, y, width, height] as fractions inside the video.')
    if cfg.get('cost_meter_cap','Auto') not in ('Auto',10,10.5,11):
        raise ValueError('Maximum cost must be Auto, 10, 10.5, or 11.')
    if cfg.get('ocr_workers','Auto') not in ('Auto',1,2,4):
        raise ValueError('CPU workers must be Auto, 1, 2, or 4.')
    boxes = [cfg[k] for k in ('timer_roi','cost_digit_roi','cost_bar_roi')]
    boxes += cfg['portrait_rois'] + cfg['badge_rois'] + [cfg['cursor']['edge_search_roi']]
    if any(x<0 or y<0 or a<=0 or b<=0 or x+a>w or y+b>h for x,y,a,b in boxes):
        raise ValueError('One or more HUD rectangles are outside analysis_size.')
    if len(cfg['portrait_rois']) != len(cfg['badge_rois']) or not cfg['portrait_rois']:
        raise ValueError('Configure one badge ROI per portrait ROI.')
    return apply_launcher_tools(cfg)


def crop(im, box):
    x,y,w,h = box
    return im.crop((x,y,x+w,y+h))


def normalize(im, cfg):
    x,y,w,h = cfg['viewport']
    iw,ih = im.size
    return im.crop((round(x*iw), round(y*ih), round((x+w)*iw), round((y+h)*ih))).resize(tuple(cfg['analysis_size']), RESAMPLE)


def parse_timer(raw):
    m = re.fullmatch(r'(\d{1,2}):(\d{2})[.,](\d{3})', re.sub(r'\s+', '', raw))
    if not m:
        return None
    minute, second, milli = map(int, m.groups())
    if second >= 60:
        return None
    return f'{minute:02}:{second:02}.{milli:03}', round(minute*60+second+milli/1000, 3)


def worker_count(cfg):
    cpu=(getattr(os,'process_cpu_count',os.cpu_count)() or 1)
    choice=cfg.get('ocr_workers','Auto')
    if choice=='Auto':
        return min(4,max(1,cpu//2))
    return min(cpu,max(1,int(choice)))


class OCRScan:
    """Bounded exact-image cache and CPU workers owned by one scan."""
    def __init__(self,workers):
        self.workers=workers
        self.pool=None
        self.lock=Lock()
        self.cache=OrderedDict()
        self.env={**os.environ,'OMP_THREAD_LIMIT':'1'} if workers>1 else None

    def __enter__(self):
        if self.workers>1:
            self.pool=ThreadPoolExecutor(max_workers=self.workers,thread_name_prefix='hud')
        self.token=_OCR_SCAN.set(self)
        return self

    def __exit__(self,*args):
        try:
            if self.pool:
                self.pool.shutdown(wait=True,cancel_futures=True)
        finally:
            _OCR_SCAN.reset(self.token)

    def read(self,im,number_only,tess,wide_digit=False):
        key=(im.mode,im.size,im.tobytes(),number_only,tess,wide_digit)
        with self.lock:
            if key in self.cache:
                self.cache.move_to_end(key)
                return self.cache[key]
        value=_read_ocr(im,number_only,tess,wide_digit,env=self.env)
        with self.lock:
            self.cache[key]=value
            self.cache.move_to_end(key)
            if len(self.cache)>256:
                self.cache.popitem(last=False)
        return value


_OCR_SCAN=ContextVar('ocr_scan',default=None)


def ocr(im,number_only,tess,wide_digit=False):
    state=_OCR_SCAN.get()
    return state.read(im,number_only,tess,wide_digit) if state else _read_ocr(im,number_only,tess,wide_digit)


def ocr_batch(images,number_only,tess):
    """Read independent crops concurrently and return them in source order."""
    state=_OCR_SCAN.get()
    if not state or not state.pool:
        return [ocr(im,number_only,tess) for im in images]
    jobs={}
    order=[]
    for im in images:
        key=(im.mode,im.size,im.tobytes())
        if key not in jobs:
            jobs[key]=state.pool.submit(state.read,im,number_only,tess)
        order.append(jobs[key])
    return [job.result() for job in order]


def _read_ocr(im, number_only, tess, wide_digit=False, env=None):
    gray = ImageOps.autocontrast(im.convert('L')).resize((im.width*4,im.height*4), RESAMPLE)
    for src in (ImageOps.invert(gray), gray.point(lambda p: 0 if p>145 else 255)):
        src = ImageOps.expand(src, 20, 255)
        import io
        buf = io.BytesIO()
        src.save(buf, format='PNG')
        cmd = [tess,'stdin','stdout','-l','eng','--psm','10' if number_only and not wide_digit else '7',
               '-c','tessedit_char_whitelist=' + ('0123456789' if number_only else '0123456789:.,')]
        data=os.environ.get('BA_STUDIO_TESSDATA')
        if data and (Path(data)/'eng.traineddata').is_file():
            cmd+=['--tessdata-dir',data]
        raw = subprocess.run(cmd,input=buf.getvalue(),capture_output=True,timeout=15,check=False,creationflags=NO_WINDOW,env=env)
        if raw.returncode:
            error=raw.stderr.decode(errors='replace')
            bundled=ROOT/'tessdata'
            if not data and (bundled/'eng.traineddata').is_file() and any(
                    part in error.lower() for part in ('error opening data file','failed loading language',"couldn't load any languages")):
                # Also support selecting a custom executable after the launcher
                # opened in review-only mode, without editing system TESSDATA_PREFIX.
                raw=subprocess.run([*cmd,'--tessdata-dir',str(bundled)],input=buf.getvalue(),capture_output=True,
                                   timeout=15,check=False,creationflags=NO_WINDOW,env=env)
            if raw.returncode:
                raise ValueError('Tesseract failed: ' + raw.stderr.decode(errors='replace').strip())
        val = raw.stdout.decode(errors='replace').strip()
        if number_only:
            if val.isdigit() and 0 <= int(val) <= 11:
                return int(val)
        else:
            out = parse_timer(val)
            if out:
                return out
    return None


STOCK_METER=(682,565,254,12)


def meter_capacity(cfg):
    if cfg['bar_segment_count']!=10:
        return float(cfg['bar_segment_count'])
    choice=cfg.get('cost_meter_cap','Auto')
    return 11. if choice=='Auto' else float(choice)


def auto_ten_unit_meter(cfg):
    # Auto-calibrated rectangles describe the first 10 cells. Stale metadata
    # never affects a manually redrawn rectangle or a legacy profile.
    return cfg.get('_auto_meter_roi') is not None and cfg['_auto_meter_roi']==cfg['cost_bar_roi']


def extended_meter_roi(im,cfg):
    x,y,w,h=cfg['cost_bar_roi']
    if (x,y,w,h)==STOCK_METER and cfg['bar_segment_count']==10:
        # Existing profiles end before the end of a normal bar. The extra
        # charge uses the same space/pitch per unit and extends rightwards.
        w=min(im.width-x,math.ceil(264*meter_capacity(cfg)/10))
    elif auto_ten_unit_meter(cfg) and cfg['bar_segment_count']==10:
        w=min(im.width-x,math.ceil(w*meter_capacity(cfg)/10))
    return x,y,w,h


def extended_meter_front(im,cfg,minimum):
    """Read the extra cell only after seeing the tenth slash in the lit run."""
    cap=meter_capacity(cfg)
    if cfg['bar_segment_count']!=10 or cap<=10:
        return None
    x,y,w,h=extended_meter_roi(im,cfg)
    if w<60 or h<4:
        return None
    rgb=np.asarray(crop(im,(x,y,w,h)).convert('HSV'),dtype=np.float32)
    hue,sat,value=np.moveaxis(rgb,2,0)
    lo,hi=cfg['bar_hue']
    bright=((hue*(360/255)>=max(0,lo-26))&(hue*(360/255)<=min(360,hi+3))&
            (sat>=88)&(value>=minimum))
    present=(bright[h//5:max(h//5+1,4*h//5)].mean(axis=0)>=.48)
    hits=np.flatnonzero(present)
    if tuple(cfg['cost_bar_roi'])==STOCK_METER:
        nominal=26.4
    elif auto_ten_unit_meter(cfg):
        nominal=cfg['cost_bar_roi'][2]/10
    else:
        nominal=w/cap
    if len(hits)<int(nominal*6) or hits[0]>nominal*.30:
        return None
    ends=np.flatnonzero(np.diff(hits)>max(4,nominal*.32))
    if len(ends):
        hits=hits[:ends[0]+1]
    if len(hits)<3 or present[hits[0]:hits[-1]+1].mean()<.66:
        return None
    div=np.flatnonzero(np.diff(hits)>1)
    slash=(hits[div]+hits[div+1])/2.
    if len(slash)<10:
        return None  # normal 10-unit fill has only nine interior slashes
    # Require the slashes to keep the same pitch through the extension.
    slash=slash[:10]
    steps=np.diff(slash)
    pitch=float(np.median(steps))
    if not nominal*.80<=pitch<=nominal*1.20 or np.max(np.abs(steps-pitch))>max(2.8,pitch*.16):
        return None
    if not .62*pitch<=slash[0]-hits[0]+2<=1.16*pitch:
        return None
    end=float(hits[-1])
    if end-slash[-1]<max(2.5,pitch*.10) or end-slash[-1]>pitch*1.14:
        return None
    if int(present[hits[-1]+max(3,round(pitch*.32))+1:].sum())>max(4,round(pitch*.26)):
        return None
    balance=10.+(end-slash[-1]-.9)/pitch
    if cap-balance<=.08:
        return float(cap)
    return round(min(cap,balance),2)


def base_meter_roi(cfg):
    """The legacy reader measures the first ten units, not the extra cell."""
    x,y,w,h=cfg['cost_bar_roi']
    cap=cfg.get('cost_meter_cap','Auto')
    if (x,y,w,h)!=STOCK_METER and not auto_ten_unit_meter(cfg) and cfg['bar_segment_count']==10 and cap in (10.5,11):
        w=round(w*10/float(cap))
    return x,y,w,h


from cost_debt import orange_balance,has_minus_sign,blue_badge,verified_signed_change


def debt_balance(im,cfg):
    return orange_balance(im,base_meter_roi(cfg),cfg['cost_digit_roi'],cfg['bar_segment_count'])


def bar_estimate(im, cfg):
    if (debt:=debt_balance(im,cfg)) is not None:
        return debt
    hsv = np.asarray(crop(im,base_meter_roi(cfg)).convert('HSV'), dtype=np.float32)
    lo, hi = cfg['bar_hue']
    hue = hsv[:,:,0] * (360/255)
    active = (hue >= lo) & (hue <= hi) & (hsv[:,:,1] > 82) & (hsv[:,:,2] > 90)
    # Ignore the top/bottom outline and tiny isolated cyan spots.
    middle = active[active.shape[0]//5 : max(active.shape[0]//5+1, 4*active.shape[0]//5)]
    occupied = middle.mean(axis=0) >= .50
    n = cfg['bar_segment_count']
    cells = np.array_split(occupied,n)
    if any(len(c)<4 for c in cells):
        raise ValueError('Increase the cost bar ROI width for the configured segment count.')
    filled = []
    for c in cells:
        g = int(len(c)*cfg['bar_cell_gap_fraction'])
        inner = c[g:-g] if g else c
        filled.append(float(inner.mean()))
    total = 0.0
    for i,f in enumerate(filled):
        if f >= .80:
            total += 1
        else:
            total += f
            # A later blue shape after an empty segment is not part of the bar.
            if f < .20 and sum(x>.8 for x in filled[i+1:]) > 3:
                return None
            break
    # Preserve the quick detector's normal ROI while checking for a real
    # eleventh cell when it already sees a nearly full ten-unit meter.
    if total>=9.75 and meter_capacity(cfg)>10:
        extended=extended_meter_front(im,cfg,90)
        if extended is not None:
            return extended
    return round(total, 2)


def calibrated_cost(value, digit, cap):
    if value is None or digit is None:
        return None
    if digit == cap and value >= cap-(.65 if cap<=10 else .08):
        return float(cap)
    # Reject disagreement instead of forcing a fractional reading to fit OCR.
    if value < digit-.18 or value >= digit+1.02:
        return None
    return round(max(float(digit),min(digit+.99,value)),2)


def meter_front(im,cfg,minimum):
    """Measure the right edge of the bar's contiguous bright fill."""
    x,y,w,h=base_meter_roi(cfg)
    # The original starter box stopped a few pixels before the tenth segment.
    if (x,y,w,h)==(682,565,254,12) and im.width>=946:
        w=264
    n=cfg['bar_segment_count']
    if n<1 or min(w,h)<4:
        return None
    pitch=w/n
    pixels=np.asarray(crop(im,(x,y,w,h)).convert('HSV'),dtype=np.float32)
    hue,sat,value=np.moveaxis(pixels,2,0)
    lo,hi=cfg['bar_hue']
    active=((hue*(360/255)>=max(0,lo-26))&(hue*(360/255)<=min(360,hi+3))&
            (sat>=88)&(value>=minimum))
    line=active[h//5:max(h//5+1,4*h//5)].mean(axis=0)
    present=line>=.43
    hits=np.flatnonzero(present)
    if len(hits)<max(3,round(.12*pitch)) or hits[0]>max(3,.30*pitch):
        return None
    left=int(hits[0])
    right=left
    max_gap=max(3,round(.30*pitch))
    for pos in hits[1:]:
        if pos-right>max_gap:
            break
        right=int(pos)
    if right-left<2 or present[left:right+1].mean()<.65:
        return None
    if int(present[right+max_gap+1:].sum())>max(4,round(.24*pitch)):
        return None  # Another large blue object in the HUD crop.
    if right>=w-3 and np.percentile(value,90)-np.percentile(value,10)<8 and float(sat.std())<5:
        return None  # A uniform cyan overlay is not a full bar.
    return min(float(n),(right+.25)/pitch)


_COST_UNKNOWN=object()


def white_cost_digit(im,tess):
    """Retry pale digits against a colored HUD, requiring two agreeing masks."""
    rgb=np.asarray(im.convert('RGB'),dtype=np.int16)
    pale=np.ptp(rgb,axis=2)<65
    votes={}
    for floor in (125,145,165):
        mask=np.where(pale & (rgb.min(axis=2)>floor),255,0).astype(np.uint8)
        if not mask.any():
            continue
        value=ocr(Image.fromarray(mask),True,tess)
        if value is not None:
            votes[value]=votes.get(value,0)+1
            if votes[value]==2:
                return value
    return None


def read_saved_cost(path,cfg,tess):
    """Shared by the automatic blank-only retry and Find costs."""
    with Image.open(path) as img:
        w,h=cfg['analysis_size']
        if abs(img.width/img.height-w/h)>.035:
            return None
        img=img.convert('RGB')
        if img.size!=(w,h):
            img=img.resize((w,h),RESAMPLE)
        return read_cost_before(img,cfg,tess)


def slash_meter_geometry(im,cfg):
    """Return a fractional fill using observed separators and the bright edge.

    The width of the crop is just a search region. It is not ten units: there
    may be an extra half-cell, padding, or a differently positioned HUD.
    """
    cap=meter_capacity(cfg)
    x,y,w,h=extended_meter_roi(im,cfg)
    if cfg['bar_segment_count']!=10 or w<100 or h<4:
        return None
    base_pitch=25.2 if tuple(cfg['cost_bar_roi'])==STOCK_METER else base_meter_roi(cfg)[2]/10
    color=np.asarray(crop(im,(x,y,w,h)).convert('RGB'),dtype=np.float32)
    rgb=color[h//4:max(h//4+1,3*h//4)]
    red,green,blue=np.moveaxis(rgb,2,0)
    lum=np.median((green+blue)/2,axis=0)
    cyan=np.median(blue-red,axis=0)
    # A pause veil darkens the filled bar and its separators together. Use
    # the left, fully charged cells to normalize this common dimming before
    # measuring the front. Keep the regular spacing and digit checks below:
    # a dark background or a cyan effect must not become a meter reading.
    head=slice(0,min(w,round(2.05*base_pitch)))
    reference=float(np.percentile(lum[head],68))
    if 58<=reference<146:
        wanted=(lum[head]>=.82*reference)&(cyan[head]>=max(28.,.50*reference))
        hits=np.flatnonzero(wanted)
        if len(hits)>=.90*base_pitch and hits[0]<=.30*base_pitch:
            gain=202./reference
            lum=lum*gain
            cyan=cyan*gain
    filled=np.flatnonzero((lum>=140)&(cyan>=36))
    if not len(filled) or filled[0]>max(6,base_pitch*.31):
        return None
    first=int(filled[0])
    bright=float(np.percentile(lum[first:min(first+round(base_pitch*2),w)],68))
    if bright<146:
        return None
    edges=[]
    for ratio in (.69,.73,.77):
        level=max(126.,bright*ratio)
        hits=np.flatnonzero((lum>=level)&(cyan>=33))
        if not len(hits) or hits[0]>first+3:
            continue
        quit=np.flatnonzero(np.diff(hits)>max(4,round(base_pitch*.29)))
        end=int(hits[quit[0]] if len(quit) else hits[-1])
        if end-first<base_pitch*2.5:
            continue
        # Interpolate the core-to-background transition, not the diffuse glow.
        slope=float(lum[end]-lum[end+1]) if end+1<w else 0.
        frac=max(0.,min(1.,float((lum[end]-level)/slope))) if slope>0 else 0.
        edges.append(end+frac)
    if len(edges)<2 or max(edges)-min(edges)>max(3.5,base_pitch*.16):
        return None
    front=float(np.median(edges))
    n=int(front)-3
    if n<6:
        return None
    valleys,info=find_peaks(-lum[:n],prominence=13.,distance=max(3,round(base_pitch*.18)))
    keep=(valleys>=first+base_pitch*.59)
    valleys,valence=valleys[keep],info['prominences'][keep]
    if len(valleys)<3:
        return None
    # Pick a regularly spaced sequence, allowing washed-out separators to be
    # skipped. Left-edge anchoring prevents a dark spot in the glow from
    # being counted as a new cost unit.
    best=None
    for step in np.linspace(.84*base_pitch,1.16*base_pitch,41):
        for origin in np.arange(first-5.,first+1.,1.):
            units=np.rint((valleys-origin)/step)
            error=np.abs(valleys-(origin+units*step))
            ok=(units>=1)&(units<=10)&(error<=max(1.9,step*.065))
            if ok.sum()<3:
                continue
            if len(set(units[ok]))!=ok.sum():
                continue
            count=int(ok.sum())
            if count<.56*min(10,int((front-origin)/step)):
                continue
            score=count+.008*float(np.minimum(valence[ok],80).sum())-.22*float(error[ok].mean())
            if best is None or score>best[0]:
                best=(score,units[ok],valleys[ok])
    if best is None:
        return None
    _,units,points=best
    pitch,origin=np.polyfit(units,points,1)
    if not .84*base_pitch<=pitch<=1.16*base_pitch or not -6.<=origin<=first+1.:
        return None
    if max(abs(points-(origin+units*pitch)))>2.3:
        return None
    return min(cap,max(0.,(front-origin)/pitch))


def confirmed_slash_cost(value,digit,raw,im,cfg,tess):
    if value is None:
        return None
    cap=meter_capacity(cfg)
    if digit is not None and digit-.09<=value<=digit+1.13:
        # The digit ticks slightly after the glow changes. Keep the estimate
        # below the next integer when the fill only just reaches a slash.
        value=max(digit,min(digit+.99,value))
        return round(min(cap,value),2)
    if digit is None and raw is not None and abs(raw-value)<=.5:
        return round(value,2)
    # When the number disagrees, read the white glyph separately. Do not
    # snap to an integer from the rough fill ratio.
    if digit is not None:
        alt=white_cost_digit(crop(im,cfg['cost_digit_roi']),tess)
        if alt is not None and alt-.09<=value<=alt+1.13:
            return round(min(cap,max(alt,min(alt+.99,value))),2)
    return None


def read_cost_before(im,cfg,tess,digit=_COST_UNKNOWN,raw=_COST_UNKNOWN):
    """Read available cost, not the price of the skill. None means unreadable."""
    if digit is _COST_UNKNOWN:
        digit=ocr(crop(im,cfg['cost_digit_roi']),True,tess)
    if raw is _COST_UNKNOWN:
        raw=bar_estimate(im,cfg)
    if (debt:=debt_balance(im,cfg)) is not None:
        return debt if has_minus_sign(im,cfg['cost_digit_roi']) else None
    measured=slash_meter_geometry(im,cfg)
    confirmed=confirmed_slash_cost(measured,digit,raw,im,cfg,tess)
    if confirmed is not None and confirmed<=10.1:
        return confirmed
    cap=meter_capacity(cfg)
    if cap>10 and (digit is None or digit>=9 or (raw is not None and raw>=9.70)):
        readings=[extended_meter_front(im,cfg,v) for v in (96,110)]
        if all(v is not None for v in readings) and abs(readings[0]-readings[1])<=.18:
            value=readings[1]
            # Geometry is the primary reading; the ten and eleven badges
            # cannot tell whether a partially filled extra unit is present.
            if digit is None or digit>=9 or (raw is not None and raw>10 and abs(raw-value)<=.22):
                if cap==11 and value>=10.82:
                    if digit==11:
                        return 11.
                    x,y,w,h=cfg['cost_digit_roi']
                    left=max(0,x-3)
                    box=(left,y,min(im.width-left,w+6),h)
                    if ocr(crop(im,box),True,tess,wide_digit=True)==11:
                        return 11.
                if confirmed is None or abs(confirmed-value)<=.20:
                    return value
    if confirmed is not None:
        return confirmed
    # The legacy 10-cell reader is still the fallback for ordinary fills.
    cap=min(cap,float(cfg['bar_segment_count']))
    familiar=calibrated_cost(raw,digit,cap)
    high= [meter_front(im,cfg,t) for t in (96,110)]
    if all(v is not None for v in high) and (abs(high[0]-high[1])<=.30 or
        (abs(high[0]-high[1])<=.37 and calibrated_cost(high[1],digit,cap) is not None)):
        value=high[1]  # Ignore the faint glow beyond the charged portion.
        anchored=calibrated_cost(value,digit,cap)
        if anchored is not None:
            return anchored
        # If the meter just crossed into the next segment the whole digit
        # can briefly lag. And some compressed digits are misread altogether.
        if (raw is not None and (abs(raw-value)<=.46 or
            (digit is not None and digit-.23<=value<=digit+1.22))):
            if digit==cap and value>=cap-.35:
                return float(cap)
            return round(value,2)
        if value>=.50 and abs(high[0]-high[1])<=.22:
            alt=white_cost_digit(crop(im,cfg['cost_digit_roi']),tess)
            checked=calibrated_cost(value,alt,cap)
            if checked is not None:
                return checked
    mid=[meter_front(im,cfg,t) for t in (61,78)]
    if all(v is not None for v in mid) and abs(mid[0]-mid[1])<=.23:
        low=calibrated_cost(mid[1],digit,cap)
        if low is not None and mid[1]>=.14:
            return low
    if digit==cap and raw is not None and raw>=cap-.65:
        return float(cap)
    # A zero with no bright portion is legitimate, but a completely absent
    # digit and bar is not a zero. Preserve corroborated legacy readings.
    return familiar


def sigmoid_free_feature(im):
    x = np.asarray(im.convert('L').resize((40,40), RESAMPLE),dtype=np.float32)
    x -= x.mean()
    norm = np.linalg.norm(x)
    return x/norm if norm > 82 else np.zeros_like(x)


def portrait_features(im,cfg):
    return [sigmoid_free_feature(crop(im,r)) for r in cfg['portrait_rois']]


# Keep queue turnover separate from portrait identity. For identifying a
# student, ignore card frames and compare the central artwork at several
# offsets: targeting can lift a card and change the glow/brightness.
_ICON_OFFSETS=[(x,y) for y in (0,-6,6,-12,12) for x in (0,-4,4)]


def icon_feature(im):
    arr=np.asarray(im.convert('RGB').resize((48,56),RESAMPLE),dtype=np.float32)
    gray=arr @ np.array([.299,.587,.114],dtype=np.float32)
    chroma=arr / (arr.sum(axis=2,keepdims=True)+12.)
    structures=[]
    colors=[]
    for dx,dy in _ICON_OFFSETS:
        area=np.s_[16+dy:40+dy,9+dx:39+dx]
        raw=gray[area].reshape(-1).copy()
        raw-=raw.mean()
        norm=np.linalg.norm(raw)
        structures.append(raw/norm if norm>=60 else np.zeros_like(raw))
        colors.append(chroma[area].reshape(-1))
    core=chroma[16:40,9:39]
    gray_level=float(np.abs(core-core.mean(axis=2,keepdims=True)).mean())
    return np.stack(structures),np.stack(colors),gray,gray_level


def aligned_gray_score(a,b):
    """Require two textured face regions to agree under the same shift/scale.

    A single patch can match two different students' eyes/hair. Joining the
    scores at one common alignment keeps the grayscale path conservative.
    """
    best=-1.
    height,width,spacing=18,24,14
    for reference,target in ((a,b),(b,a)):
        patches={}
        for mid in (16,20,24,28,30,34,38,42):
            patch=reference[mid-height//2:mid+height//2,12:12+width].copy()
            patch-=patch.mean()
            length=np.linalg.norm(patch)
            if length>=75:
                patches[mid]=patch/length
        if not patches:
            continue
        # Batch the face zones so FFT computes the target transform only once.
        kernels=np.stack([patch[::-1,::-1] for patch in patches.values()])
        for factor in (1.,.90,1.10):
            frame=zoom(target,factor,order=1) if factor!=1. else target
            totals=lambda src: np.pad(src,((1,0),(1,0))).cumsum(axis=0).cumsum(axis=1)
            first,second=totals(frame),totals(frame*frame)
            def window_sum(z):
                return z[height:,width:]-z[:-height,width:]-z[height:,:-width]+z[:-height,:-width]
            var=np.maximum(window_sum(second)-window_sum(first)**2/(height*width),1.)
            denom=np.sqrt(var)
            convolutions=fftconvolve(frame[None,:,:],kernels,mode='valid',axes=(-2,-1))
            confidence=dict(zip(patches,np.where(var>=75**2,convolutions/denom,-1.)))
            if var.shape[0]<=spacing:
                continue
            y,x=np.ogrid[:var.shape[0]-spacing,:var.shape[1]]
            for mid in (16,20,24,28):
                if mid not in confidence or mid+spacing not in confidence:
                    continue
                first_score=confidence[mid][:-spacing]
                second_score=confidence[mid+spacing][spacing:]
                dy=np.abs(y+height//2-mid*factor)
                dx=np.abs(x+width//2-24*factor)
                valid=(dy<=22)&(dx<=8)
                joined=.70*np.minimum(first_score,second_score)+.30*np.maximum(first_score,second_score)
                best=max(best,float(np.where(valid,joined-.001*dy,-1).max()))
    return best


def gray_bridge(a,b):
    """Recognize both fully muted and partially desaturated HUD portraits."""
    low,high=sorted((a[3],b[3]))
    return low<.012 or high<.023 or (low<=.038 and low<=.63*high)


def icon_similarity(a,b,allow_gray=True,gray_score=None):
    def scores(x,y):
        structure=np.einsum('ij,j->i',x[0],y[0][0])
        differences=np.abs(x[1]-y[1][0]).mean(axis=1)
        return np.where(differences>.076,-1,structure-2.5*differences)
    base=float(max(scores(a,b).max(),scores(b,a).max()))
    # Do not relax color matching between two clearly colored portraits.
    if allow_gray and gray_bridge(a,b):
        gray=(gray_score or aligned_gray_score)(a[2],b[2])
        if gray>=.94:
            return max(base,min(.95,.85+1.5*(gray-.94)))
        if gray>=.925 or base>=.82:
            # With desaturated views the direct score can be high because
            # just the shared central patch matches. It can't establish a
            # name on its own, but it may inform a review suggestion.
            return min(.80,max(base,.76))
    return base


def raised_card(im,rois):
    """Find the lifted EX card using its upper rim and the red Cancel strip."""
    slots=[]
    for i,(x,y,w,h) in enumerate(rois):
        if min(w,h)<16 or y<round(1.0*h):
            continue
        band=crop(im,(x,y+round(h*.77),w,max(3,round(h*.17))))
        rgb=np.asarray(band.convert('RGB'),dtype=np.int16)
        r,g,b=rgb[:,:,0],rgb[:,:,1],rgb[:,:,2]
        if ((r>125)&(r>g+60)&(r>b+55)).mean()<.72:
            continue
        rim=crop(im,(x+round(w*.30),y-round(h*.99),max(4,round(w*.60)),max(3,round(h*.26))))
        grad=np.abs(np.diff(np.asarray(rim.convert('L'),dtype=np.int16),axis=0))
        if ((grad>25).mean(axis=1)>.72).any():
            slots.append(i)
    return slots[0] if len(slots)==1 else None


def cancel_strip_slot(im,rois):
    """The selected card's red bottom strip remains visible through many pause veils."""
    slots=[]
    for i,(x,y,w,h) in enumerate(rois):
        if min(w,h)<16 or y+round(h*.98)>im.height:
            continue
        band=crop(im,(x,y+round(h*.77),w,max(3,round(h*.17))))
        rgb=np.asarray(band.convert('RGB'),dtype=np.int16)
        r,g,b=rgb.transpose(2,0,1)
        mask=(r>65)&(r-g>np.maximum(26,.43*r))&(r-b>np.maximum(22,.42*r))
        if mask.mean()>=.71:
            slots.append(i)
    return slots[0] if len(slots)==1 else None


def selected_cast_views(before,first,posts,history,cfg,known_slot=None,previous_cast=-math.inf):
    """Only identify an already-paid cast; never create a cast from a selection.

    The card often lowers and becomes gray at payment, but stays in the slot
    during its animation. Require one sustained pre-cast Cancel strip to
    close, not an old selection or an immediate conflicting slot.
    """
    frame=1/cfg['sample_fps']
    at=first[0]
    rois=cfg['portrait_rois']
    # Use only nearby pre-payment views; a rapid second cast cannot inherit
    # an old strip unless it itself was held immediately before this debit.
    sources={p[0]:p for p in history if at-min(.22,4.25*frame)<=p[0]<at}
    sources[before[0]]=before
    prior=sorted(sources.values(),key=lambda p:p[0],reverse=True)
    prior=[p for p in prior if p[2] is not None and before[2] is not None and
           (abs(p[2]-before[2])<=.55 or same_visible_meter_plateau(p,before,cfg))]
    if not prior or at-prior[0][0]>1.55*frame:
        return None
    slot=cancel_strip_slot(prior[0][1],rois)
    if slot is None or known_slot not in (None,slot):
        return None
    view_samples=[]
    for p in prior:
        if (view_samples and view_samples[-1][0]-p[0]>1.55*frame) or cancel_strip_slot(p[1],rois)!=slot:
            break
        view_samples.append(p)
    if len(view_samples)<2:
        return None
    later=[p for p in posts if p[0]-at<=.15+frame/2 and p[2] is not None and
           first[2] is not None and abs(p[2]-first[2])<=.6]
    if len(later)<2 or any(cancel_strip_slot(p[1],rois)==slot for p in later[:3]):
        return None
    roi=rois[slot]
    usable=[]
    for p in view_samples:
        image=p[1]
        views=card_views(image,roi,True)
        if has_portrait(card_preview(image,roi,True),views):
            usable.append(p)
    if not usable:
        return None
    # A short pause can cover most of the still-held portrait. Follow the
    # same ribbon back to a cleaner view, never across a previous payment.
    # A missed stripe is tolerated briefly only before it resumes in place.
    older=[]
    gap=0
    anchor=view_samples[-1][0]
    for p in sorted(history,key=lambda v:v[0],reverse=True):
        if not max(at-.91,previous_cast+.17)<=p[0]<anchor:
            continue
        seen=cancel_strip_slot(p[1],rois)
        if seen not in (None,slot):
            break
        if seen is None:
            gap+=1
            if gap>3:
                break
            continue
        gap=0
        if p[2] is None or abs(p[2]-before[2])>.73:
            if not same_visible_meter_plateau(p,before,cfg):
                break
        views=card_views(p[1],roi,True)
        if has_portrait(card_preview(p[1],roi,True),views):
            older.append((portrait_quality(views[0]),p))
    usable.extend(p for _,p in sorted(older,key=lambda item:item[0],reverse=True)[:2])
    return slot,usable


def moving_cancel_strip_slot(im,rois):
    """Find a red Cancel ribbon as it moves vertically with a selected card."""
    slots=[]
    for index,(x,y,w,h) in enumerate(rois):
        top=y+round(.68*h)
        bottom=y+round(.98*h)
        if min(w,h)<16 or bottom>im.height:
            continue
        rgb=np.asarray(crop(im,(x,top,w,bottom-top)).convert('RGB'),dtype=np.int16)
        r,g,b=rgb.transpose(2,0,1)
        red=(r>65)&(r-g>np.maximum(26,.43*r))&(r-b>np.maximum(22,.42*r))
        wide=red.mean(axis=1)>=.72
        if len(wide)>=3 and np.convolve(wide,np.ones(3,dtype=int),'valid').max()==3:
            slots.append(index)
    return slots[0] if len(slots)==1 else None


def paid_selection_views(before,first,posts,history,cfg,known_slot=None,previous_cast=-math.inf):
    """Connect a spend to its card when the Cancel ribbon outlasts payment.

    Match a single ribbon on consecutive samples close to the debit, then
    require it to close at the same paid meter level. Do not follow a ribbon
    into another spend. Prefer pre-payment artwork, plus at most two views
    of the same still-held card, never from after the ribbon disappears.
    """
    period=1/cfg['sample_fps']
    at=first[0]
    if before[2] is None or first[2] is None:
        return None
    rois=cfg['portrait_rois']
    prior=[]
    oldest=max(at-.42,previous_cast+max(.16,3*period))
    for sample in reversed(history):
        if sample[0]>before[0] or sample[0]<oldest:
            continue
        if prior and prior[-1][0]-sample[0]>1.55*period:
            break
        prior.append(sample)
    if not prior or prior[0][0]!=before[0]:
        return None
    tail=[]
    for sample in posts:
        if (sample[0]-at>.42+period/2 or sample[2] is None or
            abs(sample[2]-first[2])>.62 or
            (tail and sample[0]-tail[-1][0]>1.55*period)):
            break
        tail.append(sample)
    if len(tail)<4:
        return None
    slot_of=lambda p: moving_cancel_strip_slot(p[1],rois)
    post_slots=[slot_of(p) for p in tail]
    runs=[j for j,v in enumerate(post_slots[:-1]) if v is not None and post_slots[j+1]==v]
    if not runs:
        return None
    j=runs[0]
    slot=post_slots[j]
    if (tail[j][0]-at>.135+period/2 or known_slot not in (None,slot) or
            any(v is not None and v!=slot for v in post_slots)):
        return None
    end=j+2
    while end<len(tail) and post_slots[end]==slot:
        end+=1
    if len(tail)-end<2 or any(v is not None for v in post_slots[end:]):
        return None
    pre_slots=[slot_of(p) for p in prior]
    if any(v is not None and v!=slot for v in pre_slots[:3]):
        return None
    roi=rois[slot]
    # A strong pre-payment marker or previously identified slot provides an
    # independent anchor. Otherwise verify the same face was already in this
    # slot before payment, not a card selected just after it.
    ramp=[(p[0],edge) for p in reversed(prior[:4]) if (edge:=upper_card_edge(p[1],roi)) is not None]
    # The selection flash may turn a white portrait dark at payment.
    # A continuous upright rise immediately before that same ribbon is
    # independent evidence for pairing despite the large shade change.
    lifting=(len(ramp)>=3 and ramp[-1][0]==before[0] and
             ramp[-1][1]<=roi[1]-.66*roi[3] and
             ramp[0][1]-ramp[-1][1]>=max(5,.13*roi[3]) and
             all(b[0]-a[0]<=1.55*period and b[1]<=a[1]+1 for a,b in zip(ramp,ramp[1:])))
    anchored=lifting or slot in pre_slots[:3]
    if known_slot is None and not anchored:
        pre=hand_views(before[1],rois)[slot]
        post=hand_views(tail[j][1],rois)[slot]
        if max(float((a*b).sum()) for a in pre for b in post)<.68:
            return None
    usable=[]
    for index,p in enumerate(prior):
        # Stop if a previous paid edge is visible in this history. An
        # isolated raw shade dip is allowed when the measured front agrees.
        if p[2] is None:
            break
        if index>0 and p[2]>before[2]+.62 and strict_front_fell(p,before,cfg):
            break
        if pre_slots[index] not in (None,slot):
            break
        rim=upper_card_edge(p[1],roi) if lifting else None
        raised=(pre_slots[index]==slot or raised_card(p[1],rois)==slot or
                (rim is not None and rim<roi[1]-.62*roi[3]))
        views=card_views(p[1],roi,raised)
        if has_portrait(card_preview(p[1],roi,raised),views):
            usable.append((p,raised))
        elif usable:
            break
    if not usable:
        return None
    usable=usable[:7]
    if anchored:
        # Only sample within the very same visible ribbon run, with no
        # other payment; never learn a replacement card after the closure.
        linked=[]
        pre_shapes=[icon_feature(view)[2] for (_,im,_),raised in usable[:2]
                    for view in card_views(im,roi,raised)]
        for p in [p for p in tail[j:end] if p[0]-at<=.17+period/2][-2:]:
            views=card_views(p[1],roi,True)
            if not has_portrait(card_preview(p[1],roi,True),views):
                continue
            def shape_score(images):
                shapes=[icon_feature(v)[2] for v in images]
                return max(aligned_gray_score(a,b) for a in pre_shapes for b in shapes)
            winner=shape_score(views)
            if winner<.90:
                continue
            others=max((shape_score(card_views(p[1],other,False)) for i,other in enumerate(rois) if i!=slot),
                       default=-1.)
            if winner-others>=.12:
                linked.append((p,True))
        usable.extend(linked)
    return slot,usable


def upper_card_edge(im,roi):
    """Upper rim row of a moving card, or None for a soft/background edge."""
    x,y,w,h=roi
    if min(w,h)<16 or y<1.1*h:
        return None
    top=y-round(h*1.06)
    rim=crop(im,(x+round(w*.30),top,round(w*.60),round(h*.62)))
    gray=np.asarray(rim.convert('L'),dtype=np.int16)
    cov=(np.abs(np.diff(gray,axis=0))>23).mean(axis=1)
    hits=np.flatnonzero(cov>=.73)
    return top+int(hits[0]) if len(hits) else None


def descending_paid_card(before,first,posts,history,cfg,known_slot=None,previous_cast=-math.inf):
    """A fast cast can have a visibly lifted card without a complete ribbon.

    Require the same raised rim on both sides of the paid edge, then follow
    its downward movement at that paid balance. A later card starting to
    rise, a static border, and the last cast's card cannot qualify.
    """
    rois=cfg['portrait_rois']
    period=1/cfg['sample_fps']
    at=first[0]
    if before[2] is None or first[2] is None or at-before[0]>1.55*period:
        return None
    tracked=[]
    for slot,roi in enumerate(rois):
        x,y,w,h=roi
        first_rim=upper_card_edge(first[1],roi)
        pre_rim=upper_card_edge(before[1],roi)
        if (first_rim is None or pre_rim is None or pre_rim>y-.66*h or
                abs(first_rim-pre_rim)>max(3,.11*h)):
            continue
        trace=[first_rim]
        for p in posts[1:]:
            if p[0]-at>.32+period/2 or p[2] is None or abs(p[2]-first[2])>.62:
                break
            e=upper_card_edge(p[1],roi)
            if e is not None:
                trace.append(e)
        if (len(trace)>=4 and trace[-1]-trace[0]>=max(6,.16*h) and
                all(right>=left-2 for left,right in zip(trace,trace[1:]))):
            tracked.append(slot)
    if len(tracked)!=1 or known_slot not in (None,tracked[0]):
        return None
    slot=tracked[0]
    roi=rois[slot]
    # Stop at an empty slot or at the previous spend. Older neutral art can
    # be clearer, but must be the card we saw rise immediately before payment.
    lo=max(at-.32,previous_cast+max(.18,3*period))
    samples=[before,*[p for p in reversed(history) if lo<=p[0]<before[0]]]
    usable=[]
    for p in samples:
        edge=upper_card_edge(p[1],roi)
        raised=edge is not None and edge<roi[1]-.63*roi[3]
        views=card_views(p[1],roi,raised)
        if not has_portrait(card_preview(p[1],roi,raised),views):
            break
        if p[2] is None or (p[2]>before[2]+.62 and strict_front_fell(p,before,cfg)):
            break
        usable.append((p,raised))
    return (slot,usable) if usable else None


def outlined_payment_views(before,first,posts,history,cfg,previous_cast):
    """Recover a paid portrait from a distinct targeting or card motion cue."""
    at,_,balance=first
    period=1/cfg['sample_fps']
    rois=cfg['portrait_rois']
    if balance is None or before[2] is None:
        return None
    pre=[p for p in history if max(at-.29,previous_cast+.16)<=p[0]<at]
    if not pre or pre[-1][0]!=before[0]:
        return None
    post=[p for p in posts if p[0]-at<=.30 and p[2] is not None and abs(p[2]-balance)<=.48]
    if len(post)<3 or len(pre)<3:
        return None

    def light(im,roi):
        x,y,w,h=roi
        return float(np.asarray(crop(im,(x+round(.13*w),y+round(.06*h),
                          round(.76*w),round(.66*h))).convert('L')).mean())
    pre_light=np.array([[light(p[1],r) for r in rois] for p in pre[-3:]])
    post_light=np.array([[light(p[1],r) for r in rois] for p in post[:3]])

    def soft_ribbon(im,roi):
        x,y,w,h=roi
        band=np.asarray(crop(im,(x,y+round(.68*h),w,max(3,round(.30*h)))).convert('RGB'),dtype=np.int16)
        r,g,b=band.transpose(2,0,1)
        coverage=((r>75)&(r-g>.24*r)&(r-b>.22*r)).mean(axis=1)
        return len(coverage)>=3 and np.convolve((coverage>=.67),np.ones(3,dtype=int),'valid').max()==3

    cues=[]
    for slot,roi in enumerate(rois):
        other=[i for i in range(len(rois)) if i!=slot]
        # Closing a targeting overlay makes *both* other cards much brighter.
        # The selected portrait was already bright and does not brighten too.
        spotlight=(len(other)>=2 and np.all(pre_light[:,slot]>155) and
                   np.all(pre_light[:,other]<115) and
                   np.all(post_light[:,other]-pre_light[:,other]>44) and
                   np.all(np.abs(post_light[:,slot]-pre_light[:,slot])<23))
        # A faint translucent Cancel ribbon on a newly arriving card is
        # still distinctive when two consecutive frames agree on its slot.
        soft=[p for p in pre[-4:] if soft_ribbon(p[1],roi)]
        faint=(len(soft)>=2 and soft[-1][0]-soft[-2][0]<=1.55*period and
               at-soft[-1][0]<=2.55*period and
               not any(soft_ribbon(p[1],rois[j]) for p in pre[-3:] for j in other) and
               not any(soft_ribbon(p[1],roi) for p in post[:3]))
        edges=[upper_card_edge(p[1],roi) for p in pre[-4:]]
        paid_edges=[upper_card_edge(p[1],roi) for p in post]
        y,h=roi[1],roi[3]
        # A fresh rim that was already lifted before payment, then remains
        # at that same height for three paid views, survives a fast pause.
        held=(edges[-1] is not None and edges[-2] is not None and edges[-1]<=y-.74*h and
              abs(edges[-2]-edges[-1])<=2 and any(e is None for e in edges[:-2]) and
              all(e is not None and abs(e-edges[-1])<=3 for e in paid_edges[:3]) and
              all(upper_card_edge(p[1],rois[j]) is None for p in [*pre[-2:],*post[:3]] for j in other))
        # Some animations pull the used card sharply upwards AFTER payment.
        # Only accept a three-frame rise that ends in loss of the rim.
        sweep=[e for e in paid_edges if e is not None]
        lifted_out=(len(sweep)>=3 and all(e is None for e in edges[-2:]) and
                    sweep[0]-sweep[-1]>=max(8,.21*h) and
                    all(v-u<=2 for u,v in zip(sweep,sweep[1:])) and
                    paid_edges[-1] is None and
                    all(upper_card_edge(p[1],rois[j]) is None for p in post[:5] for j in other))
        if spotlight or faint or held or lifted_out:
            flag=lambda p: held and upper_card_edge(p[1],roi) is not None
            evidence=[(p,flag(p)) for p in reversed(pre)
                      if has_portrait(card_preview(p[1],roi,flag(p)),card_views(p[1],roi,flag(p)))]
            if evidence:
                cues.append((slot,evidence[:4]))
    return cues[0] if len(cues)==1 else None


def stable_prior_artwork(anchor,history,at,cfg,slot,previous_cast):
    """Add clear, same-slot portraits before a known card's payment."""
    rois=cfg['portrait_rois']
    roi=rois[slot]
    im=anchor[1]
    held=hand_views(im,rois)[slot]
    earliest=max(at-.29,previous_cast+.16)
    result=[]
    for p in reversed(history):
        if not earliest<=p[0]<anchor[0] or p[2] is None:
            continue
        frame=p[1]
        hands=hand_views(frame,rois)
        scores=[max(float((a*b).sum()) for a in held for b in group) for group in hands]
        if scores[slot]<.83 or scores[slot]-max((score for i,score in enumerate(scores) if i!=slot),default=0)<.09:
            break
        raised=slot==raised_card(frame,rois) or slot==moving_cancel_strip_slot(frame,rois)
        views=card_views(frame,roi,raised)
        if not has_portrait(card_preview(frame,roi,raised),views):
            break
        result.append((p,raised))
        if len(result)>=3:
            break
    return result


class SelectedPortraitTrack:
    """Keep one sharp frame of a continuously selected card through a pause."""
    def __init__(self):
        self.slot=None
        self.last=self.checked=-math.inf
        self.best=None
        self.n=0

    def update(self,sample,rois):
        at,image,_=sample
        slot=cancel_strip_slot(image,rois)
        if slot is None:
            slot=raised_card(image,rois)
        if at-self.last>.32 or (slot is not None and slot!=self.slot):
            self.slot=slot
            self.best=None
            self.n=0
            self.checked=-math.inf
        if slot is None:
            return None
        self.last=at
        if at-self.checked>=.075:
            self.checked=at
            view=card_views(image,rois[slot],True)[0]
            if not portrait_occluded(view):
                quality=portrait_quality(view)
                if quality>=19:
                    chroma=icon_feature(view)[3]
                    if chroma>=.022:
                        self.n+=1
                        rank=min(chroma,.042)*1100+quality*.44
                        if self.best is None or rank>=self.best[0]:
                            self.best=(rank,sample)
        if self.n>=2 and self.best is not None and at-self.best[1][0]<=10:
            return slot,self.best[1]
        return None


def card_preview(im,roi,raised):
    """Show the badge, portrait and card border; recognition uses the face crop."""
    x,y,w,h=roi
    left=max(0,x-round(.34*w))
    top=max(0,y-round(h*(1.34 if raised else .43)))
    right=min(im.width,x+w+round(w*.49))
    bottom=min(im.height,y+h+round(h*.24))
    return im.crop((left,top,right,bottom))


def card_views(im,roi,raised):
    unshifted=crop(im,roi)
    x,y,w,h=roi
    if not raised:
        # The strip can be lower during the card's entrance animation.
        # This only proposes an additional portrait crop, not a casting slot.
        band=crop(im,(x,y+round(h*.70),w,max(4,round(h*.49))))
        rgb=np.asarray(band.convert('RGB'),dtype=np.int16)
        red,green,blue=rgb.transpose(2,0,1)
        streak=((red>125)&(red>green+60)&(red>blue+55)).mean(axis=1)>=.59
        if len(streak)<4 or not np.convolve(streak.astype(int),np.ones(4,dtype=int),'valid').max()==4:
            return (unshifted,)
        lifted=crop(im,(x+round(w*.18),max(0,y-round(h*.33)),w,h))
        return unshifted,lifted
    # The lifted card scales the same, but its face moves up along
    # the slanted card edge. Retain the old crop for saved v0.5 labels.
    lifted=crop(im,(x+round(w*.18),max(0,y-round(h*.43)),w,h))
    return lifted,unshifted


def portrait_ranking(views,templates,gray_score=None):
    if not views:
        return []
    def rank(allow_gray):
        results={}
        for meta,t in templates:
            key=meta['student']
            results[key]=max(results.get(key,-1),max(icon_similarity(feat,t,allow_gray,gray_score) for feat in views))
        return sorted(results.items(),key=lambda x:x[1],reverse=True)
    primary=rank(False)
    if primary and primary[0][1]>=.84 and not any(
            gray_bridge(f,t) for f in views for _,t in templates):
        if len(primary)==1 or primary[0][1]-primary[1][1]>=.08:
            return primary
    return rank(True)


def portrait_decision(ranking,cfg):
    """Strong matches are assigned; weaker matches are only review options."""
    if not ranking:
        return '',()
    name,score=ranking[0]
    margin=score-ranking[1][1] if len(ranking)>1 else 1.
    if score>=max(.82,cfg['portrait_match_min']) and margin>=max(.07,cfg['portrait_match_margin']):
        return name,()
    if score>=.73 or (len(ranking)>1 and score>=.60 and margin>=.14):
        options=[name]
        if len(ranking)>1 and ranking[1][1]>=.67 and margin<.10:
            options.append(ranking[1][0])
        return '',tuple(options)
    return '',()


def _gray_shortlist(views,references,take=6):
    # Rank vertically/horizontally shifted central structure first. Refine
    # only a few promising pairs per *student*, never prune runner-up names.
    best=[]
    for _,template in references:
        for view in views:
            a,b=view[0],template[0]
            coarse=max(float(np.einsum('ij,j->i',a,b[0]).max()),
                       float(np.einsum('ij,j->i',b,a[0]).max()))
            best.append((coarse,view,template))
    best.sort(key=lambda candidate:candidate[0],reverse=True)
    return best[:take]


def grayscale_portrait_ranking(views,templates,gray_score=None):
    """Compare local shading/shape in both colored and muted artwork."""
    if not views or not templates:
        return []
    scorer=gray_score or aligned_gray_score
    by_name={}
    for item,feature in templates:
        by_name.setdefault(item['student'],[]).append((item,feature))
    results=[]
    for name,items in by_name.items():
        preferred=[(m,t) for m,t in items if m.get('gray_reference')]
        reference=preferred or items
        shortlist=_gray_shortlist(views,reference)
        if preferred and all(meta.get('reference_kind')=='gray' for meta,_ in preferred):
            # A clearer gray view leads the comparison without hiding the
            # user's older verified geometry (e.g. raised versus flat).
            fallback=[(meta,feat) for meta,feat in items if not meta.get('gray_reference')]
            shortlist.extend(_gray_shortlist(views,fallback))
        if preferred:
            # Explicitly labeled, distinct art belongs to the same name but
            # must still be considered alongside its preferred base image.
            variants=[(m,t) for m,t in items if m.get('visual_variant')]
            shortlist.extend(_gray_shortlist(views,variants))
        score=max(float(scorer(view[2],template[2])) for _,view,template in shortlist)
        results.append((name,max(0.,min(1.,score))))
    return sorted(results,key=lambda row:(-row[1],row[0]))


class PortraitAssessment(tuple):
    """Keep acceptance and ordinary prompt choices separate from a weak visual guess."""
    def __new__(cls,name,options,score,review,best_guess=None):
        result=super().__new__(cls,(name,options,score,review))
        result.best_guess=best_guess
        return result


STUDENT_AUTO_MATCH_MIN=.90


def format_review_similarity(score):
    # Don't display a below-cutoff match as 90.0% due to rounding.
    if score<STUDENT_AUTO_MATCH_MIN and f'{score:.1%}'=='90.0%':
        return f'{min(score,.8999):.2%}'
    return f'{score:.1%}'


def _portrait_evidence(views,templates,cfg,gray_score=None):
    """Return accepted name, review choices, grayscale score and review flag.

    The 70% threshold is a review floor, not proof of identity. Unverified
    old templates can still produce a strong legacy match but do not get the
    same grayscale acceptance threshold as a verified color reference.
    """
    if not views or not templates:
        return '',(),None,True
    scorer=gray_score or aligned_gray_score
    checked={}
    def score_pair(a,b):
        key=tuple(sorted((id(a),id(b))))
        if key not in checked:
            checked[key]=scorer(a,b)
        return checked[key]
    gray=grayscale_portrait_ranking(views,templates,score_pair)
    # Also test strong alignments against unmarked legacy views for the
    # existing comparison. All remaining pairs still contribute their cheap
    # color-aware structural score; a missed expensive check cannot promote
    # a weak grayscale bridge through the legacy guard.
    names={}
    for item,template in templates:
        names.setdefault(item['student'],[]).append((item,template))
    for references in names.values():
        for _,view,template in _gray_shortlist(views,references,4):
            if gray_bridge(view,template):
                score_pair(view[2],template[2])
    def checked_score(a,b):
        return checked.get(tuple(sorted((id(a),id(b)))),-1.)
    legacy=portrait_ranking(views,templates,checked_score)
    legacy_name,legacy_options=portrait_decision(legacy,cfg)
    first,score=gray[0]
    margin=score-gray[1][1] if len(gray)>1 else 0.
    if score>=STUDENT_AUTO_MATCH_MIN:
        # There is no highest-scoring student if two labels have identical
        # portraits. Treat that as missing identity rather than breaking ties
        # alphabetically or turning a 100% score into a yellow guess.
        tied=tuple(name for name,value in gray if score-value<=1e-6)
        if len(tied)>1:
            return '',tied[:2],score,True
        return first,(),score,False
    if score>=.70 and legacy_name and (legacy_name==first and (len(gray)==1 or margin>=.045)):
        return legacy_name,(),score,False
    if legacy_name:
        # A suboptimal preferred crop can have just the wrong section of a
        # raised card. A different, explicitly named appearance of the *same*
        # portrait may corroborate a strong legacy match, never a new name.
        legacy_refs=names[legacy_name]
        corroborating=max(score_pair(v[2],ref[2]) for _,v,ref in _gray_shortlist(views,legacy_refs,4))
        other=max((value for name,value in gray if name!=legacy_name),default=0.)
        if corroborating>=.70 and corroborating-other>=.07:
            return legacy_name,(),min(1.,corroborating),False
    has_clear_reference=any(item.get('gray_reference') and item.get('reference_kind')!='gray'
                            and item['student']==first for item,_ in templates)
    minimum=max(.87 if has_clear_reference else .91,cfg.get('portrait_match_min',.72))
    strong=score>=minimum and margin>=max(.10,cfg.get('portrait_match_margin',.06))
    # Do not let a grayscale-only fallback overrule a conflicting high-
    # confidence color assignment, especially for different outfit variants.
    if strong and not (legacy_name and legacy_name!=first):
        return first,(),score,False
    options=[]
    if score>=.64:
        options.append(first)
        if len(gray)>1 and gray[1][1]>=.64 and margin<.10:
            options.append(gray[1][0])
    # Keep useful existing suggestions when the grayscale face is mangled;
    # none of these options will be assigned by the application automatically.
    for option in (legacy_name,*legacy_options):
        if option and option not in options and len(options)<2:
            options.append(option)
    return PortraitAssessment('',tuple(options),score,True,(first,score))


def portrait_assessment(views,templates,cfg,gray_score=None):
    """Auto-fill only at 90% similarity; keep weaker matches for inspection."""
    result=_portrait_evidence(views,templates,cfg,gray_score)
    name,options,score,_=result
    if not name or score>=STUDENT_AUTO_MATCH_MIN:
        return result
    return PortraitAssessment('',(name,*options),score,True,(name,score))


def match_views(views,templates,cfg):
    return portrait_assessment(views,templates,cfg)[0]


def match_name(feat,templates,cfg):
    return match_views((feat,),templates,cfg)


def match_card(im,roi,raised,templates,cfg):
    if not templates:
        return ''
    views=card_views(im,roi,raised)
    if not has_portrait(card_preview(im,roi,raised),views):
        return ''
    return match_views(tuple(icon_feature(icon) for icon in views),templates,cfg)


def hand_views(im,rois):
    lifted=raised_card(im,rois)
    return [tuple(sigmoid_free_feature(v) for v in card_views(im,r,i==lifted))
            for i,r in enumerate(rois)]


def hand_presence(old,new):
    """Find each original face anywhere in the current hand."""
    return [max(float((a*b).sum()) for a in variants for other in new for b in other)
            for variants in old]


@dataclass(frozen=True)
class EmptyDeparture:
    slot: int
    before_offsets: tuple[int, ...]
    empty_offsets: tuple[int, ...]


def _uninterrupted(samples, needed):
    start=0
    for j,n in enumerate(samples):
        if j and n!=samples[j-1]+1:
            start=j
        if j-start+1>=needed:
            return tuple(samples[start:j+1])
    return ()


def _until_renewed_spend(samples, fps, cfg, read_meter):
    """Cut before a sustained second debit, not a brightness-only glitch."""
    # Allow the already-confirmed debit to finish its animation first.
    first=max(2,math.ceil(.10*fps))
    compatible={}
    for n,im in samples.items():
        if n<0:
            continue
        readings=tuple(read_meter(im,cfg))
        if (len(readings)==2 and all(isinstance(v,(float,int)) and math.isfinite(v) for v in readings)
                and abs(readings[0]-readings[1])<=.34):
            compatible[n]=sum(readings)/2
    threshold=max(.76,cfg.get('cast_drop_min',.65))
    for n in sorted(compatible):
        if n<first:
            continue
        before=[compatible[k] for k in (n-2,n-1) if k in compatible]
        after=[compatible[k] for k in (n,n+1,n+2) if k in compatible]
        if len(before)<2 or len(after)<2:
            continue
        if (max(before)-min(before)>.27 or max(after)-min(after)>.42):
            continue
        if min(before)-max(after)>=threshold:
            return n
    return max(samples,default=0)+1


def auto_skill_enabled(image):
    # Only the AUTO button below the separate speed toggle, in the
    # normalized game HUD. White/grey is off, saturated gold is on.
    w,h=image.size
    patch=image.crop((round(w*.951),round(h*.925),round(w*.987),round(h*.973)))
    a=np.asarray(patch.convert('RGB'),dtype=np.int16)
    if not a.size:
        return False
    r,g,b=a.transpose(2,0,1)
    return float(((r>165)&(g>125)&(r-b>55)&(g-b>35)).mean())>=.54


def auto_paid_departure(samples,cfg,*,next_debit_offset=None):
    """An already-paid AUTO cast can flash EMPTY for only two samples."""
    fps=cfg['sample_fps']
    if not all(k in samples for k in (-2,-1,0)) or not all(auto_skill_enabled(samples[k][1]) for k in (-2,-1,0)):
        return None
    rois=cfg['portrait_rois']
    hi=min(6,math.floor(.30*fps))
    if next_debit_offset is not None:
        hi=min(hi,next_debit_offset-1)
    pre=[samples[k] for k in (-2,-1)]
    post=[samples[k] for k in range(0,hi+1) if k in samples]
    if len(post)<4 or any(moving_cancel_strip_slot(p[1],rois) is not None for p in (*pre,*post)):
        return None
    def empties(p):
        return tuple(i for i,roi in enumerate(rois) if empty_wordmark(card_preview(p[1],roi,False)))
    if any(empties(p) for p in (*pre,post[0])):
        return None
    found=[empties(p) for p in post]
    marked={slot for hit in found for slot in hit}
    if len(marked)!=1:
        return None
    slot=next(iter(marked))
    hit=next((j for j in range(1,len(found)-1) if found[j]==found[j+1]==(slot,)),None)
    if hit is None or (post[hit+1][0]-post[hit][0])>1.4/fps:
        return None
    if not all(has_portrait(card_preview(p[1],rois[slot],False),card_views(p[1],rois[slot],False)) for p in pre):
        return None
    # Both other cards must remain recognizable across the same two frames.
    for i,roi in enumerate(rois):
        if i==slot:
            continue
        old=icon_feature(crop(pre[-1][1],roi))[2]
        if any(aligned_gray_score(old,icon_feature(crop(post[n][1],roi))[2])<.80
               for n in (hit,hit+1)):
            return None
    return slot,[(p,False) for p in reversed(pre)]


def find_empty_departure(frames, cfg, *, next_debit_offset=None,
                         is_empty=None, read_meter=None, card_is_visible=None):
    """Find one new, sustained EMPTY lane in exact sampled offsets from a paid cast.

    `frames` is {offset_from_debit: PIL_image}, at cfg['sample_fps']; the replay
    caller should not cross its analysis bounds or a previous debit. Supply a
    known next debit as its offset even if the footage is unavailable there.
    Nothing in this routine should turn a slot transition into a cast.
    Optional dependency hooks are for isolated tests.
    """
    fps=cfg['sample_fps']
    if fps<10 or not cfg.get('portrait_rois'):
        return None
    rois=cfg['portrait_rois']
    def defaults_empty(im,roi):
        return empty_wordmark(card_preview(im,roi,False))
    def defaults_visible(im,roi):
        lifted=raised_card(im,rois)==rois.index(roi)
        views=card_views(im,roi,lifted)
        return (has_portrait(card_preview(im,roi,lifted),views)
                and portrait_quality(views[0])>=11)
    check_empty=is_empty or defaults_empty
    check_visible=card_is_visible or defaults_visible
    for_meter=read_meter or (lambda im,cfg: (meter_front(im,cfg,v) for v in (96,110)))
    lo=-max(3,math.floor(.24*fps))
    hi=math.floor(.60*fps)
    if next_debit_offset is not None:
        hi=min(hi,next_debit_offset-max(1,math.ceil(.07*fps)))
    available={n:im for n,im in frames.items() if type(n) is int and lo<=n<=hi}
    if 0 not in available or -1 not in available:
        return None
    stop=_until_renewed_spend(available,fps,cfg,for_meter)
    samples={n:im for n,im in available.items() if n<stop}
    pre=sorted(n for n in samples if n<0)
    if len(pre)<2 or not _uninterrupted(pre,2):
        return None
    post=sorted(n for n in samples if n>=0)
    # Do not reason across a gap in the evidence after payment.
    end=next((j for j,n in enumerate(post) if n!=j),len(post))
    post=post[:end]
    enough=max(2,math.ceil(.105*fps))
    first_post=max(1,math.ceil(.05*fps))
    if len(post)<first_post+enough:
        return None
    empties={n:tuple(i for i,roi in enumerate(rois) if check_empty(samples[n],roi))
             for n in (*pre,*post)}
    # An already-empty lane belongs to an earlier queue transition. A second
    # changing lane is just as ambiguous as two simultaneous EMPTY labels.
    if any(empties[n] for n in pre):
        return None
    observed={i for n in post for i in empties[n]}
    if len(observed)!=1:
        return None
    slot=observed.pop()
    marks=[n for n in post if slot in empties[n]]
    confirmed=_uninterrupted([n for n in marks if n>=first_post],enough)
    if not confirmed:
        return None
    # A second EMPTY burst after a new card appeared means the queue moved
    # again. Missing one wordmark is tolerated; do not bridge a longer gap.
    if any(b-a>=3 for a,b in zip(marks,marks[1:])):
        return None
    visible=tuple(n for n in pre if check_visible(samples[n],rois[slot]))
    if not _uninterrupted(visible,2):
        return None
    return EmptyDeparture(slot,visible[-4:],confirmed)



def cast_card_departure(before,after_frames,cfg,slot=None):
    """Find an old card that is gone, not merely dim, raised, or moved to another slot.

    A slot hint can disambiguate a fast cast only when that portrait is still
    recognizable at the start of the transition and disappears from the hand
    by the end. It never substitutes for observed departure.
    """
    if len(after_frames)<2:
        return None
    rois=cfg['portrait_rois']
    cutoff=cfg['portrait_match_min']
    old=hand_views(before,rois)
    scores=[hand_presence(old,hand_views(after,rois)) for after in after_frames]
    tail=scores[-2:]
    # Avoid counting a different menu, obscured HUD, or entirely replaced hand.
    if not any(all(row[i]>=cutoff for row in tail) for i in range(len(rois))):
        return None
    gone=min(.64,cutoff-.045)
    missing=[i for i in range(len(rois)) if all(row[i]<gone for row in tail)]
    # Borderline matches are neither reliable survivors nor departures.
    # Don't infer a unique disappearance when another slot is ambiguous.
    certain_survivors=[i for i in range(len(rois)) if all(row[i]>=cutoff for row in tail)]
    if len(missing)==1 and len(missing)+len(certain_survivors)==len(rois) and slot in (None,missing[0]):
        return missing[0]
    if slot in missing and len(scores)>=3:
        # A previous cast may already be changing a different card. Our card
        # must make its own clear present-to-absent transition on these frames.
        floor=max(.62,cutoff-.07)
        if max(row[slot] for row in scores[:-2])>=floor and                 max(row[slot] for row in tail)<floor-.09:
            return slot
    return None


def recover_cast_card(before,posts,pre,cfg):
    """Use a clear two-frame interval instead of insisting that the last frames stay clear.

    Later effect flashes can hide otherwise surviving cards. Check that the
    same original portrait does not clearly return after a candidate pair.
    A repeatably raised old card can resolve an otherwise ambiguous pair,
    but only if that portrait is absent and a different card still survives.
    """
    if len(posts)<2:
        return None
    rois=cfg['portrait_rois']
    cutoff=cfg['portrait_match_min']
    gone=min(.64,cutoff-.045)
    live=max(.84,cutoff+.11)
    old=hand_views(before,rois)
    scores=[hand_presence(old,hand_views(frame,rois)) for _,frame,_ in posts]
    lifted=raised_card(before,rois)
    stable_lift=False
    if lifted is not None:
        for _,frame,_ in pre[1:]:
            if raised_card(frame,rois)==lifted:
                prior=hand_views(frame,rois)[lifted]
                if max(float((a*b).sum()) for a in old[lifted] for b in prior)>=cutoff:
                    stable_lift=True
                    break
    unique=set()
    supported_lift=set()
    # A pair must come from the same persistent paid meter level, not a
    # disappearing HUD or an independent second cost drop.
    first_cost=posts[0][2]
    if first_cost is None:
        return None
    for i,(left,right) in enumerate(zip(scores,scores[1:])):
        pair=(posts[i][2],posts[i+1][2])
        if (any(bar is None or abs(bar-first_cost)>.65 for bar in pair)
                or abs(pair[0]-pair[1])>.40):
            continue
        survivors=[j for j in range(len(rois)) if min(left[j],right[j])>=cutoff]
        if not survivors:
            continue
        missing=[j for j in range(len(rois)) if max(left[j],right[j])<gone]
        missing=[j for j in missing if all(later[j]<live for later in scores[i+2:])]
        if len(missing)==1 and len(survivors)==len(rois)-1:
            unique.update(missing)
        elif stable_lift and lifted in missing:
            supported_lift.add(lifted)
    if len(unique)==1:
        return next(iter(unique))
    if not unique and len(supported_lift)==1:
        return next(iter(supported_lift))
    return None


def prior_card_views(before,history,cfg):
    """Give the name resolver a few stable pre-spend hand views of its own."""
    period=1/cfg['sample_fps']
    views=[before]
    for p in reversed(history):
        if p[0]>=before[0]:
            continue
        if (len(views)>=5 or views[-1][0]-p[0]>1.51*period
                or p[2] is None or before[2] is None or abs(p[2]-before[2])>.45):
            break
        views.append(p)
    return views


def recover_cast_from_prior_view(before,posts,history,cfg):
    """A card can lower/turn gray just before the actual meter drop.

    Review two older snapshots of that same visible card rather than allowing
    a final ambiguous pre-frame to hide the identity. The post-spend evidence
    still has to show it gone.
    """
    pre=prior_card_views(before,history,cfg)
    images=[x[1] for x in posts]
    rois=cfg['portrait_rois']
    final_hand=hand_views(before[1],rois)
    still_visible=max(.62,cfg['portrait_match_min']-.075)
    matches=[]
    for i,sample in enumerate(pre[1:],1):
        slot=cast_card_departure(sample[1],images,cfg)
        if slot is None:
            slot=recover_cast_card(sample[1],posts,pre[i:],cfg)
        if slot is not None:
            earlier_hand=hand_views(sample[1],rois)
            # If it is already gone at the nearest pre-spend frame, leave
            # association to card_departed_before_drop, which uses the actual
            # departure edge and refuses to borrow a neighboring spell's card.
            if hand_presence(earlier_hand,final_hand)[slot]>=still_visible:
                matches.append((slot,sample,earlier_hand[slot]))
    if len(matches)<2:
        return None
    slot,sample,appearance=matches[0]
    cutoff=cfg['portrait_match_min']
    if any(other!=slot or max(float((a*b).sum()) for a in appearance for b in views)<cutoff
           for other,_,views in matches[1:]):
        return None
    return slot,sample


def card_departed_before_drop(before,first,posts,history,cfg,previous_cast=-math.inf):
    """Link a clear visual departure that precedes an already confirmed spend.

    A pair of stable old-card views and a pair showing that exact portrait
    absent must both be on the original (higher) meter level. The other
    portraits must survive, and the missing one cannot reappear in the
    surrounding visible samples. Neither a prior cast nor an uncovered cost
    drop gets an identity just from the window being close.
    """
    if not posts or before[2] is None or first[2] is None:
        return None
    sec=first[0]
    period=1/cfg['sample_fps']
    lower=max(sec-.32-period/2,previous_cast+.27)
    high=[]
    for p in reversed(history):
        if p[0]<lower or p[2] is None or abs(p[2]-before[2])>.55:
            break
        if high and high[-1][0]-p[0]>1.51*period:
            break
        high.append(p)
    high.reverse()
    if len(high)<4 or sec-high[-1][0]>1.51*period:
        return None
    rois=cfg['portrait_rois']
    cutoff=cfg['portrait_match_min']
    gone=min(.64,cutoff-.045)
    live=max(.83,cutoff+.10)
    hv=[hand_views(p[1],rois) for p in high]
    paid=[hand_views(frame,rois) for at,frame,bar in posts
          if at-sec<=.17+period/2 and bar is not None and abs(bar-first[2])<=.65]
    if len(paid)<2:
        return None
    candidates=[]
    for k in range(1,len(high)-2):
        # The visual edge must be near this expenditure, not any old hand
        # change somewhere in the buffer.
        if sec-high[k+1][0]>.24+period/2:
            continue
        stable=[max(float((a*b).sum()) for a in hv[k-1][j] for b in variants)
                for j,variants in enumerate(hv[k])]
        if sum(x>=cutoff for x in stable)<len(rois):
            continue
        scores=[hand_presence(hv[k],other) for other in [*hv[k+1:],*paid]]
        gone_slots=[j for j in range(len(rois)) if max(scores[0][j],scores[1][j])<gone]
        if len(gone_slots)!=1:
            continue
        slot=gone_slots[0]
        if any(min(scores[0][j],scores[1][j])<cutoff for j in range(len(rois)) if j!=slot):
            continue
        if any(q[slot]>=live for q in scores[2:]):
            continue
        if not any(all(q[j]>=cutoff for q in scores[-len(paid):][:2])
                   for j in range(len(rois)) if j!=slot):
            continue
        candidates.append((slot,high[k],hv[k][slot],high))
    if not candidates:
        return None
    slot,sample,face,evidence=candidates[-1]
    if any(other!=slot or max(float((a*b).sum()) for a in face for b in vectors)<cutoff
           for other,_,vectors,_ in candidates):
        return None
    return slot,sample,evidence


def locate_card(before, after_frames, cfg, spent, tess):
    a = portrait_features(before,cfg)
    bs = [portrait_features(x,cfg) for x in after_frames]
    cutoff = cfg['portrait_match_min']
    # A queue can shift. Check whether each old face survives in ANY post-cast slot.
    still = [max(float((f*t).sum()) for row in bs for t in row) for f in a]
    removed = [i for i,v in enumerate(still) if v < cutoff]
    if len(removed)==1 and max(still)>=cutoff:
        return removed[0], 'portrait left the card queue'
    # When several portraits change, a unique matching cost badge can propose a
    # slot for review, but only if at least one portrait survived the transition.
    if removed and max(still)>=cutoff and spent is not None:
        badges = dict(zip(removed,ocr_batch([crop(before,cfg['badge_rois'][i]) for i in removed],True,tess)))
        same = [i for i,d in badges.items() if d is not None and abs(float(d)-spent)<.48]
        if len(same)==1:
            return same[0], 'candidate slot from badge; verify'
    return None, 'casting card not distinguishable'


def corr(a,t):
    h,w=t.shape
    if a.shape[0] < h or a.shape[1] < w:
        return None
    t = t - t.mean()
    scale = np.linalg.norm(t)
    if scale < 1e-6:
        return None
    t/=scale
    kernel=np.ones(t.shape,dtype=np.float32)
    s=fftconvolve(a,kernel,mode='valid')
    sq=fftconvolve(a*a,kernel,mode='valid')
    variance=np.maximum(sq-s*s/(h*w),0.)
    denom=np.sqrt(variance)
    num=fftconvolve(a,t[::-1,::-1],mode='valid')
    return np.divide(num,denom,out=np.full_like(num,-1.),where=denom>.035)


def edges(im):
    e=im.convert('L').filter(ImageFilter.FIND_EDGES)
    arr=np.asarray(e,dtype=np.float32).copy()/255
    arr[[0,-1],:] = 0
    arr[:,[0,-1]] = 0
    return arr


def scale_pixel(value,source,target):
    """Map the first and last pixels exactly, on a zero-based grid."""
    if source<=1 or target<=1:
        return 0
    return min(target-1,max(0,round(value*(target-1)/(source-1))))


@dataclass
class CursorModel:
    edge: np.ndarray
    hotspot: tuple
    core: tuple | None = None
    color: np.ndarray | None = None


def make_cursor_template(im,hotspot):
    """Keep appearance checks separate from the normalized edge match."""
    w,h=im.size
    dx,dy=hotspot
    model=CursorModel(edges(im),tuple(hotspot))
    # The common NW-facing pale arrow has a bright interior; use the
    # user's tip to sample it instead of learning the surrounding scene.
    # Non-arrow and dark pointers still use confident edge matches.
    if not (6<=w<=64 and 8<=h<=64 and 0<=dx<w and 0<=dy<h):
        return model
    rgb=np.asarray(im.convert('RGB'),dtype=np.float32)
    scale=min((w-dx)/16,(h-dy)/18)
    for ratio in (1.,.8,1.15):
        points=[(round(dx+x*scale*ratio),round(dy+y*scale*ratio)) for x,y in
                ((2,4),(2,7),(3,10),(2,12),(5,8),(6,10),(8,10),(4,6),(3,8))]
        points=list(dict.fromkeys((px,py) for px,py in points if 0<=px<w and 0<=py<h))
        if len(points)<5:
            continue
        xx,yy=map(np.array,zip(*points))
        values=rgb[yy,xx]
        if (values.min(axis=1)>=145).mean()>=.77:
            model.core=(yy,xx)
            model.color=np.median(values,axis=0)
            break
    return model


def cursor_search_roi(cfg):
    roi=cfg['cursor']['edge_search_roi']
    aw,ah=cfg['analysis_size']
    if tuple(roi)==(0,0,1057,465) and (aw,ah)==(1057,596):
        # v0.6 and earlier shipped this partial-screen search box.
        return 0,0,aw,ah
    return roi


def locate_cursor(im,cfg,cursor):
    if cursor is None:
        return None
    opt=cfg['cursor']
    roi=cursor_search_roi(cfg)
    search=crop(im,roi)
    model=cursor if isinstance(cursor,CursorModel) else None
    shape=model.edge if model else cursor
    field=corr(edges(search),shape)
    if field is None or field.size==0:
        return None
    h,w=shape.shape
    if model and model.core is not None:
        # Reject a scenery match that lacks the expected arrow fill.
        # Compare the winning position to other plausible arrow matches.
        yy,xx=model.core
        rgb=np.asarray(search.convert('RGB'),dtype=np.float32)
        strongest=float(field.max())
        best=None
        rival=.32
        for _ in range(18):
            y,x=np.unravel_index(np.argmax(field),field.shape)
            score=float(field[y,x])
            if score<.32:
                break
            values=rgb[y+yy,x+xx]
            if ((values.min(axis=1)>=145).mean()>=.66 and
                np.abs(np.median(values,axis=0)-model.color).mean()<38):
                if best is None:
                    best=(score,x,y)
                else:
                    rival=score
                    break
            field[max(0,y-h//2):y+h//2+1,max(0,x-w//2):x+w//2+1]=-1
        else:
            # If the shortlist fills up, be conservative about unseen peers.
            rival=max(.32,float(field.max()))
        if best is None:
            return None
        top,x,y=best
        threshold=.40 if opt.get('min_score',.8)==.8 else opt['min_score']
        margin=.065 if opt.get('min_margin',.05)==.05 else opt['min_margin']
        if top<threshold or top-rival<margin or (strongest-top>.08 and top<.56):
            return None
    else:
        y,x=np.unravel_index(np.argmax(field),field.shape)
        score=float(field[y,x])
        field[max(0,y-h//2):y+h//2+1,max(0,x-w//2):x+w//2+1]=-1
        threshold=opt.get('min_score',.80)
        margin=opt.get('min_margin',.05)
        if model and threshold==.80 and margin==.05:
            threshold,margin=.62,.10
        if score<threshold or score-float(field.max())<margin:
            return None
    dx,dy=model.hotspot if model else opt['hotspot']
    aw,ah=cfg['analysis_size']
    ow,oh=cfg['output_size']
    return scale_pixel(x+roi[0]+dx,aw,ow),scale_pixel(y+roi[1]+dy,ah,oh)


def resolve_video(source, temp):
    if not source.startswith(('http://','https://')):
        p=Path(source).expanduser()
        if not p.is_file():
            raise ValueError(f'Video does not exist: {source}')
        return str(p.resolve())
    if not urlparse(source).hostname:
        raise ValueError('Enter a valid video URL.')
    host = urlparse(source).hostname.lower()
    if host == 'drive.google.com' and (urlparse(source).path.startswith('/file/d/') or urlparse(source).path == '/uc'):
        target = Path(temp) / 'drive-video.mp4'
        print('Downloading Google Drive file (full video). Analysis starts afterward.',flush=True)
        cmd = [worker_python(), '-m', 'gdown', '--no-cookies', '-O', str(target), source]
        result = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', check=False, creationflags=NO_WINDOW)
        if result.returncode or not target.is_file():
            raise ValueError('Could not import this Google Drive file. Check the link permits download, or choose a local copy.\n' + result.stderr[-1000:])
        return str(target)
    print('Downloading the online file (full video). Analysis starts afterward.',flush=True)
    cmd=[worker_python(),'-m','yt_dlp','--ignore-config','--no-playlist','--no-cache-dir','--no-simulate','-f',
         'bv[height<=1080]/b[height<=1080]/bv/b','-o',str(Path(temp)/'video.%(ext)s'),
         '--print','after_move:filepath','--',source]
    if shutil.which('node') and not shutil.which('deno'):
        cmd[3:3]=['--js-runtimes','node']
    result=subprocess.run(cmd,capture_output=True,text=True,encoding='utf-8',errors='replace',check=False,creationflags=NO_WINDOW)
    lines=result.stdout.strip().splitlines()
    path=Path(lines[-1]) if lines else None
    if result.returncode or path is None or not path.is_file():
        raise ValueError('Could not get the video. Try updating yt-dlp, or choose a local video.\n'+result.stderr[-1800:])
    return str(path)


def frame_read_command(path,cfg,start):
    w,h=cfg['analysis_size']
    x,y,vw,vh=cfg['viewport']
    filt=(f'crop=iw*{vw}:ih*{vh}:iw*{x}:ih*{y},'
          f'fps={cfg["sample_fps"]},scale={w}:{h}:flags=lanczos')
    return [executable(cfg['ffmpeg']),'-nostdin','-hide_banner','-loglevel','error',
            '-ss',str(start),'-i',path],filt


def probe_video_duration(path,cfg,*,local_only=False):
    """Optional duration metadata; unknown streams still analyze normally."""
    protocols=['-protocol_whitelist','file,pipe'] if local_only else []
    try:
        ffmpeg=Path(executable(cfg['ffmpeg']))
        candidate=ffmpeg.with_name('ffprobe'+ffmpeg.suffix)
        probe=str(candidate) if candidate.is_file() else shutil.which('ffprobe')
        if probe:
            result=subprocess.run([probe,'-v','error',*protocols,'-show_entries','format=duration',
                                   '-of','default=noprint_wrappers=1:nokey=1',path],
                                  capture_output=True,text=True,timeout=5,creationflags=NO_WINDOW)
            if not result.returncode:
                try:
                    duration=float(result.stdout.strip())
                except ValueError:
                    duration=None
                if duration is not None and math.isfinite(duration) and duration>0:
                    return duration
        # The launcher may find a standalone ffmpeg installation.
        meta=subprocess.run([str(ffmpeg),'-nostdin','-hide_banner',*protocols,'-i',path],
                            capture_output=True,text=True,timeout=5,creationflags=NO_WINDOW)
        m=re.search(r'Duration:\s*(\d+):(\d+):(\d+\.\d+)',meta.stderr)
        if m:
            h,minutes,seconds=map(float,m.groups())
            return h*3600+minutes*60+seconds
    except (OSError,ValueError,subprocess.SubprocessError):
        pass
    return None


def scan_percent(elapsed,total):
    return min(99,max(0,int(100*elapsed/total))) if total and total>0 else None


def review_frames(path,cfg,start,count):
    """Seek a small batch of sampled frames for the viewer, without OCR or disk writes."""
    w,h=cfg['analysis_size']
    cmd,filt=frame_read_command(path,cfg,start)
    cmd+=['-map','0:V:0','-an','-sn','-vf',filt,'-frames:v',str(count),
          '-pix_fmt','rgb24','-threads','1','-f','rawvideo','pipe:1']
    try:
        result=subprocess.run(cmd,capture_output=True,timeout=15,creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise ValueError('Reading the source video timed out. Try again or choose a local copy.') from None
    size=w*h*3
    if result.returncode or len(result.stdout)%size:
        raise ValueError('Could not read the source video.')
    return [Image.frombytes('RGB',(w,h),result.stdout[i:i+size])
            for i in range(0,len(result.stdout),size)]


def read_frames(path,cfg,start=0,end=None):
    w,h=cfg['analysis_size']
    cmd,filt=frame_read_command(path,cfg,start)
    if end is not None:
        cmd+=['-t',str(end-start)]
    cmd+=['-an','-sn','-vf',filt,'-pix_fmt','rgb24','-threads','1','-f','rawvideo','pipe:1']
    with tempfile.TemporaryFile() as errors:
        proc=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=errors,creationflags=NO_WINDOW)
        try:
            for n in range(10**9):
                val=proc.stdout.read(w*h*3)
                if not val:
                    break
                if len(val)!=w*h*3:
                    raise ValueError('FFmpeg returned an incomplete video frame.')
                at=start+n/cfg['sample_fps']
                # FFmpeg can round its output duration to a frame boundary.
                # Never hand an out-of-range frame to the analysis loop.
                if end is not None and at>=end-1e-9:
                    return
                yield at,Image.frombytes('RGB',(w,h),val)
            code=proc.wait()
            if code:
                errors.seek(0)
                raise ValueError('Video decoding failed: '+errors.read().decode(errors='replace')[-1600:])
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()


def student_assets(cfg):
    base=cfg['_base']
    students=[]
    for item in cfg['skills']:
        try:
            source=BytesIO(b64decode(item['image_png'],validate=True)) if 'image_png' in item else base / item['template']
            with Image.open(source) as img:
                students.append((item,icon_feature(img)))
        except (OSError,ValueError):
            continue  # An old template may have been moved; allow re-labeling.

    return students


def cursor_asset(cfg):
    if not cfg.get('track_cursor', True):
        return None
    filename=cfg['cursor'].get('template')
    if not filename:
        return None
    try:
        with Image.open(cfg['_base'] / filename) as img:
            return make_cursor_template(img,cfg['cursor']['hotspot'])
    except OSError:
        return None


def configured_assets(cfg):
    return student_assets(cfg),cursor_asset(cfg)


def analyze(source,cfg,out,start=0,end=None,defer_table=False,legacy_cast_matching=False):
    workers=worker_count(cfg)
    with OCRScan(workers):
        print(f'CPU workers for OCR: {workers} · Sampling: {cfg["sample_fps"]:g} frames/sec',flush=True)
        return _analyze(source,cfg,out,start,end,defer_table,legacy_cast_matching)


def _analyze(source,cfg,out,start,end,defer_table,legacy_cast_matching=False):
    if start < 0 or (end is not None and end<=start):
        raise ValueError('Start must be nonnegative; end must be after start.')
    tesseract=executable(cfg['tesseract'] or 'tesseract')
    students,cursor=configured_assets(cfg)
    out=Path(out).expanduser().resolve()
    out.mkdir(parents=True,exist_ok=True)
    # Use a fresh output directory to avoid mixing captured frames from different runs.
    if (out/'timeline.csv').exists() or (out/'frames').exists():
        raise ValueError(f'Choose a new output folder: {out}')
    (out/'frames').mkdir()
    rows=[]
    from redraw_cards import Tracker
    from stance_cards import Collector as StanceCollector
    stance=StanceCollector(sys.modules[__name__],cfg)
    from stance_cost_monitor import Monitor, recover as recover_stance_debits
    stance_debits=Monitor()
    from pause_debits import PauseDebits
    pause_debits=PauseDebits(sys.modules[__name__],cfg,tesseract)
    from debt_recovery import DebtRecovery
    debt_recovery=DebtRecovery(sys.modules[__name__],cfg)
    from overlap_casts import Seeds, recover as recover_overlap
    zero_seeds=Seeds(cfg['portrait_rois'],moving_cancel_strip_slot,1/cfg['sample_fps'])
    redraw=Tracker(cfg['portrait_rois'],1/cfg['sample_fps'],moving_cancel_strip_slot,
                   lambda im,roi: empty_wordmark(card_preview(im,roi,False)),
                   lambda im,roi: empty_wordmark(card_preview(im,roi,False),minimum=.55,contrast=12.))
    awaiting=[]
    awaiting_name=[]
    verify_edges=set()
    late_rapid={}
    rapid_seeds=[]
    paid_edges=[]
    last_paid_slot=None
    resume_probe=None
    recent=deque(maxlen=max(5,round(.93*cfg['sample_fps'])+2))
    portrait_track=SelectedPortraitTrack()
    tracked=deque(maxlen=recent.maxlen)
    departure_window=max(5,round(.15*cfg['sample_fps'])+1,cfg['post_frames'])
    late_window=max(departure_window,round(.30*cfg['sample_fps'])+1)
    final_window=max(late_window,round(.43*cfg['sample_fps'])+1)
    empty_window=max(final_window,math.floor(.60*cfg['sample_fps'])+1)

    def finish(candidate, wait_for_name=True, resume=None):
        nonlocal last_ts,last_paid_slot
        before,first,posts,prehistory=candidate
        guarded=first[0] in verify_edges
        verify_edges.discard(first[0])
        rapid_slot=late_rapid.pop(first[0],None)
        if rapid_slot is not None and not confirm_late_rapid_payment(before,posts,rapid_slot,cfg):
            return
        event_cfg={**cfg,'_verify_meter_edge':True} if guarded else cfg
        event=build_event(before,first,posts,event_cfg,tesseract,students,cursor,prehistory)
        if event is None:
            return
        if resume is not None:
            slot,price,clean=resume
            if event.get('portrait_slot')!=slot:
                event.update(student='',portrait_slot=slot,portrait_certain=True)
                event.pop('_portrait_index',None)
            if price is not None:
                event['card_cost']=price
            event['_resume_card']=clean
        rois=cfg['portrait_rois']
        if rapid_slot is not None:
            event.update(student='',portrait_certain=True,portrait_slot=rapid_slot,_late_rapid_slot=rapid_slot)
            event.pop('_portrait_index',None)
        last_paid_slot=next((v for v in (moving_cancel_strip_slot(before[1],rois),
                                        raised_card(before[1],rois),event.get('portrait_slot'))
                             if v is not None),None)
        if rapid_slot is not None:
            last_paid_slot=rapid_slot
        # Extra frames clarify the name only. They never move a paid cast
        # or change the meter reading/spacing decision.
        prior_ts,last_ts=last_ts,first[0]
        if wait_for_name and event.get('portrait_certain') and len(posts)<final_window:
            awaiting_name.append((candidate,event,prior_ts))
        elif not event.get('portrait_certain'):
            if wait_for_name and len(posts)<late_window:
                awaiting_name.append((candidate,event,prior_ts))
            else:
                finish_late(candidate,event,prior_ts)
        else:
            record(candidate,event,prior_ts)

    def finish_late(candidate,event,prior_ts,may_wait=False):
        before,first,posts,prehistory=candidate
        if not event.get('portrait_certain'):
            # Keep the original shorter departure decision if already
            # established; only expand the evidence for unresolved events.
            pre,_=adjacent_frames(before,first,posts,prehistory,cfg)
            slot=recover_cast_card(before[1],posts[:final_window],pre,cfg)
            sample=before
            if slot is None:
                early=card_departed_before_drop(before,first,posts[:final_window],prehistory,cfg,prior_ts)
                if early is not None:
                    slot,sample,early_frames=early
                    event['_early_card_frames']=early_frames
            if slot is not None:
                event.update(portrait_slot=slot,portrait_certain=True)
                if sample is not before:
                    event['_portrait_index']=next(i for i,p in enumerate(prehistory) if p is sample)
                if students:
                    roi=cfg['portrait_rois'][slot]
                    event['student']=match_card(sample[1],roi,slot==raised_card(sample[1],cfg['portrait_rois']),
                                                students,cfg)
                event['_keep_late_frames']=len(posts)
        if may_wait and len(posts)<(final_window if event.get('portrait_certain') else empty_window):
            return False
        record(candidate,event,prior_ts)
        return True

    def record(candidate,event,prior_ts):
        before,first,posts,prehistory=candidate
        selected=selected_cast_views(before,first,posts,prehistory,cfg,previous_cast=prior_ts)
        existing=event.get('portrait_slot')
        if selected is not None and existing not in (None,selected[0]):
            # A uniquely held Cancel ribbon that closes at payment is
            # stronger than guessing which face changed in an overlay.
            if len(selected[1])>=3:
                event.update(student='',portrait_slot=selected[0],portrait_certain=True)
                event.pop('_portrait_index',None)
            else:
                selected=None
        if selected is not None:
            slot,views=selected
            selected=(slot,[(p,True) for p in views])
        delayed=paid_selection_views(before,first,posts,prehistory,cfg,event.get('portrait_slot'),prior_ts)
        if delayed is None and selected is None:
            delayed=descending_paid_card(before,first,posts,prehistory,cfg,event.get('portrait_slot'),prior_ts)
        if delayed is None and selected is None and not event.get('portrait_certain'):
            delayed=outlined_payment_views(before,first,posts,prehistory,cfg,prior_ts)
        verified_views=[]
        if selected is not None or delayed is not None:
            slot,verified_views=selected or delayed
            if selected is not None and delayed is not None and delayed[0]==slot:
                have={p[0] for p,_ in verified_views}
                verified_views.extend((p,raised) for p,raised in delayed[1] if p[0] not in have)
            if not event.get('portrait_certain'):
                event.update(portrait_certain=True,portrait_slot=slot)
        elif event.get('portrait_certain'):
            slot=event['portrait_slot']
            anchor=prehistory[event['_portrait_index']] if '_portrait_index' in event else before
            verified_views=stable_prior_artwork(anchor,prehistory,first[0],cfg,slot,prior_ts)
        if not event.get('portrait_certain') and len(posts)>=min(empty_window,final_window+1):
            period=cfg['sample_fps']
            window={round((x[0]-first[0])*period):x for x in (*prehistory,*posts)
                    if x[0]>prior_ts}
            next_offset=round((last_ts-first[0])*period) if last_ts>first[0] else None
            empty=find_empty_departure({k:v[1] for k,v in window.items()},cfg,
                                       next_debit_offset=next_offset)
            if empty is None:
                automatic=auto_paid_departure(window,cfg,next_debit_offset=next_offset)
                if automatic is not None:
                    slot,verified_views=automatic
                    event.update(portrait_slot=slot,portrait_certain=True,auto_cast=True)
                    reads=ocr_batch([crop(p[1],cfg['badge_rois'][slot]) for p,_ in verified_views],True,tesseract)
                    if len(reads)==2 and reads[0]==reads[1] and reads[0] is not None and 0<reads[0]<=10:
                        event['card_cost']=reads[0]
                    event['_keep_late_frames']=len(posts)
            if empty is not None:
                slot=empty.slot
                event.update(portrait_slot=slot,portrait_certain=True)
                verified_views=[(window[n],slot in (raised_card(window[n][1],cfg['portrait_rois']),
                                moving_cancel_strip_slot(window[n][1],cfg['portrait_rois'])))
                                for n in reversed(empty.before_offsets)]
                event['_keep_late_frames']=len(posts)
        if (rapid_slot:=event.pop('_late_rapid_slot',None)) is not None:
            # Earlier stale lane hints can describe the first paid card.
            # Keep the new, independently held ribbon as the identity anchor.
            slot=rapid_slot
            event.update(student='',portrait_slot=slot,portrait_certain=True)
            verified_views=[(before,False),*[(p,True) for p in posts[:3]
                              if moving_cancel_strip_slot(p[1],cfg['portrait_rois'])==slot]]
        recovered=None
        if event.get('portrait_certain'):
            slot=event['portrait_slot']
            roi=cfg['portrait_rois'][slot]
            track=next((v for ts,v in reversed(tracked) if ts==before[0]),None)
            blocked=any(portrait_occluded(view) for p,lifted in verified_views if p[0]<first[0]
                        for view in card_views(p[1],roi,lifted))
            if (blocked and track is not None and track[0]==slot
                    and track[1][0]>prior_ts+.11 and before[0]-track[1][0]>.17
                    and slot==cancel_strip_slot(before[1],cfg['portrait_rois'])):
                recovered=track[1]
        if recovered is not None and students:
            event['student']=match_card(recovered[1],cfg['portrait_rois'][event['portrait_slot']],True,students,cfg)
        if recovered is None and verified_views and students and not event.get('student'):
            roi=cfg['portrait_rois'][slot]
            views=tuple(icon_feature(view) for (_,im,_),raised in verified_views
                        for view in card_views(im,roi,raised))
            event['student']=match_views(views,students,cfg)
        if event.get('portrait_certain'):
            slot=event['portrait_slot']
            roi=cfg['portrait_rois'][slot]
            candidates={p[0]:(p,raised) for p,raised in verified_views if p[0]<first[0]}
            # A verified slot can also supply pre-frames under the same
            # selected card, including fast casts without a saved view list.
            for p in [before,*prehistory[-5:]]:
                if p[0] in candidates or p[0]<=prior_ts or p[0]>before[0]:
                    continue
                raised=slot in (raised_card(p[1],cfg['portrait_rois']),
                                moving_cancel_strip_slot(p[1],cfg['portrait_rois']))
                candidates[p[0]]=(p,raised)
            def same_outgoing_copy(old,old_raised,new,new_raised):
                a=[icon_feature(v)[2] for v in card_views(old,roi,old_raised)]
                b=[icon_feature(v)[2] for v in card_views(new,roi,new_raised)]
                return max((aligned_gray_score(x,y) for x in a for y in b),default=0.)>=.90
            copy_views=recent_copy(candidates.values(),roi,first[0],cfg['sample_fps'],
                                   paying_frame=first[1],same_art=same_outgoing_copy)
            # The same raised portrait can reveal the copy rails as it
            # lowers on the first paid frame, but never after that hand turn.
            release=(not copy_views and
                     slot in (moving_cancel_strip_slot(before[1],cfg['portrait_rois']),
                              raised_card(before[1],cfg['portrait_rois'])) and
                     slot!=moving_cancel_strip_slot(first[1],cfg['portrait_rois']) and
                     copied_on_release(before[1],first[1],roi))
            if copy_views or release:
                event['copied_card']=True
                if release:
                    copy_views=[(before[1],True)]
                # The card's printed price is not the meter balance, nor
                # necessarily the amount subtracted (other buffs can overlap).
                bx,by,bw,bh=cfg['badge_rois'][slot]
                dx,dy=round(roi[2]*.18),round(roi[3]*.43)
                crops=[crop(im,(bx+dx,by-dy,bw,bh) if lifted else (bx,by,bw,bh))
                       for im,lifted in copy_views[:3]]
                readable=[image for image in crops if readable_badge(image)]
                prices=[v for v in ocr_batch(readable,True,tesseract) if v is not None]
                if len(prices)>=(1 if release else 2) and len(set(prices))==1:
                    event['card_cost']=prices[0]
        i=len(rows)+1
        event['frame']=f'frames/{i:03}_cast.jpg'
        event['before_frame']=f'frames/{i:03}_before.jpg'
        first[1].save(out/event['frame'],quality=91)
        before[1].save(out/event['before_frame'],quality=91)
        if event['cost_before'] is None:
            event['cost_before']=read_saved_cost(out/event['before_frame'],cfg,tesseract)
        event['status']='review' if event['time_unclear'] or missing_row_fields(event) else 'candidate'
        portrait_index=event.pop('_portrait_index',None)
        if portrait_index is not None:
            event['portrait_frame']=f'frames/{i:03}_portrait.jpg'
            prehistory[portrait_index][1].save(out/event['portrait_frame'],quality=91)
        # The manual viewer needs the actual neighboring sampled frames even
        # if the meter or cursor changed. Automated retries keep their own
        # stricter subset. Reuse files when the evidence refers to the same frame.
        paths={before[0]:event['before_frame'],first[0]:event['frame']}
        if portrait_index is not None:
            paths[prehistory[portrait_index][0]]=event['portrait_frame']

        def save_neighbor(sample,offset):
            ts,img,_=sample
            if ts not in paths:
                name=f'frames/{i:03}_near_{offset:+d}.jpg'
                img.save(out/name,quality=91)
                paths[ts]=name
            return paths[ts]

        samples=[(n,p) for n,p in enumerate(prehistory[-3:],-len(prehistory[-3:]))]
        samples.extend(enumerate(posts[:4]))
        event['nearby_frames']=[
            {'offset':n,'video_seconds':round(sample[0],3),'frame':save_neighbor(sample,n)}
            for n,sample in samples
        ]
        if recovered is not None:
            offset=round((recovered[0]-first[0])*cfg['sample_fps'])
            name=save_neighbor(recovered,offset)
            event['portrait_frame']=name
            event['portrait_recovered']=True
            event['portrait_evidence']=[{'frame':name,'offset':offset,'raised':True}]
        elif verified_views:
            event['portrait_evidence']=[
                {'frame':save_neighbor(p,round((p[0]-first[0])*cfg['sample_fps'])),
                 'offset':round((p[0]-first[0])*cfg['sample_fps']),'raised':raised}
                for p,raised in verified_views
            ]
            if 'portrait_frame' not in event and (selected is not None or delayed is not None or event.get('auto_cast') or rapid_slot is not None):
                event['portrait_frame']=event['portrait_evidence'][0]['frame']
        if (clean:=event.pop('_resume_card',None)) is not None:
            event['portrait_frame']=name=f'frames/{i:03}_resume_card.jpg'
            clean.save(out/name,quality=91)
            event['portrait_evidence']=[{'frame':name,'offset':-1,'raised':True},
                                        *event.get('portrait_evidence',[])]
        keep=event.pop('_keep_late_frames',departure_window)
        if delayed is None:
            del posts[keep:]
        if len(posts)>4:
            event['departure_frames']=[
                {'offset':n,'frame':save_neighbor(sample,n)}
                for n,sample in enumerate(posts[4:],4)
            ]
        if early_frames:=event.pop('_early_card_frames',None):
            event['early_card_frames']=[
                {'offset':offset,'video_seconds':round(p[0],3),'frame':save_neighbor(p,offset)}
                for p in early_frames
                if (offset:=round((p[0]-first[0])*cfg['sample_fps']))<0
            ]
        if event['track_cursor'] and not display_cursor(event):
            pre,post=adjacent_frames(before,first,posts,prehistory,cfg)
            event['cursor_neighbors']={'pre':[paths[p[0]] for p in pre],
                                       'post':[paths[p[0]] for p in post]}
        rows.append(event)

    hist=deque(maxlen=max(6,round(cfg['sample_fps']*.24)+2))
    pending=None
    last_ts=-math.inf
    nframes=0
    last_debt=-math.inf
    window=f'{display_time(start)} to '+(display_time(end) if end is not None else 'end of video')
    with tempfile.TemporaryDirectory(prefix='ba-video-') as temp:
        path=resolve_video(source,temp)
        duration=probe_video_duration(path,cfg)
        stop=min(end,duration) if end is not None and duration is not None else (end if end is not None else duration)
        total=stop-start if stop is not None else None
        progress=None
        inferred={}
        print(f'Analyzing only {window} (video time).',flush=True)
        for sec,img in read_frames(path,cfg,start,end):
            nframes+=1
            pct=scan_percent(sec-start,total)
            if pct is not None and pct!=progress:
                progress=pct
                print(f'SCAN_PROGRESS {pct}',flush=True)
            if nframes%max(1,round(cfg['sample_fps']*10))==0:
                print(f'{window} · at {display_time(sec)} · {len(rows)} candidate casts',flush=True)
            b=bar_estimate(img,cfg)
            if b is not None and b<0:
                last_debt=sec
            elif sec-last_debt<1.20 and not blue_badge(img,cfg['cost_digit_roi']):
                # An orange or obscured meter does not reset to blue zero.
                # Let only a real visible blue badge end a debt period.
                b=None
            history=tuple(recent)
            sample=(sec,img,b)
            if (recent and b is not None and recent[-1][2] is not None
                    and recent[-1][2]-b>=cfg['cast_drop_min']
                    and strict_front_fell(recent[-1],sample,cfg)):
                paid_edges.append(sec)
                if .07<=sec-last_ts<=.42:
                    rapid_seeds.append(sec)
            redraw.observe(sample)
            stance.observe(sec,img)
            if stance.enabled:
                stance_debits.observe(sec,b)
            pause_debits.observe(sample,rows)
            debt_recovery.observe(sample)
            zero_seeds.observe(sec,img)
            recent.append(sample)
            tracked.append((sec,portrait_track.update(sample,cfg['portrait_rois'])))
            for item in awaiting_name[:]:
                candidate,event,prior_ts=item
                candidate[2].append((sec,img,b))
                if len(candidate[2]) in (late_window,final_window,empty_window):
                    if finish_late(candidate,event,prior_ts,may_wait=True):
                        awaiting_name.remove(item)
            for candidate in awaiting[:]:
                _,_,post,_=candidate
                post.append((sec,img,b))
                need=max(departure_window,math.ceil(.23*cfg['sample_fps'])+1) if candidate[1][0] in late_rapid else departure_window
                if len(post)>=need:
                    finish(candidate)
                    awaiting.remove(candidate)
            if b is None:
                if pending is not None:
                    verify_edges.discard(pending[1][0])
                    late_rapid.pop(pending[1][0],None)
                pending=None
                hist.clear()
                continue
            if pending is not None:
                before,first,posts,prehistory=pending
                current=(sec,img,b)
                prior=posts[-1]
                # A shade change can open a provisional dip just ahead of a
                # genuine spend. If the first edge is demonstrably not a
                # drop, keep the actual later edge instead of discarding both.
                if (prior[2]-b>=cfg['cast_drop_min'] and strict_front_fell(prior,current,cfg)
                    and ((len(posts)==1 and same_visible_meter_plateau(before,first,cfg)) or
                         (len(posts)>=2 and front_disagrees_with_drop(before,first,posts,cfg)))):
                    if first[0] in verify_edges:
                        verify_edges.discard(first[0])
                        verify_edges.add(sec)
                    pending=(prior,current,[current],history)
                    hist.append(current)
                    continue
                if b <= before[2]-cfg['cast_drop_min']*.75:
                    posts.append((sec,img,b))
                    if len(posts)>=cfg['post_frames']:
                        candidate=(before,first,posts,prehistory)
                        if len(posts)>=departure_window:
                            finish(candidate)
                        else:
                            awaiting.append(candidate)
                        pending=None
                        hist.clear()
                else:
                    verify_edges.discard(first[0])
                    late_rapid.pop(first[0],None)
                    pending=None
            elif hist:
                newest=hist[-1]
                current=(sec,img,b)
                delta=newest[2]-b
                threshold=cfg['cast_drop_min']
                recent_high=max(h[2] for h in hist)
                normal_spacing=sec-last_ts>=cfg['min_cast_spacing_seconds']
                if threshold<=delta<=cfg['cast_drop_max']:
                    # Honor the inclusive boundary despite binary float representation.
                    clean=round(recent_high-newest[2],8)<=.32
                    physical=(not clean or not normal_spacing) and strict_front_fell(newest,current,cfg)
                    if normal_spacing and (clean or physical):
                        pending=(newest,current,[current],history)
                    elif not normal_spacing and physical and distinct_rapid_card(
                            newest,history,current,cfg,last_ts,last_paid_slot):
                        pending=(newest,current,[current],history)
                if pending is None and threshold<=delta<=cfg['cast_drop_max']:
                    slot=late_confirmed_rapid_slot(newest,current,cfg,last_ts,last_paid_slot)
                    if slot is not None:
                        late_rapid[sec]=slot
                        pending=(newest,current,[current],history)
                # Borderline one-unit costs and delayed fill graphics are
                # candidates only; payment still needs agreeing physical
                # edges and decreasing OCR digits before the row is kept.
                if (pending is None and normal_spacing and sec-last_ts>=.65 and len(hist)>=2
                        and threshold*.80<=delta<=cfg['cast_drop_max']
                        and same_visible_meter_plateau(hist[-2],newest,cfg)
                        and (delta>=threshold or strict_front_fell(newest,current,cfg,threshold*.80))):
                    verify_edges.add(sec)
                    pending=(newest,current,[current],history)
            # Independently inspect a missed payment when the pause veil
            # lifts. A normal paid cast always takes precedence.
            if resume_probe is not None:
                old,probe_posts,prior,slot=resume_probe
                probe_posts.append(sample)
                if sec-probe_posts[0][0]>=.295:
                    if last_ts<=probe_posts[0][0]-cfg['min_cast_spacing_seconds']:
                        candidate=confirm_resume_payment(old,probe_posts,prior,slot,cfg,tesseract)
                        if candidate is not None:
                            price,clean=resume_card_price(
                                path,candidate[0],candidate[1],slot,cfg,tesseract,start,end)
                            finish(candidate,wait_for_name=False,resume=(slot,price,clean))
                    resume_probe=None
            if (resume_probe is None and hist and sec-last_ts>=cfg['min_cast_spacing_seconds']):
                if (slot:=resume_payment_candidate(hist[-1],sample,history,cfg)) is not None:
                    resume_probe=(hist[-1],[sample],history,slot)
            hist.append((sec,img,b))
        if nframes:
            print('SCAN_PHASE checking',flush=True)
        for item in awaiting_name:
            finish_late(*item)
        for candidate in awaiting:
            finish(candidate,wait_for_name=False)
        if nframes:
            for candidate,slot,price,clear in pause_debits.confirm(tesseract,rows):
                before,first,posts,prior=candidate
                event=build_event(before,first,posts,cfg,tesseract,students,cursor,prior)
                if event is None:
                    continue
                event.update(student='',portrait_slot=slot,portrait_certain=True,card_cost=price)
                event.pop('_portrait_index',None)
                if clear is not None:
                    event['_resume_card']=clear
                prior_ts=max((r['video_seconds'] for r in rows if r['video_seconds']<first[0]),
                             default=-math.inf)
                record(candidate,event,prior_ts)
            for candidate,slot,price in debt_recovery.recover(rows,tesseract):
                before,first,posts,prior=candidate
                near=next((r for r in rows if abs(r['video_seconds']-first[0])<=.15),None)
                if near is not None:
                    if not near.get('portrait_certain') and near.get('debt_after') is not None:
                        near.update(portrait_slot=slot,portrait_certain=True,card_cost=price)
                        name=near['frame'].replace('_cast.jpg','_debt_card.jpg')
                        im=before[1]
                        im.save(out/name,quality=91)
                        raised=slot in (moving_cancel_strip_slot(im,cfg['portrait_rois']),
                                        raised_card(im,cfg['portrait_rois']))
                        near['portrait_frame']=name
                        near['portrait_evidence']=[{'frame':name,'offset':round((before[0]-first[0])*cfg['sample_fps']),
                                                    'raised':raised},*near.get('portrait_evidence',[])]
                    continue
                event=build_event(before,first,posts,{**cfg,'_verified_signed_bridge':True},tesseract,students,cursor,prior)
                if event is None:
                    continue
                event.update(student='',portrait_slot=slot,portrait_certain=True,card_cost=price)
                event.pop('_portrait_index',None)
                prior_ts=max((r['video_seconds'] for r in rows if r['video_seconds']<first[0]),
                             default=-math.inf)
                record(candidate,event,prior_ts)
            recover_overlap(sys.modules[__name__],path,zero_seeds.results,rows,redraw.results,
                            cfg,out,start,end,tesseract,students,cursor)
            from held_payment import recover as recover_held_payments
            recover_held_payments(sys.modules[__name__],path,cfg,rows,out,tesseract,start,end,stance.holds)
            from split_payment import recover as recover_split_payments
            recover_split_payments(sys.modules[__name__],path,cfg,rows,out,tesseract,start,end,paid_edges)
            from switch_payment import repair as repair_card_switches
            repair_card_switches(sys.modules[__name__],path,cfg,rows,out,tesseract,start,end)
            from rapid_payment import recover as recover_rapid_payments
            recover_rapid_payments(sys.modules[__name__],path,cfg,rows,out,tesseract,start,end,rapid_seeds)
            ordered=sorted(rows,key=lambda r:r['video_seconds'])
            # The retries do not feed back into cast, copy, or payment detection.
            from field_retry import retry_missing_fields
            retry_missing_fields(path,ordered,cfg,start,end,tesseract,cursor)
            from flash_veto import (remove_held_meter_flashes, remove_idle_meter_flashes,
                                    remove_meter_flashes, remove_pause_menu_flashes)
            remove_held_meter_flashes(sys.modules[__name__],ordered,cfg,out,tesseract)
            remove_idle_meter_flashes(sys.modules[__name__],path,ordered,cfg,start,end,tesseract)
            remove_meter_flashes(sys.modules[__name__],path,ordered,cfg,start,end,tesseract)
            remove_pause_menu_flashes(sys.modules[__name__],path,ordered,cfg,start,end,tesseract)
            rows[:]=ordered
            if not legacy_cast_matching:
                from price_matching import recover as recover_prices
                inferred=recover_prices(sys.modules[__name__],cfg,ordered,out,tesseract)
            from adaptive_portrait import add_outgoing_evidence
            add_outgoing_evidence(path,ordered,cfg,out,start,end)
            free=record_redraws(redraw.results,rows,cfg,out,tesseract,cursor,path,start,end)
            if free:
                from flash_veto import remove_redraw_refill_flashes
                remove_redraw_refill_flashes(sys.modules[__name__],path,rows,free,cfg,start,end)
            rows.extend(free)
            from stance_cards import annotate, recover_adjacent_debt, remove_stance_flashes
            if stance.enabled and annotate(sys.modules[__name__],path,rows,cfg,out,tesseract,start,end,stance.holds):
                recover_adjacent_debt(sys.modules[__name__],path,rows,cfg,out,tesseract,start,end,stance.holds)
                remove_stance_flashes(sys.modules[__name__],path,rows,cfg,tesseract,start,end,out)
                recover_stance_debits(sys.modules[__name__],path,cfg,rows,out,tesseract,start,end,stance_debits.windows)
            # Stance evidence is more specific than a generic two-price redraw.
            from charge_modes import annotate_charge_modes
            annotate_charge_modes(sys.modules[__name__],path,sorted(rows,key=lambda r:r['video_seconds']),cfg,out,start,end)
            from battle_clock_retry import retry_battle_clocks
            retry_battle_clocks(path,sorted(rows,key=lambda row:row['video_seconds']),cfg,start,end,tesseract)
            from card_action_time import anchor_cast_times
            anchor_cast_times(sys.modules[__name__],path,rows,cfg,start,end,out,tesseract,cursor)
            from flash_veto import remove_pause_echoes
            remove_pause_echoes(sys.modules[__name__],path,rows,cfg,out,start,end,tesseract)
    if not nframes:
        raise ValueError('No frames decoded in the selected interval.')
    rows=[outrow for row in rows for outrow in inferred.get(id(row),[row])]
    rows=[normalize_timing(r) for r in sorted(rows,key=lambda r:r['video_seconds'])]
    (out/'timeline.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
    source_name=Path(source).name if '://' not in source else source
    if not defer_table:
        write_tables(out,rows,source_name,cfg['output_size'])
    print(f'{len(rows)} candidate casts · {nframes} frames',flush=True)
    print('SCAN_PROGRESS 100',flush=True)
    if not defer_table:
        print(f'Review: {out / "review.html"}',flush=True)
    return rows


def redraw_meter_bridge(path,cfg,at,start,end):
    """Check a blue fill through a bright effect before vetoing a zero cost shot."""
    from statistics import median
    lo=max(start,at-.30)
    hi=min(end,at+.19) if end is not None else at+.19
    if hi-lo<.30:
        return None
    try:
        strip=review_frames(path,{**cfg,'sample_fps':30},lo,math.ceil((hi-lo)*30))
    except (ValueError,OSError):
        return None
    old=[]; new=[]; strict_new=[]
    for i,im in enumerate(strip):
        t=lo+i/30
        a,b=(meter_front(im,cfg,level) for level in (96,110))
        if b is None or debt_balance(im,cfg) is not None:
            continue
        if at-.301<=t<=at-.11 and a is not None and abs(a-b)<=.23:
            old.append(b)
        if at-.001<=t<=at+.19:
            strict_new.append(b)
            if a is not None and abs(a-b)<=.23:
                new.append(b)
    if len(old)<3 or max(old)-min(old)>.38:
        return None
    balance=median(old)
    if len(new)>=3 and min(new)>=balance-.25 and max(new)-min(new)<=.43:
        return balance
    # At near-zero, a flare can break the lower-threshold trace altogether;
    # the small continuous bright segment still proves this was not a debit.
    if (balance<.60 and len(strict_new)>=3 and max(strict_new)<=.78
            and min(strict_new)>=balance-.20 and max(strict_new)-min(strict_new)<=.30):
        return balance
    return None


def record_redraws(releases,paid,cfg,out,tess,cursor,path=None,start=0,end=None):
    """Append free casts only after the paid detector and all paid retries finish."""
    rows=[]
    for release in releases:
        at,actor,after_meter=release.cast
        before,prior,prior_meter=release.before
        slot=release.slot
        duplicate=None
        for row in paid:
            delta=abs(row['video_seconds']-at)
            same=row.get('portrait_certain') and row.get('portrait_slot')==slot
            if same and delta<=.25 and row.get('cost_before') is None and not (
                    row.get('card_cost') or row.get('copied_card') or row.get('debt_after') is not None
                    or row.get('split_cost_source') or row.get('inferred_cast_group')):
                duplicate=row
        if any(abs(row['video_seconds']-at)<=max(.15,2/cfg['sample_fps'])
               and (not row.get('portrait_certain') or row.get('portrait_slot')==slot)
               and row is not duplicate for row in paid):
            continue
        bridged=None
        if (prior_meter is None or after_meter is None or
                prior_meter-after_meter>=cfg['cast_drop_min']*.75):
            bridged=redraw_meter_bridge(path,cfg,at,start,end) if path else None
            if bridged is None:
                continue
        if duplicate is not None and duplicate.get('action_frame'):
            # The detector already saw this action; only its meter hypothesis
            # was false. Keep the earlier visible release timestamp.
            at=duplicate['video_seconds']
            try:
                with Image.open(out/duplicate['action_frame']) as im:
                    actor=im.convert('RGB')
            except OSError:
                pass
        clock,old_clock=ocr_batch([crop(frame,cfg['timer_roi']) for frame in (actor,prior)],False,tess)
        # Paused/gray frames sometimes read "61:xx" or "07:xx" instead of
        # "01:xx". Use nearby paid clocks to reject misreads, not a verified
        # zero-cost card transition. Cast time is the video frame, not OCR.
        anchors=[row for row in paid if 0<at-row['video_seconds']<=12
                 and not row.get('time_unclear') and isinstance(row.get('battle_seconds'),(int,float))
                 and 0<=row['battle_seconds']<=900]
        anchor=max(anchors,key=lambda row:row['video_seconds'],default=None)
        def plausible(value):
            return value and 0<=value[1]<=900 and (anchor is None or
                    -1.2<=anchor['battle_seconds']-value[1]<=3*(at-anchor['video_seconds'])+1.2)
        clock=clock if plausible(clock) else None
        old_clock=old_clock if plausible(old_clock) else None
        if clock and old_clock and not -.2<=old_clock[1]-clock[1]<=1.25:
            clock=old_clock=None
        if clock is None:
            for _,frame,_ in release.following:
                look=ocr(crop(frame,cfg['timer_roi']),False,tess)
                if plausible(look) and (not old_clock or -.25<=old_clock[1]-look[1]<=1.4):
                    clock=look
                    break
        eligible=[row for row in paid if row.get('portrait_certain') and row.get('portrait_slot')==slot
                  and .05<=release.chain_start-row['video_seconds']<=5.]
        parent=max(eligible,key=lambda row:row['video_seconds'],default={})
        clock=clock or old_clock
        if duplicate is not None and duplicate.get('battle_time') and duplicate.get('action_frame'):
            clock=(duplicate['battle_time'],duplicate['battle_seconds'])
        track=cfg.get('track_cursor',True)
        xy=locate_cursor(actor,cfg,cursor) if track else None
        if xy is None and track:
            xy=retry_cursor([prior],[p[1] for p in release.following],cfg,cursor)
        row=dict(video_seconds=round(at,3),student=parent.get('student',''),
                 battle_time=clock[0] if clock else '',battle_seconds=clock[1] if clock else None,
                 cost_before=(round(bridged,2) if bridged is not None
                              else read_cost_before(prior,cfg,tess,raw=prior_meter)),
                 cursor_x=xy[0] if xy else None,cursor_y=xy[1] if xy else None,track_cursor=track,
                 time_unclear=not bool(clock),notes='' if clock else 'Time unclear',
                 portrait_slot=slot,portrait_certain=True,card_cost=0,redraw_used=4-release.uses,
                 redraw_remaining_before=release.uses,redraw_parent_frame=parent.get('frame'))
        if parent.get('copied_card'):
            row['copied_card']=True
        if duplicate is not None:
            paid.remove(duplicate)
        tag=f"free_{round(at*1000):09d}_{slot+1}"
        row['frame']=f'frames/{tag}_cast.jpg'
        row['before_frame']=f'frames/{tag}_before.jpg'
        actor.save(out/row['frame'],quality=91)
        prior.save(out/row['before_frame'],quality=91)
        row['status']='review' if missing_row_fields(row) else 'candidate'
        rows.append(row)
    return rows


def inherit_redraw_names(rows):
    """Reuse the paid card's student without matching or learning weapon artwork."""
    parents={r.get('frame'):r for r in rows if r.get('frame') and not r.get('redraw_used')}
    changed=0
    for row in rows:
        if (not row.get('redraw_used') or row.get('student') or row.get('student_manually_cleared')
                or row.get('status') in ('manual','reviewed')):
            continue
        name=parents.get(row.get('redraw_parent_frame'),{}).get('student')
        if name:
            row['student']=name
            changed+=1
    return changed


def adjacent_frames(before,first,posts,history,cfg):
    """Up to three sampled frames each side, within this cast's transition."""
    at,_,before_bar=before
    sec,_,after_bar=first
    gap=1.51/cfg['sample_fps']
    pre=[before]
    # history includes the supplied immediate pre-cast frame.
    for sample in reversed(history):
        ts,_,bar=sample
        if ts>=at:
            continue
        if len(pre)>=3 or pre[-1][0]-ts>gap or (bar is not None and abs(bar-before_bar)>.45):
            break
        pre.append(sample)
    post=[]
    for sample in posts[1:4]:
        ts,_,bar=sample
        if (ts-(post[-1][0] if post else sec)>gap or (bar is not None and
                (abs(bar-after_bar)>.55 or bar>before_bar-cfg['cast_drop_min']*.75))):
            break
        post.append(sample)
    return pre,post


def retry_cursor(pre,post,cfg,cursor):
    """Require agreement across the cast; don't borrow a moving pointer."""
    if cursor is None or not pre or not post:
        return None
    points=[[p for frame in side if frame is not None
             if (p:=locate_cursor(frame,cfg,cursor)) is not None] for side in (pre,post)]
    found=points[0]+points[1]
    if not all(points) or any(abs(a-b)>4 for axis in zip(*found) for a in axis for b in axis):
        return None
    return points[0][0]


def retry_card(pre,post,cfg,tess,slot,certain):
    """Look for independent evidence of the same card leaving the queue."""
    if not post:
        return slot,certain,pre[0]
    candidates=[]
    for sample in pre:
        img=sample[1]
        evidence=set()
        for _,after,_ in post:
            chosen,reason=locate_card(img,[after],cfg,None,tess)
            if reason=='portrait left the card queue':
                evidence.add(chosen)
        if len(evidence)==1:
            vote=next(iter(evidence))
            if not certain or vote==slot:
                candidates.append((vote,sample))
    if candidates and len({vote for vote,_ in candidates})==1:
        # Never hide other cards based on one comparison alone.
        if len(candidates)>=2 or (candidates[0][1] is pre[0] and len(post)>=2 and
             all(locate_card(pre[0][1],[p[1]],cfg,None,tess)[0]==candidates[0][0] for p in post)):
            return candidates[0][0],True,candidates[0][1]
    return slot,certain,pre[0]


def retry_pre_cost(pre,post,first,cfg,tess,digit,last_timer):
    """Two agreeing pre-cast values, checked against the lower post-cast bar."""
    if len(pre)<3 or not post:
        return None
    checks=[read_cost_before(frame,cfg,tess,raw=raw) for _,frame,raw in pre[1:]]
    if any(v is None for v in checks) or abs(checks[0]-checks[1])>.25:
        return None
    value=checks[0]
    if digit is not None and not digit-.20<=value<=digit+1.18:
        return None
    cap=meter_capacity(cfg)
    if any(not cfg['cast_drop_min']*.75<=value-p[2]<=min(cap,cfg['cast_drop_max']+.5)
           for p in [first,*post] if p[2] is not None):
        return None
    # Reject cuts and keep the retry on the same battle countdown.
    prior,later=ocr_batch([crop(pre[1][1],cfg['timer_roi']),crop(post[-1][1],cfg['timer_roi'])],False,tess)
    if not prior or not later or not -.05<=prior[1]-later[1]<=.50:
        return None
    if last_timer and not later[1]-.06<=last_timer[1]<=prior[1]+.06:
        return None
    return value


def quick_cast_slot(before,after,cfg,tess,spent):
    """Identify a fast cast whose greyed card is still in the same slot."""
    price=round(spent)
    if not 1<=price<=11 or abs(spent-price)>.38 or len(after)<2:
        return None
    old=portrait_features(before,cfg)
    agreed=[]
    rois=cfg['badge_rois']
    readings=ocr_batch([crop(frame,b) for frame in after for b in rois],True,tess)
    for i,frame in enumerate(after):
        costs=readings[i*len(rois):(i+1)*len(rois)]
        if costs.count(price)!=1 or any(v is None for v in costs):
            continue
        slot=costs.index(price)
        new=portrait_features(frame,cfg)
        if float((old[slot]*new[slot]).sum())<.64:
            continue   # card slot changed occupant
        im=crop(frame,cfg['portrait_rois'][slot])
        rgb=np.asarray(im.convert('RGB'),dtype=np.float32)
        if float(np.ptp(rgb,axis=2).mean())>30:
            continue   # it did not remain grayed out
        agreed.append(slot)
    if len(agreed)>=2 and len(set(agreed))==1:
        return agreed[0]
    return None


def same_visible_meter_plateau(before,after,cfg):
    """Corroborate a shade-only step with two readable, unclipped fill edges."""
    a,b=([meter_front(p[1],cfg,level) for level in (96,110)] for p in (before,after))
    if any(v is None for v in (*a,*b)):
        return False
    if meter_capacity(cfg)>10 and max(*a,*b)>=9.75:
        return False
    return (abs(a[0]-a[1])<=.22 and abs(b[0]-b[1])<=.22
            and all(abs(x-y)<=.23 for x,y in zip(a,b)))


def distinct_rapid_card(before,history,current,cfg,previous_at,previous_slot):
    """Relax the duplicate guard only for a different, visibly selected card."""
    if previous_slot is None or current[0]-previous_at<max(.10,2/cfg['sample_fps']):
        return False
    rois=cfg['portrait_rois']
    slot=moving_cancel_strip_slot(before[1],rois)
    if slot is None or slot==previous_slot:
        return False
    prior=next((p for p in reversed(history) if previous_at<p[0]<before[0]),None)
    return bool(prior and moving_cancel_strip_slot(prior[1],rois)==slot and
                moving_cancel_strip_slot(current[1],rois)!=slot)


def late_confirmed_rapid_slot(before,current,cfg,previous_at,previous_slot):
    """The new ribbon can finish rising on the debit, not the frame before it."""
    if previous_slot is None or not .20<=current[0]-previous_at<=.45:
        return None
    rois=cfg['portrait_rois']
    slot=moving_cancel_strip_slot(current[1],rois)
    if slot is None or slot==previous_slot or moving_cancel_strip_slot(before[1],rois) is not None:
        return None
    if not strict_front_fell(before,current,cfg):
        return None
    return slot


def confirm_late_rapid_payment(before,posts,slot,cfg):
    """A new held lane, a sustained edge drop, and a clear release."""
    if len(posts)<5:
        return False
    rois=cfg['portrait_rois']
    ribbons=[moving_cancel_strip_slot(p[1],rois) for p in posts]
    held=next((i for i,x in enumerate(ribbons) if x!=slot),len(ribbons))
    if held<2 or held==len(ribbons) or any(x is not None for x in ribbons[held:]):
        return False
    if sum(strict_front_fell(before,p,cfg,minimum=.58) for p in posts[:min(len(posts),5)])<3:
        return False
    roi=rois[slot]
    old=card_views(before[1],roi,False)
    if not has_portrait(card_preview(before[1],roi,False),old):
        return False
    new=card_views(posts[0][1],roi,True)
    return max((aligned_gray_score(icon_feature(a)[2],icon_feature(b)[2])
                for a in old for b in new),default=0.)>=.76


def resume_control_level(im):
    """Brightness of a fixed part of the AUTO button through the pause veil."""
    w,h=im.size
    return sum(im.getpixel((round(w*x),round(h*y)))[1]
               for x in (.963,.968,.973) for y in (.932,.940,.948))/9


def resume_payment_candidate(before,first,history,cfg):
    """Only reopen a subthreshold debit at a visible unpause."""
    fps=cfg['sample_fps']
    if (fps<10 or before[2] is None or first[2] is None
            or before[2]-first[2]>=cfg['cast_drop_min']
            or first[0]-before[0]>1.4/fps):
        return None
    level=resume_control_level(first[1])
    if level<105:
        return None
    # The previous frame may already be bright: resuming can precede the
    # payment by a sample. Require a short plateau of dim controls before it.
    prior=[p for p in history if 0<first[0]-p[0]<=.20]
    dim=[p for p in prior if resume_control_level(p[1])<=level-40]
    if len(dim)<2 or first[0]-dim[-1][0]>.12:
        return None
    rois=cfg['portrait_rois']
    slot=moving_cancel_strip_slot(before[1],rois)
    if (slot is None or moving_cancel_strip_slot(dim[-1][1],rois)!=slot
            or moving_cancel_strip_slot(first[1],rois) is not None
            or not strict_front_fell(before,first,cfg,minimum=max(.95,cfg['cast_drop_min']))):
        return None
    return slot


def _resume_fill(sample,cfg):
    def edges(reader):
        a,b=(reader(sample[1],cfg,level) for level in (96,110))
        return (a+b)/2 if a is not None and b is not None and abs(a-b)<=.25 else None
    base=edges(meter_front)
    if base is not None and base>=9.65 and meter_capacity(cfg)>10:
        extended=edges(extended_meter_front)
        if extended is not None and extended>=base:
            return extended
    return base


def confirm_resume_payment(before,posts,history,slot,cfg,tess):
    """Corroborate the physical debit, old card, and battle HUD independently."""
    fps=cfg['sample_fps']
    rois=cfg['portrait_rois']
    first=posts[0]
    if (len(posts)<4 or any(b[0]-a[0]>1.4/fps for a,b in zip(posts,posts[1:]))
            or min(resume_control_level(p[1]) for p in posts)<resume_control_level(first[1])-22):
        return None
    high=_resume_fill(before,cfg)
    fills=[_resume_fill(p,cfg) for p in posts]
    if high is None or any(v is None for v in fills):
        return None
    drop=high-fills[0]
    if (not max(.95,cfg['cast_drop_min'])<=drop<=cfg['cast_drop_max']
            or max(fills)-min(fills)>.55):
        return None
    previous=[_resume_fill(p,cfg) for p in history[-3:] if p[0]<before[0]]
    if not any(v is not None and abs(high-v)<=.26 for v in previous):
        return None
    empties=[tuple(i for i,r in enumerate(rois) if empty_wordmark(card_preview(p[1],r,False)))
             for p in posts]
    hits=[k for k,e in enumerate(empties) if e==(slot,)]
    if not _uninterrupted(hits,2) or any(e and e!=(slot,) for e in empties):
        return None
    # A clip edit or unrelated hand change must not look like an unpause.
    for i,r in enumerate(rois):
        if i==slot:
            continue
        a=icon_feature(crop(before[1],r))[2]
        if any(aligned_gray_score(a,icon_feature(crop(posts[k][1],r))[2])<.72 for k in hits[:2]):
            return None
    pre_clock,early_clock,post_clock=ocr_batch(
        [crop(p[1],cfg['timer_roi']) for p in (before,first,posts[-1])],False,tess)
    if (not early_clock or not post_clock or not -.05<=early_clock[1]-post_clock[1]<=.55
            or (pre_clock and not -.05<=pre_clock[1]-early_clock[1]<=.40)):
        return None
    after_digits=ocr_batch([crop(p[1],cfg['cost_digit_roi']) for p in posts[-3:]],True,tess)
    if sum(v is not None and v==math.floor(f) for v,f in zip(after_digits,fills[-3:]))<2:
        return None
    # Use physical estimates for this one independently verified cast. The
    # normal detector and its thresholds are unchanged.
    def set_fill(p,fill):
        return p[0],p[1],fill
    evidence=[set_fill(p,f) for p,f in zip(posts,fills)]
    return set_fill(before,high),evidence[0],evidence,history


def resume_card_price(path,before,first,slot,cfg,tess,start,end):
    """Recover a clear top-left badge if coarse sampling skipped it."""
    rois=cfg['portrait_rois']
    bx,by,bw,bh=cfg['badge_rois'][slot]
    _,_,w,h=rois[slot]
    raised_badge=(bx+round(w*.18),by-round(h*.44),bw+2,bh+2)
    begin=max(start,before[0]-.05)
    stop=min(first[0]+.032,end if end is not None else math.inf)
    count=max(0,min(16,math.ceil((stop-begin)*60-1e-7)))
    try:
        nearby=review_frames(path,{**cfg,'sample_fps':60},begin,count) if count else []
    except (OSError,ValueError):
        nearby=[]
    clear=[]
    for im in (before[1],*nearby):
        if (resume_control_level(im)<resume_control_level(first[1])-24
                or moving_cancel_strip_slot(im,rois)!=slot):
            continue
        fill=_resume_fill((0,im,None),cfg)
        if fill is not None and abs(fill-before[2])<=.33:
            clear.append(im)
    if not clear:
        return None,None
    # Different animations may display a discounted badge. Use a plausible
    # read as corroboration, never require exact equality with the meter.
    prices=ocr_batch([crop(im,raised_badge) for im in clear],True,tess)
    drop=before[2]-first[2]
    agreed=[(v,im) for v,im in zip(prices,clear)
            if v is not None and 1<=v<=11 and abs(drop-v)<=.85]
    if not agreed or len({v for v,_ in agreed})!=1:
        return None,clear[-1]
    return agreed[-1]


def strict_front_fell(before,after,cfg,minimum=None):
    """Require two brightness readings to corroborate a true adjacent fall."""
    def observe(sample):
        return [meter_front(sample[1],cfg,level) for level in (96,110)]
    a,b=observe(before),observe(after)
    minimum=cfg['cast_drop_min'] if minimum is None else minimum
    return (all(v is not None for v in (*a,*b)) and abs(a[0]-a[1])<=.34
            and abs(b[0]-b[1])<=.34
            and all(x-y>=minimum for x,y in zip(a,b)))


def front_disagrees_with_drop(before,first,posts,cfg):
    """Reject spurious drops from the fast detector's narrow color band.

    The game changes the shade of filled segments at some charge levels.
    The stricter brightness edges can show the bar still filling while the
    quick hue count collapses. Only veto on agreeing independent readings;
    a hidden, extended, or unreadable edge is not evidence of no spend.
    """
    cap=meter_capacity(cfg)
    def agreeing_edges(sample):
        image=sample[1]
        ordinary=tuple(meter_front(image,cfg,level) for level in (96,110))
        a,b=ordinary
        if a is None or b is None or abs(a-b)>.34:
            return None
        if cap>10 and max(sample[2] or 0,(a+b)/2)>=9.65:
            extended=tuple(extended_meter_front(image,cfg,level) for level in (96,110))
            if all(v is not None for v in extended) and abs(extended[0]-extended[1])<=.22:
                return ordinary,extended
        return ordinary,None
    old=agreeing_edges(before)
    if old is None:
        return False
    old_base,old_extended=old
    if cap>10 and old_extended is None and sum(old_base)/2>=9.80:
        return False  # The ordinary edge cannot verify a clipped pre-cast balance.
    checks=[first,*[p for p in posts[1:] if p[0]-first[0]<=.151]][:4]
    edges=[agreeing_edges(p) for p in checks]
    # Require the immediate frame and at least one neighbor to contradict
    # the apparent spend at both brightness levels, not just on average.
    if not edges or edges[0] is None:
        return False
    readable=[v for v in edges if v is not None]
    tolerance=cfg['cast_drop_min']*.45
    if len(readable)<2:
        return False
    for normal,extended in readable:
        if any(a<b-tolerance for a,b in zip(normal,old_base)):
            return False
        if old_extended:
            if extended:
                if any(a<b-tolerance for a,b in zip(extended,old_extended)):
                    return False
            elif max(old_extended)-min(normal)>=max(.1,cfg['cast_drop_min']-.07):
                # The extension can temporarily fail its separator check.
                # The ordinary front is only a conservative lower bound:
                # a real spend must still be too large to fit that bound.
                return False
    return True



def build_event(before,first,posts,cfg,tess,students,cursor,prehistory=()):
    before_at,im1,b1=before
    sec,actor,_=first
    if not cfg.get('_verified_signed_bridge') and front_disagrees_with_drop(before,first,posts,cfg):
        return None
    pre,post=adjacent_frames(before,first,posts,prehistory,cfg)
    _,im2,b2=next((p for p in reversed(post) if p[2] is not None),first)
    timer,last_timer=ocr_batch([crop(actor,cfg['timer_roi']),crop(im1,cfg['timer_roi'])],False,tess)
    if timer and last_timer and abs(timer[1]-last_timer[1])>1.5:
        return None  # do not turn a seek, edit, or menu cut into a cast
    before_clock=last_timer
    if timer is None:
        if before_clock is None:
            for _,frame,_ in pre[1:]:
                before_clock=ocr(crop(frame,cfg['timer_roi']),False,tess)
                if before_clock:
                    break
        after_clock=None
        for _,frame,_ in post:
            after_clock=ocr(crop(frame,cfg['timer_roi']),False,tess)
            if after_clock:
                break
        if before_clock and after_clock and not -.05<=before_clock[1]-after_clock[1]<=.50:
            return None  # Readable clocks show an apparent edit.
        if after_clock and before_clock==after_clock:
            timer=before_clock  # Frozen game clock, same OCR on both sides.
    signed=(b1 is not None and b1<0) or (b2 is not None and b2<0)
    clock_from_neighbor=False
    if signed:
        digit_roi=cfg['cost_digit_roi']
        if not verified_signed_change(b1,b2):
            return None
        if b1>=0 and not blue_badge(im1,digit_roi):
            return None  # Uncovering an orange bar isn't a new payment.
        if b1<0 and not has_minus_sign(im1,digit_roi):
            return None
        if timer is not None and timer[1]>600 and not (before_clock and abs(before_clock[1]-timer[1])<1.5):
            timer=None
        if before_clock is not None and before_clock[1]>600 and timer is None:
            before_clock=None
        if timer is None and before_clock is None:
            reads=ocr_batch([crop(p[1],cfg['timer_roi']) for p in [*pre[:3],*post[:3]]],False,tess)
            reasonable=[v for v in reads if v and v[1]<=600]
            if len(reasonable)>=2 and max(v[1] for v in reasonable)-min(v[1] for v in reasonable)<=.55:
                timer=reasonable[len(reasonable)//2]
                clock_from_neighbor=True

        # The normal badge OCR strips a minus. For the orange period the
        # independently read hue+fill carry the signed value instead.
        d1,d2=ocr_batch([crop(im1,cfg['cost_digit_roi']),crop(im2,cfg['cost_digit_roi'])],True,tess)
        for v,d in ((b1,d1),(b2,d2)):
            if (not cfg.get('_verified_signed_bridge') and v is not None
                    and v<0 and d is not None and abs(abs(v)-d)>1.20):
                return None
        d1=None if b1 is not None and b1<0 else d1
        d2=None if b2 is not None and b2<0 else d2
        if b2 is not None and b2<0 and sum(
                p[2] is not None and p[2]<0 and has_minus_sign(p[1],cfg['cost_digit_roi'])
                for p in posts[:5])<2:
            return None
    else:
        d1,d2=ocr_batch([crop(im1,cfg['cost_digit_roi']),crop(im2,cfg['cost_digit_roi'])],True,tess)
    if not signed and cfg.get('_verify_meter_edge') and (
            d1 is None or d2 is None or d1<=d2 or
            sum(strict_front_fell(before,p,cfg,cfg['cast_drop_min']*.80)
                for p in posts[:5])<2):
        return None
    cap=meter_capacity(cfg)
    c1,c2=(b1 if signed and b1 is not None and b1<0 else calibrated_cost(b1,d1,cap),
           b2 if signed and b2 is not None and b2<0 else calibrated_cost(b2,d2,cap))
    min_drop=cfg['cast_drop_min']*.75
    # A sustained meter drop creates a row, even if the card/clock is
    # unreadable. A card animation or a cost badge alone never does.
    if b1 is None or first[2] is None or b2 is None or min(b1-first[2],b1-b2)<min_drop:
        return None
    if not any(p[2] is not None and b1-p[2]>=min_drop for p in posts[1:]):
        return None  # A one-frame dip is not a reliable cost reduction.
    if not signed and max(first[2],b2)<=.12 and d2!=0:
        # A fully concealed meter also looks like a zero-length fill. A real
        # spend to zero keeps its HUD digit; check another adjacent frame if
        # the chosen sample didn't read clearly.
        empty_frames=[actor,*(p[1] for p in post if p[1] is not im2)]
        if 0 not in ocr_batch([crop(im,cfg['cost_digit_roi']) for im in empty_frames],True,tess):
            return None
    if c1 is not None and c2 is not None and c1-c2<min_drop:
        return None
    spent=round(c1-c2,2) if c1 is not None and c2 is not None else None
    after=[p[1] for p in posts] or [actor]
    slot=cast_card_departure(im1,after,cfg)
    sample=pre[0]
    if slot is None:
        quick=quick_cast_slot(im1,[actor,*(p[1] for p in post)],cfg,tess,spent if spent is not None else b1-b2)
        hint=quick if quick is not None else raised_card(im1,cfg['portrait_rois'])
        slot=cast_card_departure(im1,after,cfg,hint) if hint is not None else None
    if slot is None:
        slot=recover_cast_card(im1,posts,pre,cfg)
    if slot is None:
        earlier=recover_cast_from_prior_view(before,posts,prehistory,cfg)
        if earlier is not None:
            slot,sample=earlier
    certain=slot is not None
    roi=cfg['portrait_rois'][slot] if certain else None
    student=match_card(sample[1],roi,slot==raised_card(sample[1],cfg['portrait_rois']),
                       students,cfg) if roi and students else ''
    if roi and students and not student:
        baseline=portrait_features(sample[1],cfg)[slot]
        names={name for p in pre if float((baseline*portrait_features(p[1],cfg)[slot]).sum())>=.82
               if (name:=match_card(p[1],roi,slot==raised_card(p[1],cfg['portrait_rois']),students,cfg))}
        if len(names)==1:
            student=names.pop()
    track=cfg.get('track_cursor',True)
    xy=locate_cursor(actor,cfg,cursor) if track else None
    if track and xy is None:
        xy=retry_cursor([p[1] for p in pre],[p[1] for p in post],cfg,cursor)
    clock=timer or before_clock
    cost=read_cost_before(im1,cfg,tess,d1,b1)
    if cost is None:
        cost=retry_pre_cost(pre,post,first,cfg,tess,d1,last_timer)
    # A HUD flash can temporarily shorten the raw bar. Prefer actual
    # before/after estimates when both are available.
    after_cost=read_cost_before(im2,cfg,tess,d2,b2) if cost is not None else None
    verified=cost is not None and after_cost is not None and cost-after_cost>=min_drop
    if cost is not None and after_cost is not None and not verified:
        return None
    if d1 is not None and d2 is not None and d2>d1 and not verified:
        return None  # Don't use a rough bar dip against a rising readable digit.
    row=dict(student=student,battle_time=clock[0] if clock else '',battle_seconds=clock[1] if clock else None,
             video_seconds=round(sec,3),
             cost_before=cost,cursor_x=xy[0] if xy else None,cursor_y=xy[1] if xy else None,
             notes='' if timer and not clock_from_neighbor else 'Time unclear',
             time_unclear=timer is None or clock_from_neighbor,
             portrait_slot=slot,portrait_certain=certain,track_cursor=track)
    if clock_from_neighbor:
        row['_clock_not_from_cast']=True
    if signed:
        row['debt_after']=round(c2,2)
    if sample is not pre[0]:
        row['_portrait_index']=next(i for i,p in enumerate(prehistory) if p is sample)
    row['status']='review' if row['time_unclear'] or missing_row_fields(row) else 'candidate'
    return row


def write_tables(out,rows,source,size):
    export_csv(out/'timeline.csv',rows)
    data=json.dumps(rows,ensure_ascii=False).replace('<','\\u003c')
    keys=json.dumps(CSV_HEADERS)
    w,h=size
    page=(ROOT/'review-template.html').read_text(encoding='utf-8')
    page=page.replace('[[TITLE_SOURCE]]',html.escape(source)).replace('[[SIZE]]',f'{w} × {h}')
    page=page.replace('[[KEYS]]',keys).replace('[[ROWS]]',data)
    (out/'review.html').write_text(page,encoding='utf-8')


def open_still(source,cfg,at):
    p=Path(source)
    if p.suffix.lower() in ('.png','.jpg','.jpeg','.bmp','.webp'):
        return normalize(Image.open(p).convert('RGB'),cfg)
    with tempfile.TemporaryDirectory(prefix='ba-still-') as temp:
        path=resolve_video(source,temp)
        frames=read_frames(path,cfg,at,at+max(.2,2/cfg['sample_fps']))
        try:
            return next(frames)[1]
        except StopIteration:
            raise ValueError('No frame at that video time.') from None
        finally:
            frames.close()


def inspect(source,cfg,at):
    tess=executable(cfg['tesseract'] or 'tesseract')
    im=open_still(source,cfg,at)
    digit=ocr(crop(im,cfg['cost_digit_roi']),True,tess)
    bar=bar_estimate(im,cfg)
    timer=ocr(crop(im,cfg['timer_roi']),False,tess)
    ts,cur=configured_assets(cfg)
    lifted=raised_card(im,cfg['portrait_rois'])
    return {'image_size':list(im.size),'battle_time':timer[0] if timer else None,
            'visible_cost_integer':digit,'blue_bar_raw_estimate':bar,
            'cost_estimate':read_cost_before(im,cfg,tess,digit,bar),
            'raised_card':lifted+1 if lifted is not None else None,
            'visible_cards':[match_card(im,roi,i==lifted,ts,cfg) for i,roi in enumerate(cfg['portrait_rois'])],
            'cursor':locate_cursor(im,cfg,cur)}


def register(source,cfg,conf,at,slot,student):
    if not 1<=slot<=len(cfg['portrait_rois']):
        raise ValueError('Slot is outside the configured set; slots start at 1.')
    if not student.strip():
        raise ValueError('Provide a student name.')
    from uuid import uuid4
    path=Path(conf).resolve()
    saved=json.loads(path.read_text(encoding='utf-8-sig'))
    (path.parent/'templates').mkdir(exist_ok=True)
    name='templates/portrait-'+uuid4().hex[:12]+'.png'
    im=open_still(source,cfg,at)
    card_views(im,cfg['portrait_rois'][slot-1],raised_card(im,cfg['portrait_rois'])==slot-1)[0].save(path.parent/name)
    saved['skills'].append({'student':student.strip(),'template':name})
    path.write_text(json.dumps(saved,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(f'Added {student} ({name})')


def set_cursor(source,cfg,conf,at,box,hotspot):
    x,y,w,h=box
    aw,ah=cfg['analysis_size']
    if x<0 or y<0 or w<5 or h<5 or x+w>aw or y+h>ah or not(0<=hotspot[0]<w and 0<=hotspot[1]<h):
        raise ValueError('Choose a 5×5 or larger crop in analysis pixels, with the cursor tip inside it.')
    path=Path(conf).resolve()
    saved=json.loads(path.read_text(encoding='utf-8-sig'))
    (path.parent/'templates').mkdir(exist_ok=True)
    im=open_still(source,cfg,at)
    crop(im,box).save(path.parent/'templates/cursor.png')
    saved['cursor'].update(template='templates/cursor.png',hotspot=hotspot)
    path.write_text(json.dumps(saved,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('Saved cursor template. Use inspect to verify the match before scanning.')


def timestamp(v):
    value=v.strip()
    if re.fullmatch(r'\d+(?::\d{1,2}){0,2}(?:\.\d+)?',value):
        try:
            parts=[float(p) for p in value.split(':')]
            n=sum(p*60**i for i,p in enumerate(reversed(parts)))
            if math.isfinite(n) and all(p<60 for p in parts[1:]):
                return n
        except (ValueError,OverflowError):
            pass
    raise argparse.ArgumentTypeError('Enter a timestamp like 0:33, 4:20.500, or 33 seconds (as 33).')


def main(args=None):
    cli=argparse.ArgumentParser(description='Blue Archive EX skill timeline from recorded footage.')
    cli.add_argument('--config',default=str(ROOT/'config.json'))
    sub=cli.add_subparsers(required=True,dest='command')
    a=sub.add_parser('analyze',help='scan video and save an editable review plus CSV/JSON')
    a.add_argument('source')
    a.add_argument('--start',type=timestamp,default=0)
    a.add_argument('--end',type=timestamp)
    a.add_argument('--out',required=True)
    a.add_argument('--defer-table',action='store_true',help=argparse.SUPPRESS)
    a.add_argument('--legacy-cast-matching',action='store_true',help='Use the previous cast matching for comparison')
    for mode in ('inspect','frame','register','cursor'):
        q=sub.add_parser(mode)
        q.add_argument('source')
        q.add_argument('--at',type=timestamp,default=0)
        if mode=='frame':
            q.add_argument('--out',required=True)
        elif mode=='register':
            q.add_argument('--slot',type=int,required=True)
            q.add_argument('--student',required=True)
        elif mode=='cursor':
            q.add_argument('--box',nargs=4,type=int,required=True,metavar=('X','Y','WIDTH','HEIGHT'))
            q.add_argument('--hotspot',nargs=2,type=int,default=[0,0],metavar=('DX','DY'))
    o=cli.parse_args(args)
    try:
        cfg=profile(o.config)
        if o.command=='analyze':
            analyze(o.source,cfg,o.out,o.start,o.end,o.defer_table,o.legacy_cast_matching)
        elif o.command=='inspect':
            print(json.dumps(inspect(o.source,cfg,o.at),indent=2,ensure_ascii=False))
        elif o.command=='frame':
            open_still(o.source,cfg,o.at).save(o.out)
        elif o.command=='register':
            register(o.source,cfg,o.config,o.at,o.slot,o.student)
        elif o.command=='cursor':
            set_cursor(o.source,cfg,o.config,o.at,o.box,o.hotspot)
    except (OSError,ValueError,KeyError,subprocess.SubprocessError) as e:
        print(f'Error: {e}',file=sys.stderr)
        return 1
    return 0


if __name__=='__main__':
    sys.exit(main())
