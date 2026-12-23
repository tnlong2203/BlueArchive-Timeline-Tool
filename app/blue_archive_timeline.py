"""Desktop workbench for Blue Archive footage; OCR runs locally."""
from __future__ import annotations

from datetime import datetime
from base64 import b64decode, b64encode
from dataclasses import asdict
from io import BytesIO
from hashlib import blake2b
from argparse import ArgumentTypeError
from http.client import HTTPException
import time
import json
import math
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import threading
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from uuid import uuid4

from PIL import Image, ImageTk

import timeline as engine
from jobs import ScanCancelled, ScanProcess
import row_check
import gap_review
import card_labels
import special_card_labels
import auto_calibrate
import scan_timing
import cast_playback
import app_updates

APP_VERSION = '1.0.59'
UPDATE_INTERVAL_MS = 5 * 60 * 1000
BASE = Path(__file__).resolve().parent
HOME = Path(os.environ.get('LOCALAPPDATA', Path.home() / '.local' / 'share')) / 'BlueArchiveTimeline'
DEMO = BASE / 'demo'
BG, PANEL, EDGE, TEXT, MUTED, ACCENT = '#0c1321','#152135','#293c57','#eef5ff','#a5b8d0','#76d7ff'
REGIONS = {
    'Battle clock': ('timer_roi', None), 'Cost digit': ('cost_digit_roi', None),
    'Blue cost bar': ('cost_bar_roi', None),
    **{f'Card {i + 1} portrait': ('portrait_rois', i) for i in range(3)},
    **{f'Card {i + 1} cost badge': ('badge_rois', i) for i in range(3)},
    'Cursor template': (None, None),
}
COLS = [('video_seconds','Video time',101),('battle_time','Battle time',101),
        ('cost_before','Cost',75),('student','Student',164),('cursor','Cursor (X, Y)',126),
        ('notes','Notes',125)]
EDIT = [('video_seconds','Video time'),('battle_time','Battle countdown'),
        ('cost_before','Cost before'),('student','Student'),('cursor','Cursor (X, Y)'),('manual_note','Notes')]


def session_output_override(settings):
    if 'session_output' in settings:
        return settings['session_output']
    legacy = settings.get('output')
    old_default = str(Path.home()/'Documents'/'Blue Archive Timelines')
    return legacy if legacy != old_default else None


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def put_json(path,value):
    p=Path(path)
    temp=p.with_suffix(p.suffix+'.part')
    temp.write_text(json.dumps(value,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    temp.replace(p)


def new_profile(home):
    home.mkdir(parents=True,exist_ok=True)
    dest=home/'config.json'
    if not dest.exists():
        defaults=read_json(BASE/'config.json')
        defaults['skills']=[]
        defaults['_fps_default_v34']=True
        p=defaults.get('cursor',{}).get('template')
        if p:
            defaults['cursor']['template']=str((BASE/p).resolve())
        put_json(dest,defaults)
    else:
        old=read_json(dest)
        changed=False
        if not old.get('_fps_default_v34'):
            if old.get('sample_fps')==20:
                old['sample_fps']=30
            old['_fps_default_v34']=True
            changed=True
        if old.get('skills'):
            old['skills']=[]
            changed=True
        if changed:
            put_json(dest,old)
        # Clean up only the auto-generated portrait files from older versions.
        # Do not delete cursor templates, external images or saved session evidence.
        folder=home/'templates'
        if not folder.is_symlink():
            for file in folder.glob('portrait-*.png'):
                if (re.fullmatch(r'portrait-[0-9a-f]{12}\.png',file.name)
                    and file.is_file() and not file.is_symlink()):
                    try:
                        file.unlink()
                    except OSError:
                        pass  # If another app still holds it open, retry on next launch.
    return dest


def portrait_record(student,icon):
    data=BytesIO()
    icon.save(data,format='PNG')
    return {'student':student,'image_png':b64encode(data.getvalue()).decode('ascii')}


def timeline_cost_text(value):
    """Round the on-screen Cost column without changing saved readings."""
    from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
    if value in (None, ''):
        return ''
    try:
        amount=Decimal(str(value))
        if not amount.is_finite():
            return ''
        amount=amount.quantize(Decimal('0.1'),rounding=ROUND_HALF_UP)
        return '0.0' if amount==0 else f'{amount:.1f}'
    except InvalidOperation:
        return ''


def validate_row(values, size):
    clean={k:(str(v).strip() if v is not None else '') for k,v in values.items()}
    for key in ('video_seconds','cost_before'):
        if clean.get(key):
            try:
                val=engine.timestamp(clean[key]) if key=='video_seconds' else float(clean[key])
            except Exception as exc:
                raise ValueError(f'Invalid {"video timestamp" if key=="video_seconds" else "cost"}.') from exc
            if not math.isfinite(val) or (key=='video_seconds' and val<0) or (key=='cost_before' and not -5<=val<=11):
                raise ValueError('Video time must be nonnegative and cost must be between -5 and 11.')
            clean[key]=round(val,3 if key=='video_seconds' else 2)
        else:
            clean[key]=None
    clock=clean.get('battle_time')
    parsed=engine.parse_timer(clock) if clock else None
    if clock and parsed is None:
        raise ValueError('Use MM:SS.mmm for battle countdown, or leave it blank.')
    if parsed:
        clean['battle_time'],clean['battle_seconds']=parsed
    else:
        clean['battle_seconds']=None
    point=clean.pop('cursor','')
    if point:
        if point.startswith('(') and point.endswith(')'):
            point=point[1:-1].strip()
        pair=re.fullmatch(r'(\d+)\s*,\s*(\d+)',point)
        if not pair:
            raise ValueError('Enter the cursor as (X, Y), for example (1021, 560), or leave it blank.')
        x,y=map(int,pair.groups())
        if not (0<=x<size[0] and 0<=y<size[1]):
            raise ValueError(f'Cursor must be within {size[0]} × {size[1]} pixels.')
        clean.update(cursor_x=x,cursor_y=y)
    else:
        clean.update(cursor_x=None,cursor_y=None)
    return clean


class ImageCanvas(tk.Canvas):
    def __init__(self,parent,pick=None,drag=False,zoomable=False,**kw):
        super().__init__(parent,bg=BG,highlightbackground=EDGE,highlightthickness=1,**kw)
        self.original=self.picture=None
        self.bounds=None
        self.pick=pick
        self.drag_enabled=drag
        self.first=None
        self.box=None
        self.overlays=[]
        self.zoom=1.
        self.center=(.5,.5)
        self.pan_start=None
        if zoomable:
            self.bind('<Control-MouseWheel>',self.wheel)
            self.bind('<Control-Button-4>',self.wheel)
            self.bind('<Control-Button-5>',self.wheel)
            self.bind('<ButtonPress-2>',self.start_pan)
            self.bind('<B2-Motion>',self.pan)
            self.bind('<ButtonRelease-2>',lambda e:setattr(self,'pan_start',None))
        self.bind('<Configure>',lambda e:self.paint())
        if pick:
            self.bind('<ButtonPress-1>',self.down)
            self.bind('<B1-Motion>',self.move)
            self.bind('<ButtonRelease-1>',self.up)

    def set(self,img,overlays=(),preserve_view=False):
        if img is not self.original and not preserve_view:
            self.zoom=1.
            self.center=(.5,.5)
            self.first=self.pan_start=None
        self.original=img
        self.overlays=list(overlays)
        self.paint()

    def fit(self):
        self.zoom=1.
        self.center=(.5,.5)
        self.first=self.pan_start=None
        self.paint()

    def wheel(self,e):
        if self.bounds is None or self.first is not None:
            return 'break'
        delta=getattr(e,'delta',0)
        steps=(1 if e.num==4 else -1) if e.num in (4,5) else (
            math.copysign(max(1,abs(delta)/120),delta) if delta else 0)
        zoom=max(1.,min(8.,self.zoom*1.24**steps))
        if zoom==self.zoom:
            return 'break'
        if zoom==1.:
            self.fit()
            return 'break'
        x,y,w,h=self.bounds
        cx,cy=self.winfo_width()/2,self.winfo_height()/2
        ratio=zoom/self.zoom
        self.center=tuple(max(0.,min(1.,v)) for v in (
            (e.x-x+(cx-e.x)/ratio)/w,(e.y-y+(cy-e.y)/ratio)/h))
        self.zoom=zoom
        self.paint()
        return 'break'

    def start_pan(self,e):
        if self.bounds and self.zoom>1 and self.first is None:
            self.pan_start=(e.x,e.y,self.center,self.bounds[2:])

    def pan(self,e):
        if self.pan_start:
            x,y,(cx,cy),(w,h)=self.pan_start
            self.center=tuple(max(0.,min(1.,v)) for v in (cx-(e.x-x)/w,cy-(e.y-y)/h))
            self.paint()

    def paint(self):
        self.delete('all')
        self.bounds=None
        if self.original is None:
            self.create_text(self.winfo_width()/2,self.winfo_height()/2,text='No frame loaded',fill=MUTED,font=('Segoe UI',12))
            return
        iw,ih=self.original.size
        w,h=max(1,self.winfo_width()-4),max(1,self.winfo_height()-4)
        factor=min(w/iw,h/ih)*self.zoom
        dw,dh=max(1,round(iw*factor)),max(1,round(ih*factor))
        def origin(area,total,center):
            if self.zoom==1.:
                return (area-total)//2+2
            low,high=sorted((0,area-total))
            return round(max(low,min(high,area/2-center*total)))+2
        x,y=origin(w,dw,self.center[0]),origin(h,dh,self.center[1])
        self.bounds=(x,y,dw,dh)
        l,t=max(2,x),max(2,y)
        r,b=min(w+2,x+dw),min(h+2,y+dh)
        source=((l-x)*iw/dw,(t-y)*ih/dh,(r-x)*iw/dw,(b-y)*ih/dh)
        viewport=self.original.resize((r-l,b-t),Image.Resampling.BILINEAR,box=source)
        self.picture=ImageTk.PhotoImage(viewport)
        self.create_image(l,t,image=self.picture,anchor='nw')
        for (rx,ry,rw,rh),label in self.overlays:
            rect=(x+rx*dw/iw,y+ry*dh/ih,x+(rx+rw)*dw/iw,y+(ry+rh)*dh/ih)
            self.create_rectangle(*rect,outline=ACCENT,width=2)
            if label:
                self.create_text(rect[0]+2,rect[1]-1,text=label,anchor='sw',fill=ACCENT,font=('Segoe UI',9,'bold'))

    def source_point(self,pos,clip=False):
        if self.bounds is None:
            return None
        x,y,w,h=self.bounds
        a,b=pos
        if not clip and not (x<=a<x+w and y<=b<y+h):
            return None
        iw,ih=self.original.size
        return (max(0,min(iw-1,int((a-x)*iw/w))),max(0,min(ih-1,int((b-y)*ih/h))))

    def down(self,e):
        if self.source_point((e.x,e.y)) is None:
            return
        self.first=(e.x,e.y)

    def move(self,e):
        if self.first is not None and self.drag_enabled:
            self.delete('drag')
            self.create_rectangle(*self.first,e.x,e.y,outline='#ffd576',width=2,tags='drag')

    def up(self,e):
        if self.first is None:
            return
        p=self.source_point(self.first,True)
        q=self.source_point((e.x,e.y),True)
        self.first=None
        self.delete('drag')
        if not self.drag_enabled:
            self.pick(q)
            return
        x,y=map(min,zip(p,q))
        w,h=abs(p[0]-q[0])+1,abs(p[1]-q[1])+1
        self.pick((x,y,w,h))


class ReferenceViews(tuple):
    """Verified alternate view without promoting an uncertain prediction."""
    def __new__(cls,images,clear_gray=None):
        result=super().__new__(cls,images)
        result.clear_gray=clear_gray
        return result


class MenuAction:
    """A menu command with a small ttk-style state interface."""
    def __init__(self, menu, label):
        self.menu=menu
        self.label=label
        self.index=menu.index('end')
        self.disabled=False

    def state(self, flags):
        self.disabled='disabled' in flags
        self.menu.entryconfigure(self.index,state='disabled' if self.disabled else 'normal')

    def instate(self,flags):
        return all(flag=='disabled' and self.disabled or flag=='!disabled' and not self.disabled
                   for flag in flags)

    def invoke(self):
        if not self.disabled:
            return self.menu.invoke(self.index)


def needs_review(row):
    return (bool(engine.missing_row_fields(row)) or engine.is_time_unclear(row) or engine.action_unclear(row)
            or (not row.get('student') and bool(row.get('student_match_review'))))


def next_review_index(rows, selected):
    if not rows:
        return None
    start=selected if isinstance(selected,int) and 0<=selected<len(rows) else -1
    for n in range(1,len(rows)+1):
        j=(start+n)%len(rows)
        if needs_review(rows[j]):
            return j
    return None


def card_display_box(frame,roi):
    """Fixed calibration guide showing both the raised and resting card."""
    x,y,w,h=roi
    left=max(0,x-round(.33*w))
    top=max(0,y-round(1.28*h))
    right=min(frame.width,x+w+round(.33*w))
    bottom=min(frame.height,y+h+round(.30*h))
    return left,top,right-left,bottom-top


class Workbench:
    def __init__(self,root,home=HOME,update_root=None):
        self.root=root
        self.update_root=update_root
        self.available_update=None
        self.checking_update=False
        self.manual_update_check=False
        self.update_check_job=None
        self.home=Path(home)
        self.config_path=new_profile(self.home)
        self.settings_path=self.home/'settings.json'
        self.settings=read_json(self.settings_path) if self.settings_path.exists() else {}
        self.cfg=engine.apply_launcher_tools(read_json(self.config_path))
        self.portrait_source=None
        self.source=tk.StringVar(value=self.settings.get('source',''))
        self.start=tk.StringVar(value=self.settings.get('start','0:00'))
        self.end=tk.StringVar(value=self.settings.get('end',''))
        self.track_cursor=tk.BooleanVar(value=self.settings.get('track_cursor',True))
        self.session_tracks_cursor=True
        self.scan_summary=tk.StringVar(value='')
        self.scan_progress_caption=None
        self.scan_started_at=None
        self.scan_elapsed=tk.StringVar(value='')
        self.at=tk.StringVar(value='0:00')
        self.width=tk.StringVar(value=str(self.cfg['output_size'][0]))
        self.height=tk.StringVar(value=str(self.cfg['output_size'][1]))
        self.fps=tk.StringVar(value=str(self.cfg['sample_fps']))
        self.cpu_workers=tk.StringVar(value=str(self.cfg.get('ocr_workers','Auto')))
        cap=self.cfg.get('cost_meter_cap','Auto')
        self.cost_cap=tk.StringVar(value=cap if cap=='Auto' else f'{cap:g}')
        self.default_output=app_updates.install_root(BASE)/'Timeline Sessions'
        self.output=tk.StringVar(value=session_output_override(self.settings) or str(self.default_output))
        self.notice=tk.StringVar(value='Ready. Choose a video or open a saved timeline.')
        self.selection=tk.StringVar(value='Battle clock')
        self.video_frame=None
        self.raw_preview=False
        self.frame_origin=''
        self.frame_sec=0.0
        self.rows=[]
        self.run_folder=None
        self.run_size=tuple(self.cfg['output_size'])
        self.is_demo=False
        self.busy=False
        self.scan_job=None
        self.message_queue=queue.Queue()
        self.cursor_box=None
        self.cursor_return=None
        self.evidence_image=None
        self.frame_viewer=None
        self.cast_clip=None
        self.session_scan_start=self.session_scan_end=None
        self.cast_clip_timer=None
        self.cast_clip_end=None
        self.cast_clip_next=None
        self.cast_clip_position=None
        self.cast_clip_still=None
        self.cast_clip_markers=((),())
        self.cast_playing_rows=()
        self.cast_play_selection=None
        self.cast_clip_overlay=()
        self.cast_clip_deadline=None
        self.cast_seek_source=None
        self.cast_seek_duration=None
        self.cast_seek_drag=False
        self.cast_seek_still=False
        self.row_check_window=None
        self.review_links={}
        self.naming=None
        self.redraw_naming=None
        self.auto_redraw_pending=False
        self.redraw_prompt_seen=set()
        self.name_suggestions={}
        self.last_removed=None
        self.text_columns=self.settings.get('text_columns',[key for key,_,_ in COLS])
        self.fit_theme()
        self.build()
        self.poll_id=self.root.after(75,self.poll)
        self.root.bind('<Destroy>',self.on_destroy,add='+')
        self.root.protocol('WM_DELETE_WINDOW',self.close)
        if self.update_root is not None:
            self.update_check_job=self.root.after(1200,self.scheduled_update_check)

    def fit_theme(self):
        r=self.root
        r.title('Blue Archive Timeline v'+APP_VERSION)
        r.geometry('1240x810')
        r.minsize(910,650)
        r.configure(bg=BG)
        s=ttk.Style(r)
        s.theme_use('clam')
        s.configure('.',font=('Segoe UI',10))
        s.configure('.',background=BG,foreground=TEXT,fieldbackground=PANEL,bordercolor=EDGE,
                    lightcolor=EDGE,darkcolor=EDGE,troughcolor=PANEL,focuscolor=ACCENT)
        s.configure('Panel.TFrame',background=PANEL)
        s.configure('Panel.TLabel',background=PANEL)
        s.configure('TLabel',background=BG,foreground=TEXT)
        s.configure('Muted.TLabel',foreground=MUTED)
        s.configure('Title.TLabel',foreground=ACCENT,font=('Segoe UI',23,'bold'))
        s.configure('Section.TLabel',font=('Segoe UI',14,'bold'))
        s.configure('TEntry',padding=6,insertcolor=TEXT)
        s.configure('Review.TEntry',padding=2,insertcolor=TEXT)
        s.configure('TCombobox',padding=5,insertcolor=TEXT)
        s.map('TCombobox',fieldbackground=[('readonly',PANEL)],foreground=[('readonly',TEXT)])
        s.configure('TButton',padding=(12,7),background=PANEL,foreground=TEXT)
        s.map('TButton',background=[('active',EDGE)],foreground=[('disabled',MUTED)])
        s.configure('Primary.TButton',background=ACCENT,foreground=BG,font=('Segoe UI',10,'bold'))
        s.map('Primary.TButton',background=[('active','#abedff'),('disabled',EDGE)])
        s.configure('TMenubutton',padding=(11,8),background=PANEL,foreground=TEXT,arrowcolor=TEXT)
        s.map('TMenubutton',background=[('active',EDGE)],foreground=[('disabled',MUTED)])
        s.configure('Primary.TMenubutton',background=ACCENT,foreground=BG,arrowcolor=BG,
                    font=('Segoe UI',10,'bold'))
        s.map('Primary.TMenubutton',background=[('active','#abedff'),('disabled',EDGE)])
        s.configure('Compact.TButton',padding=(9,5))
        s.configure('CompactPrimary.TButton',padding=(9,5),background=ACCENT,foreground=BG,
                    font=('Segoe UI',10,'bold'))
        s.map('CompactPrimary.TButton',background=[('active','#abedff'),('disabled',EDGE)])
        s.map('Compact.TButton',background=[('active',EDGE)])
        s.configure('TNotebook',tabmargins=(0,0,0,6))
        s.configure('TNotebook.Tab',padding=(18,7),background=PANEL,foreground=MUTED)
        s.map('TNotebook.Tab',background=[('selected',EDGE)],foreground=[('selected',TEXT)])
        s.configure('Treeview',rowheight=26,background=PANEL,fieldbackground=PANEL,foreground=TEXT)
        s.configure('Treeview.Heading',background=EDGE,foreground=TEXT,padding=(6,6))
        s.map('Treeview',background=[('selected','#274e79')],foreground=[('selected',TEXT)])
        s.configure('TScrollbar',background=EDGE,troughcolor=PANEL,arrowcolor=MUTED)
        s.configure('Horizontal.TProgressbar',background=ACCENT)

    def textbox(self,parent,height):
        return tk.Text(parent,height=height,wrap='word',bg=PANEL,fg=TEXT,
                       borderwidth=0,highlightthickness=1,highlightbackground=EDGE,
                       insertbackground=TEXT,selectbackground='#274e79',padx=9,pady=8)

    def button(self,parent,label,handler,primary=False):
        return ttk.Button(parent,text=label,command=handler,style='Primary.TButton' if primary else 'TButton')

    def menu_button(self,parent,label,primary=False,postcommand=None):
        button=ttk.Menubutton(parent,text=label,style='Primary.TMenubutton' if primary else 'TMenubutton',
                              takefocus=True)
        menu=tk.Menu(button,tearoff=False,bg=PANEL,fg=TEXT,activebackground=EDGE,
                     activeforeground=TEXT,disabledforeground=MUTED,
                     relief='solid',borderwidth=1,postcommand=postcommand)
        button.configure(menu=menu)
        return button,menu

    @staticmethod
    def menu_action(menu,label,callback):
        menu.add_command(label=label,command=callback)
        return MenuAction(menu,label)

    def build(self):
        outer=ttk.Frame(self.root,padding=(22,16))
        outer.pack(fill='both',expand=True)
        top=ttk.Frame(outer)
        top.pack(fill='x',pady=(0,9))
        brand=ttk.Frame(top)
        brand.pack(side='left',fill='x')
        ttk.Label(brand,text='Blue Archive Timeline',style='Title.TLabel').pack(anchor='w')
        ttk.Label(brand,text='Local video analyzer',style='Muted.TLabel').pack(anchor='w')
        common=ttk.Frame(top)
        common.pack(side='right',anchor='n',pady=7)
        self.open_session_button=self.button(common,'Open saved session…',self.browse_session)
        self.open_session_button.pack(side='left')
        self.settings_button=self.button(common,'Settings…',self.settings_dialog)
        self.settings_button.pack(side='left',padx=(7,0))
        version_box=ttk.Frame(common,style='Panel.TFrame',padding=(10,7))
        version_box.pack(side='left',padx=(7,0))
        self.version_label=ttk.Label(version_box,text='v'+APP_VERSION,style='Panel.TLabel')
        self.version_label.pack(side='left',padx=(0,12))
        self.update_dot=tk.Canvas(version_box,width=8,height=8,bg=PANEL,
                                  highlightthickness=0,borderwidth=0)
        self.update_dot.create_oval(0,0,8,8,fill='#ff6474',outline='')
        self.refresh_update_button=self.button(common,'Refresh',self.refresh_app_update)
        self.refresh_update_button.pack(side='left',padx=(5,0))
        self.tabs=ttk.Notebook(outer)
        self.tabs.pack(fill='both',expand=True)
        self.input=ttk.Frame(self.tabs,padding=12)
        self.cal=ttk.Frame(self.tabs,padding=12)
        self.review=ttk.Frame(self.tabs,padding=12)
        for f,label in [(self.input,'Video'),(self.review,'Timeline'),(self.cal,'Calibrate')]:
            self.tabs.add(f,text=label)
        self.build_input()
        self.build_calibration()
        self.build_review()
        self.tabs.bind('<<NotebookTabChanged>>',self.cast_preview_tab_changed,add='+')
        self.root.bind('<Escape>',self.cancel_cast_preview,add='+')
        foot=ttk.Frame(outer)
        foot.pack(side='bottom',before=self.tabs,fill='x',pady=(8,0))
        self.progress=ttk.Progressbar(foot,mode='indeterminate',length=140)
        self.elapsed_display=ttk.Label(foot,textvariable=self.scan_elapsed,style='Muted.TLabel')
        ttk.Label(foot,textvariable=self.notice,style='Muted.TLabel').pack(side='left',fill='x')

    def build_input(self):
        f=self.input
        f.columnconfigure(0,weight=1)
        f.rowconfigure(8,weight=1)
        ttk.Label(f,text='1. Choose a video',style='Section.TLabel').grid(row=0,column=0,sticky='w',pady=(0,5))
        ttk.Label(f,text='Choose a local file or paste a video link. Online videos may download first.',
                  style='Muted.TLabel').grid(row=1,column=0,sticky='w')
        line=ttk.Frame(f);line.grid(row=2,column=0,sticky='ew',pady=(6,18));line.columnconfigure(0,weight=1)
        self.source_entry=ttk.Entry(line,textvariable=self.source)
        self.source_entry.grid(row=0,column=0,sticky='ew')
        self.button(line,'Choose file…',self.browse_video).grid(row=0,column=1,padx=(9,0))
        ttk.Label(f,text='2. Set the video range',style='Section.TLabel').grid(row=3,column=0,sticky='w')
        times=ttk.Frame(f);times.grid(row=4,column=0,sticky='w',pady=(7,0))
        ttk.Label(times,text='Start').grid(row=0,column=0,padx=(0,7))
        ttk.Entry(times,textvariable=self.start,width=11).grid(row=0,column=1,padx=(0,16))
        ttk.Label(times,text='End').grid(row=0,column=2,padx=(0,7))
        ttk.Entry(times,textvariable=self.end,width=11).grid(row=0,column=3,padx=(0,10))
        self.button(times,'Use whole video',self.whole_video).grid(row=0,column=4)
        ttk.Label(f,text='Example: 0:33 to 4:20. Leave End blank to scan to the end.',
                  style='Muted.TLabel').grid(row=5,column=0,sticky='w',pady=(5,16))
        actions=ttk.Frame(f);actions.grid(row=6,column=0,sticky='ew',pady=(0,14))
        self.go=self.button(actions,'Analyze video',self.scan,True);self.go.pack(side='left')
        self.stop=self.button(actions,'Cancel analysis',self.cancel_scan)
        self.stop.state(['disabled'])
        self.track_control=ttk.Checkbutton(actions,text='Track cursor',variable=self.track_cursor)
        self.track_control.pack(side='left',padx=(16,0))
        status=ttk.Frame(f);status.grid(row=7,column=0,sticky='ew',pady=(0,6))
        self.log_toggle=self.button(status,'Show analysis log',lambda:self.set_log_visible(not self.log_visible))
        self.log_toggle.pack(side='left')
        ttk.Label(status,textvariable=self.scan_summary,style='Muted.TLabel').pack(side='left',padx=(12,0))
        self.log=self.textbox(f,9);self.log.grid(row=8,column=0,sticky='nsew')
        self.set_log_visible(False)
        self.logline('Choose a video and press Analyze video. If the HUD is being misread, use Calibrate.')

    def set_log_visible(self,visible):
        self.log_visible=bool(visible)
        if visible:
            self.log.grid()
            self.input.rowconfigure(8,weight=1)
            self.log_toggle.configure(text='Hide analysis log')
        else:
            self.log.grid_remove()
            self.input.rowconfigure(8,weight=0)
            self.log_toggle.configure(text='Show analysis log')

    def show_cancel(self,visible):
        if visible:
            self.stop.pack(side='left',padx=(8,0),before=self.track_control)
        else:
            self.stop.pack_forget()

    def whole_video(self):
        self.start.set('0:00')
        self.end.set('')

    def settings_dialog(self):
        win=tk.Toplevel(self.root);win.title('Analysis settings');win.transient(self.root)
        win.configure(bg=BG)
        box=ttk.Frame(win,padding=16);box.pack(fill='both',expand=True)
        specs=[('Coordinate width',self.width),('Coordinate height',self.height),
               ('Samples per second',self.fps),('Save sessions in',self.output)]
        for i,(label,var) in enumerate(specs):
            ttk.Label(box,text=label).grid(row=i,column=0,sticky='w',padx=(0,8))
            ttk.Entry(box,textvariable=var,width=38).grid(row=i,column=1,sticky='ew',pady=4)
        self.button(box,'Choose folder',self.choose_output).grid(row=3,column=2,padx=(7,0))
        ttk.Label(box,text='Max cost').grid(row=4,column=0,sticky='w')
        ttk.Combobox(box,textvariable=self.cost_cap,state='readonly',values=('Auto','10','10.5','11')).grid(
            row=4,column=1,sticky='ew',pady=4)
        ttk.Label(box,text='CPU workers (OCR)').grid(row=5,column=0,sticky='w')
        ttk.Combobox(box,textvariable=self.cpu_workers,state='readonly',values=('Auto','1','2','4')).grid(
            row=5,column=1,sticky='ew',pady=4)
        self.button(box,'Setup paths',self.dependency_dialog).grid(row=6,column=0,sticky='w',pady=(10,0))
        self.button(box,'Import URL once',self.import_url).grid(row=6,column=1,sticky='w',pady=(10,0))
        def save():
            if self.persist_cfg():
                self.store_settings()
                win.destroy()
        self.button(box,'Save',save,True).grid(row=6,column=2,sticky='e',pady=(10,0))

    def build_calibration(self):
        f=self.cal
        f.columnconfigure(0,weight=4)
        f.columnconfigure(1,weight=2,minsize=270)
        f.rowconfigure(1,weight=1)
        header=ttk.Frame(f);header.grid(row=0,column=0,columnspan=2,sticky='ew',pady=(0,10))
        ttk.Entry(header,textvariable=self.at,width=12).pack(side='left')
        self.button(header,'Load frame',lambda:self.load_frame(False)).pack(side='left',padx=7)
        self.button(header,'Open screenshot',self.load_screenshot).pack(side='left')
        self.button(header,'Set gameplay crop',lambda:self.load_frame(True)).pack(side='left',padx=7)
        self.button(header,'Test readings',self.test_frame).pack(side='left')
        self.button(header,'Fit frame',lambda:self.preview.fit()).pack(side='left',padx=(7,0))
        self.button(header,'Auto calibrate…',self.auto_calibrate,True).pack(side='right')
        self.preview=ImageCanvas(f,pick=self.cal_select,drag=True,zoomable=True,width=680,height=380)
        self.preview.grid(row=1,column=0,sticky='nsew',padx=(0,13))
        side=ttk.Frame(f);side.grid(row=1,column=1,sticky='nsew');side.columnconfigure(0,weight=1);side.rowconfigure(6,weight=1)
        ttk.Label(side,text='Select a HUD item',style='Section.TLabel').grid(row=0,column=0,sticky='w')
        ttk.Combobox(side,textvariable=self.selection,state='readonly',values=list(REGIONS)).grid(row=1,column=0,sticky='ew',pady=5)
        self.cal_note=tk.StringVar(value='Draw a box on the preview. Ctrl + scroll to zoom; middle-drag to pan.')
        ttk.Label(side,textvariable=self.cal_note,wraplength=260,style='Muted.TLabel').grid(row=2,column=0,sticky='w',pady=(0,8))
        labels=ttk.Frame(side);labels.grid(row=3,column=0,sticky='ew',pady=(0,10))
        for caption,fn in [('Label card',self.label_card),('Save profile',self.persist_cfg)]:
            self.button(labels,caption,fn).pack(side='left',padx=(0,3))
        ttk.Label(side,text='Labeled portraits').grid(row=4,column=0,sticky='w',pady=(4,3))
        roster=ttk.Frame(side);roster.grid(row=5,column=0,sticky='nsew');roster.columnconfigure(0,weight=1)
        self.roster=ttk.Treeview(roster,show='tree headings',height=3,selectmode='browse')
        self.roster.heading('#0',text='Student')
        self.roster.column('#0',width=240,minwidth=100)
        self.roster.grid(row=0,column=0,sticky='ew')
        self.button(roster,'Remove selected label',self.remove_card).grid(row=1,column=0,sticky='w',pady=5)
        self.ocr_readout=self.textbox(side,2);self.ocr_readout.grid(row=6,column=0,sticky='nsew')
        self.update_roster()

    def build_review(self):
        f=self.review
        f.rowconfigure(1,weight=1)
        f.columnconfigure(0,weight=3,minsize=452)
        f.columnconfigure(1,weight=2,minsize=325)
        bar=ttk.Frame(f);bar.grid(row=0,column=0,columnspan=2,sticky='ew',pady=(0,10))
        outputs=ttk.Frame(bar);outputs.pack(fill='x')
        self.export_button,self.export_menu=self.menu_button(outputs,'Export',True)
        self.export_button.pack(side='left')
        self.menu_action(self.export_menu,'CSV spreadsheet…',self.export)
        self.menu_action(self.export_menu,'Plain text…',self.export_text_dialog)
        self.row_actions,self.row_actions_menu=self.menu_button(outputs,'Row actions',postcommand=self.refresh_menu_states)
        self.row_actions.pack(side='left',padx=(6,0))
        self.name_action=self.menu_action(self.row_actions_menu,'Name students…',self.name_students)
        self.menu_action(self.row_actions_menu,'Add row',self.add_row)
        self.remove_button=self.menu_action(self.row_actions_menu,'Remove selected row',self.delete_row)
        self.undo_remove=self.menu_action(self.row_actions_menu,'Undo removal',self.restore_row)
        self.remove_button.state(['disabled'])
        self.undo_remove.state(['disabled'])
        self.row_actions_menu.add_separator()
        self.cost_action=self.menu_action(self.row_actions_menu,'Fill missing costs…',self.find_costs)
        self.cursor_action=self.menu_action(self.row_actions_menu,'Set up cursor…',self.cursor_setup_from_cast)
        self.next_issue=self.button(outputs,'Next to review',self.select_next_issue)
        self.next_issue.pack(side='left',padx=(6,0))
        self.undo_quick=self.button(outputs,'Undo removal',self.restore_row)
        self.counter=tk.StringVar(value='No session loaded')
        ttk.Label(outputs,textvariable=self.counter,style='Muted.TLabel').pack(side='right')
        self.review_hint=tk.StringVar(value='Analyze a video or open a saved session to see its casts.')
        legend=ttk.Frame(bar);legend.pack(fill='x',pady=(6,0))
        ttk.Label(legend,textvariable=self.review_hint,style='Muted.TLabel').pack(side='left')
        self.legend_missing=ttk.Label(legend,text='● Missing info',foreground='#f5a8b3')
        self.legend_review=ttk.Label(legend,text='● Check name or time',foreground='#f0c87d')
        body=ttk.Frame(f);body.grid(row=1,column=0,sticky='nsew',padx=(0,12));body.rowconfigure(0,weight=1);body.columnconfigure(0,weight=1)
        self.table=ttk.Treeview(body,columns=[k for k,_,_ in COLS],show='headings',selectmode='browse')
        self.table.grid(row=0,column=0,sticky='nsew')
        ys=ttk.Scrollbar(body,orient='vertical',command=self.table.yview);ys.grid(row=0,column=1,sticky='ns')
        xs=ttk.Scrollbar(body,orient='horizontal',command=self.table.xview);xs.grid(row=1,column=0,sticky='ew')
        def horizontal_scroll(first,last):
            xs.set(first,last)
            if float(first)<=0 and float(last)>=.999:
                xs.grid_remove()
            else:
                xs.grid()
        self.table.configure(yscrollcommand=ys.set,xscrollcommand=horizontal_scroll)
        for key,label,width in COLS:
            self.table.heading(key,text='Cursor' if key=='cursor' else label)
            self.table.column(key,width=width,stretch=False,minwidth=48)
        self.table.bind('<Configure>',self.fit_timeline_columns)
        self.table.tag_configure('playing',background='#175879',foreground='#ffffff')
        self.table.tag_configure('missing',background='#4d2636',foreground='#fff0f1')
        self.table.tag_configure('student_review',background='#47391f',foreground='#fff3cb')
        self.table.bind('<<TreeviewSelect>>',self.select_timeline_row)
        side=ttk.Frame(f);side.grid(row=1,column=1,sticky='nsew');side.columnconfigure(1,weight=1);side.rowconfigure(1,weight=1,minsize=70)
        preview_head=ttk.Frame(side);preview_head.grid(row=0,column=0,columnspan=2,sticky='ew')
        self.cast_preview_title=tk.StringVar(value='Cast frame')
        ttk.Label(preview_head,textvariable=self.cast_preview_title,style='Section.TLabel').pack(side='left')
        self.inspect_button=ttk.Button(preview_head,text='Inspect frames…',command=self.open_frame_viewer,
                                       style='Compact.TButton')
        self.inspect_button.pack(side='right')
        self.play_cast_button=ttk.Button(preview_head,text='Play preview',command=self.toggle_cast_preview,
                                         style='Compact.TButton')
        self.play_cast_button.pack(side='right',padx=(0,5))
        self.evidence=ImageCanvas(side,width=420,height=240)
        self.evidence.grid(row=1,column=0,columnspan=2,sticky='nsew',pady=(6,8))
        self.evidence.bind('<Button-1>',self.open_frame_viewer)
        player=ttk.Frame(side);player.grid(row=2,column=0,columnspan=2,sticky='ew',pady=(0,5))
        player.columnconfigure(0,weight=1)
        self.cast_seek_value=tk.DoubleVar(value=0)
        self.cast_seek_label=tk.StringVar(value='Video time')
        self.cast_seek_bar=ttk.Scale(player,from_=0,to=1,variable=self.cast_seek_value,takefocus=True)
        self.cast_seek_bar.grid(row=0,column=0,sticky='ew',padx=(0,6))
        self.cast_seek_bar.state(['disabled'])
        ttk.Label(player,textvariable=self.cast_seek_label,style='Muted.TLabel').grid(row=0,column=1)
        for event,handler in (('<Button-1>',self.cast_seek_press),('<B1-Motion>',self.cast_seek_motion),
                              ('<ButtonRelease-1>',self.cast_seek_release),('<Left>',self.cast_seek_key),
                              ('<Right>',self.cast_seek_key),('<Home>',self.cast_seek_key),('<End>',self.cast_seek_key)):
            self.cast_seek_bar.bind(event,handler)
        editor=ttk.Frame(side);editor.grid(row=3,column=0,columnspan=2,sticky='ew')
        editor.columnconfigure(1,weight=1,minsize=67)
        editor.columnconfigure(3,weight=1,minsize=67)
        self.review_vars={}
        editor_labels={**dict(EDIT),'battle_time':'Battle time','cost_before':'Cost','cursor':'Cursor X, Y'}
        base_layout=(('video_seconds',0,0,1),('battle_time',0,2,1),('student',1,0,3),
                     ('cost_before',2,0,1),('cursor',2,2,1),('manual_note',3,0,3))
        for k,line,col,span in base_layout:
            ttk.Label(editor,text=editor_labels[k],style='Muted.TLabel').grid(
                row=line,column=col,sticky='w',padx=(6 if col else 0,5),pady=2)
            var=self.review_vars[k]=tk.StringVar()
            if k=='student':
                self.student_entry=ttk.Combobox(editor,textvariable=var,width=14,
                   values=self.roster_names(),postcommand=lambda:self.student_entry.configure(values=self.roster_names()))
                widget=self.student_entry
            else:
                widget=ttk.Entry(editor,textvariable=var,style='Review.TEntry',width=9)
            widget.grid(row=line,column=col+1,columnspan=span,sticky='ew',pady=(1,1))
        self.timing_flag=tk.BooleanVar()
        ttk.Checkbutton(editor,text='Time unclear',variable=self.timing_flag).grid(
                         row=4,column=1,columnspan=3,sticky='w',pady=(2,0))
        self.student_choices=ttk.Frame(side)
        self.student_choices.grid(row=4,column=0,columnspan=2,sticky='ew',pady=(0,1))
        b=ttk.Frame(side);b.grid(row=5,column=0,columnspan=2,sticky='ew',pady=(5,0))
        self.save_button=ttk.Button(b,text='Save row',command=self.save_row,style='CompactPrimary.TButton')
        self.save_button.pack(side='left')
        self.check_selected=ttk.Button(b,text='Check row…',command=self.check_row,style='Compact.TButton')
        self.check_selected.pack(side='left',padx=(6,0))
        self.check_selected.state(['disabled'])
        self.missing_hint=tk.StringVar()
        self.row_detail=ttk.Label(side,textvariable=self.missing_hint,style='Muted.TLabel',wraplength=298)
        self.row_detail.grid(row=5,column=0,columnspan=2,sticky='w',pady=(4,0))
        self.cursor_hint=tk.StringVar()
        self.cursor_detail=ttk.Label(side,textvariable=self.cursor_hint,style='Muted.TLabel',wraplength=298)
        self.cursor_detail.grid(row=6,column=0,columnspan=2,sticky='w')
        self.review_compact=False
        def sidesize(event):
            self.review_compact=event.height<395
            for lab in (self.row_detail,self.cursor_detail):
                lab.configure(wraplength=max(270,event.width-9))
            if self.review_compact:
                self.cursor_detail.grid_remove()
            elif self.cursor_hint.get():
                self.cursor_detail.grid()
        side.bind('<Configure>',sidesize)

        self.sync_review()

    def fit_timeline_columns(self,event):
        bases=(82,84,48,93,92,56)
        extra=max(0,event.width-3-sum(bases))
        for rank,(key,_,_width) in enumerate(COLS):
            weight=(12,14,8,30,10,26)[rank]
            self.table.column(key,width=bases[rank]+extra*weight//100)

    def refresh_menu_states(self):
        if self.rows:
            if not self.legend_missing.winfo_manager():
                self.legend_missing.pack(side='left')
                self.legend_review.pack(side='left',padx=(12,0))
        else:
            self.legend_missing.pack_forget()
            self.legend_review.pack_forget()
        has_session=bool(self.run_folder) and not self.is_demo and not self.busy
        has_rows=has_session and bool(self.rows)
        def state(w,enabled):
            w.state(['!disabled' if enabled else 'disabled'])
        state(self.export_button,bool(self.rows) and not self.busy)
        state(self.row_actions,has_session)
        state(self.name_action,has_rows)
        state(self.cursor_action,has_session)
        state(self.cost_action,has_rows and any(r.get('cost_before') in (None,'') for r in self.rows))
        state(self.remove_button,has_rows and self.current() is not None)
        state(self.undo_remove,has_session and self.last_removed is not None)
        if self.last_removed is not None and has_session:
            if not self.undo_quick.winfo_manager():
                self.undo_quick.pack(side='left',padx=(6,0))
        else:
            self.undo_quick.pack_forget()
        state(self.next_issue,has_rows and any(needs_review(r) for r in self.rows))
        state(self.open_session_button,not self.busy)
        state(self.settings_button,not self.busy)
        state(self.refresh_update_button,not self.busy)
        i=self.current()
        timed=(i is not None and i<len(self.rows)
               and self.playback_bounds(i) is not None)
        state(self.play_cast_button,self.cast_clip is not None or (timed and not self.busy))
        self.refresh_cast_seek()

    def editor_snapshot(self):
        return tuple(v.get() for v in self.review_vars.values())+(self.timing_flag.get(),)

    def select_next_issue(self):
        if self.busy:
            return
        selected=self.current()
        j=next_review_index(self.rows,selected)
        if j is None:
            self.notice.set('No rows are flagged for review.')
            return
        if j==selected:
            self.notice.set('This is the only row flagged for review.')
            return
        if selected is not None and self.editor_snapshot()!=getattr(self,'review_snapshot',None):
            if not messagebox.askyesno('Unsaved row edits','Discard unsaved edits and go to the next flagged row?',
                                       parent=self.root):
                return
        self.refresh_rows(j,rebuild=False)
        self.sync_review()
        self.table.focus_set()

    def logline(self,text):
        self.log.insert('end',str(text)+'\n')
        self.log.see('end')

    def safe(self,fn):
        try:
            return fn()
        except (ValueError,OSError,KeyError,TypeError,ArgumentTypeError) as exc:
            messagebox.showerror('Blue Archive Timeline',str(exc),parent=self.root)
            return None

    def poll(self):
        try:
            while True:
                name,data=self.message_queue.get_nowait()
                if name=='log':
                    self.logline(data)
                    if self.scan_progress_caption is None:
                        self.notice.set(data[:130])
                elif name=='app_update':
                    self.receive_update_check(*data)
                elif name=='cast_duration':
                    source,duration=data
                    if source==self.cast_seek_source:
                        self.cast_seek_duration=duration
                        self.refresh_cast_seek()
                elif name=='scan_started':
                    self.scan_started_at=data
                    self.elapsed_display.pack(side='right',padx=(10,0))
                elif name=='scan_progress':
                    caption,phase,value=data
                    self.scan_progress_caption=caption
                    if value is None:
                        if str(self.progress['mode'])!='indeterminate':
                            self.progress.configure(mode='indeterminate')
                            self.progress.start(12)
                        self.notice.set(f'{caption}: {phase}…')
                    else:
                        if str(self.progress['mode'])!='determinate':
                            self.progress.stop()
                            self.progress.configure(mode='determinate',maximum=100)
                        self.progress.configure(value=value)
                        self.notice.set(f'{caption}: {phase}… {value}%')
                elif name=='done':
                    self.busy=False
                    self.scan_progress_caption=None
                    self.scan_started_at=None
                    self.scan_elapsed.set('')
                    self.elapsed_display.pack_forget()
                    self.progress.stop()
                    self.progress.pack_forget()
                    self.go.state(['!disabled'])
                    callback,result,error=data
                    self.stop.state(['disabled'])
                    self.show_cancel(False)
                    self.scan_job=None
                    self.refresh_menu_states()
                    if isinstance(error,ScanCancelled):
                        self.notice.set('Analysis canceled. No session was saved.')
                        self.logline('Analysis canceled. Choose a range and analyze again whenever ready.')
                    elif error:
                        self.notice.set('Could not finish. See the message or the Video tab log.')
                        self.logline(error)
                        self.set_log_visible(True)
                        messagebox.showerror('Could not finish',error,parent=self.root)
                    else:
                        self.notice.set('Ready')
                        self.safe(lambda:callback(result))
        except queue.Empty:
            pass
        if self.scan_started_at is not None:
            self.scan_elapsed.set('Elapsed: '+scan_timing.live_elapsed_label(time.perf_counter()-self.scan_started_at))
        self.poll_id=self.root.after(75,self.poll)

    def on_destroy(self,event):
        if event.widget is self.root:
            self.halt_cast_decoder()
            self.root.after_cancel(self.poll_id)
            if self.update_check_job is not None:
                self.root.after_cancel(self.update_check_job)
            self.cfg['skills'].clear()
            self.portrait_source=None

    def scheduled_update_check(self):
        self.check_app_update()
        self.update_check_job=self.root.after(UPDATE_INTERVAL_MS,self.scheduled_update_check)

    def refresh_app_update(self):
        if self.busy:
            self.notice.set('Wait for the current operation to finish before checking for updates.')
            return
        if self.update_root is None:
            self.notice.set('In-app updates are available in the installed Windows app.')
        else:
            self.notice.set('Checking for app updates…')
            self.check_app_update(manual=True)

    def check_app_update(self,manual=False):
        self.manual_update_check=self.manual_update_check or manual
        if self.checking_update:
            return
        self.checking_update=True
        def check():
            try:
                result=(app_updates.check(APP_VERSION),True)
            except (OSError,ValueError,HTTPException):
                result=(None,False)
            self.message_queue.put(('app_update',result))
        threading.Thread(target=check,daemon=True).start()

    def receive_update_check(self,release,succeeded):
        manual=self.manual_update_check
        self.manual_update_check=self.checking_update=False
        if succeeded:
            self.available_update=release
            if release:
                self.update_dot.place(relx=1,x=-8,rely=.5,anchor='e')
            else:
                self.update_dot.place_forget()
        if manual and not self.busy:
            if succeeded and release:
                self.notice.set(f'App update v{release.version} available.')
                self.offer_app_update()
            elif succeeded:
                self.notice.set('Blue Archive Timeline is up to date.')
            else:
                self.notice.set('Could not check for updates. Try again when online.')

    def offer_app_update(self):
        release=self.available_update
        if not release or self.busy:
            return
        selected=self.current()
        if (selected is not None and getattr(self,'review_snapshot',None) is not None
            and self.editor_snapshot()!=self.review_snapshot):
            messagebox.showinfo('App update','Save your row edits before updating.',parent=self.root)
            return
        if not messagebox.askyesno('App update',
                                   f'Install v{release.version} and restart? Saved timelines and settings will stay on this computer.',
                                   parent=self.root):
            return
        def start():
            self.store_settings()
            root=self.update_root
            def install():
                package=app_updates.stage(root,release)
                try:
                    if (package.package/'app'/'requirements.txt').read_bytes().splitlines()!= (BASE/'requirements.txt').read_bytes().splitlines():
                        raise ValueError('This release changes Python dependencies. Install it from GitHub Releases and run setup once.')
                    app_updates.activate(root,package)
                except Exception:
                    shutil.rmtree(package.package,ignore_errors=True)
                    raise
            self.background('Downloading and verifying the update…',install,lambda _:self.root.after_idle(self.root.destroy))
        self.safe(start)

    def background(self,message,worker,then,cancel_job=None):
        if self.busy:
            self.notice.set('Wait for the current operation to finish.')
            return
        self.busy=True
        self.scan_job=cancel_job
        self.go.state(['disabled'])
        self.stop.state(['!disabled'] if cancel_job else ['disabled'])
        self.show_cancel(cancel_job is not None)
        self.refresh_menu_states()
        self.progress.configure(mode='indeterminate',value=0)
        self.progress.pack(side='right',padx=(10,0))
        self.progress.start(12)
        self.notice.set(message)
        self.logline(message)
        def thread():
            try:
                result=worker()
            except ScanCancelled as exc:
                self.message_queue.put(('done',(then,None,exc)))
            except Exception as exc:
                self.message_queue.put(('done',(then,None,str(exc))))
            else:
                self.message_queue.put(('done',(then,result,None)))
        threading.Thread(target=thread,daemon=True).start()

    def cancel_scan(self):
        if self.scan_job is not None and self.scan_job.cancel():
            self.stop.state(['disabled'])
            self.notice.set('Stopping analysis…')
            self.logline('Stopping analysis…')

    def dependency_dialog(self):
        win=tk.Toplevel(self.root);win.title('Executable paths');win.configure(bg=BG)
        win.transient(self.root);win.resizable(False,False)
        box=ttk.Frame(win,padding=16);box.pack(fill='both',expand=True)
        vals={}
        for i,(key,label) in enumerate([('ffmpeg','FFmpeg'),('tesseract','Tesseract')]):
            vals[key]=tk.StringVar(value=self.cfg.get(key,''))
            ttk.Label(box,text=label).grid(row=i,column=0,sticky='w')
            ttk.Entry(box,textvariable=vals[key],width=47).grid(row=i,column=1,sticky='ew',padx=8,pady=5)
            def choose(v=vals[key]):
                p=filedialog.askopenfilename(parent=win)
                if p:v.set(p)
            self.button(box,'Browse',choose).grid(row=i,column=2)
        def save():
            self.cfg.update({k:v.get().strip() or ('ffmpeg' if k=='ffmpeg' else '') for k,v in vals.items()})
            self.persist_cfg()
            win.destroy()
        self.button(box,'Save paths',save,True).grid(row=2,column=1,sticky='e',pady=(10,0))

    def browse_video(self):
        p=filedialog.askopenfilename(parent=self.root,filetypes=[('Video files','*.mp4 *.mkv *.webm *.mov *.avi *.m4v'),('All files','*.*')])
        if p:self.source.set(p)

    def choose_output(self):
        p=filedialog.askdirectory(parent=self.root)
        if p:self.output.set(p)

    def store_settings(self):
        output=self.output.get().strip()
        put_json(self.settings_path,{'source':self.source.get(),
                  'session_output':output if output and Path(output)!=self.default_output else None,
                  'start':self.start.get().strip() or '0:00','end':self.end.get().strip(),
                  'track_cursor':self.track_cursor.get(),'text_columns':self.text_columns})

    def persist_cfg(self):
        def run():
            w,h,fps=int(self.width.get()),int(self.height.get()),float(self.fps.get())
            if not 1<=w<=16384 or not 1<=h<=16384:
                raise ValueError('Output dimensions must be between 1 and 16384 pixels.')
            if not math.isfinite(fps) or not 1<=fps<=60:
                raise ValueError('Sample rate must be between 1 and 60.')
            cap=self.cost_cap.get()
            workers=self.cpu_workers.get()
            draft=dict(self.cfg,output_size=[w,h],sample_fps=fps,ocr_workers='Auto' if workers=='Auto' else int(workers),cost_meter_cap='Auto' if cap=='Auto' else float(cap))
            disk={**draft,'skills':[]}
            try:
                tmp=self.home/'validate-config.json'
                put_json(tmp,disk)
                engine.profile(tmp)
            finally:
                if tmp.exists():tmp.unlink()
            put_json(self.config_path,disk)
            self.cfg=draft
            self.notice.set('Calibration profile saved locally.')
            return True
        return self.safe(run)

    def import_url(self):
        source=self.source.get().strip()
        if not source.startswith(('https://','http://')):
            messagebox.showinfo('Import URL','Paste the public video link in the Video tab first.',parent=self.root)
            return
        out=self.home/'Imported videos'/uuid4().hex[:10]
        def work():
            out.mkdir(parents=True)
            try:
                return engine.resolve_video(source,out)
            except Exception:
                shutil.rmtree(out,ignore_errors=True)
                raise
        def done(path):
            self.source.set(path);self.store_settings()
            self.notice.set('Video imported. The same local copy will be used for preview and scanning.')
        self.background('Importing video once…',work,done)

    def scan(self):
        def start_scan():
            src=self.source.get().strip()
            if not src:
                raise ValueError('Choose a local video or paste a URL.')
            if not src.startswith(('https://','http://')):
                src=str(Path(src).expanduser().resolve())
            a=engine.timestamp(self.start.get().strip() or '0')
            b=engine.timestamp(self.end.get().strip()) if self.end.get().strip() else None
            if b is not None and b<=a:
                raise ValueError('End must be after Start.')
            if self.busy:
                self.notice.set('Wait for the current operation to finish.')
                return
            if not self.output.get().strip():raise ValueError('Choose a folder to save sessions.')
            if not self.persist_cfg():return
            self.use_portraits_for(src)
            self.store_settings()
            base=Path(self.output.get()).expanduser()
            stem=Path(src).stem if not src.startswith(('https://','http://')) else 'online-video'
            stem=''.join(c if c.isalnum() or c in '-_ ' else '_' for c in stem)[:42].strip() or 'video'
            out=(base/(stem+' '+datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid4().hex[:4])).resolve()
            cfg={**self.cfg,'track_cursor':self.track_cursor.get()}
            meta={'app_version':APP_VERSION,'source':src,'resolution':cfg['output_size'],'start':a,'end':b,
                  'sample_fps':cfg['sample_fps'],'viewport':cfg['viewport'],'analysis_size':cfg['analysis_size'],
                  'hud_profile':{key:cfg[key] for key in ('timer_roi','badge_rois')},
                  'portrait_rois':cfg['portrait_rois'],'label_before_table':True,'track_cursor':cfg['track_cursor'],
                  'meter_profile':{k:cfg[k] for k in ('cost_digit_roi','cost_bar_roi','bar_hue','bar_segment_count','bar_cell_gap_fraction','cost_meter_cap')}}
            snapshot=self.home/f'scan-{uuid4().hex[:8]}.json'
            put_json(snapshot,cfg)
            job=ScanProcess()
            stage=out.parent/('.incomplete-'+uuid4().hex[:8])
            scratch=stage/'scratch'
            cmd=[engine.worker_python(),'-u',str(BASE/'timeline.py'),'--config',str(snapshot),
                 'analyze',src,'--out',str(stage),'--start',str(a),'--defer-table']
            if b is not None:
                cmd.extend(['--end',str(b)])

            def work():
                try:
                    job.check()
                    scratch.mkdir(parents=True)
                    started=time.perf_counter()

                    def emit_progress(phase,value=None):
                        self.message_queue.put(('scan_progress',('Analysis',phase,value)))

                    def log(msg):
                        nonlocal started
                        if msg.startswith('Analyzing only '):
                            # Do not count downloading the video or starting Python.
                            started=time.perf_counter()
                            self.message_queue.put(('scan_started',started))
                            emit_progress('Scanning frames')
                        if msg=='SCAN_PHASE checking':
                            emit_progress('Checking casts')
                        elif msg.startswith('SCAN_PROGRESS ') and msg[14:].isdigit():
                            value=min(100,max(0,int(msg[14:])))
                            emit_progress('Scan complete' if value==100 else 'Scanning frames',value)
                        else:
                            self.message_queue.put(('log',msg))

                    job.run(cmd,log,{key:str(scratch) for key in ('TMPDIR','TEMP','TMP')})
                    seconds=round(time.perf_counter()-started,3)
                    rows=read_json(stage/'timeline.json')
                    job.check()
                    shutil.rmtree(scratch)
                    put_json(stage/'session.json',{**meta,'analysis_timing':{'new':{'seconds':seconds,'casts':len(rows)}}})
                    return job.commit(lambda:stage.rename(out))
                finally:
                    snapshot.unlink(missing_ok=True)
                    # Keep existing runs untouched; the unpublished folder belongs to this scan only.
                    if stage.exists():
                        for attempt in range(4):
                            try:
                                shutil.rmtree(stage)
                                break
                            except OSError:
                                if attempt==3:
                                    raise ValueError('Analysis stopped, but Windows still has a temporary file open. The unfinished folder is '+str(stage))
                                time.sleep(.25)

            def done(folder):
                self.logline(scan_timing.summary(read_json(folder/'session.json').get('analysis_timing')))
                self.open_session(folder,prompt=True)

            label=engine.display_time(a)+' to '+(engine.display_time(b) if b is not None else 'end')
            self.scan_summary.set('')
            self.background('Analyzing '+label+'…',work,done,cancel_job=job)
        self.safe(start_scan)

    def load_frame(self,raw):
        def prepare():
            src=self.source.get().strip()
            if not src:raise ValueError('Choose a video in the Video tab first, or open a screenshot.')
            sec=engine.timestamp(self.at.get().strip() or '0')
            cfg=engine.profile(self.config_path)
            if raw:cfg['viewport']=[0,0,1,1]
            self.background('Loading preview frame…',lambda:engine.open_still(src,cfg,sec),
                            lambda img:self.set_cal_frame(img,raw,src,sec))
        self.safe(prepare)

    def load_screenshot(self):
        path=filedialog.askopenfilename(parent=self.root,filetypes=[('Images','*.png *.jpg *.jpeg *.webp *.bmp')])
        if path:
            def load():
                with Image.open(path) as im:
                    frame=engine.normalize(im.convert('RGB'),engine.profile(self.config_path))
                self.set_cal_frame(frame,False,path,0)
            self.safe(load)

    def set_cal_frame(self,img,raw,source,sec):
        self.video_frame=img
        self.raw_preview=raw
        self.frame_origin=source
        self.frame_sec=sec
        self.cursor_box=None
        self.cursor_return=None
        self.cal_note.set('Drag around the gameplay picture, excluding borders/overlays.' if raw else
                          'Choose an item, then drag a rectangle. For a cursor, click its tip after dragging.')
        self.render_cal()

    def render_cal(self):
        if self.raw_preview or self.video_frame is None:
            overlays=[]
        elif self.cursor_box:
            overlays=[(self.cursor_box,'Click cursor tip')]
        else:
            overlays=[(engine.extended_meter_roi(self.video_frame,self.cfg) if k=='cost_bar_roi' else self.cfg[k],s)
                      for s,(k,j) in REGIONS.items() if k and j is None]
            overlays += [(card_display_box(self.video_frame,roi),str(i+1))
                         for i,roi in enumerate(self.cfg['portrait_rois'])]
        self.preview.set(self.video_frame,overlays)

    def cal_select(self,rect):
        if self.video_frame is None or self.busy:return
        x,y,w,h=rect
        if self.raw_preview:
            if w<70 or h<60:return
            iw,ih=self.video_frame.size
            self.cfg['viewport']=[x/iw,y/ih,w/iw,h/ih]
            if self.persist_cfg():
                cfg=dict(self.cfg)
                cropped=engine.normalize(self.video_frame,cfg)
                self.set_cal_frame(cropped,False,self.frame_origin,self.frame_sec)
            return
        if self.cursor_box is not None and (w<5 and h<5):
            a,b,c,d=self.cursor_box
            if not(a<=x<a+c and b<=y<b+d):
                self.cal_note.set('Click the pointer tip inside the marked box, or drag again.')
                return
            template=self.save_template(engine.crop(self.video_frame,self.cursor_box),'cursor')
            self.cfg['cursor'].update(template=template,hotspot=[x-a,y-b])
            self.cursor_box=None
            if self.persist_cfg():
                self.render_cal()
                self.cal_note.set('Cursor template saved. It will be used automatically for new scans.')
                if self.cursor_return==self.run_folder and self.cursor_return is not None:
                    self.cursor_return=None
                    self.tabs.select(self.review)
                    self.fill_cursors_after_setup()
            return
        if w<5 or h<5:return
        key,index=REGIONS[self.selection.get()]
        if key is None:
            self.cursor_box=rect;self.render_cal()
            self.cal_note.set('Click the visible pointer tip inside the highlighted rectangle.')
            return
        if key=='cost_bar_roi' and w < self.cfg['bar_segment_count']*4:
            self.cal_note.set('Select the entire meter, including any extra segment after 10.')
            return
        if index is None:
            self.cfg[key]=list(rect)
            if key=='cost_bar_roi':
                self.cfg.pop('_auto_meter_roi',None)
        else:
            self.cfg[key][index]=list(rect)
        self.persist_cfg();self.render_cal()
        self.cal_note.set(self.selection.get()+' updated.')

    def save_template(self,img,kind):
        p=Path('templates')/(kind+'-'+uuid4().hex[:12]+'.png')
        (self.home/p.parent).mkdir(exist_ok=True)
        img.save(self.home/p)
        return p.as_posix()

    def label_card(self):
        if self.video_frame is None or self.raw_preview:
            messagebox.showinfo('Label card','Load a gameplay frame with a clearly visible card first.',parent=self.root)
            return
        slot=simpledialog.askinteger('Card slot','Which card? 1 is leftmost.',minvalue=1,maxvalue=3,parent=self.root)
        if slot is None:return
        student=simpledialog.askstring('Student','Student name, including variant:',parent=self.root)
        if not student or not student.strip():return
        rois=self.cfg['portrait_rois']
        views=engine.card_views(self.video_frame,rois[slot-1],engine.raised_card(self.video_frame,rois)==slot-1)
        if self.busy:
            self.notice.set('Wait for the current scan before editing labels.')
            return
        source=self.frame_origin if self.frame_origin and Path(self.frame_origin).suffix.lower() not in (
            '.png','.jpg','.jpeg','.bmp','.webp') else self.source.get().strip()
        self.use_portraits_for(source)
        self.remember_portrait(student.strip(),views,self.portrait_assets())
        self.update_roster()
        self.cal_note.set(f'Slot {slot} saved as {student.strip()}.')

    def use_portraits_for(self,source):
        if not source:
            return
        key=source if source.startswith(('http://','https://')) else os.path.normcase(str(Path(source).expanduser().resolve()))
        if self.portrait_source is not None and key!=self.portrait_source:
            self.cfg['skills'].clear()
            self._gray_match_cache={}
            self.update_roster()
        self.portrait_source=key

    def update_roster(self):
        self.roster.delete(*self.roster.get_children())
        for i,name in enumerate(self.roster_names()):
            self.roster.insert('','end',iid=str(i),text=name)

    def remove_card(self):
        s=self.roster.selection()
        if not self.busy and s and messagebox.askyesno('Remove label','Forget this student label, including any saved special card?',parent=self.root):
            name=self.roster.item(s[0],'text')
            self.cfg['skills'][:]=[record for record in self.cfg['skills'] if record['student']!=name]
            saved=special_card_labels.load(self.home)
            keep=[r for r in saved if r['student']!=name]
            if keep!=saved:
                put_json(self.home/'special-card-labels.json',keep)
            self.update_roster()

    def auto_calibrate(self):
        """Run against a visible gameplay frame; never write on detection."""
        def start():
            if self.busy:
                self.notice.set('Wait for the current operation to finish.')
                return
            if self.raw_preview:
                raise ValueError('Finish the gameplay crop or load a normal gameplay frame first.')
            previous_frame=self.video_frame
            img=previous_frame
            current_source=self.source.get().strip()
            if (img is not None and current_source and current_source!=self.frame_origin and
                Path(self.frame_origin).suffix.lower() not in ('.png','.jpg','.jpeg','.webp','.bmp')):
                img=None  # Do not apply a stale preview from the previous video.
            src=self.frame_origin if img is not None else current_source
            if not src and img is None:
                raise ValueError('Choose a video or open a screenshot with the full battle HUD.')
            sec=self.frame_sec if img is not None else engine.timestamp(self.at.get().strip() or '0')
            cfg=engine.profile(self.config_path)
            def work():
                frame=img if img is not None else engine.open_still(src,cfg,sec)
                tess=engine.executable(cfg['tesseract'] or 'tesseract')
                return frame,auto_calibrate.propose(frame,cfg,tess)
            def done(result):
                frame,groups=result
                if previous_frame is not self.video_frame or current_source!=self.source.get().strip():
                    self.notice.set('Preview changed. Run Auto calibrate again.')
                    return
                if img is None:
                    self.set_cal_frame(frame,False,src,sec)
                self.show_auto_calibration(frame,groups)
            self.background('Finding the HUD in the preview frame…',work,done)
        return self.safe(start)

    def show_auto_calibration(self,frame,groups):
        if not groups:
            self.cal_note.set('Nothing changed. Load a clear battle frame with all three cards down.')
            messagebox.showinfo('Auto calibrate','No HUD areas could be verified. Try a clear battle frame '
                                'with all three cards visible and none selected.',parent=self.root)
            return
        win=tk.Toplevel(self.root)
        win.configure(bg=BG)
        win.transient(self.root)
        win.title('Review automatic calibration')
        win.geometry(f'{min(850,self.root.winfo_screenwidth()-60)}x{min(650,self.root.winfo_screenheight()-100)}')
        content=ttk.Frame(win,padding=12)
        content.pack(fill='both',expand=True)
        ttk.Label(content,text='Check the boxes on the frame before applying.',style='Section.TLabel').pack(anchor='w')
        ttk.Label(content,text='Unchecked and undetected areas keep their current settings.',
                  style='Muted.TLabel').pack(anchor='w',pady=(3,8))
        view=ImageCanvas(content,width=640,height=350,zoomable=True)
        view.pack(fill='both',expand=True)
        toggles=ttk.Frame(content)
        toggles.pack(fill='x',pady=(10,4))
        selected={}
        def update():
            overlays=[]
            for name, var in selected.items():
                if not var.get():
                    continue
                change=groups[name]
                for label,(key,j) in REGIONS.items():
                    if key not in change:
                        continue
                    value=change[key]
                    if j is None:
                        if key=='cost_bar_roi':
                            value=engine.extended_meter_roi(frame,{**self.cfg,**change})
                        overlays.append((value,label))
                    elif key=='portrait_rois':
                        overlays.append((value[j],str(j+1)))
                    else:
                        overlays.append((value[j],''))
            view.set(frame,overlays,preserve_view=True)
            apply_button.state(['!disabled' if any(v.get() for v in selected.values()) else 'disabled'])
        for name in auto_calibrate.BOX_GROUPS:
            if name in groups:
                var=selected[name]=tk.BooleanVar(master=win,value=True)
                ttk.Checkbutton(toggles,text=name,variable=var,command=update).pack(side='left',padx=(0,12))
            else:
                ttk.Label(toggles,text=name+': not found',style='Muted.TLabel').pack(side='left',padx=(0,12))
        actions=ttk.Frame(content)
        actions.pack(fill='x',pady=(6,0))
        def apply():
            changes={k:v for name,var in selected.items() if var.get() for k,v in groups[name].items()}
            if not changes:
                return
            previous=self.cfg
            self.cfg={**previous,**changes}
            if not self.persist_cfg():
                self.cfg=previous
                return
            win.destroy()
            self.cursor_box=None
            self.render_cal()
            self.cal_note.set('HUD calibration saved. Use Test readings to verify it before scanning.')
        apply_button=self.button(actions,'Apply selected',apply,True)
        apply_button.pack(side='right')
        self.button(actions,'Cancel',win.destroy).pack(side='right',padx=6)
        ttk.Label(actions,text='Ctrl + scroll to zoom',style='Muted.TLabel').pack(side='left')
        win.bind('<Escape>',lambda _e:win.destroy())
        win.grab_set()
        update()

    def test_frame(self):
        if self.video_frame is None or self.raw_preview:
            messagebox.showinfo('Test readings','Load a cropped gameplay preview first.',parent=self.root)
            return
        img=self.video_frame.copy()
        cfg=engine.profile(self.config_path)
        cfg['skills']=list(self.cfg['skills'])
        def work():
            tess=engine.executable(cfg['tesseract'] or 'tesseract')
            timer=engine.ocr(engine.crop(img,cfg['timer_roi']),False,tess)
            digit=engine.ocr(engine.crop(img,cfg['cost_digit_roi']),True,tess)
            raw=engine.bar_estimate(img,cfg)
            cost=engine.read_cost_before(img,cfg,tess,digit,raw)
            roster,cursor=engine.configured_assets(cfg)
            lift=engine.raised_card(img,cfg['portrait_rois'])
            names=[engine.match_card(img,roi,i==lift,roster,cfg) or 'unknown' for i,roi in enumerate(cfg['portrait_rois'])]
            cursor=engine.locate_cursor(img,cfg,cursor)
            return (f'Clock: {timer[0] if timer else "unreadable"}\n'
                    f'Whole cost: {digit}   Bar estimate: {raw}\nEstimated cost: {cost}\n'
                    f'Cards: {", ".join(names)}\nPointer: {cursor or "not detected"}')
        def done(msg):
            self.ocr_readout.delete('1.0','end');self.ocr_readout.insert('end',msg)
            self.notice.set('Preview readings ready.')
        self.background('Reading the selected HUD regions…',work,done)

    def browse_session(self):
        base=Path(self.output.get().strip() or self.default_output).expanduser()
        start=base if base.is_dir() else self.default_output.parent
        folder=filedialog.askdirectory(title='Open a timeline session folder',parent=self.root,
                                       initialdir=str(start))
        if folder:self.safe(lambda:self.open_session(Path(folder)))

    def open_session(self,folder,demo=False,prompt=False):
        folder=Path(folder).resolve()
        edit=folder/'timeline-edited.json'
        was_edited=edit.exists()
        data=read_json(edit if was_edited and not demo else folder/'timeline.json')
        if not isinstance(data,list) or any(not isinstance(r,dict) for r in data):
            raise ValueError('This folder does not contain a readable timeline session.')
        info=read_json(folder/'session.json') if (folder/'session.json').exists() else {}
        self.stop_cast_preview(restore=False)
        self.scan_summary.set(scan_timing.summary(info.get('analysis_timing')))
        self.run_size=tuple(info.get('resolution',self.cfg['output_size']))
        self.session_tracks_cursor=info.get('track_cursor',True)
        self.session_source=info.get('source','')
        # Relative source paths in a portable session are relative to that session.
        src=self.session_source
        self.session_review_video=None
        if isinstance(src,str) and src:
            if src.startswith(('https://','http://')):
                self.session_review_video=self.review_links.get(src)
            else:
                p=Path(src).expanduser()
                if not p.is_absolute() and not (folder/p).is_file():
                    p=p.resolve()
                p=folder/p
                if p.is_file():
                    self.session_review_video=str(p.resolve())
        def scan_setting(name):
            return info.get(name,self.cfg[name])
        self.session_scan_start=info.get('start')
        self.session_scan_end=info.get('end')
        self.session_hud_profile=info.get('hud_profile') or {}
        if self.row_check_window is not None:
            self.row_check_window.destroy()
            self.row_check_window=None
        self.session_frame_cfg={k:scan_setting(k) for k in ('sample_fps','viewport','analysis_size')}
        self.original_cast_times={}
        if not demo:
            try:
                originals=read_json(folder/'timeline.json') if edit.exists() else data
                self.original_cast_times={r['frame']:r.get('confirmation_video_seconds',r.get('video_seconds')) for r in originals
                                          if isinstance(r,dict) and isinstance(r.get('frame'),str)}
            except (OSError,ValueError,TypeError):
                pass
        if not demo:
            self.use_portraits_for(self.session_source or str(folder))
        self.session_portrait_rois=info.get('portrait_rois',self.cfg['portrait_rois'])
        self.session_analysis_size=tuple(info.get('analysis_size',self.cfg['analysis_size']))
        self.session_meter_profile=info.get('meter_profile') or {}
        self.rows=[engine.normalize_timing({'track_cursor':self.session_tracks_cursor,**row}) for row in data]
        self.run_folder=folder
        self.last_removed=None
        self.undo_remove.state(['disabled'])
        self.card_feature_cache={}
        self._gray_match_cache={}
        self.clear_portraits={}
        self.split_portrait_cache={}
        self.name_suggestions={}
        self.student_retry_attempts=set()
        self.is_demo=demo
        if not demo:
            corrected=[row for row in self.rows if self.verify_prompt_slot(row)]
            if corrected:
                self.save_rows()
        if self.frame_viewer is not None:
            self.frame_viewer.close()
        self.evidence.set(None)
        self.evidence_image=None
        self.pending_table=not demo and (prompt or (info.get('label_before_table',False) and not (folder/'timeline.csv').exists()))
        # A saved edited session is review-only on reopen, even if it was
        # exported before the operator finished naming its redraw icons.
        self.auto_redraw_pending=self.pending_table and not was_edited
        self.redraw_prompt_seen=set()
        if not demo and self.prepare_clear_portraits(self.open_named_timeline):
            return
        if not demo:
            self.restore_confirmed_portraits()
        self.open_named_timeline()

    def open_named_timeline(self):
        demo=self.is_demo
        if self.pending_table:
            self.table.delete(*self.table.get_children())
            self.tabs.select(self.input)
            self.notice.set('Name the student icons before generating the timeline.')
            self.name_students(quiet=True)
            if self.naming is not None or self.redraw_naming is not None or self.busy:
                return
            if not self.pending_table:
                return  # No usable icons; close() has already opened the timeline.
        if not demo and not self.pending_table:
            if self.reuse_student_names(self.portrait_assets()):
                self.save_rows()
            if self.retry_missing_students(self.finish_timeline):
                return
        self.finish_timeline()

    def finish_timeline(self):
        if self.pending_table and self.continue_redraw_naming():
            return
        if self.pending_table:
            source=self.session_source
            title=source if '://' in source else Path(source).name
            engine.write_tables(self.run_folder,self.rows,title,self.run_size)
            self.pending_table=False
        self.refresh_rows(0,True)
        self.tabs.select(self.review)
        hint=(f' {len(self.name_suggestions)} possible name matches to review.' if self.name_suggestions else
              ' Select a row to see its cast frame.')
        timing=self.scan_summary.get()
        self.notice.set('Preview demo only. No real match analyzed.' if self.is_demo else
                        (f'{len(self.rows)} candidate casts.' + (f' {timing}' if timing else hint)))
        self.sync_review()

    def refresh_rows(self,select=None,rebuild=True):
        if rebuild:
            self.cast_playing_rows=()
            self.table.delete(*self.table.get_children())
            for i,r in enumerate(self.rows):
                vals=[]
                for k,_,_ in COLS:
                    v=r.get(k)
                    if k=='video_seconds':v=engine.display_time(v)
                    if k=='cursor':v=engine.display_cursor(r)
                    if k=='notes':v=engine.display_notes(r)
                    if k=='student':
                        v=engine.display_student(r)
                        if not r.get('student'):
                            guess=self.visible_student_guess(r)
                            if guess:
                                name,similarity=guess
                                v=f'{name}? · {engine.format_review_similarity(similarity)}'
                            elif i in self.name_suggestions:
                                v='Review: '+ ' / '.join(self.name_suggestions[i])
                            if (guess or i in self.name_suggestions) and r.get('copied_card') is True:
                                v+=' (c)'
                    if k=='cost_before':v=timeline_cost_text(v)
                    vals.append(v if v is not None else '')
                score=r.get('student_review_similarity',r.get('student_match_score'))
                if (not r.get('student') and r.get('student_match_review') and
                        (score is None or score<engine.STUDENT_AUTO_MATCH_MIN)):
                    tags=('student_review',)
                else:
                    tags=('missing',) if engine.missing_row_fields(r) else ('student_review',) if engine.is_time_unclear(r) or engine.action_unclear(r) else ()
                self.table.insert('','end',iid=str(i),values=vals,tags=tags)
        if rebuild and getattr(self,'cast_clip_position',None) is not None:
            self.cast_clip_markers=cast_playback.row_markers(self.rows)
            self.reflect_cast_playhead(self.cast_clip_position)
        if select is not None and self.rows:
            iid=str(max(0,min(select,len(self.rows)-1)))
            self.table.selection_set(iid)
            self.table.see(iid)
        if self.run_folder:
            count=sum(needs_review(row) for row in self.rows)
            self.counter.set(f'{"DEMO · " if self.is_demo else ""}{len(self.rows)} casts · {count} to review')
        else:self.counter.set('No session loaded')
        if hasattr(self,'review_hint'):
            self.review_hint.set('' if self.rows else 'Analyze a video or open a saved session to see its casts.')
            self.refresh_menu_states()

    def current(self):
        s=self.table.selection()
        return int(s[0]) if s else None

    def select_timeline_row(self,event=None):
        i=self.current()
        playing=(self.cast_clip is not None and not self.cast_seek_still
                 and self.tabs.select()==str(self.review))
        if playing and i==self.cast_play_selection:
            return
        self.sync_review()
        if not playing or self.busy or i is None or i>=len(self.rows):
            return
        path=getattr(self,'session_review_video',None)
        bounds=self.playback_bounds(i)
        if bounds is None or not path or not Path(path).is_file():
            return
        self.capture_cast_still()
        self.cast_clip_end=bounds[1]
        self.cast_clip_next=self.rows[i]['video_seconds']
        if self.cast_clip_end is not None and self.cast_clip_next>=self.cast_clip_end:
            self.cast_clip_next=max(bounds[0],self.cast_clip_end-1/cast_playback.FPS)
        self.start_cast_decoder(path)

    def sync_review(self):
        self.stop_cast_preview(restore=False)
        i=self.current()
        has_row=i is not None and i<len(self.rows)
        self.remove_button.state(['!disabled' if has_row else 'disabled'])
        self.check_selected.state(['!disabled' if has_row else 'disabled'])
        self.save_button.state(['!disabled' if has_row and not self.is_demo else 'disabled'])
        self.cursor_hint.set('')
        self.missing_hint.set('')
        for child in self.student_choices.winfo_children():
            child.destroy()
        if i is None or i>=len(self.rows):
            for v in self.review_vars.values():v.set('')
            self.load_review_image(None)
            if self.frame_viewer is not None:
                self.frame_viewer.close()
            self.timing_flag.set(False)
            self.cursor_detail.grid_remove()
            self.row_detail.grid_remove()
            self.review_snapshot=self.editor_snapshot()
            self.refresh_menu_states()
            return
        row=self.rows[i]
        missing=engine.missing_row_fields(row)
        if missing:
            hint='Missing: '+', '.join(missing)
            if not row.get('student') and row.get('student_match_review'):
                guess=self.visible_student_guess(row)
                score=guess[1] if guess else row.get('student_match_score')
                if isinstance(score,(int,float)) and math.isfinite(score):
                    hint+=f' · Portrait similarity: {engine.format_review_similarity(score)}. Check the name.'
                    if guess and not row.get('portrait_certain'):
                        hint+=' Casting card also needs review.'
                else:
                    hint+=' · Portrait match needs review.'
        else:
            hint=''
        if row.get('copied_card') is True:
            badge=row.get('card_cost')
            copy_hint='Copied card' if badge is None else f'Copied card · Card price: {badge}'
            hint=' · '.join(v for v in (copy_hint,hint) if v)
        if row.get('debt_after') is not None:
            hint=' · '.join(v for v in (f"Balance after cast: {row['debt_after']:g}",hint) if v)
        if row.get('auto_cast') and row.get('card_cost') is not None and not row.get('copied_card'):
            hint=' · '.join(v for v in (f"Auto cast · Card price: {row['card_cost']}",hint) if v)
        elif not row.get('copied_card') and not row.get('redraw_used') and row.get('card_cost') is not None:
            hint=' · '.join(v for v in (f"Card price: {row['card_cost']}",hint) if v)
        if row.get('timing_source') in ('card_action','queued_at_resume'):
            evidence_label='Queued card at resume' if row['timing_source']=='queued_at_resume' else 'Card action'
            if row.get('confirmation_video_seconds') is not None:
                evidence_label+=f" · Cost at {engine.display_time(row['confirmation_video_seconds'])}"
            hint=' · '.join(v for v in (evidence_label,hint) if v)
        elif row.get('timing_source')=='cost_drop':
            hint=' · '.join(v for v in ('Timed by cost drop (no clear card action)',hint) if v)
        self.missing_hint.set(hint)
        for key,var in self.review_vars.items():
            value=row.get(key)
            if key=='video_seconds':value=engine.display_time(value)
            if key=='cursor':value=engine.display_cursor(row)
            var.set('' if value is None else str(value))
        self.timing_flag.set(engine.is_time_unclear(row))
        if row.get('redraw_used'):
            self.button(self.student_choices,'Name redraw icon…',
                        lambda i=i:self.name_redraw_icon(i)).pack(side='left',padx=(0,4))
        review_names=self.student_review_names(i)
        if review_names:
            ttk.Label(self.student_choices,text='Confirm name:').pack(side='left',padx=(0,4))
            guess=self.visible_student_guess(row)
            for name in review_names:
                caption=name if len(name)<=19 else name[:18]+'…'
                if guess and name==guess[0]:
                    caption+=f' ({engine.format_review_similarity(guess[1])})'
                self.button(self.student_choices,caption,
                            lambda i=i,name=name:self.safe(lambda:self.confirm_known(i,name))).pack(side='left',padx=(0,4))
        action_image=self.saved_image(row,'action_frame')
        image=action_image if action_image is not None else self.saved_image(row,'frame')
        self.load_review_image(image)
        if self.frame_viewer is not None:
            self.frame_viewer.follow(row)
        if image is not None and engine.display_cursor(row) and (action_image is None or row.get('cursor_from_action')):
            self.show_cursor_marker(row['cursor_x'],row['cursor_y'])
        if row.get('track_cursor',True) and not engine.display_cursor(row):
            self.cursor_hint.set(
                'No cursor match. You can type the coordinates and save the row.'
                if self.cfg['cursor'].get('template') else
                'Cursor setup is in Row actions.')
        for detail in (self.cursor_detail,self.row_detail):
            if (detail.cget('textvariable') and self.root.getvar(detail.cget('textvariable'))
                    and not (detail is self.cursor_detail and self.review_compact)):
                detail.grid()
            else:
                detail.grid_remove()
        self.review_snapshot=self.editor_snapshot()
        self.refresh_menu_states()

    def saved_image(self,row,key,folder=None):
        folder=folder if folder is not None else self.run_folder
        if not folder or not row.get(key):
            return None
        p=(folder/row[key]).resolve()
        if not p.is_relative_to(folder) or not p.is_file():
            return None
        try:
            with Image.open(p) as im:
                return im.convert('RGB')
        except OSError:
            return None

    def load_review_image(self,img):
        self.evidence_image=img
        self.inspect_button.state(['!disabled' if img is not None else 'disabled'])
        self.evidence.configure(cursor='hand2' if img is not None else '')
        self.evidence.set(img)

    def playback_bounds(self,i):
        return cast_playback.clip_bounds(self.rows[i].get('video_seconds'),
                                         self.session_scan_start,self.session_scan_end)

    def link_review_video(self,path):
        if path!=getattr(self,'session_review_video',None):
            self.stop_cast_preview()
            self.session_review_video=path
            self.refresh_cast_seek()

    def cast_seek_bounds(self):
        start=self.session_scan_start if cast_playback.valid_time(self.session_scan_start) else 0
        ends=[p for p in (self.session_scan_end,self.cast_seek_duration)
              if cast_playback.valid_time(p)]
        return (start,min(ends)) if ends and min(ends)>start else None

    def refresh_cast_seek(self):
        path=getattr(self,'session_review_video',None)
        source=path if path and self.rows and Path(path).is_file() else None
        if source!=self.cast_seek_source:
            self.cast_seek_source=source
            self.cast_seek_duration=None
            if source:
                messages=self.message_queue
                cfg={'ffmpeg':self.cfg['ffmpeg']}
                def probe():
                    duration=engine.probe_video_duration(source,cfg,local_only=True)
                    messages.put(('cast_duration',(source,duration)))
                threading.Thread(target=probe,daemon=True).start()
        enabled=bool(source and not self.busy and self.cast_seek_bounds())
        self.cast_seek_bar.state(['!disabled' if enabled else 'disabled'])
        if not self.cast_seek_drag:
            i=self.current()
            at=self.cast_clip_position
            if at is None and i is not None and i<len(self.rows):
                at=self.rows[i].get('video_seconds')
            self.show_cast_seek_time(at)

    def show_cast_seek_time(self,at):
        bounds=self.cast_seek_bounds() if self.cast_seek_source else None
        if not bounds or not cast_playback.valid_time(at):
            self.cast_seek_value.set(0)
            self.cast_seek_label.set('Video time')
            return
        start,end=bounds
        at=min(end,max(start,at))
        self.cast_seek_value.set((at-start)/(end-start))
        self.cast_seek_label.set(f'{engine.display_time(at)} / {engine.display_time(end)}')

    def cast_seek_press(self,event):
        if self.cast_seek_bar.instate(['!disabled']):
            self.cast_seek_bar.focus_set()
            self.cast_seek_drag=True
            self.cast_seek_motion(event)
        return 'break'

    def cast_seek_motion(self,event):
        if self.cast_seek_drag and (bounds:=self.cast_seek_bounds()):
            x0,_=self.cast_seek_bar.coords(0)
            x1,_=self.cast_seek_bar.coords(1)
            start,end=bounds
            self.show_cast_seek_time(start+(end-start)*min(1,max(0,(event.x-x0)/max(1,x1-x0))))
        return 'break'

    def cast_seek_release(self,event):
        if self.cast_seek_drag and (bounds:=self.cast_seek_bounds()):
            self.cast_seek_motion(event)
            self.cast_seek_drag=False
            start,end=bounds
            self.seek_cast_preview(start+(end-start)*self.cast_seek_value.get())
        return 'break'

    def cast_seek_key(self,event):
        if self.cast_seek_bar.instate(['!disabled']) and (bounds:=self.cast_seek_bounds()):
            start,end=bounds
            at=start+(end-start)*self.cast_seek_value.get()
            target={'Home':start,'End':end,'Left':at-5,'Right':at+5}.get(event.keysym,at)
            self.seek_cast_preview(target)
        return 'break'

    def seek_cast_preview(self,at):
        bounds=self.cast_seek_bounds()
        path=self.cast_seek_source
        if self.busy or not bounds or not path or self.tabs.select()!=str(self.review):
            return
        playing=self.cast_clip is not None and not self.cast_seek_still
        start,end=bounds
        # A seek to the right edge shows the last playable frame, not EOF.
        at=max(start,min(at,end-min(1/cast_playback.FPS,(end-start)/2)))
        if self.cast_clip_next is None:
            self.capture_cast_still()
        self.halt_cast_decoder()
        self.cast_clip_next=at
        self.cast_clip_end=self.session_scan_end if cast_playback.valid_time(self.session_scan_end) else None
        self.show_cast_seek_time(at)
        self.start_cast_decoder(path,still=not playing)

    def capture_cast_still(self):
        self.cast_play_selection=self.current()
        self.cast_clip_markers=cast_playback.row_markers(self.rows)
        self.cast_clip_still=self.evidence_image
        self.cast_clip_overlay=tuple(self.evidence.overlays)

    def highlight_playing_rows(self,rows):
        visible=tuple(str(i-1) for i in rows if self.table.exists(str(i-1)))
        previous=self.cast_playing_rows
        if visible==previous:
            return
        for iid in previous:
            if iid not in visible and self.table.exists(iid):
                tags=self.table.item(iid,'tags')
                self.table.item(iid,tags=tuple(tag for tag in tags if tag!='playing'))
        for iid in visible:
            if iid not in previous:
                self.table.item(iid,tags=('playing',*self.table.item(iid,'tags')))
        self.cast_playing_rows=visible
        if visible and not self.table.bbox(visible[0]):
            self.table.see(visible[0])
        # Unlike a selection, a tag or scroll never fires the row editor.

    def reflect_cast_playhead(self,at):
        self.cast_preview_title.set(cast_playback.playhead_caption(self.cast_clip_markers,at))
        self.highlight_playing_rows(cast_playback.playhead_rows(self.cast_clip_markers,at))

    def halt_cast_decoder(self):
        if self.cast_clip_timer is not None:
            self.root.after_cancel(self.cast_clip_timer)
            self.cast_clip_timer=None
        if self.cast_clip is not None:
            self.cast_clip.stop()
            self.cast_clip=None

    def stop_cast_preview(self,restore=True):
        self.halt_cast_decoder()
        self.highlight_playing_rows(())
        if self.cast_clip_next is not None and restore:
            self.evidence.set(self.cast_clip_still,self.cast_clip_overlay)
        self.cast_clip_end=self.cast_clip_next=self.cast_clip_position=self.cast_clip_deadline=None
        self.cast_clip_still=None
        self.cast_clip_markers=((),())
        self.cast_clip_overlay=()
        self.cast_play_selection=None
        self.cast_seek_still=False
        self.cast_seek_drag=False
        if self.rows and (i:=self.current()) is not None and i<len(self.rows):
            self.show_cast_seek_time(self.rows[i].get('video_seconds'))
        self.cast_preview_title.set('Cast frame')
        self.play_cast_button.configure(text='Play preview')

    def cast_preview_tab_changed(self,event=None):
        if self.tabs.select()!=str(self.review):
            self.stop_cast_preview()

    def cancel_cast_preview(self,event=None):
        if self.cast_clip_next is not None and self.tabs.select()==str(self.review):
            self.stop_cast_preview()
            self.notice.set('Preview stopped. Showing the saved cast frame.')
            return 'break'

    def toggle_cast_preview(self):
        if self.cast_clip is not None:
            self.halt_cast_decoder()
            self.cast_seek_still=False
            self.cast_clip_deadline=None
            self.play_cast_button.configure(text='Resume preview')
            self.notice.set('Preview paused. Press Resume preview to continue.')
            return
        i=self.current()
        if self.busy or i is None or i>=len(self.rows) or self.tabs.select()!=str(self.review):
            return
        bounds=self.playback_bounds(i)
        if bounds is None:
            return
        path=getattr(self,'session_review_video',None)
        if not path or not Path(path).is_file():
            self.stop_cast_preview()
            self.notice.set('Preview needs the original video. Link a local copy in Inspect frames.')
            return
        if self.cast_clip_next is None:
            self.cast_clip_next,self.cast_clip_end=bounds
            self.capture_cast_still()
        if self.cast_clip_end is not None and self.cast_clip_next>=self.cast_clip_end:
            self.stop_cast_preview()
            return
        self.start_cast_decoder(path)

    def start_cast_decoder(self,path,still=False):
        self.cast_seek_still=still
        cfg={**self.session_frame_cfg,'ffmpeg':self.cfg['ffmpeg']}
        player=self.cast_clip=cast_playback.LocalClip(path,cfg,self.cast_clip_next,self.cast_clip_end)
        self.play_cast_button.configure(text='Resume preview' if still else 'Pause preview')
        self.reflect_cast_playhead(self.cast_clip_next)
        end=(engine.display_time(self.cast_clip_end) if self.cast_clip_end is not None else 'end of video')
        self.notice.set('Preview (muted) · '+engine.display_time(self.cast_clip_next)+' to '+end)
        self.cast_clip_deadline=time.perf_counter()+12
        player.start()
        self.cast_clip_timer=self.root.after(20,lambda:self.poll_cast_preview(player))

    def poll_cast_preview(self,player):
        # Ignore a result from a canceled, paused, or replaced player.
        if player is not self.cast_clip:
            return
        self.cast_clip_timer=None
        try:
            kind,at,value=player.frames.get_nowait()
        except queue.Empty:
            if time.perf_counter()>self.cast_clip_deadline:
                self.stop_cast_preview()
                self.notice.set('Preview timed out. The saved cast frame is still available.')
            else:
                self.cast_clip_timer=self.root.after(20,lambda:self.poll_cast_preview(player))
            return
        if kind!='frame':
            self.stop_cast_preview()
            self.notice.set(value if kind=='error' else 'Preview finished. Press Play preview to replay.')
            return
        started=time.perf_counter()
        self.cast_clip_position=at
        self.reflect_cast_playhead(at)
        self.cast_clip_next=at+1/cast_playback.FPS
        self.cast_clip_deadline=started+12
        self.evidence.set(value)
        if not self.cast_seek_drag:
            self.show_cast_seek_time(at)
        if self.cast_seek_still:
            self.halt_cast_decoder()
            self.cast_seek_still=False
            self.cast_clip_next=at
            self.notice.set('Preview paused. Press Resume preview to continue.')
            return
        delay=max(1,round(1000/cast_playback.FPS-1000*(time.perf_counter()-started)))
        self.cast_clip_timer=self.root.after(delay,lambda:self.poll_cast_preview(player))

    def open_frame_viewer(self,event=None):
        i=self.current()
        if i is None or self.evidence_image is None or i>=len(self.rows):
            return
        if event is not None and self.evidence.source_point((event.x,event.y)) is None:
            return
        self.stop_cast_preview()
        if self.frame_viewer is None:
            self.frame_viewer=CastFrameViewer(self)
        self.frame_viewer.follow(self.rows[i])
        self.frame_viewer.win.deiconify()
        self.frame_viewer.win.lift()
        self.frame_viewer.canvas.focus_set()

    def prepare_clear_portraits(self, then):
        """Read pre-click evidence in the background without changing the saved casts."""
        import portrait_reference
        folder=self.run_folder
        if (not getattr(self,'session_review_video',None) or not folder or self.is_demo
                or not any(portrait_reference.family(r) for r in self.rows)
                or not any(self.automatic_student_blank(r) for r in self.rows)):
            return False
        source=self.session_review_video
        cfg={**self.cfg,**self.session_frame_cfg,'portrait_rois':self.session_portrait_rois,
             '_enrichment_end':self.session_scan_end}
        anchors=self.original_cast_times
        rows=[(r,anchors.get(r.get('frame'),r.get('video_seconds'))) for r in self.rows if r.get('frame')]
        rows=sorted(((r,t) for r,t in rows if isinstance(t,(float,int)) and math.isfinite(t)),key=lambda pair:pair[1])
        start=float(self.session_scan_start or 0)
        def work():
            return portrait_reference.find(engine,source,cfg,rows,start)
        def done(evidence):
            if self.run_folder!=folder:
                return
            self.clear_portraits=evidence
            self.card_feature_cache.clear()
            self.restore_confirmed_portraits()
            then()
        self.background('Looking for clear cards before the click…',work,done)
        return True

    def verified_art(self,row):
        return getattr(self,'clear_portraits',{}).get(row.get('frame')) or self.verified_split_art(row)

    def verified_split_art(self,row):
        # A single before-image may be penalized for white hair even when
        # the eyes are sharp. Allow it only if the paid lane's outgoing art
        # independently verifies it, with no wider visual-match threshold.
        slot=row.get('portrait_slot')
        anchor=row.get('confirmation_video_seconds',row.get('video_seconds'))
        if (not row.get('split_payment') or not row.get('portrait_certain') or
                type(slot) is not int or not 0<=slot<len(self.session_portrait_rois) or
                not isinstance(anchor,(int,float)) or not math.isfinite(anchor)):
            return None
        outgoing=tuple((p.get('video_seconds'),p.get('frame'))
                       for p in row.get('outgoing_portrait_evidence',[]) if isinstance(p,dict)
                       and isinstance(p.get('video_seconds'),(int,float))
                       and -.004<=p['video_seconds']-anchor<=.57 and isinstance(p.get('frame'),str))
        if len({t for t,_ in outgoing})<2:
            return None
        cache=self.split_portrait_cache
        key=(row.get('frame'),row.get('portrait_frame'),anchor,slot,outgoing)
        if key not in cache:
            import portrait_reference
            prior=[]
            for img,rois,lifted,_ in self.portrait_frame_candidates(row):
                roi=rois[slot]
                preview=engine.card_preview(img,roi,lifted==slot)
                prior.extend((preview,view) for view in engine.card_views(img,roi,lifted==slot))
            views=[(at,self.saved_image({'frame':path},'frame')) for at,path in outgoing]
            cache[key]=portrait_reference.corroborate_split(engine,prior,views,self.cached_portrait_gray)
        return cache[key]

    def name_assets(self,row,assets):
        import portrait_reference
        group=portrait_reference.family(row)
        return [(m,f) for m,f in assets if m.get('portrait_family','')==group
                and special_card_labels.eligible(row,m)]

    def portrait_frame_candidates(self,row):
        """Use the main frame and evidence explicitly linked to its casting slot."""
        evidence=row.get('portrait_evidence') or ()
        frame_key='portrait_frame'
        main=self.saved_image(row,frame_key)
        if main is None:
            frame_key='before_frame'
            main=self.saved_image(row,frame_key)
        preferred=row.get(frame_key)
        exact=next((item for item in evidence if isinstance(item,dict)
                    and item.get('frame')==preferred),None)
        seen=set()
        aw,ah=self.session_analysis_size
        for item in (exact or {'frame':preferred},*evidence):
            if not isinstance(item,dict) or not item.get('frame') or item['frame'] in seen:
                continue
            seen.add(item['frame'])
            img=main if item['frame']==preferred else self.saved_image(item,'frame')
            if img is None or abs(img.width/img.height-aw/ah)>.04:
                continue
            rois=[(round(x*img.width/aw),round(y*img.height/ah),
                   max(1,round(w*img.width/aw)),max(1,round(h*img.height/ah)))
                  for x,y,w,h in self.session_portrait_rois]
            lifted=engine.raised_card(img,rois)
            if lifted is None and evidence:
                lifted=engine.cancel_strip_slot(img,rois)
            slot=row.get('portrait_slot')
            if type(slot) is int and type(item.get('raised')) is bool:
                if item['raised']:
                    lifted=slot
                elif lifted==slot:
                    lifted=None
            yield img,rois,lifted,item['frame']==preferred

    def card_icons(self,row,all_views=False,display=False):
        # Other cards are only for manual selection; never train them with
        # evidence linked to the casting slot.
        candidates=self.portrait_frame_candidates(row)
        count=len(self.session_portrait_rois)
        groups=[[] for _ in range(count)]
        slot=row.get('portrait_slot')
        certain=row.get('portrait_certain') and type(slot) is int and 0<=slot<count
        has_evidence=bool(row.get('portrait_evidence'))
        saw_frame=False
        for img,rois,lifted,preferred in candidates:
            saw_frame=True
            indexes=range(count) if preferred else (slot,) if certain else ()
            for i in indexes:
                roi=rois[i]
                preview=engine.card_preview(img,roi,i==lifted)
                raw_views=engine.card_views(img,roi,i==lifted)
                clean=tuple(v for v in raw_views if not card_labels.portrait_occluded(v))
                # Dim or partly covered art can still be compared with a
                # clean template when nothing clearer was linked to the cast.
                views=clean or raw_views
                if row.get('portrait_recovered') and i==slot:
                    views=views[:1]
                if not card_labels.has_portrait(preview,views):
                    continue
                quality=card_labels.portrait_quality(views[0]) if i==slot and has_evidence else 0.
                groups[i].append((quality+(5 if preferred else 0),preview,views))
            if not (certain and has_evidence):
                break
        if certain and not groups[slot] and row.get('outgoing_portrait_evidence'):
            # If the cast frame was obscured, show the same outgoing face
            # that the automatic name retry uses. Never treat it as a whole
            # video frame or teach it for a different manually chosen slot.
            for item in row['outgoing_portrait_evidence']:
                view=self.saved_image(item,'frame')
                if view is not None:
                    groups[slot].append((card_labels.portrait_quality(view),view,(view,)))
        if certain and (art:=self.verified_art(row)):
            groups[slot]=[(1000.,art[1],art[2])]
        if not saw_frame and not any(groups):
            return []
        for group in groups:
            group.sort(key=lambda data:data[0],reverse=True)
        if display:
            return [group[0][1] if group else None for group in groups]
        if all_views:
            return [tuple({(v.size,v.tobytes()):v for _,_,views in group for v in views}.values())
                    for group in groups]
        return [group[0][2][0] if group else None for group in groups]

    def naming_art(self,row):
        """Best readable preview and teaching crops of a verified cast slot."""
        slot=row.get('portrait_slot')
        if not row.get('portrait_certain') or not isinstance(slot,int):
            return None
        if art:=self.verified_art(row):
            return True,art[1],art[2][:1]
        choices=[]
        def add(preview,views,full=True):
            if (not views or card_labels.portrait_occluded(views[0])
                    or not card_labels.has_portrait(preview,views)):
                return
            clean=tuple(v for v in views if not card_labels.portrait_occluded(v)
                        and card_labels.portrait_quality(v)>=15)
            if not clean:
                return
            ranked=[(self.color_reference_rank(v,f),v,f) for v in clean
                    for f in (engine.icon_feature(v),)]
            vivid=any(q is not None and f[3]>=.038 and card_labels.portrait_quality(v)>=31
                       for q,v,f in ranked)
            rank=max((q for q,_,_ in ranked if q is not None),default=0.)
            # Keep readable grayscale when the clip has no better option.
            # A strong full-card image beats an isolated fallback face.
            choices.append((vivid, bool(full), rank, card_labels.portrait_quality(clean[0]),
                            preview,clean))
        for img,rois,lifted,_ in self.portrait_frame_candidates(row):
            if not 0<=slot<len(rois):
                continue
            roi=rois[slot]
            preview=engine.card_preview(img,roi,slot==lifted)
            views=engine.card_views(img,roi,slot==lifted)
            if row.get('portrait_recovered'):
                views=views[:1]
            add(preview,views)
        for item in row.get('outgoing_portrait_evidence') or ():
            if (view:=self.saved_image(item,'frame')) is not None:
                add(view,(view,),False)
        if not choices:
            return None
        ordered=sorted(choices,key=lambda c:c[:4],reverse=True)
        vivid,_,_,_,preview,primary=ordered[0]
        # Use a few more verified poses from the same cast as backups.
        # Deduplicate fixed poses before limiting how many crops we store.
        views={}
        for choice in ordered:
            for v in choice[-1]:
                views.setdefault((v.size,v.tobytes()),v)
        return vivid,preview,tuple(views.values())[:12]

    def roster_names(self):
        return sorted({item['student'] for item in (*self.cfg['skills'],*special_card_labels.load(self.home))},
                      key=str.casefold)

    def portrait_assets(self):
        return engine.student_assets({**self.cfg,'_base':self.home,
                'skills':[*self.cfg['skills'],*special_card_labels.load(self.home)]})

    def remember_special_card(self,row,index,slot,name,views):
        import portrait_reference
        kind=special_card_labels.family(row)
        if (not kind or not row.get('mode_checked') or row.get('copied_card') or row.get('redraw_used')
                or not row.get('portrait_certain') or slot!=row.get('portrait_slot')):
            return
        verified=self.verified_art(row)
        if kind.startswith('stance_') and not verified:
            return  # An occluded still is not a permanent stance reference.
        candidates=verified[2][:1] if verified else self.reference_views(index,slot,views)
        quality,crop=max(((q,v) for v in candidates
                         if (q:=portrait_reference.frame_quality(v)) is not None),
                         default=(0,None),key=lambda p:p[0])
        if crop is None:
            return
        crop=crop.copy()
        crop.thumbnail((48,48),Image.Resampling.LANCZOS)
        record=portrait_record(name,crop)
        record.update(special_family=kind,portrait_family=portrait_reference.family(row),
                      gray_reference=True,gray_reference_quality=round(quality,2),reference_kind='color')
        stored=special_card_labels.load(self.home)
        assets=engine.student_assets({'skills':stored,'_base':self.home})
        feature=engine.icon_feature(crop)[2]
        matching={id(meta) for meta,feat in assets if meta['special_family']==kind
                  and self.cached_portrait_gray(feature,feat[2])>=.94}
        records=special_card_labels.updated(stored,record,lambda old:id(old) in matching)
        if records!=stored:
            put_json(self.home/'special-card-labels.json',records)

    @staticmethod
    def color_reference_rank(image,feature):
        clarity=card_labels.portrait_quality(image)
        chroma=feature[3]
        # A color reference must have visible detail, not merely a glow or
        # the saturated border. The match itself ignores the stored color.
        if chroma<.017 or clarity<19 or card_labels.portrait_occluded(image):
            return None
        return min(chroma,.042)*1100 + clarity*.44

    def departing_reference_views(self,index,slot,linked_views):
        # Use only adjacent views that still show the verified outgoing card.
        row=self.rows[index]
        at=row.get('video_seconds')
        if not isinstance(at,(int,float)):
            return ()
        roi=self.session_portrait_rois[slot]
        rois=self.session_portrait_rois
        owned=[engine.icon_feature(view) for view in linked_views if not card_labels.portrait_occluded(view)]
        if not owned:
            return ()
        next_at=self.rows[index+1].get('video_seconds') if index+1<len(self.rows) else None
        candidates=[]
        for evidence in sorted((q for q in row.get('nearby_frames',[]) if 'video_seconds' in q),
                               key=lambda q:q['video_seconds']):
            ts=evidence['video_seconds']
            if ts<at or ts-at>.145 or (isinstance(next_at,(int,float)) and ts>=next_at):
                continue
            im=self.saved_image(evidence,'frame')
            if im is None or im.size!=tuple(self.session_analysis_size):
                break
            lifted=slot in (engine.raised_card(im,rois),engine.moving_cancel_strip_slot(im,rois))
            preview=engine.card_preview(im,roi,lifted)
            if card_labels.empty_wordmark(preview):
                break
            choices=engine.card_views(im,roi,lifted)
            other_features=[engine.icon_feature(other) for k,other_roi in enumerate(rois)
                            if k!=slot for other in engine.card_views(im,other_roi,False)]
            rival=max((self.cached_portrait_gray(f[2],g[2]) for f in other_features for g in owned),default=0.)
            for view in choices:
                if card_labels.portrait_occluded(view) or card_labels.portrait_quality(view)<20:
                    continue
                f=engine.icon_feature(view)
                score=max(self.cached_portrait_gray(f[2],g[2]) for g in owned)
                if score>=.845 and score-rival>=.105:
                    candidates.append((ts,view))
        if len({ts for ts,_ in candidates})<2:
            return ()
        # Demand agreement across different physical samples, not two crop
        # variants of the same picture. Stop using a view lost in a flash.
        output=[]
        for a,view in candidates:
            f=engine.icon_feature(view)
            if any(a!=b and self.cached_portrait_gray(f[2],engine.icon_feature(other)[2])>=.90
                   for b,other in candidates):
                output.append(view)
        return tuple(output)

    def reference_views(self,index,slot,linked_views):
        """Look for a clearer earlier view only of an already confirmed card."""
        images=tuple(linked_views)
        if not images or not 0<=index<len(self.rows):
            return images
        current=self.rows[index]
        # An explicitly corrected slot has no verified earlier track yet.
        if current.get('portrait_slot')!=slot or not current.get('portrait_certain'):
            return images
        owned=[engine.icon_feature(image) for image in images]
        if any(self.color_reference_rank(image,f) is not None and f[3]>=.023
               for image,f in zip(images,owned)):
            return images
        # Outgoing portraits were linked to this paid slot during analysis.
        # They may show the eyes and face more clearly after the overlay fades.
        outgoing=tuple(view for item in current.get('outgoing_portrait_evidence',[])
                       if (view:=self.saved_image(item,'frame')) is not None)
        departing=self.departing_reference_views(index,slot,images)
        images=(*images,*outgoing,*departing)
        clear_gray=max(departing,key=card_labels.portrait_quality,default=None)
        at=current.get('video_seconds')
        if not isinstance(at,(int,float)):
            return ReferenceViews(images,clear_gray)
        candidates=[]
        for j in range(index-1,max(-1,index-3),-1):
            old=self.rows[j]
            ts=old.get('video_seconds')
            if (not isinstance(ts,(int,float)) or not 0<at-ts<=6 or
                    not old.get('portrait_certain') or old.get('portrait_slot')==slot):
                break
            im=self.saved_image(old,'before_frame')
            if im is None or im.size!=tuple(self.session_analysis_size):
                continue
            rois=self.session_portrait_rois
            lifted=engine.raised_card(im,rois)
            ro=rois[slot]
            views=engine.card_views(im,ro,slot==lifted)
            if not card_labels.has_portrait(engine.card_preview(im,ro,slot==lifted),views):
                continue
            proposed=[]
            for view in views:
                f=engine.icon_feature(view)
                quality=self.color_reference_rank(view,f)
                if quality is None:
                    continue
                scores=sorted((self.cached_portrait_gray(f[2],g[2]) for g in owned),reverse=True)
                if scores[0]<.94 and not (len(scores)>1 and scores[0]>=.90 and scores[1]>=.87):
                    continue
                proposed.append((quality,view,scores[0]))
            if proposed:
                # Guard against a lookalike from a different lane or outfit.
                other=[]
                for k,roi in enumerate(rois):
                    if k!=slot:
                        other.extend(engine.icon_feature(v) for v in engine.card_views(im,roi,k==lifted))
                rival=max((self.cached_portrait_gray(f[2],g[2]) for f in other for g in owned),default=-1.)
                candidates.extend((q,v) for q,v,match in proposed if match-rival>=.12)
        if candidates:
            images=(*images,max(candidates,key=lambda item:item[0])[1])
        return ReferenceViews(images,clear_gray)

    def remember_portrait(self, name, views, assets, *, allow_variant=False, family=''):
        same_name=[(meta,f) for meta,f in assets if meta['student']==name and meta.get('portrait_family','')==family]
        def record(view):
            item=portrait_record(name,view)
            if family:
                item['portrait_family']=family
            return item
        existing=[(meta,f) for meta,f in same_name if not meta.get('visual_variant')]
        # Never teach the same pause menu as if it were a student.
        choices=[(view,engine.icon_feature(view)) for view in views
                 if not card_labels.portrait_occluded(view)]
        scored=[(quality,view,f) for view,f in choices
                if (quality:=self.color_reference_rank(view,f)) is not None]
        primary=max(scored,key=lambda item:item[0]) if scored else None
        kind='color'
        if (primary is None or primary[2][3]<.023) and (gray:=getattr(views,'clear_gray',None)) is not None:
            quality=card_labels.portrait_quality(gray)
            original=card_labels.portrait_quality(primary[1]) if primary is not None else 0.
            # Don't discard existing useful references just because they
            # have little color. Override a weak tint only when a verified
            # same-card view plainly has more face detail.
            if quality>=28 and quality>=original+8:
                primary=(quality,gray,engine.icon_feature(gray))
                kind='gray'
        if allow_variant and same_name and choices:
            # A newly named, visibly distinct card can share the display
            # name. Store one clear example without evicting the original
            # portrait or using up its regular per-name backup slots.
            view,feat=(primary[1:] if primary else
                       max(choices,key=lambda choice:card_labels.portrait_quality(choice[0])))
            if card_labels.portrait_quality(view)>=23:
                closeness=max(self.cached_portrait_gray(feat[2],old[2]) for _,old in same_name)
                if closeness<.82:
                    item=record(view)
                    item['visual_variant']=True
                    self.cfg['skills'].append(item)
                    assets.append((item,feat))
                    return
                if any(meta.get('visual_variant') and self.cached_portrait_gray(feat[2],old[2])>=.90
                       for meta,old in same_name):
                    return  # Another confirmation of an already-known variant.
        if primary is not None:
            quality,view,f=primary
            marked=[(meta,g) for meta,g in existing if meta.get('gray_reference')]
            old_color=any(meta.get('reference_kind')!='gray' and old[3]>=.023 for meta,old in marked)
            old_weak_color=any(meta.get('reference_kind')!='gray' and old[3]<.023 for meta,old in marked)
            better=(not marked or (kind=='color' and f[3]>=.023 and not old_color) or
                    (kind=='gray' and not old_color and old_weak_color) or
                    (kind=='color' or not old_color) and
                    quality>max(meta.get('gray_reference_quality',0) for meta,_ in marked)+2)
            if better:
                for meta,_ in marked:
                    meta.pop('gray_reference',None)
                if len(existing)>=6:
                    # Preserve the clearer verified fallback appearances.
                    meta,old=existing.pop()
                    assets[:]=[(m,g) for m,g in assets if m is not meta]
                    self.cfg['skills'][:]=[m for m in self.cfg['skills'] if m is not meta]
                item=record(view)
                item.update(gray_reference=True,gray_reference_quality=round(quality,2),reference_kind=kind)
                self.cfg['skills'].append(item)
                assets.append((item,f))
                existing.append((item,f))
        backups=(sorted(choices,key=lambda choice:card_labels.portrait_quality(choice[0]),reverse=True)
                 if kind=='gray' else choices)
        for icon,feat in backups:
            if len(existing)>=6:
                break
            if any(engine.icon_similarity(sample,feat,gray_score=self.cached_portrait_gray)>=.95
                   for _,sample in existing):
                continue
            item=record(icon)
            self.cfg['skills'].append(item)
            assets.append((item,feat))
            existing.append((item,feat))

    def restore_confirmed_portraits(self):
        assets=self.portrait_assets()
        count=len(assets)
        for index,row in enumerate(self.rows):
            slot=row.get('portrait_slot')
            if not row.get('student_confirmed') or not row.get('student') or not engine.display_card(row):
                continue
            views=self.card_icons(row,all_views=True)
            if 0<=slot<len(views):
                if not row.get('redraw_used'):
                    self.learn_reference(index,slot,row['student'],views[slot],assets)
        if len(assets)!=count:
            self.update_roster()

    def recover_saved_student_cards(self):
        """Retry blank identities when asked, without changing named rows or decoding video."""
        candidates=[(i,r) for i,r in enumerate(self.rows) if not r.get('student')
                    and not r.get('portrait_certain') and not r.get('inferred_cast_group') and r.get('before_frame')
                    and (r.get('nearby_frames') or r.get('departure_frames'))]
        if not candidates:
            return False
        folder=self.run_folder
        cfg={**self.cfg,**self.session_frame_cfg,**self.session_meter_profile,
             'portrait_rois':self.session_portrait_rois}
        def work():
            found=[]
            for i,row in candidates:
                images,_=row_check.assemble_frames(folder,row,cfg,None,None)
                slot=row_check.departure_from_frames(images,cfg)
                if slot is not None:
                    found.append((i,row,slot))
            return found
        def done(found):
            if self.run_folder!=folder:
                return
            updated=list(self.rows)
            accepted=[]
            for i,row,slot in found:
                if i<len(updated) and updated[i] is row and not row.get('student'):
                    updated[i]={**row,'portrait_slot':slot,'portrait_certain':True}
                    accepted.append(i)
            if accepted:
                self.save_rows(updated)
                self.rows=updated
                for i in accepted:
                    self.card_feature_cache.pop(i,None)
            self.name_students(retry_saved=False)
        self.background('Rechecking unnamed student cards from saved frames…',work,done)
        return True

    @staticmethod
    def automatic_student_blank(row):
        return (not row.get('student') and not row.get('redraw_used') and row.get('status') not in ('manual','reviewed')
                and not row.get('student_manually_cleared') and not row.get('inferred_cast_group'))

    def retry_missing_students(self,then=None):
        """Run once per unresolved row and available roster after ordinary naming."""
        if (self.busy or self.is_demo or not self.run_folder
                or not self.session_review_video
                or not Path(self.session_review_video).is_file()):
            return False
        assets=self.portrait_assets()
        if not assets:
            return False
        retry_keys=getattr(self,'student_retry_attempts',set())
        self.student_retry_attempts=retry_keys
        names=tuple(sorted({record['student'] for record,_ in assets}))
        variants=tuple(sorted({(record['student'],blake2b(feat[2].tobytes(),digest_size=16).digest())
                               for record,feat in assets if record.get('visual_variant')}))
        signature=names,variants
        start=float(self.session_scan_start or 0)
        end=self.session_scan_end
        source=self.session_review_video
        folder=self.run_folder
        cfg={**self.cfg,**self.session_frame_cfg,**self.session_meter_profile,
             'portrait_rois':self.session_portrait_rois}
        # Use the immutable paid frame anchor, not a hand-edited video time.
        originals=self.original_cast_times
        def anchor(row):
            return originals.get(row.get('frame'),row.get('video_seconds'))
        anchored=[anchor(row) for row in self.rows]
        paid=sorted({float(v) for v in (*anchored,*originals.values())
                     if isinstance(v,(float,int)) and math.isfinite(v)})
        from bisect import bisect_left,bisect_right
        retries=[]
        auto_variants=self.auto_variant_assets(assets)
        for i,row in enumerate(self.rows):
            at=anchored[i]
            key=(row.get('frame'),at,signature)
            if (not self.automatic_student_blank(row) or not row.get('frame') or not isinstance(at,(float,int))
                    or not math.isfinite(at) or key in retry_keys):
                continue
            left=bisect_left(paid,at)
            right=bisect_right(paid,at)
            previous=paid[left-1] if left else start-1
            stop=paid[right] if right<len(paid) else end
            retry_keys.add(key)
            # Snapshot the row so a callback cannot accidentally change an
            # earlier manual edit or reuse another session's assets.
            dim=(auto_variants and len(row.get('portrait_evidence') or ())==1
                 and self.poor_automatic_prompt(row,self.card_icons(row)))
            retries.append((i,row,{**row,'video_seconds':at},previous,stop,dim))
        if not retries:
            return False
        def work():
            import adaptive_portrait
            found=[]
            for i,original,row,previous,stop,dim in retries:
                try:
                    eligible=self.name_assets(row,assets)
                    if not eligible:
                        continue
                    result=adaptive_portrait.retry_student(source,row,cfg,start,stop,previous,eligible)
                    if result is None and dim:
                        owners,variants=auto_variants
                        result=self.retry_dim_auto_source(source,row,cfg,stop,owners,variants)
                    advisory=None
                    if result is None and cfg.get('sample_fps') and (helper:=getattr(adaptive_portrait,'retry_student_guess',None)):
                        advisory=helper(source,row,cfg,start,stop,previous,eligible)
                except (OSError,ValueError):
                    continue
                if result is not None or advisory is not None:
                    found.append((i,original,result,advisory))
            return found
        def done(found):
            if self.run_folder!=folder:
                return
            updated=list(self.rows)
            applied=[]
            suggested=[]
            for i,original,result,advisory in found:
                if i>=len(updated) or updated[i] is not original or not self.automatic_student_blank(original):
                    continue
                if result is None:
                    slot,name,score=advisory
                    if score>=engine.STUDENT_AUTO_MATCH_MIN:
                        # A strong, corroborated portrait identifies the name,
                        # not the physical slot. Do not promote slot certainty.
                        row={**original,'student':name,'student_match_score':round(score,4)}
                        for key in ('student_match_review','student_review_guess',
                                    'student_review_similarity','student_review_slot'):
                            row.pop(key,None)
                        updated[i]=row
                        applied.append(i)
                    else:
                        old=self.visible_student_guess(original)
                        if old is not None and score<=old[1]:
                            continue
                        updated[i]={**original,'student_match_review':True,'student_review_guess':name,
                                    'student_review_similarity':min(.8999,round(score,4)),'student_review_slot':slot}
                        suggested.append(i)
                    continue
                slot,name,score=result
                # Confidence is informational. Do not edit time, cost,
                # pointer, copy marker, or the user's notes.
                row={**original,'student':name,'portrait_slot':slot,
                     'portrait_certain':True,'student_match_score':round(score,4)}
                row.pop('student_match_review',None)
                row.pop('student_review_guess',None)
                row.pop('student_review_similarity',None)
                row.pop('student_review_slot',None)
                updated[i]=row
                applied.append(i)
            if applied or suggested:
                engine.inherit_redraw_names(updated)
                self.save_rows(updated)
                self.rows=updated
                for i in applied:
                    self.name_suggestions.pop(i,None)
                    self.card_feature_cache.pop(i,None)
            if then:
                then()
            if not self.pending_table:
                self.refresh_rows(self.current())
                self.sync_review()
                if applied:
                    self.notice.set(f'Second pass found {len(applied)} additional student '+('name.' if len(applied)==1 else 'names.'))
                elif suggested:
                    self.notice.set(f'Second pass left {len(suggested)} yellow name '+('suggestion.' if len(suggested)==1 else 'suggestions.'))
        self.background(f'Rechecking {len(retries)} unnamed student '+('row…' if len(retries)==1 else 'rows…'),work,done)
        return True

    def verify_prompt_slot(self,row):
        """Use a unique rise-and-hold across payment, never a later isolated card."""
        if (row.get('student') or row.get('redraw_used') or row.get('inferred_cast_group') or not row.get('portrait_certain')
                or row.get('portrait_evidence') or not row.get('outgoing_portrait_evidence')
                or row.get('status') in ('manual','reviewed') or row.get('copied_card')):
            return False
        rois=self.session_portrait_rois
        records={r['offset']:r for r in row.get('nearby_frames',[]) if isinstance(r.get('offset'),int)}
        records.update({r['offset']:r for r in row.get('departure_frames',[]) if isinstance(r.get('offset'),int)})
        frames={offset:self.saved_image(records[offset],'frame') for offset in range(-3,5) if offset in records}
        if any(frames.get(offset) is None for offset in range(-3,5)):
            return False
        ribbons=[engine.moving_cancel_strip_slot(frames[k],rois) for k in (1,2,3,4)]
        slot=ribbons[0]
        if slot is None or slot==row.get('portrait_slot') or any(v!=slot for v in ribbons):
            return False
        edges=[engine.upper_card_edge(frames[k],rois[slot]) for k in (-3,-2,-1,0,1)]
        if (any(v is None for v in edges) or
                any(a-b<1 or a-b>9 for a,b in zip(edges,edges[1:])) or
                edges[0]-edges[-1]<max(7,rois[slot][3]*.15)):
            return False
        thumb=engine.card_preview(frames[4],rois[slot],True)
        views=engine.card_views(frames[4],rois[slot],True)
        if not card_labels.has_portrait(thumb,views):
            return False
        row.update(portrait_slot=slot,portrait_frame=records[4]['frame'],portrait_evidence=[
            {'frame':records[k]['frame'],'offset':k,'raised':True} for k in (4,3,2,1)])
        for key in ('outgoing_portrait_evidence','portrait_recovered','student_review_guess',
                    'student_review_similarity','student_review_slot','student_match_score','student_match_review'):
            row.pop(key,None)
        return True

    def redraw_view(self,row,preview=False):
        """The verified outgoing redraw has its own artwork, not a portrait template."""
        slot=row.get('portrait_slot')
        image=self.saved_image(row,'before_frame')
        if image is None or type(slot) is not int or not 0<=slot<len(self.session_portrait_rois):
            return None
        roi=self.session_portrait_rois[slot]
        if preview:
            return engine.card_preview(image,roi,True)
        view=engine.card_views(image,roi,True)[0]
        return view if card_labels.portrait_quality(view)>=13 else None

    def redraw_feature(self,row):
        key=(self.run_folder,row.get('before_frame'),row.get('frame'))
        cache=getattr(self,'_redraw_features',None)
        if cache is None:
            cache=self._redraw_features={}
        if key not in cache:
            if len(cache)>256:
                cache.clear()
            views=[]
            slot=row.get('portrait_slot')
            if type(slot) is int and 0<=slot<len(self.session_portrait_rois):
                from redraw_cards import badges
                roi=self.session_portrait_rois[slot]
                x,y,w,h=roi
                # Compare the same part of the artwork in raised and flat
                # poses, omitting the price, red strip and counter.
                for key_name,raised in (('before_frame',True),('frame',False)):
                    im=self.saved_image(row,key_name)
                    if im is None:
                        continue
                    if not raised and badges(im,roi)!=row.get('redraw_remaining_before'):
                        continue  # Don't learn an EMPTY or replacement at release.
                    box=(x+round(w*(.13 if raised else .055)),
                         y+round(h*(-.31 if raised else .12)),round(w*.88),round(h*.72))
                    view=engine.crop(im,box)
                    if (not card_labels.portrait_occluded(view) and card_labels.portrait_quality(view)>=13):
                        views.append(engine.icon_feature(view))
            cache[key]=tuple(views) or None
        return cache[key]

    def redraw_matches(self,left,right):
        return bool(left is not None and right is not None and
                    any(self.cached_portrait_gray(a[2],b[2])>=engine.STUDENT_AUTO_MATCH_MIN
                        for a in left for b in right))

    def poor_automatic_prompt(self,row,icons):
        """Don't teach a dim single transition image as a new student."""
        linked=row.get('portrait_evidence') or ()
        slot=row.get('portrait_slot')
        return bool((len(linked)==1 or not linked and row.get('outgoing_portrait_evidence'))
                    and not row.get('portrait_recovered') and type(slot) is int
                    and 0<=slot<len(icons) and icons[slot] is not None
                    and card_labels.portrait_quality(icons[slot])<29)

    def match_dim_cast(self,row,assets):
        """Two adjacent actual cast frames must agree before replacing a poor seed."""
        slot=row.get('portrait_slot')
        if type(slot) is not int:
            return None
        rois=self.session_portrait_rois
        roi=rois[slot]
        samples={e.get('offset'):e for e in row.get('nearby_frames',[])}
        votes=[]
        hashes=set()
        for offset in (0,1,2):
            im=self.saved_image(samples.get(offset,{}),'frame')
            if im is None or engine.moving_cancel_strip_slot(im,rois) not in (None,slot):
                break
            preview=engine.card_preview(im,roi,False)
            if card_labels.empty_wordmark(preview):
                break
            view=engine.card_views(im,roi,False)[0]
            if card_labels.portrait_occluded(view) or card_labels.portrait_quality(view)<27:
                break
            pic=view.tobytes()
            if pic in hashes:
                continue
            hashes.add(pic)
            features=(engine.icon_feature(view),)
            # The dim flat card can match a verified secondary geometry
            # better than the clear color reference used by ordinary casts.
            templates=[(dict(meta,gray_reference=False),feat) for meta,feat in assets]
            ranking=engine.grayscale_portrait_ranking(features,templates,self.cached_portrait_gray)
            if (ranking and ranking[0][1]>=engine.STUDENT_AUTO_MATCH_MIN
                    and (len(ranking)==1 or ranking[0][1]-ranking[1][1]>=.04)):
                name,score=ranking[0]
                votes.append((offset,name,score))
        if len(votes)>=2 and votes[0][0]==0 and len({v[1] for v in votes})==1:
            return votes[0][1],(),min(v[2] for v in votes),False
        return None

    def redraw_parent_anchors(self):
        """Reserve a paid-card prompt for each still-unlabeled redraw artwork."""
        children={}
        for row in self.rows:
            if row.get('redraw_used') and (parent:=row.get('redraw_parent_frame')):
                children.setdefault(parent,[]).append(row)
        if not children:
            return set()
        groups=[]
        for i,row in enumerate(self.rows):
            siblings=children.get(row.get('frame'))
            if not siblings:
                continue
            if not row.get('student') and not self.automatic_student_blank(row):
                continue
            views=[f for child in siblings if (f:=self.redraw_feature(child)) is not None]
            group=next((g for g in groups if any(self.redraw_matches(a,b) for a in views for b in g[0])),None)
            if group is None:
                group=([],[])
                groups.append(group)
            group[0].extend(views[:3])
            group[1].append((i,row))
        anchors=set()
        for _,members in groups:
            if any(row.get('student_confirmed') and row.get('student') for _,row in members):
                continue
            for i,row in members:
                if not row.get('student') and row.get('portrait_certain') and self.row_card_feature(i):
                    anchors.add(i)
                    break
        return anchors

    def redraw_groups(self):
        groups={}
        for i,row in enumerate(self.rows):
            if row.get('redraw_used'):
                key=row.get('redraw_parent_frame') or ('standalone',i)
                groups.setdefault(key,[]).append(i)
        return list(groups.values())

    def matching_redraw_groups(self,index):
        groups=self.redraw_groups()
        home=next((group for group in groups if index in group),[])
        references=[v for i in home if (v:=self.redraw_feature(self.rows[i])) is not None]
        return [group for group in groups if group is home or any(
            self.redraw_matches(known,self.redraw_feature(self.rows[i]))
            for known in references for i in group)]

    def continue_redraw_naming(self):
        """Run the redraw wizard only after fresh paid naming/recovery."""
        if not self.auto_redraw_pending:
            return False
        if self.redraw_naming is not None:
            return True
        for i,row in enumerate(self.rows):
            if (i in self.redraw_prompt_seen or not row.get('redraw_used')
                    or row.get('redraw_icon_name') or row.get('student_manually_cleared')
                    or row.get('status') in ('manual','reviewed')):
                continue
            # Require usable artwork before asking for a label. A different
            # row from this family may have a better captured card.
            if self.redraw_feature(row) is None:
                continue
            if self._redraw_name_dialog(i,automatic=True) is not None:
                self.redraw_prompt_seen.update(j for group in self.matching_redraw_groups(i) for j in group)
                return True
        self.auto_redraw_pending=False
        return False

    def name_redraw_icon(self,index):
        if (self.busy or self.naming is not None or self.redraw_naming is not None
                or self.is_demo or self.current()!=index):
            return
        return self._redraw_name_dialog(index)

    def _redraw_name_dialog(self,index,automatic=False):
        row=self.rows[index]
        if not row.get('redraw_used'):
            return
        preview=self.redraw_view(row,preview=True)
        if preview is None:
            if not automatic:
                self.notice.set('This cast does not have a saved redraw icon image.')
            return
        folder=self.run_folder
        win=tk.Toplevel(self.root)
        self.redraw_naming=win
        win.title('Name redraw icon')
        win.transient(self.root)
        panel=ttk.Frame(win,padding=16)
        panel.pack(fill='both',expand=True)
        time=engine.display_time(row.get('video_seconds')) or ''
        title='Name this redraw icon'+(f' · {time}' if time else '')
        ttk.Label(panel,text=title,style='Section.TLabel').pack(anchor='w')
        preview.thumbnail((160,160),Image.Resampling.LANCZOS)
        photo=ImageTk.PhotoImage(preview,master=win)
        image_label=ttk.Label(panel,image=photo)
        image_label.image=photo
        image_label.pack(pady=8)
        ttk.Label(panel,text='This name is separate from the paid card.').pack(anchor='w')
        value=tk.StringVar(master=win,value=row.get('redraw_icon_name') or ('' if automatic else row.get('student') or ''))
        entry=ttk.Combobox(panel,textvariable=value,values=self.roster_names(),width=34)
        entry.pack(fill='x',pady=6)
        error=tk.StringVar(master=win)
        ttk.Label(panel,textvariable=error).pack(anchor='w')
        def close(finish=False):
            self.redraw_naming=None
            win.destroy()
            if automatic and self.run_folder==folder:
                if finish:
                    self.auto_redraw_pending=False
                self.safe(self.finish_timeline)
        def save():
            name=value.get().strip()
            if not name:
                error.set('Enter a name for the redraw icon.')
                return
            if self.run_folder!=folder or index>=len(self.rows) or self.rows[index] is not row:
                close()
                return
            if self.safe(lambda:self.learn_redraw_icon(index,name)):
                close()
        self.button(panel,'Save name',save,True).pack(side='left')
        if automatic:
            self.button(panel,'Skip',close).pack(side='left',padx=(6,0))
            self.button(panel,'Show timeline',lambda:close(True)).pack(side='right')
        else:
            self.button(panel,'Cancel',close).pack(side='right')
        win.protocol('WM_DELETE_WINDOW',close)
        win.bind('<Return>',lambda e:save())
        win.bind('<Escape>',lambda e:close())
        win.grab_set()
        entry.focus_set()
        return win

    def learn_redraw_icon(self,index,name):
        row=self.rows[index]
        if not row.get('redraw_used') or not str(name).strip():
            return False
        row['redraw_icon_name']=name
        row['redraw_icon_confirmed']=True
        if not row.get('student') and not row.get('student_manually_cleared'):
            row['student']=name
        changed=1
        for indexes in self.matching_redraw_groups(index):
            group=[self.rows[i] for i in indexes]
            if index not in indexes and any(item.get('redraw_icon_confirmed') and
                    item.get('redraw_icon_name')!=name for item in group):
                continue
            for other in group:
                if (other is row or other.get('redraw_icon_name') or other.get('student_manually_cleared')
                        or other.get('status') in ('manual','reviewed')):
                    continue
                other['redraw_icon_name']=name
                if not other.get('student'):
                    other['student']=name
                changed+=1
        self.save_rows()
        if not getattr(self,'pending_table',False):
            self.refresh_rows(index)
            self.sync_review()
        self.notice.set(f'Redraw icon name saved on {changed} row'+('s.' if changed!=1 else '.'))
        return True

    def name_students(self,quiet=False,retry_saved=True):
        if self.busy or self.naming is not None or self.is_demo or not self.rows:
            return
        if not quiet and retry_saved and self.recover_saved_student_cards():
            return
        ready=[i for i,r in enumerate(self.rows) if not r.get('student') and r.get('before_frame')
               and not r.get('redraw_used') and not r.get('inferred_cast_group')
               and r.get('portrait_certain') and type(r.get('portrait_slot')) is int]
        selected=self.current()
        if self.reuse_student_names(self.portrait_assets(),ready):
            self.save_rows()
        if not self.pending_table:
            self.refresh_rows(selected)
            self.sync_review()
        ready=[i for i in ready if not self.rows[i].get('student') and i not in self.name_suggestions]
        if (not quiet and selected is not None and not self.rows[selected].get('student')
            and self.rows[selected].get('before_frame') and not self.rows[selected].get('redraw_used')):
            pending=[selected]+[i for i in ready if i!=selected]
        else:
            pending=ready
        if pending:
            self.naming=StudentNamer(self,pending,quiet,None if quiet else selected)
            self.naming.start()
        elif self.retry_missing_students(self.finish_timeline if self.pending_table else None):
            return
        elif not quiet:
            self.notice.set('Select an unnamed row to review it, or choose a name in the Student field.')

    def row_card_feature(self,index):
        if index not in self.card_feature_cache:
            row=self.rows[index]
            slot=row.get('portrait_slot')
            views=self.card_icons(row,all_views=True)
            icons=views[slot] if type(slot) is int and 0<=slot<len(views) else ()
            self.card_feature_cache[index]=tuple(engine.icon_feature(v) for v in icons)
        return self.card_feature_cache[index]

    def cached_portrait_gray(self,a,b):
        # New name entries rescore the unresolved rows; don't repeat the
        # same expensive alignment against portraits that were already known.
        # The bounded memory cache contains only content hashes and numbers.
        if not hasattr(self,'_gray_match_cache'):
            self._gray_match_cache={}
        cache=self._gray_match_cache
        key=tuple(sorted((blake2b(a.tobytes(),digest_size=16).digest(),
                          blake2b(b.tobytes(),digest_size=16).digest())))
        if key not in cache:
            if len(cache)>=8192:
                del cache[next(iter(cache))]
            cache[key]=engine.aligned_gray_score(a,b)
        return cache[key]

    @staticmethod
    def visible_student_guess(row):
        if (row.get('student') or row.get('student_manually_cleared')
                or not row.get('student_match_review')
                or not (row.get('portrait_certain') or type(row.get('student_review_slot')) is int)):
            return None
        name=row.get('student_review_guess')
        similarity=row.get('student_review_similarity')
        if (isinstance(name,str) and name.strip() and isinstance(similarity,(float,int))
                and math.isfinite(similarity) and 0<similarity<=1):
            return name,float(similarity)
        return None

    def student_review_names(self,index):
        row=self.rows[index]
        if row.get('student'):
            return ()
        guess=self.visible_student_guess(row)
        names=self.name_suggestions.get(index,())
        return tuple(dict.fromkeys(((guess[0],) if guess else ())+tuple(names)))[:2]

    def auto_variant_assets(self,assets):
        """Collect clear corroborating views of manually confirmed AUTO owners."""
        owners={row['student'] for row in self.rows
                if row.get('auto_cast') and row.get('student_confirmed') and row.get('student')}
        if not assets or not owners:
            return None
        candidates={}
        for ii,r in enumerate(self.rows):
            name=r.get('student')
            if (name not in owners or r.get('auto_cast') or r.get('redraw_used') or
                    not r.get('portrait_certain') or len(r.get('portrait_evidence') or ())<2 or
                    (not r.get('student_confirmed') and (r.get('student_match_score') or 0)<.90)):
                continue
            slot=r.get('portrait_slot')
            views=self.card_icons(r,all_views=True)
            if not isinstance(slot,int) or not 0<=slot<len(views):
                continue
            for im in views[slot]:
                quality=card_labels.portrait_quality(im)
                if quality>=35 and not card_labels.portrait_occluded(im):
                    candidates.setdefault(name,[]).append((quality,im))
        known=list(assets)
        for name,variants in candidates.items():
            # This is retry-only evidence. Don't update the user's reference library
            # or use automatic assignments to train other ordinary names.
            known.extend(({'student':name},engine.icon_feature(im)) for _,im in
                         sorted(variants,key=lambda row:row[0],reverse=True)[:15])
        if len(known)==len(assets):
            return None
        return owners,known

    @staticmethod
    def retry_dim_auto_source(source,row,cfg,stop,owners,assets):
        """Require both weak early and clear later evidence of the same outgoing card."""
        slot=row.get('portrait_slot')
        rois=cfg['portrait_rois']
        if not row.get('portrait_certain') or type(slot) is not int or not 0<=slot<len(rois):
            return None
        at=row['video_seconds']
        end=min(at+1.65,stop-.03) if stop is not None else at+1.65
        if end<=at+.28:
            return None
        roi=rois[slot]
        templates=[(dict(meta,gray_reference=False),f) for meta,f in assets]
        early={}
        late={}
        seen=set()
        from contextlib import closing
        with closing(engine.read_frames(source,{**cfg,'sample_fps':20},at,end)) as frames:
            for sec,im in frames:
                if engine.moving_cancel_strip_slot(im,rois) not in (None,slot):
                    break
                if card_labels.empty_wordmark(engine.card_preview(im,roi,False)):
                    break
                im=engine.card_views(im,roi,False)[0]
                if card_labels.portrait_occluded(im):
                    continue
                quality=card_labels.portrait_quality(im)
                pic=im.tobytes()
                if pic in seen or quality<27:
                    continue
                seen.add(pic)
                ranking=engine.grayscale_portrait_ranking((engine.icon_feature(im),),templates)
                if not ranking:
                    continue
                label,score=ranking[0]
                delta=score-ranking[1][1] if len(ranking)>1 else 1.
                if sec-at<=.22 and score>=.86:
                    early.setdefault(label,[]).append(score)
                elif quality>=34 and score>=.92 and delta>=.055:
                    late.setdefault(label,[]).append(score)
        possible=[(name,min(sorted(scores,reverse=True)[:2])) for name,scores in late.items()
                  if len(scores)>=2 and len(early.get(name,()))>=2 and name in owners]
        return (slot,*possible[0]) if len(possible)==1 else None

    def recover_dim_auto_variants(self,assets,indexes=None):
        """An AUTO opener's dim portrait can look different from its paid normal card."""
        data=self.auto_variant_assets([(m,f) for m,f in assets if not m.get('special_family')])
        if data is None:
            return 0
        owners,known=data
        pending=[]
        for i in indexes if indexes is not None else range(len(self.rows)):
            row=self.rows[i]
            if (self.automatic_student_blank(row) and row.get('portrait_certain')
                    and len(row.get('portrait_evidence') or ())==1
                    and self.poor_automatic_prompt(row,self.card_icons(row))):
                pending.append(i)
        if not pending:
            return 0
        applied=0
        for i in pending:
            row=self.rows[i]
            evidence=self.match_dim_cast(row,known)
            if evidence and evidence[0] in owners:
                row.update(student=evidence[0],student_match_score=round(evidence[2],4))
                for k in ('student_match_review','student_review_guess','student_review_similarity','student_review_slot'):
                    row.pop(k,None)
                self.name_suggestions.pop(i,None)
                applied+=1
        return applied

    def reuse_student_names(self,assets,indexes=None):
        changed=0
        reserved=self.redraw_parent_anchors() if assets else set()
        parents={row.get('redraw_parent_frame') for row in self.rows if row.get('redraw_used')}
        verified_owners={row.get('student') for row in self.rows if row.get('student_confirmed') and
                         row.get('frame') and row.get('frame') in parents} if reserved else set()
        for i in indexes if indexes is not None else range(len(self.rows)):
            row=self.rows[i]
            self.name_suggestions.pop(i,None)
            if not assets or not self.automatic_student_blank(row) or not row.get('portrait_certain'):
                continue
            feat=self.row_card_feature(i)
            if feat and not row.get('redraw_used') and not row.get('copied_card'):
                confirmed=self.verified_art(row)
                if confirmed or len(row.get('portrait_evidence') or ())>=2:
                    by_form={}
                    for meta,ref in assets:
                        if kind:=meta.get('special_family'):
                            q=max(self.cached_portrait_gray(v[2],ref[2]) for v in feat)
                            by_form[kind]=max(q,by_form.get(kind,0))
                    special_card_labels.reconcile(row,sorted(by_form.items(),key=lambda p:-p[1]))
            eligible=self.name_assets(row,assets)
            result=engine.portrait_assessment(feat,eligible,self.cfg,self.cached_portrait_gray)
            if (not self.verified_art(row) and not str(row.get('skill_mode') or '').startswith('stance_')
                    and row.get('portrait_evidence') and len(row['portrait_evidence'])==1
                    and not row.get('portrait_recovered')):
                icons=self.card_icons(row)
                if self.poor_automatic_prompt(row,icons):
                    result=self.match_dim_cast(row,eligible) or ('',(),None,False)
            match,options,score,review=result
            if i in reserved and not (match and match in verified_owners):
                for key in ('student_match_score','student_match_review','student_review_guess','student_review_similarity','student_review_slot'):
                    row.pop(key,None)
                continue
            guess=getattr(result,'best_guess',None)
            if not match and not self.verified_art(row) and row.get('outgoing_portrait_evidence'):
                outgoing=[self.saved_image(item,'frame') for item in row['outgoing_portrait_evidence']]
                outgoing=[engine.icon_feature(view) for view in outgoing if view is not None]
                adaptive=engine.portrait_assessment(outgoing,eligible,self.cfg,self.cached_portrait_gray)
                if adaptive[0]:
                    match,options,score,review=adaptive
                elif adaptive[2] is not None and (score is None or adaptive[2]>score):
                    options=options or adaptive[1]
                    score=adaptive[2]
                alternative=getattr(adaptive,'best_guess',None)
                if alternative and (not guess or alternative[1]>guess[1]):
                    guess=alternative
            advisory=self.visible_student_guess(row) if type(row.get('student_review_slot')) is int else None
            if advisory and not any(meta.get('student')==advisory[0] for meta,_ in eligible):
                advisory=None
            advice_slot=row.pop('student_review_slot',None)
            if advisory is not None and (not guess or advisory[1]>guess[1]):
                guess=advisory
                row['student_review_slot']=advice_slot
            row.pop('student_review_guess',None)
            row.pop('student_review_similarity',None)
            if score is None:
                row.pop('student_match_score',None)
            else:
                row['student_match_score']=(min(.8999,round(float(score),4)) if score<engine.STUDENT_AUTO_MATCH_MIN
                                            else round(float(score),4))
            if match:
                row['student']=match
                row.pop('student_match_review',None)
                row.pop('student_review_slot',None)
                changed+=1
            else:
                if review and (score is not None or options or guess):
                    row['student_match_review']=True
                    if guess and guess[1]>0:
                        row['student_review_guess']=guess[0]
                        row['student_review_similarity']=min(.8999,round(float(guess[1]),4))
                else:
                    row.pop('student_match_review',None)
                # A weak resemblance is not enough to suppress the naming
                # dialog, regardless of how many names are already known.
                if options and (score is None or score<.82):
                    options=()
                if options:
                    self.name_suggestions[i]=options
        return changed+self.recover_dim_auto_variants(assets,indexes)+engine.inherit_redraw_names(self.rows)

    def confirm_known(self,index,name):
        if self.busy or self.naming is not None or name not in self.student_review_names(index):
            return
        row=self.rows[index]
        slot=row.get('portrait_slot')
        if row.get('portrait_certain') and type(slot) is int:
            icons=self.card_icons(row)
            if 0<=slot<len(icons) and icons[slot] is not None and self.learn_student(index,slot,name):
                return
        if self.current()==index:
            # Confirming a name for an advisory lane does not verify the lane
            # or train an obscured image. This is a normal manual row edit.
            self.review_vars['student'].set(name)
            self.save_row()

    def learn_reference(self,index,slot,name,views,assets):
        import portrait_reference
        row=self.rows[index]
        group=portrait_reference.family(row) if slot==row.get('portrait_slot') else ''
        verified=self.verified_art(row) if slot==row.get('portrait_slot') else None
        if verified:
            views=verified[2][:1]
        elif group:
            # Do not teach a card covered by the click effect as a stance
            # template. A manual name still sticks on that individual row.
            return
        else:
            views=self.reference_views(index,slot,views)
        self.remember_portrait(name,views,assets,allow_variant=True,family=group)

    def learn_student(self,index,slot,name,teaching_views=None):
        assets=self.portrait_assets()
        row=self.rows[index]
        if row.get('redraw_used'):
            return False
        cards=self.card_icons(row,all_views=True)
        views=cards[slot] if 0<=slot<len(cards) else ()
        if not views:
            return False
        preferred=teaching_views or views
        self.learn_reference(index,slot,name,preferred,assets)
        self.remember_special_card(row,index,slot,name,preferred)
        self.update_roster()
        if row.get('portrait_slot')!=slot:
            getattr(self,'clear_portraits',{}).pop(row.get('frame'),None)
            row.pop('outgoing_portrait_evidence',None)
            row.pop('portrait_evidence',None)
            row.pop('portrait_recovered',None)
            row.pop('copied_card',None)
            row.pop('card_cost',None)
            row.pop('skill_mode',None)
            row.pop('_stance_card_seen',None)
            row.pop('mode_checked',None)
            row.pop('mode_conflict',None)
            row.pop('visual_special_family',None)
        row.update(student=name,portrait_slot=slot,portrait_certain=True,student_confirmed=True)
        row.pop('student_manually_cleared',None)
        row.pop('student_match_review',None)
        row.pop('student_match_score',None)
        row.pop('student_review_guess',None)
        row.pop('student_review_similarity',None)
        row.pop('student_review_slot',None)
        self.card_feature_cache[index]=tuple(engine.icon_feature(appearance) for appearance in views)
        changed=1+self.reuse_student_names(assets)
        self.save_rows()
        if not self.pending_table:
            self.refresh_rows(index)
            self.sync_review()
            self.notice.set(f'Saved {name}. Filled {changed} row'+('s.' if changed!=1 else '.'))
        return True

    def show_cursor_marker(self,cx,cy):
        if self.evidence_image is None:
            return
        iw,ih=self.evidence_image.size
        ow,oh=self.run_size
        try:
            x,y=engine.scale_pixel(float(cx),ow,iw),engine.scale_pixel(float(cy),oh,ih)
        except (ValueError,TypeError,OverflowError):
            return
        if 0<=x<iw and 0<=y<ih:
            self.evidence.set(self.evidence_image,[((max(0,x-3),max(0,y-3),7,7),'Cursor')])

    def find_costs(self):
        if self.busy:
            self.notice.set('Wait for the current operation to finish.')
            return
        if not self.run_folder or self.is_demo:
            self.notice.set('Open a real scan session first.')
            return
        folder=self.run_folder
        todo=[row for row in self.rows if row.get('cost_before') in (None,'') and row.get('before_frame')]
        if not todo:
            self.notice.set('No blank cost rows with saved pre-cast frames.')
            return
        cfg={**self.cfg,**self.session_meter_profile}
        size=self.session_analysis_size
        def work():
            tess=engine.executable(cfg['tesseract'] or 'tesseract')
            values=[]
            for row in todo:
                path=(folder/row['before_frame']).resolve()
                if not path.is_relative_to(folder):
                    continue
                try:
                    cost=engine.read_saved_cost(path,{**cfg,'analysis_size':size},tess)
                except OSError:
                    continue
                if cost is not None:
                    values.append((row,cost))
            return values
        def done(values):
            if self.run_folder!=folder:
                return
            selected=self.current()
            by_id={id(row):cost for row,cost in values}
            count=0
            for row in self.rows:
                if id(row) in by_id and row.get('cost_before') in (None,''):
                    row['cost_before']=by_id[id(row)]
                    count+=1
            if count:
                self.save_rows()
                self.refresh_rows(selected)
                self.sync_review()
            blank=sum(row.get('cost_before') in (None,'') for row in self.rows)
            self.notice.set(f'Filled {count} costs. {blank} still blank.')
        self.background(f'Checking {len(todo)} pre-cast meter readings…',work,done)

    def fill_cursors_after_setup(self):
        if self.busy:
            self.notice.set('Wait for the current operation to finish.')
            return
        if not self.run_folder or self.is_demo:
            self.notice.set('Open a real scan session first.')
            return
        if not self.cfg['cursor'].get('template'):
            self.notice.set('Use Set up cursor on a cast where the pointer is visible first.')
            return
        folder=self.run_folder
        cfg={**self.cfg,'_base':self.home,'output_size':self.run_size}
        missing=[row for row in self.rows if row.get('track_cursor',True) and not engine.display_cursor(row)]
        todo=[row for row in missing if row.get('frame')]
        if not todo:
            self.notice.set('No blank cursor rows with saved cast frames.')
            return
        def work():
            cursor=engine.cursor_asset(cfg)
            if cursor is None:
                raise ValueError('No saved cursor template. Use Set up cursor on a frame with a visible pointer.')
            matches=[]
            for row in todo:
                img=self.saved_image(row,'frame',folder)
                if img is None:
                    continue
                iw,ih=img.size
                aw,ah=cfg['analysis_size']
                if abs(iw/ih-aw/ah)>.035:
                    continue
                if img.size!=(aw,ah):
                    img=img.resize((aw,ah),Image.Resampling.LANCZOS)
                point=engine.locate_cursor(img,cfg,cursor)
                if point is None and isinstance(row.get('cursor_neighbors'),dict):
                    def group(side):
                        for path in row['cursor_neighbors'].get(side,[])[:3]:
                            frame=self.saved_image({'frame':path},'frame',folder)
                            if frame is not None and abs(frame.width/frame.height-aw/ah)<=.035:
                                yield frame.resize((aw,ah),Image.Resampling.LANCZOS)
                    point=engine.retry_cursor(list(group('pre')),list(group('post')),cfg,cursor)
                if point is not None:
                    matches.append((row,point))
            return matches
        def done(matches):
            if self.run_folder!=folder:
                return
            selected=self.current()
            keys={id(row):pt for row,pt in matches}
            changed=0
            for row in self.rows:
                if id(row) in keys and not engine.display_cursor(row):
                    row['cursor_x'],row['cursor_y']=keys[id(row)]
                    changed+=1
            if changed:
                self.save_rows()
                self.refresh_rows(selected)
                self.sync_review()
            blank=sum(row.get('track_cursor',True) and not engine.display_cursor(row) for row in self.rows)
            self.notice.set(f'Found {changed} new cursor positions. {blank} still blank.')
        self.background(f'Checking {len(todo)} saved cast frames for the cursor…',work,done)

    def cursor_setup_from_cast(self):
        i=self.current()
        self.selection.set('Cursor template')
        self.tabs.select(self.cal)
        if not self.is_demo and i is not None and self.evidence_image is not None:
            if self.evidence_image.size==tuple(self.cfg['analysis_size']):
                sec=self.rows[i].get('video_seconds')
                self.set_cal_frame(self.evidence_image,False,'',sec if isinstance(sec,(int,float)) else 0)
                self.cursor_return=self.run_folder
                self.cal_note.set('If the pointer is visible here, draw a tight box around it, then click its tip. This checks every saved cast with a blank cursor.')
                return
        self.cal_note.set('Load a gameplay frame that shows the pointer. Draw a tight box around it, then click its tip.')

    def save_rows(self,rows=None):
        if self.run_folder and not self.is_demo:
            put_json(self.run_folder/'timeline-edited.json',self.rows if rows is None else rows)

    def save_row(self):
        i=self.current()
        if i is None:return
        def apply():
            before=self.rows[i]
            values=validate_row({k:v.get() for k,v in self.review_vars.items()},self.run_size)
            # A user-selected point is user input, not automatically recovered telemetry.
            flag=bool(self.timing_flag.get())
            self.rows[i]={**before,**values,'time_unclear':flag,
                          'status':'manual' if before.get('status')=='manual' else ('review' if flag else 'reviewed')}
            row=self.rows[i]
            if row.get('action_frame') and (row.get('cursor_x'),row.get('cursor_y'))!=(before.get('cursor_x'),before.get('cursor_y')):
                row['cursor_from_action']=True
            row['notes']=engine.display_notes(row)
            if before.get('student') and not row.get('student'):
                row['student_manually_cleared']=True
            elif row.get('student'):
                row.pop('student_manually_cleared',None)
            if any(row.get(k)!=before.get(k) for k in ('student','portrait_slot','portrait_certain')):
                self.card_feature_cache.pop(i,None)
                self.name_suggestions.pop(i,None)
                row['student_confirmed']=False
                row.pop('student_match_review',None)
                row.pop('student_match_score',None)
                row.pop('student_review_guess',None)
                row.pop('student_review_similarity',None)
                row.pop('student_review_slot',None)
                if row.get('redraw_used') and row.get('student')!=before.get('student'):
                    row.pop('redraw_icon_name',None)
                    row.pop('redraw_icon_confirmed',None)
                if row.get('student') and not row.get('redraw_used') and engine.display_card(row) and not self.is_demo:
                    slot=row['portrait_slot']
                    icons=self.card_icons(row)
                    if 0<=slot<len(icons) and icons[slot] is not None and self.learn_student(i,slot,row['student']):
                        return
            engine.inherit_redraw_names(self.rows)
            self.save_rows()
            self.refresh_rows(i)
            self.sync_review()
            self.notice.set('Row saved' + (' in this demo session.' if self.is_demo else ' to the session.'))
        self.safe(apply)

    def add_row(self):
        if not self.run_folder:
            messagebox.showinfo('Add row','Analyze a video or open a saved session first.',parent=self.root)
            return
        self.rows.append(dict(status='manual',track_cursor=self.session_tracks_cursor))
        self.save_rows()
        self.refresh_rows(len(self.rows)-1)

    def delete_row(self):
        i=self.current()
        if i is None or i>=len(self.rows) or self.pending_table:
            return
        if self.busy or self.naming is not None:
            self.notice.set('Finish the current operation before removing a row.')
            return
        row=self.rows[i]
        where=engine.display_time(row.get('video_seconds'))
        label=f' at {where}' if where else ''
        if not messagebox.askyesno('Remove row',f'Remove this cast{label} from the timeline? '
                                   'The original scan and video will not change.',parent=self.root):
            return
        def apply():
            updated=self.rows[:i]+self.rows[i+1:]
            self.save_rows(updated)
            self.rows=updated
            self.last_removed=(i,row,self.name_suggestions.get(i),self.card_feature_cache.get(i))
            self.name_suggestions={j-(j>i):val for j,val in self.name_suggestions.items() if j!=i}
            self.card_feature_cache={j-(j>i):val for j,val in self.card_feature_cache.items() if j!=i}
            self.undo_remove.state(['!disabled'])
            self.refresh_rows(i)
            self.sync_review()
            self.notice.set('Row removed. Use Undo removal to put it back.')
        self.safe(apply)

    def restore_row(self):
        if self.last_removed is None:
            return
        if self.busy or self.naming is not None:
            self.notice.set('Finish the current operation before restoring a row.')
            return
        i,row,suggestion,feature=self.last_removed
        def apply():
            updated=self.rows[:i]+[row]+self.rows[i:]
            self.save_rows(updated)
            self.rows=updated
            self.name_suggestions={j+(j>=i):v for j,v in self.name_suggestions.items()}
            self.card_feature_cache={j+(j>=i):v for j,v in self.card_feature_cache.items()}
            if suggestion is not None:
                self.name_suggestions[i]=suggestion
            if feature is not None:
                self.card_feature_cache[i]=feature
            self.last_removed=None
            self.undo_remove.state(['disabled'])
            self.refresh_rows(i)
            self.sync_review()
            self.notice.set('Removed row restored.')
        self.safe(apply)

    def check_row(self):
        i=self.current()
        if i is None or i>=len(self.rows) or self.pending_table:
            return
        if self.busy:
            self.notice.set('Wait for the current operation to finish.')
            return
        def start():
            folder=self.run_folder
            original=self.rows[i]
            values=validate_row({k:v.get() for k,v in self.review_vars.items()},self.run_size)
            row={**original,**values,'time_unclear':self.timing_flag.get()}
            cfg={**self.cfg,**self.session_frame_cfg,**self.session_meter_profile,**self.session_hud_profile,
                 'output_size':self.run_size,'portrait_rois':self.session_portrait_rois,
                 '_base':self.home}
            refs=[dict(r) for r in self.rows]
            source=self.session_review_video
            if not source or not Path(source).is_file():
                source=None
            evidence_time=None
            if original.get('frame'):
                at=self.original_cast_times.get(original['frame'],original.get('video_seconds'))
                for off,entry in evidence_entries(original):
                    if off==0 and entry.get('video_seconds') is not None and original.get('nearby_frames'):
                        at=entry['video_seconds']
                        break
                if engine.display_time(at):
                    evidence_time=float(at)
            anchor=evidence_time if evidence_time is not None else row['video_seconds']
            if anchor is not None and isinstance(self.session_scan_start,(int,float)):
                beginning=self.session_scan_start
                if math.isfinite(beginning):
                    fps=cfg['sample_fps']
                    snapped=beginning+round((anchor-beginning)*fps)/fps
                    if snapped>=0 and abs(snapped-anchor)<=.00055:
                        anchor=snapped
            # The local meter/identity evidence remains centered at payment.
            # Row Check tests the displayed timestamp independently below.
            if original.get('action_frame') and original.get('action_video_seconds') is not None:
                evidence_time=original['action_video_seconds']
            interval=gap_review.window_for(refs,i,row['video_seconds'],self.session_scan_start,self.session_scan_end)
            context=(folder,refs,cfg,interval,source) if interval is not None and not self.is_demo else None
            def work():
                return row_check.compare(folder,refs,i,row,cfg,source,anchor,evidence_time)
            def done(result):
                if self.run_folder==folder:
                    self.show_row_check(i,row,*result,context)
            self.background(f'Checking row {i+1} against nearby frames…',work,done)
        self.safe(start)

    def show_row_check(self,index,row,fields,notes,context=None):
        if self.row_check_window is not None:
            self.row_check_window.destroy()
        win=self.row_check_window=tk.Toplevel(self.root)
        def close():
            if self.row_check_window is win:
                self.row_check_window=None
            win.destroy()
        win.title('Check row')
        win.transient(self.root)
        win.configure(bg=BG)
        win.resizable(False,False)
        win.protocol('WM_DELETE_WINDOW',close)
        win.bind('<Escape>',lambda e:close())
        panel=ttk.Frame(win,padding=14)
        panel.pack(fill='both',expand=True)
        stamp=engine.display_time(row.get('video_seconds'))
        ttk.Label(panel,text=f'This row: {index+1}'+(f' · {stamp}' if stamp else ''),
                  style='Section.TLabel').pack(anchor='w')
        ttk.Label(panel,text='Compares what you entered with nearby frames. Nothing was changed.',
                  style='Muted.TLabel').pack(anchor='w',pady=(3,9))
        grid=ttk.Frame(panel)
        grid.pack(fill='x')
        for j,title in enumerate(('Field','Your entry','Frame reading','Result')):
            ttk.Label(grid,text=title,style='Muted.TLabel').grid(row=0,column=j,sticky='w',padx=(0,15),pady=(0,4))
        for i,(field,(entry,reading,status)) in enumerate(fields.items(),1):
            for j,text in enumerate((field,entry or '—',reading or '—',status)):
                color=('#ffd599' if status in ('Check','Missing') else ACCENT if status=='Agrees' else MUTED)
                opts={'foreground':color} if j==3 else {}
                ttk.Label(grid,text=text,wraplength=170,**opts).grid(row=i,column=j,sticky='w',padx=(0,15),pady=3)
        for note in notes:
            ttk.Label(panel,text=note,wraplength=565,style='Muted.TLabel').pack(anchor='w',pady=(8,0))
        if any(status in ('Unclear','Marked unclear') for _,_,status in fields.values()):
            ttk.Label(panel,text='Unclear means there wasn’t enough evidence to verify the value.',
                      wraplength=565,style='Muted.TLabel').pack(anchor='w',pady=(8,0))
        ttk.Separator(panel).pack(fill='x',pady=(12,8))
        self.build_gap_review(panel,win,index,row,context)
        self.button(panel,'Close',close).pack(anchor='e',pady=(10,0))
        win.lift()
        self.notice.set(f'Row {index+1} checked. No edits were changed.')

    def build_gap_review(self,panel,win,index,row,context):
        ttk.Label(panel,text='Possible missed casts',style='Section.TLabel').pack(anchor='w')
        recap=tk.StringVar(master=win)
        ttk.Label(panel,textvariable=recap,wraplength=565,style='Muted.TLabel').pack(anchor='w',pady=(3,5))
        if context is None:
            recap.set('The selected row needs a valid video time inside the original scan range to check the gap.')
            return
        folder,refs,cfg,interval,source=context
        interval_label=f'{engine.display_time(interval.start)} to {engine.display_time(interval.end)}'
        actions=ttk.Frame(panel)
        actions.pack(fill='x',pady=(2,4))
        body=ttk.Frame(panel)
        table_box=ttk.Frame(body)
        table_box.pack(fill='x')
        table=ttk.Treeview(table_box,columns=('video','battle','cost'),show='headings',selectmode='browse',height=3)
        table.pack(side='left',fill='x',expand=True)
        scroll=ttk.Scrollbar(table_box,orient='vertical',command=table.yview)
        scroll.pack(side='right',fill='y')
        table.configure(yscrollcommand=scroll.set)
        for key,title in (('video','Video time'),('battle','Battle time'),('cost','Cost before')):
            table.heading(key,text=title)
            table.column(key,width=135,minwidth=115)
        preview=ImageCanvas(body,zoomable=True,width=500,height=182)
        preview.pack(fill='x',pady=(5,0))
        displayed=[]
        job=None

        def select(_=None):
            choice=table.selection()
            pic=None
            if choice:
                found=displayed[int(choice[0])]
                if found.get('image'):
                    try:
                        with Image.open(BytesIO(b64decode(found['image']))) as im:
                            pic=im.convert('RGB')
                    except (OSError,ValueError):
                        pass
            preview.set(pic)
            copy.state(['!disabled' if choice else 'disabled'])
        table.bind('<<TreeviewSelect>>',select)

        def copy_time():
            selection=table.selection()
            if selection:
                stamp=engine.display_time(displayed[int(selection[0])]['video_seconds'])
                win.clipboard_clear()
                win.clipboard_append(stamp)
                self.notice.set('Copied '+stamp+'.')

        def enable_controls(state):
            for button in (choose,load):
                button.state([state])

        def finish(result):
            if not win.winfo_exists() or self.row_check_window is not win or self.run_folder!=folder:
                return
            enable_controls('!disabled')
            cancel.state(['disabled'])
            if isinstance(result,str):
                recap.set(result)
                self.notice.set('Missed-cast check did not finish. No edits were changed.')
                return
            possible,originals=result
            # If the user added a row during the scan, don't offer it again.
            if self.rows!=refs:
                possible=gap_review.new_casts(possible,self.rows,originals,row,interval,cfg['sample_fps'])
            displayed[:]=possible
            table.delete(*table.get_children())
            if not possible:
                body.pack_forget()
                select()
                recap.set(f'No additional casts flagged from {interval_label}.')
            else:
                n=len(possible)
                recap.set(f'{n} possible missed cast'+('s' if n!=1 else '')+f' from {interval_label}. Confirm before adding.')
                for j,item in enumerate(possible):
                    cost=item.get('cost_before')
                    table.insert('','end',iid=str(j),values=(engine.display_time(item.get('video_seconds')),
                                 item.get('battle_time') or 'Unclear',f'{cost:.2f}' if cost is not None else 'Unclear'))
                body.pack(fill='x',after=actions)
                table.selection_set('0')
                select()
            self.notice.set('Selected row and neighboring interval checked. No edits were changed.')

        def start(path):
            nonlocal job
            if self.busy or not Path(path).is_file() or self.run_folder!=folder:
                return
            recap.set(f'Looking for extra casts from {interval_label}…')
            enable_controls('disabled')
            cancel.state(['!disabled'])
            job=active=ScanProcess()
            def work():
                try:
                    originals=read_json(folder/'timeline.json')
                    if not isinstance(originals,list):
                        originals=[]
                except (OSError,ValueError):
                    originals=[]
                with tempfile.TemporaryDirectory(prefix='ba-gap-') as d:
                    scratch=Path(d)
                    task=scratch/'task.json'
                    out=scratch/'result.json'
                    put_json(task,dict(window=asdict(interval),rows=refs,originals=originals,selected=row,
                                       source=path,home=str(self.home),cfg={k:v for k,v in cfg.items() if k!='_base'}))
                    cmd=[engine.worker_python(),'-u',str(BASE/'gap_review.py'),str(task),str(out)]
                    try:
                        active.run(cmd,lambda text:self.message_queue.put(('log',text)))
                        active.check()
                        return read_json(out),originals
                    except ScanCancelled:
                        return 'Missed-cast check canceled. Your row check is shown above.'
                    except (OSError,ValueError) as exc:
                        return 'Could not check the gap: '+str(exc).splitlines()[-1]
            self.background('Checking for extra casts between neighboring rows…',work,finish,cancel_job=active)

        def recheck_with(path):
            self.link_review_video(path)
            if self.current()==index and index<len(self.rows) and self.rows[index]==refs[index]:
                self.check_row()
            else:
                start(path)

        def choose_file():
            if self.busy:
                return
            path=filedialog.askopenfilename(parent=win,title='Choose the original video',
                     filetypes=[('Video files','*.mp4 *.mkv *.webm *.mov *.avi *.m4v'),('All files','*.*')])
            if path:
                recheck_with(path)

        def load_link():
            link=self.session_source
            if self.busy or not isinstance(link,str) or not link.startswith(('https://','http://')):
                return
            current=self.review_links.get(link)
            if current and Path(current).is_file():
                recheck_with(current)
                return
            target=self.home/'Imported videos'/uuid4().hex[:10]
            enable_controls('disabled')
            recap.set('Downloading the linked video once so it can be reused…')
            def work():
                try:
                    target.mkdir(parents=True)
                    return engine.resolve_video(link,target),None
                except (OSError,ValueError) as exc:
                    shutil.rmtree(target,ignore_errors=True)
                    return None,str(exc).splitlines()[0]
            def done(result):
                path,error=result
                if path:
                    self.review_links[link]=path
                if not win.winfo_exists() or self.run_folder!=folder:
                    return
                enable_controls('!disabled')
                if path:
                    recheck_with(path)
                else:
                    recap.set(f'Could not load the source link. {error} Choose a local copy instead.')
            self.background('Loading original video for neighboring-frame checks…',work,done)

        def stop():
            if job is not None and job.cancel():
                cancel.state(['disabled'])
                recap.set('Stopping the missed-cast check…')

        choose=self.button(actions,'Choose video…',choose_file)
        choose.pack(side='left')
        load=self.button(actions,'Load source link',load_link)
        if isinstance(self.session_source,str) and self.session_source.startswith(('https://','http://')) and not source:
            load.pack(side='left',padx=(5,0))
        copy=self.button(actions,'Copy candidate time',copy_time)
        copy.pack(side='left',padx=(5,0))
        copy.state(['disabled'])
        cancel=self.button(actions,'Cancel gap check',stop)
        cancel.pack(side='right')
        cancel.state(['disabled'])
        def destroyed(event):
            if event.widget is win and job is not None:
                job.cancel()
        win.bind('<Destroy>',destroyed,add='+')
        if source and Path(source).is_file():
            start(source)
        else:
            recap.set(f'Choose the original video to check {interval_label} for extra casts.')

    def export_text_dialog(self):
        if not self.run_folder:
            messagebox.showinfo('Export text','Analyze a video or open a timeline first.',parent=self.root)
            return
        folder=self.run_folder
        win=tk.Toplevel(self.root)
        win.title('Export timeline as text')
        win.configure(bg=BG)
        win.transient(self.root)
        win.resizable(False,False)
        win.bind('<Escape>',lambda e:win.destroy())
        panel=ttk.Frame(win,padding=16)
        panel.pack(fill='both',expand=True)
        ttk.Label(panel,text='Choose columns to export',style='Section.TLabel').pack(anchor='w')
        ttk.Label(panel,text='One cast per line, in timeline column order.',style='Muted.TLabel').pack(anchor='w',pady=(3,8))
        selected={}
        for key,label,_ in COLS:
            flag=selected[key]=tk.BooleanVar(master=win,value=key in self.text_columns)
            ttk.Checkbutton(panel,text=label,variable=flag).pack(anchor='w',pady=2)
        buttons=ttk.Frame(panel)
        buttons.pack(fill='x',pady=(12,0))
        def save():
            cols=[key for key,var in selected.items() if var.get()]
            if not cols:
                return
            path=filedialog.asksaveasfilename(parent=win,
                initialfile='demo-timeline.txt' if self.is_demo else 'timeline-reviewed.txt',
                defaultextension='.txt',filetypes=[('Text file','*.txt')])
            if not path or not win.winfo_exists() or self.run_folder!=folder:
                return
            def apply():
                engine.export_text(path,self.rows,cols)
                self.text_columns=cols
                self.notice.set('Text exported to '+Path(path).name)
                win.destroy()
            self.safe(apply)
        action=self.button(buttons,'Save text…',save,True)
        action.pack(side='right')
        self.button(buttons,'Cancel',win.destroy).pack(side='right',padx=(0,6))
        def change(*_):
            action.state(['!disabled' if any(var.get() for var in selected.values()) else 'disabled'])
        for flag in selected.values():
            flag.trace_add('write',change)
        change()
        win.wait_visibility()
        win.grab_set()
        win.focus_set()

    def export(self):
        if not self.run_folder:
            messagebox.showinfo('Export','Analyze a video or open a timeline first.',parent=self.root)
            return
        name='demo-timeline.csv' if self.is_demo else 'timeline-reviewed.csv'
        path=filedialog.asksaveasfilename(parent=self.root,initialfile=name,
                                          defaultextension='.csv',filetypes=[('CSV','*.csv')])
        if path:self.safe(lambda:self.export_to(path))

    def export_to(self,path):
        engine.export_csv(path,self.rows)
        self.notice.set('CSV exported to '+Path(path).name)

    def close(self):
        if self.busy:
            messagebox.showinfo('Working','Wait for the active preview or scan to finish before closing.',parent=self.root)
            return
        self.store_settings()
        self.root.destroy()


def evidence_entries(row):
    """Read exact saved offsets or the smaller set from an older session."""
    action=row.get('action_frame')
    result={0:{'frame':action or row.get('frame'),
               'video_seconds':row.get('action_video_seconds') if action else row.get('video_seconds')}}
    entries=row.get('action_nearby_frames') if action else row.get('nearby_frames')
    if isinstance(entries,list):
        for entry in entries[:7]:
            if not isinstance(entry,dict):
                continue
            offset=entry.get('offset')
            frame=entry.get('frame')
            if type(offset) is int and -3<=offset<=3 and isinstance(frame,str) and frame:
                result[offset]=entry
    else:
        neighbors=row.get('cursor_neighbors')
        old=neighbors if isinstance(neighbors,dict) else {}
        for side,sign in (('pre',-1),('post',1)):
            names=old.get(side,[])
            if not isinstance(names,list):
                names=[]
            if side=='pre' and not names:
                names=[row.get('before_frame')]
            for n,name in enumerate(names[:3],1):
                result[sign*n]={'frame':name}
    return [(n,entry) for n,entry in sorted(result.items()) if isinstance(entry.get('frame'),str) and entry['frame']]


class CastFrameViewer:
    BATCH=8
    CACHE=24
    KEYS='Ctrl + scroll to zoom · Middle-drag to pan'

    def __init__(self,app):
        self.app=app
        self.key=None
        self.frames=[]
        self.index=0
        self.offset=0
        self.cache={}
        self.path=None
        self.result=queue.Queue()
        self.request=None
        self.inflight=None
        self.poll_id=None
        self.import_poll_id=None
        self.win=tk.Toplevel(app.root)
        self.win.title('Inspect cast frames')
        self.win.transient(app.root)
        self.win.geometry('800x510')
        self.win.minsize(650,320)
        self.win.configure(bg=BG)
        self.win.protocol('WM_DELETE_WINDOW',self.close)
        self.win.bind('<Destroy>',self.destroyed,add='+')
        self.win.bind('<Escape>',lambda e:self.close())
        self.win.bind('<Left>',lambda e:self.step(-1))
        self.win.bind('<Right>',lambda e:self.step(1))
        self.win.bind('<Shift-Left>',lambda e:self.step(-10))
        self.win.bind('<Shift-Right>',lambda e:self.step(10))
        panel=ttk.Frame(self.win,padding=10)
        panel.pack(fill='both',expand=True)
        controls=ttk.Frame(panel)
        controls.pack(fill='x',pady=(0,7))
        self.back10=app.button(controls,'← 10 frames',lambda:self.step(-10))
        self.back10.pack(side='left')
        self.prev=app.button(controls,'← Previous',lambda:self.step(-1))
        self.prev.pack(side='left',padx=(5,0))
        self.next=app.button(controls,'Next →',lambda:self.step(1))
        self.next.pack(side='left',padx=(5,0))
        self.forward10=app.button(controls,'10 frames →',lambda:self.step(10))
        self.forward10.pack(side='left',padx=(5,0))
        details=ttk.Frame(panel)
        details.pack(fill='x',pady=(0,5))
        app.button(details,'Fit frame',lambda:self.canvas.fit()).pack(side='right')
        self.cast=app.button(details,'Back to cast',self.back_to_cast)
        self.cast.pack(side='right',padx=(5,5))
        self.position=tk.StringVar(master=self.win)
        ttk.Label(details,textvariable=self.position,style='Muted.TLabel').pack(side='left')
        self.canvas=ImageCanvas(panel,zoomable=True,width=700,height=385)
        self.canvas.pack(fill='both',expand=True)
        self.canvas.bind('<Button-1>',lambda e:self.canvas.focus_set())
        self.hint=tk.StringVar(master=self.win)
        footer=ttk.Frame(panel)
        footer.pack(fill='x',pady=(6,0))
        ttk.Label(footer,textvariable=self.hint,style='Muted.TLabel',wraplength=435).pack(side='left',fill='x',expand=True)
        self.link_button=app.button(footer,'Load source link',self.load_link)
        if isinstance(app.session_source,str) and app.session_source.startswith(('https://','http://')):
            self.link_button.pack(side='right',padx=(5,0))
        app.button(footer,'Choose video…',self.choose_video).pack(side='right')

    def follow(self,row):
        key=(self.app.run_folder,row.get('frame'))
        if key==self.key:
            return
        self.key=key
        self.frames=[]
        seen=set()
        self.timing_source=row.get('timing_source')
        for offset,entry in evidence_entries(row):
            frame=entry['frame']
            if frame in seen:
                continue
            img=self.app.saved_image({'frame':frame},'frame')
            if img is not None:
                self.frames.append((offset,entry.get('video_seconds'),img))
                seen.add(frame)
        self.index=next((i for i,(offset,_,_) in enumerate(self.frames) if offset==0),0)
        self.offset=self.frames[self.index][0] if self.frames else 0
        original=self.app.original_cast_times.get(row.get('frame'),row.get('video_seconds'))
        at=next((entry.get('video_seconds') for n,entry in evidence_entries(row)
                 if n==0 and entry.get('video_seconds') is not None),None) if isinstance(row.get('nearby_frames'),list) else None
        try:
            self.anchor=float(original if at is None else at)
            self.fps=float(self.app.session_frame_cfg['sample_fps'])
            if not (math.isfinite(self.anchor) and self.anchor>=0 and 1<=self.fps<=60):
                self.anchor=None
        except (ValueError,TypeError,OverflowError):
            self.anchor=None
        if row.get('action_frame') and row.get('action_video_seconds') is not None:
            self.anchor=float(row['action_video_seconds'])
        scan_start=self.app.session_scan_start
        if not row.get('action_frame') and self.anchor is not None and isinstance(scan_start,(float,int)) and math.isfinite(scan_start):
            nearest=scan_start+round((self.anchor-scan_start)*self.fps)/self.fps
            if 0<=nearest and abs(nearest-self.anchor)<=.00055:
                self.anchor=nearest  # Undo millisecond rounding on known scan grids.
        self.set_source(self.app.session_review_video,preserve_view=False)

    def set_source(self,path,preserve_view=True):
        self.path=path if path and Path(path).is_file() else None
        self.cache.clear()
        self.request=None  # Results from a previous row or file are ignored.
        self.upper=None
        self.message=''
        self.lower=0 if self.anchor is None else -math.floor(self.anchor*self.fps+1e-6)
        self.back_to_cast(preserve_view)

    def choose_video(self):
        path=filedialog.askopenfilename(parent=self.win,title='Choose the original source video',
            filetypes=[('Video files','*.mp4 *.mkv *.webm *.mov *.avi *.m4v'),('All files','*.*')])
        if path:
            self.app.link_review_video(path)
            self.set_source(path)

    def load_link(self):
        # Reuse the same import mechanism as the Video tab, by explicit request.
        a=self.app
        if a.busy:
            self.message='Wait for the current operation to finish.'
            self.controls()
            return
        source=a.session_source
        cached=a.review_links.get(source)
        if cached and Path(cached).is_file():
            a.link_review_video(cached)
            self.set_source(cached)
            return
        folder=a.run_folder
        out=a.home/'Imported videos'/uuid4().hex[:10]
        def work():
            out.mkdir(parents=True)
            try:
                return engine.resolve_video(source,out)
            except Exception:
                shutil.rmtree(out,ignore_errors=True)
                raise
        def done(path):
            a.review_links[source]=path
            if a.run_folder==folder:
                a.link_review_video(path)
                if a.frame_viewer is not None:
                    a.frame_viewer.set_source(path)
            a.notice.set('Source video ready for frame review.')
        self.message='Downloading the source video…'
        self.controls()
        a.background('Downloading the source video for frame review…',work,done)
        # The app stays editable; the viewer receives the source once ready.
        self.watch_import()

    def watch_import(self):
        self.import_poll_id=None
        if self.app.busy:
            self.import_poll_id=self.win.after(250,self.watch_import)
        elif self.message=='Downloading the source video…':
            self.message='Could not download the video. Choose a local copy.'
            self.controls()

    def back_to_cast(self,preserve_view=True):
        self.request=None
        self.index=next((i for i,(off,_,_) in enumerate(self.frames) if off==0),0)
        self.offset=self.frames[self.index][0] if self.frames else 0
        self.show(preserve_view)

    def can_step(self,delta):
        sign=1 if delta>0 else -1
        n=self.offset+sign
        if not self.path or self.anchor is None:
            return 0<=self.index+sign<len(self.frames)
        if any(off==n for off,_,_ in self.frames):
            return True
        return n>=self.lower and (self.upper is None or n<=self.upper)

    def step(self,delta):
        if self.inflight is not None or not self.can_step(delta):
            return 'break'
        self.message=''
        if not self.path or self.anchor is None:
            nxt=self.offset+delta
            # The saved-only viewer may have gaps between available frames.
            if abs(delta)==1:
                self.index+=delta
            else:
                positions=range(len(self.frames))
                self.index=min(positions,key=lambda i:abs(self.frames[i][0]-nxt))
            self.offset=self.frames[self.index][0]
            self.show()
        else:
            nxt=max(self.lower,self.offset+delta)
            if self.upper is not None:
                nxt=min(max(self.offset,nxt),self.upper) if delta>0 else nxt
            if nxt in self.cache or any(off==nxt for off,_,_ in self.frames):
                self.offset=nxt
                self.show()
            else:
                self.fetch(nxt,delta)
        return 'break'

    def fetch(self,nxt,delta):
        # For a forward jump, read from the next frame so we can land on the
        # last real frame if fewer than ten remain.
        start=max(self.lower,nxt-(self.BATCH-1) if delta<0 else self.offset+1)
        stop=nxt if delta<0 else start+max(nxt-start+1,self.BATCH)-1
        if self.upper is not None:
            stop=min(stop,self.upper)
        count=stop-start+1
        when=max(0,self.anchor+start/self.fps)
        cfg={**self.app.session_frame_cfg,'ffmpeg':self.app.cfg['ffmpeg'],'sample_fps':self.fps}
        ticket=self.request=self.inflight=object()
        self.controls()
        path,result=self.path,self.result
        def read():
            try:
                frames=engine.review_frames(path,cfg,when,count)
                result.put((ticket,start,count,nxt,frames,''))
            except (ValueError,OSError) as exc:
                result.put((ticket,start,count,nxt,[],str(exc)))
        threading.Thread(target=read,daemon=True).start()
        if self.poll_id is None:
            self.poll_id=self.win.after(30,self.poll)

    def poll(self):
        self.poll_id=None
        try:
            while True:
                ticket,start,count,nxt,frames,error=self.result.get_nowait()
                if ticket is self.inflight:
                    self.inflight=None
                if ticket is not self.request:
                    self.controls()
                    continue
                self.request=None
                if error:
                    self.message=error
                    self.controls()
                    continue
                self.cache.update((start+i,img) for i,img in enumerate(frames))
                if len(frames)<count:
                    limit=start+len(frames)-1
                    self.upper=limit if self.upper is None else min(self.upper,limit)
                landing=nxt if nxt in self.cache else start+len(frames)-1
                if landing in self.cache and frames:
                    self.offset=landing
                    for off in sorted(self.cache,key=lambda off:abs(off-landing))[self.CACHE:]:
                        self.cache.pop(off)
                    self.show()
                else:
                    self.message='End of source video.'
                    self.controls()
        except queue.Empty:
            pass
        if self.inflight is not None:
            self.poll_id=self.win.after(30,self.poll)

    def controls(self):
        for button,delta in ((self.prev,-1),(self.next,1),(self.back10,-10),(self.forward10,10)):
            button.state(['!disabled' if self.inflight is None and self.can_step(delta) else 'disabled'])
        self.cast.state(['!disabled' if self.offset or self.request is not None else 'disabled'])
        if self.inflight is not None:
            info='Reading source frames…'
        elif self.message:
            info=self.message
        elif self.path and self.anchor is not None:
            info=self.KEYS
        elif self.path:
            info='No cast timestamp. Showing saved frames only.'
        else:
            info='Saved frames only. Choose the original video to see more.'
        self.hint.set(info)

    def show(self,preserve_view=True):
        self.controls()
        offset=self.offset
        entry=next(((at,img) for off,at,img in self.frames if off==offset),None)
        if entry is None and offset in self.cache:
            entry=(max(0,self.anchor+offset/self.fps),self.cache[offset])
        if entry is None:
            self.position.set('No saved frames')
            self.canvas.set(None)
            return
        at,img=entry
        if offset==0:
            label=('Queued card at resume' if getattr(self,'timing_source',None)=='queued_at_resume' else
                   'Card action' if getattr(self,'timing_source',None)=='card_action' else 'Cast frame')
        else:
            label=f'{abs(offset)} frame'+('' if abs(offset)==1 else 's')+(' before' if offset<0 else ' after')
        ts=engine.display_time(at)
        self.position.set(label+(' · '+ts if ts else ''))
        self.canvas.set(img,preserve_view=preserve_view)

    def destroyed(self,event):
        if event.widget is self.win:
            if self.poll_id is not None:
                self.win.after_cancel(self.poll_id)
                self.poll_id=None
            if self.import_poll_id is not None:
                self.win.after_cancel(self.import_poll_id)
                self.import_poll_id=None
            if self.app.frame_viewer is self:
                self.app.frame_viewer=None

    def close(self):
        self.win.destroy()
        return 'break'


class StudentNamer:
    def __init__(self,app,pending,quiet,requested=None):
        self.app=app
        self.pending=iter(pending)
        self.previews={}
        self.quiet=quiet
        self.requested=requested
        self.win=None
        self.index=None
        self.icons=[]
        self.photos=[]
        self.added=0
        self.skipped=[]

    def start(self):
        # Keep the order within each group. A vivid, unobstructed cast is a
        # better first prompt than the earliest covered or gray occurrence.
        if self.quiet:
            pending=list(self.pending)
            self.previews={i:self.app.naming_art(self.app.rows[i]) for i in pending}
            self.pending=iter(sorted(pending,key=lambda i: (
                not bool(self.app.verified_art(self.app.rows[i])),
                not (self.previews[i] and self.previews[i][0]),
                -(self.app.verified_art(self.app.rows[i]) or (0,))[0])))
        self.advance()

    def build(self):
        win=self.win=tk.Toplevel(self.app.root)
        win.withdraw()
        win.configure(bg=BG)
        win.title('Name the student')
        win.transient(self.app.root)
        win.resizable(False,False)
        win.protocol('WM_DELETE_WINDOW',self.dismiss)
        win.bind('<Escape>',lambda event:self.dismiss())
        win.bind('<Return>',lambda event:self.save())
        panel=ttk.Frame(win,padding=18)
        panel.pack(fill='both',expand=True)
        self.heading=tk.StringVar(master=win)
        ttk.Label(panel,textvariable=self.heading,style='Section.TLabel').pack(anchor='w')
        self.hint=tk.StringVar(master=win)
        ttk.Label(panel,textvariable=self.hint,style='Muted.TLabel',wraplength=460).pack(anchor='w',pady=(4,8))
        self.cards=ttk.Frame(panel)
        self.cards.pack(fill='x',pady=(0,12))
        self.choice=tk.IntVar(master=win,value=-1)
        self.name=tk.StringVar(master=win)
        self.validation=tk.StringVar(master=win)
        ttk.Label(panel,text='Student name (include the outfit or variant)').pack(anchor='w')
        self.entry=ttk.Combobox(panel,textvariable=self.name,width=44)
        self.entry.pack(fill='x',pady=(4,3))
        ttk.Label(panel,textvariable=self.validation,style='Muted.TLabel').pack(anchor='w')
        buttons=ttk.Frame(panel)
        buttons.pack(fill='x',pady=(8,0))
        self.app.button(buttons,'Save name',self.save,True).pack(side='left')
        self.app.button(buttons,'Skip similar',self.skip).pack(side='left',padx=6)
        self.app.button(buttons,'Show timeline' if self.app.pending_table else 'Done for now',self.dismiss).pack(side='right')

    def advance(self):
        a=self.app
        for i in self.pending:
            row=a.rows[i]
            if row.get('student') or (i in a.name_suggestions and i!=self.requested):
                continue
            if self.skipped and row.get('portrait_certain'):
                feat=a.row_card_feature(i)
                if feat and any(engine.icon_similarity(view,old)>=.85 for view in feat for old in self.skipped):
                    continue
            icons=a.card_icons(row)
            if not any(icon is not None for icon in icons):
                continue
            slot=row.get('portrait_slot')
            detected=type(slot) is int and 0<=slot<len(icons) and row.get('portrait_certain')
            # A confirmed cost drop can still have no identifiable student.
            # An EMPTY card is not a portrait, and another slot isn't proof.
            art=self.previews[i] if i in self.previews else a.naming_art(row)
            if detected and ((art is None and i!=self.requested) or
                             (icons[slot] is None and art is None) or
                             (not (art and art[0]) and i!=self.requested and a.poor_automatic_prompt(row,icons))):
                continue
            if detected and art is not None:
                icons[slot]=art[2][0]
            self.teaching_art=(slot,art[2]) if detected and art is not None else None
            if self.win is None:
                self.build()
            self.index,self.icons=i,icons
            self.preview_icons=a.card_icons(row,display=True) or icons
            if detected and art is not None:
                self.preview_icons[slot]=art[1]
            if not a.pending_table:
                a.refresh_rows(i,rebuild=False)
                a.sync_review()
            t=engine.display_time(row.get('video_seconds')) or 'unknown video time'
            kind=special_card_labels.NAMES.get(special_card_labels.family(row))
            self.heading.set(f'Name the student · {t}'+(f' · {kind}' if kind else ''))
            valid=type(slot) is int and 0<=slot<len(icons) and icons[slot] is not None
            self.detected_slot=slot if detected else None
            self.choice.set(slot if valid else -1)
            self.name.set('')
            self.entry.configure(values=a.roster_names())
            assets=a.portrait_assets()
            assets=(a.name_assets(row,assets) if detected
                    else [(m,f) for m,f in assets if not m.get('special_family')])
            all_views=a.card_icons(row,all_views=True) if assets else [()]*len(icons)
            self.candidates=[engine.portrait_assessment(tuple(engine.icon_feature(img) for img in views),
                                                         assets,a.cfg,a.cached_portrait_gray)[0]
                             if views else '' for views in all_views]
            if valid and i in a.name_suggestions:
                self.entry.configure(values=(*a.name_suggestions[i],*(n for n in a.roster_names() if n not in a.name_suggestions[i])))
                self.validation.set('Pick a possible name from the list, or enter a different student.')
            else:
                self.validation.set('')
            self.show_cards(self.detected_slot)
            self.win.deiconify()
            self.win.grab_set()
            self.entry.focus_set()
            return
        if self.win is None and not self.quiet:
            a.notice.set('No usable student portrait saved for this cast. You can edit the Student field directly.')
        self.close()

    def show_cards(self,only_slot=None):
        for child in self.cards.winfo_children():
            child.destroy()
        self.photos=[]
        if only_slot is not None:
            self.hint.set('Enter the student name for the detected casting card.')
        elif self.choice.get()>=0:
            self.hint.set('Select a different card if the current one is wrong.')
        else:
            self.hint.set('Select the card used for this cast. If you can’t tell, skip this row.')
        positions=range(len(self.icons)) if only_slot is None else (only_slot,)
        for j in positions:
            src=self.preview_icons[j]
            if src is None:
                continue
            scale=min(152/src.width,155/src.height)
            pic=src.resize((round(src.width*scale),round(src.height*scale)),Image.Resampling.LANCZOS)
            self.photos.append(ImageTk.PhotoImage(pic,master=self.win))
            pick=self.candidates[j]
            label=f'Card {j+1}'+(' · '+(pick if len(pick)<=16 else pick[:15]+'…') if pick else '')
            if only_slot is None:
                ttk.Radiobutton(self.cards,text=label,image=self.photos[-1],compound='top',
                                command=lambda j=j:self.name.set(self.candidates[j]),
                                variable=self.choice,value=j).pack(side='left',padx=(0,10))
            else:
                ttk.Label(self.cards,text=label,image=self.photos[-1],compound='top').pack(side='left',padx=(0,10))
        if only_slot is not None and sum(icon is not None for icon in self.icons)>1:
            self.app.button(self.cards,'Change card',self.show_cards).pack(side='left',anchor='s')

    def skip(self):
        row=self.app.rows[self.index]
        slot=row.get('portrait_slot')
        if row.get('portrait_certain') and type(slot) is int and 0<=slot<len(self.icons) and self.icons[slot] is not None:
            self.skipped.extend(self.app.row_card_feature(self.index))
        self.advance()

    def save(self):
        name=self.name.get().strip()
        name=next((n for n in self.app.roster_names() if n.casefold()==name.casefold()),name)
        slot=self.choice.get()
        if not 0<=slot<len(self.icons) or self.icons[slot] is None:
            self.validation.set('Select the card used for this cast first.')
        elif not name and self.candidates[slot]:
            self.name.set(self.candidates[slot])
            self.save()
        elif not name:
            self.validation.set('Type a new name, pick a saved name, or click Skip.')
        elif self.app.safe(lambda:self.app.learn_student(self.index,slot,name,
                           self.teaching_art[1] if self.teaching_art and slot==self.teaching_art[0] else None)):
            self.added+=1
            self.advance()

    def dismiss(self):
        # Explicitly opening the table skips both optional naming steps.
        if self.app.pending_table:
            self.app.auto_redraw_pending=False
        self.close()

    def close(self):
        if self.win is not None:
            self.win.destroy()
            self.win=None
        self.app.naming=None
        if self.app.pending_table:
            if not self.app.retry_missing_students(self.app.finish_timeline):
                self.app.safe(self.app.finish_timeline)
        elif self.app.retry_missing_students():
            return
        elif self.added:
            self.app.notice.set('Student names saved. Use Name students to review any remaining blanks.')


def main(on_ready=None,update_root=None):
    r=tk.Tk()
    if on_ready:
        r.withdraw()
    Workbench(r,update_root=update_root)
    r.update_idletasks()
    if on_ready:
        on_ready(r)
    r.mainloop()

if __name__=='__main__':
    main()
