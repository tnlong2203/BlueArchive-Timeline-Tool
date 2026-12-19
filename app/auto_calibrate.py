"""Propose verified HUD boxes from visible controls, not card artwork."""
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.signal import fftconvolve

import timeline as engine


@dataclass(frozen=True)
class Anchor:
    x: int
    y: int
    sx: float
    sy: float
    score: float


ASSETS = Path(__file__).resolve().parent / 'assets' / 'hud'
MARKERS = {
    'clock': ((891,21,17,18), (.50,0,1,.26)),
    'price': ((706,468,28,28), (.38,.48,.96,.92)),
    'cost': ((647,538,30,14), (.23,.50,.92,1)),
    **{f'slot{i+1}': ((x,538,22,22), (.40,.53,.99,1))
       for i,x in enumerate((729,813,896))}
}
BOX_GROUPS = {
    'Battle clock': ('timer_roi',),
    'Cost meter': ('cost_digit_roi','cost_bar_roi','_auto_meter_roi'),
    'Skill cards': ('portrait_rois','badge_rois'),
}


def _corr(pixels, template, weight):
    """Local weighted normalized correlation, ignoring changing scenery."""
    centered = weight * (template - (template * weight).sum() / weight.sum())
    def cross(a,b):
        return fftconvolve(a,b[::-1,::-1],mode='valid')
    mass = cross(pixels,weight)
    var = cross(pixels*pixels,weight) - mass*mass/weight.sum()
    denom = np.sqrt(np.maximum(var, 0) * (centered * template).sum())
    return np.divide(cross(pixels,centered),denom,out=np.zeros_like(denom),where=denom>6)


def _find(gray, key):
    (ox,oy,tw,th), (l,t,r,b) = MARKERS[key]
    h,w = gray.shape
    x0,y0,x1,y1 = round(w*l),round(h*t),round(w*r),round(h*b)
    area = gray[y0:y1,x0:x1]
    if not area.size:
        return []
    with Image.open(ASSETS / (key+'.png')) as src:
        base = src.convert('L')
    # Keep the glyph and its background, excluding outlines whose surrounding
    # scenery differs from one replay to the next.
    yy,xx=np.mgrid[:th,:tw]
    if key=='clock':
        weight=(((xx-8)/7.8)**2+((yy-9)/8.2)**2<=1).astype(np.float32)
    elif key=='price':
        d=np.hypot(xx-14,yy-13)
        weight=((d>=8.6)&(d<=13)&(yy<=18)).astype(np.float32)
    elif key.startswith('slot'):
        weight=((xx>=5-.19*yy)&(xx<=22-.20*yy)&(yy>=3)&(yy<=19)).astype(np.float32)
    else:
        weight=((yy>=2)&(yy<=11)&(xx>=2)&(xx<=28)).astype(np.float32)
    mask = Image.fromarray(np.uint8(weight*255))
    unit = h/596
    # Integer template sizes are discrete at game HUD scale; keep half-pixel
    # steps through 100% and wider coverage for cropped or scaled footage.
    sizes = set()
    for k in np.linspace(.62,1.40,23):
        for ar in (.88,1,1.13):
            sizes.add((max(7,round(tw*unit*k*ar)),max(7,round(th*unit*k))))
    sizes.add((round(tw*unit),round(th*unit)))
    candidates=[]
    for dw,dh in sorted(sizes):
        if dw>area.shape[1] or dh>area.shape[0]:
            continue
        templ = np.asarray(base.resize((dw,dh),Image.Resampling.BICUBIC),np.float32)
        mw = np.asarray(mask.resize((dw,dh),Image.Resampling.BILINEAR),np.float32)/255.
        corr = _corr(area,templ,mw)
        for _ in range(5 if key=='price' else 4 if key.startswith('slot') else 2):
            y,x=np.unravel_index(np.argmax(corr),corr.shape)
            score=float(corr[y,x])
            if score<(.79 if key=='clock' else .76):
                break
            # Extremely small text templates sometimes match unrelated glyphs
            # perfectly. Prefer a similarly strong, standard-size match.
            quality=score-.035*abs(dh/th/unit-1)-.02*abs(dw/tw-dh/th)
            candidates.append(Anchor(int(x)+x0,int(y)+y0,dw/tw,dh/th,quality))
            corr[max(0,y-dh//2):y+dh//2+1,max(0,x-dw//2):x+dw//2+1]=-1
    result=[]
    for a in sorted(candidates,key=lambda a:a.score,reverse=True):
        if not any(abs(a.x-p.x)<5 and abs(a.y-p.y)<4 and
                   abs(a.sx-p.sx)<.18 and abs(a.sy-p.sy)<.18 for p in result):
            result.append(a)
        if len(result)>=(40 if key=='price' else 18):
            break
    return result


def _project(rect, key, a):
    x,y,w,h=rect
    ox,oy,_,_=MARKERS[key][0]
    left,top=round(a.x+(x-ox)*a.sx),round(a.y+(y-oy)*a.sy)
    return [left,top,round(a.x+(x+w-ox)*a.sx)-left,round(a.y+(y+h-oy)*a.sy)-top]


def _fits(box, im):
    x,y,w,h=box
    return x>=0 and y>=0 and w>=4 and h>=4 and x+w<=im.width and y+h<=im.height


def _card_boxes(im, gray):
    slots=tuple(_find(gray,f'slot{i}') for i in range(1,4))
    named=_row_geometry(im,*slots)
    if named is not None:
        return named
    # Mobile recordings and disabled hotkeys lack the numbered tags.
    # Use three aligned circular price badges, not the price digits or faces.
    prices=[a for a in _find(gray,'price') if a.score>.82]
    return _row_geometry(im,*([prices]*3),use_price=True)


def _row_geometry(im, one,two,three,use_price=False):
    options=[]
    for a in one:
        for b in two:
            step=b.x-a.x
            if not im.width*.043<=step<=im.width*.122 or abs(b.y-a.y)>5*im.height/596:
                continue
            for c in three:
                if abs(c.x-b.x-step)>max(3,step*.065) or abs(c.y-b.y)>5*im.height/596:
                    continue
                if max(a.sx,b.sx,c.sx)-min(a.sx,b.sx,c.sx)>.27 or max(a.sy,b.sy,c.sy)-min(a.sy,b.sy,c.sy)>.23:
                    continue
                # Badge spacing provides a more precise horizontal scale than
                # pixel-quantized glyph sizes; verify all three agree with it.
                sx=(c.x-a.x)/167
                if use_price and (a.y<im.height*.59 or min(a.score,b.score,c.score)<.82 or (a.score+b.score+c.score)/3<.84):
                    continue
                if max(abs(p.sx-sx) for p in (a,b,c))>.21*im.height/596:
                    continue
                options.append((min(a.score,b.score,c.score)+.20*(a.score+b.score+c.score),sx,(a,b,c)))
    if not options:
        return None
    _,sx,points=max(options,key=lambda v:v[0])
    sy=float(np.median([p.sy for p in points]))
    faces=[]; badges=[]
    for i, (p, x, bx, by) in enumerate(zip(points,(714,796,879),(712,796,880),(475,476,476)),1):
        anchor=Anchor(p.x,p.y,sx,sy,p.score)
        key='price' if use_price else f'slot{i}'
        faces.append(_project((714 if use_price else x,497,55,47),key,anchor))
        badges.append(_project((712 if use_price else bx,475 if use_price else by,16,16),key,anchor))
    if all(_fits(box,im) for box in faces+badges):
        return dict(portrait_rois=faces,badge_rois=badges)


def _meter_boxes(im, gray, cfg, tess):
    if cfg['bar_segment_count']!=10:
        return None
    for a in _find(gray,'cost')[:6]:
        if a.score<.85:
            break
        digit=_project((647,551,23,27),'cost',a)
        bar=_project((682,565,264,12),'cost',a)
        if not (_fits(digit,im) and _fits(bar,im) and min(bar[2]/10,bar[3])>=4):
            continue
        # COST is slightly oblique and its small template alone gives only
        # a coarse pitch. Refine from repeated boundaries in the bar itself.
        refined = _meter_edges(im,bar)
        if refined is None:
            continue
        if abs(bar[0]-682)<=2 and abs(bar[1]-565)<=1 and abs(bar[2]-264)<=3 and abs(digit[0]-647)<=2:
            # Do not perturb the tuned stock geometry on normal frames.
            return dict(cost_digit_roi=[647,551,23,27],cost_bar_roi=list(engine.STOCK_METER),_auto_meter_roi=None)
        whole=engine.ocr(engine.crop(im,digit),True,tess)
        # Glyph geometry is a better vertical prior than slash contrast
        # (which can peak just above the actual fill).
        for guess in (bar, [refined[0],bar[1],refined[2],bar[3]], refined):
            updated={**cfg,'cost_digit_roi':digit,'cost_bar_roi':guess,'_auto_meter_roi':guess}
            raw=engine.bar_estimate(im,updated)
            debt=engine.debt_balance(im,updated)
            if debt is not None or (raw is not None and whole is not None and
                                   0<=whole<=11 and -.45<=raw-whole<=1.45):
                return dict(cost_digit_roi=digit,cost_bar_roi=guess,_auto_meter_roi=guess)



def _meter_edges(im, bar):
    x,y,w,h=bar
    g=np.asarray(im.convert('RGB'),np.float32)
    # Find the expected repeating slash spacing. Midline averages soften the
    # one-pixel borders lost when normalizing small or compressed footage.
    starts=np.arange(max(0,x-9),min(im.width,x+10))[:,None,None]
    pitches=np.linspace(w*.89/10,w*1.11/10,25)[None,:,None]
    steps=np.arange(1,10)[None,None,:]
    idx=np.rint(starts+pitches*steps).astype(int)
    shifts=np.maximum(2,np.rint(pitches*.14)).astype(int)
    best=None
    for yy in range(max(0,y-5),min(im.height-h+1,y+6)):
        band=g[yy+h//4:yy+max(h//4+1,3*h//4)].mean(axis=0)
        lo=np.clip(idx-shifts,0,im.width-1)
        hi=np.clip(idx+shifts,0,im.width-1)
        mid=np.clip(idx,0,im.width-1)
        strength=np.minimum(np.abs(band[mid]-band[lo]).mean(axis=-1),
                            np.abs(band[mid]-band[hi]).mean(axis=-1))
        # More than half of the expected divisions must be visible.
        score=np.sort(strength,axis=-1)[:,:,3:7].mean(axis=-1)
        score-=.10*np.abs(starts[:,:,0]-x)+.15*abs(yy-y)
        score-=.72*np.abs(pitches[:,:,0]-w/10)
        i,j=np.unravel_index(np.argmax(score),score.shape)
        if best is None or score[i,j]>best[0]:
            best=(score[i,j],[int(starts[i,0,0]),yy,int(round(pitches[0,j,0]*10)),h])
    return best[1] if best and best[0]>=4.5 and _fits(best[1],im) else None


def propose(im,cfg,tess):
    gray=np.asarray(im.convert('L'),np.float32)
    groups={}
    for a in _find(gray,'clock')[:8]:
        # Keep the seconds readable but exclude the blue clock icon itself.
        box=_project((907,18,83,23),'clock',a)
        if a.score>.82 and _fits(box,im) and engine.ocr(engine.crop(im,box),False,tess):
            stock=[904,19,85,21]
            if (abs(a.x-891)<=1 and abs(a.y-21)<=1 and abs(a.sx-1)<.06 and
                abs(a.sy-1)<.08 and _fits(stock,im) and
                engine.ocr(engine.crop(im,stock),False,tess)==engine.ocr(engine.crop(im,box),False,tess)):
                box=stock
            groups['Battle clock']={'timer_roi':box}
            break
    cards=_card_boxes(im,gray)
    if cards is not None:
        groups['Skill cards']=cards
    meter=_meter_boxes(im,gray,cfg,tess)
    if meter is not None:
        groups['Cost meter']=meter
    return groups
