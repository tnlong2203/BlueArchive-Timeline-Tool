"""Read the visible countdown on confirmed rows, without moving cast timestamps."""
from collections import Counter
from io import BytesIO
import math
import subprocess

import numpy as np
from PIL import Image, ImageChops, ImageFilter
import timeline as engine


def source_clock_frames(path,cfg,lo,hi,rate=60):
    """Crop from the source HUD before analysis resize, preserving fine digits."""
    aw,ah=cfg['analysis_size']
    x,y,w,h=cfg['timer_roi']
    vx,vy,vw,vh=cfg['viewport']
    fmt=lambda f:format(f,'.12g')
    view=f'crop=iw*{fmt(vw)}:ih*{fmt(vh)}:iw*{fmt(vx)}:ih*{fmt(vy)}:exact=1'
    timer=(f'crop=round(iw*{fmt(w/aw)}):round(ih*{fmt(h/ah)}):'
           f'round(iw*{fmt(x/aw)}):round(ih*{fmt(y/ah)}):exact=1')
    count=max(1,math.ceil((hi-lo)*rate-1e-8))
    cmd=[engine.executable(cfg['ffmpeg']),'-nostdin','-hide_banner','-loglevel','error',
         '-ss',f'{lo:.8f}','-i',path,'-map','0:V:0','-an','-sn','-vf',
         f'format=rgb24,{view},{timer},fps={rate}',
         '-frames:v',str(count),'-threads','1','-c:v','ppm','-f','image2pipe','pipe:1']
    completed=subprocess.run(cmd,capture_output=True,timeout=15,creationflags=engine.NO_WINDOW)
    if completed.returncode:
        return []
    buf=BytesIO(completed.stdout)
    output=[]
    for i in range(count):
        if buf.readline()!=b'P6\n':
            break
        hdr=buf.readline().split()
        if len(hdr)!=2 or buf.readline()!=b'255\n':
            break
        w,h=map(int,hdr)
        if not (0<w<=4096 and 0<h<=1024):
            break
        rgb=buf.read(w*h*3)
        if len(rgb)!=w*h*3:
            break
        ts=lo+i/rate
        if ts<hi:
            output.append((ts,Image.frombytes('RGB',(w,h),rgb)))
    return output


def read_variants(im):
    rgb=im.convert('RGB')
    r,g,b=rgb.split()
    white=ImageChops.darker(r,ImageChops.darker(g,b))
    a=np.asarray(rgb,dtype=np.int16)
    floor=a.min(2)
    neutral=Image.fromarray(np.clip(floor-(a.max(2)-floor)*.25,0,255).astype('uint8'))
    return rgb,white,neutral


def detail_timer_views(im):
    """Remove moving color/brightness behind the static white timer glyphs."""
    rgb,white,_=read_variants(im)
    gray=rgb.convert('L')
    return tuple(ImageChops.subtract(v,v.filter(ImageFilter.GaussianBlur(radius)),offset=112)
                 for v,radius in ((white,5),(gray,5),(white,6)))


def clock_candidate(readings,at):
    """Require the at-cast crop and a plausible countdown on both sides."""
    clear=[(t,v) for t,v in readings if v and 0<=v[1]<=360]
    exact=next(((t,v) for t,v in sorted(clear,key=lambda item:abs(item[0]-at))
                if abs(t-at)<=.010),None)
    def side(t,v,earlier):
        return [(s,w) for s,w in clear if .012<((t-s) if earlier else (s-t))<=.125
                and -.005<=((w[1]-v[1]) if earlier else (v[1]-w[1]))
                <=2.55*abs(t-s)+.039]
    if exact:
        t,v=exact
        before,after=side(t,v,True),side(t,v,False)
        if before and after:
            # A closer valid-looking but contradictory OCR should not be
            # ignored on both sides just to fit a distant reading.
            nearby=[(s,w) for s,w in clear if .012<abs(t-s)<=.05]
            valid={s for s,_ in (*before,*after)}
            if any(s in valid for s,_ in nearby) and len(valid)>=3:
                return v
    # No exact reading: only recover the same displayed clock on both sides.
    pre=[(t,v) for t,v in clear if -.058<=t-at<-.01]
    post=[(t,v) for t,v in clear if .01<t-at<=.058]
    if pre and post and pre[-1][1]==post[0][1]:
        return pre[-1][1]
    return None


def visible_clock(path,row,lo,hi,cfg,tess):
    at=row['video_seconds']
    rate=60
    # Align the sampled frames to this cast's video timestamp, not to an
    # arbitrary cropped start that can shift the OCR to the previous frame.
    exact=round(at*rate)/rate
    if abs(exact-at)>.002:
        exact=at
    first=exact+math.ceil((max(lo,at-.142)-exact)*rate-1e-8)/rate
    finish=min(hi,at+.142)
    if first>at-.021 or finish<at+.021:
        return None
    frames=source_clock_frames(path,cfg,first,finish,rate)
    variants=[read_variants(im) for _,im in frames]
    found=engine.ocr_batch([view for trio in variants for view in trio],False,tess)
    def collect(alternates):
        readings=[]
        for i,(ts,_) in enumerate(frames):
            votes=found[i*3:(i+1)*3]+alternates.get(i,[])
            scores=Counter(v for v in votes if v and 0<=v[1]<=360)
            if not scores:
                continue
            ordered=scores.most_common()
            v,n=ordered[0]
            unique=(len(ordered)==1 or n>ordered[1][1])
            if unique and (n>=2 or (len(scores)==1 and abs(ts-at)>.010)):
                readings.append((ts,v))
        return readings
    readings=collect({})
    candidate=clock_candidate(readings,at)
    # A plausible frozen time can hide an uncorroborated running cast. Try
    # additional enhancement if there was no supported direct exact read.
    direct=any(v==candidate and abs(t-at)<=.010 for t,v in readings)
    if direct:
        return candidate
    alternates={}
    for i,(ts,im) in enumerate(frames):
        if abs(ts-at)<=.100:
            alternates[i]=engine.ocr_batch(detail_timer_views(im),False,tess)
    return clock_candidate(collect(alternates),at) or candidate


def suspicious_clock(row):
    if row.get('time_unclear') or not row.get('battle_time') or row.get('_clock_not_from_cast'):
        return True
    value=engine.parse_timer(str(row['battle_time']))
    if not value or not 0<=value[1]<=360:
        return True
    # The HUD normally advances in 30 Hz steps. Odd milliseconds are a
    # reason to inspect the frame, never a reason to round its value.
    ms=value[1]*1000
    return abs(ms-round(ms*.03)/.03)>1.15


def retry_battle_clocks(source,rows,cfg,start,end,tess):
    """Re-read weak or implausible clocks after cast recovery; never edit manual rows."""
    from field_retry import window
    filled=0
    for i,row in enumerate(rows):
        if (row.get('status') in ('manual','reviewed') or row.get('time_manually_edited')
                or not suspicious_clock(row)):
            continue
        try:
            bounds=window(rows,i,cfg,start,end)
            clock=visible_clock(source,row,*bounds,cfg,tess) if bounds else None
        except (OSError,ValueError,subprocess.TimeoutExpired):
            continue
        if clock:
            row.update(battle_time=clock[0],battle_seconds=clock[1],time_unclear=False)
            filled+=1
        else:
            # Do not silently pass an earlier or clearly malformed OCR value
            # off as frame-exact when the native crop still cannot confirm it.
            row['time_unclear']=True
    if filled:
        print(f'Closer timer check recovered {filled} battle countdown(s).',flush=True)
    return filled
