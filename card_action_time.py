"""Timestamp proven casts by visible card action, not by a fixed backshift."""
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
import math
import subprocess

import numpy as np

RATE=60


@dataclass(frozen=True)
class Signal:
    at: float
    auto: float
    pause_button: float
    held: int | None


def queued_release(signals,payment,slot):
    """A stable pause ends while the same selected card is being committed."""
    for i in range(7,len(signals)-2):
        dim=signals[i-7:i]
        live=signals[i:i+3]
        if not -.035<=payment-live[0].at<=.205:
            continue
        levels=[f.auto for f in dim]
        controls=[f.pause_button for f in dim]
        if max(levels)-min(levels)>18 or min(f.auto for f in live)-max(levels)<41:
            continue
        if max(controls)-min(controls)>22 or min(f.pause_button for f in live)-max(controls)<52:
            continue
        if any(f.held not in (None,slot) for f in (*dim,*live)):
            continue
        if sum(f.held==slot for f in dim)<3 or sum(f.held==slot for f in (*dim[-3:],*live[:2]))<2:
            continue
        # A re-pause after this debit is allowed, not before its commitment.
        close=[f for f in signals[i:] if payment-.045<f.at<payment+.15]
        if not any(a.held!=slot and b.held!=slot and a.auto>=live[0].auto-22
                   for a,b in zip(close,close[1:])):
            continue
        return i
    return None


def release_candidates(signals,payment,slot):
    """Find a clean held→released transition before an already-confirmed debit."""
    for i in range(4,len(signals)-3):
        at=signals[i].at
        if not -.018<=payment-at<=.10:
            continue
        pre,tail=signals[i-4:i],signals[i:i+3]
        if any(s.held!=slot for s in pre) or any(s.held is not None for s in tail):
            continue
        auto=[s.auto for s in (*pre,*tail)]
        pause=[s.pause_button for s in (*pre,*tail)]
        if min(pause)>=150 and max(auto)-min(auto)<=25 and max(pause)-min(pause)<=30:
            yield i


def paused_clock_anchor(signals,readings,jump,payment_clock):
    """Use the last repeated visible paused clock, not an inferred delay."""
    resume=signals[jump].at
    dim=[(i,v) for i,v in enumerate(readings[:jump]) if resume-signals[i].at<=.29]
    groups=[(v,list(items)) for v,items in groupby(dim,key=lambda item:item[1])]
    for reading,run in reversed(groups):
        if (reading is None or len(run)<4 or resume-signals[run[-1][0]].at>.18
                or not -.004<=reading[1]-payment_clock<=.31):
            continue
        if len(run)<6 and any(v and v[1]>reading[1]+.16 for _,v in dim[-8:-3]):
            continue
        return run[-1][0],reading
    return None


def read_signals(e,frames,lo,rois):
    from stance_cards import ribbon
    def sample(i,im):
        w,h=im.size
        corner=np.asarray(im.crop((round(.926*w),round(.024*h),round(.953*w),round(.077*h))),dtype=np.int16)
        button=float(np.percentile(corner[:,:,1],88))
        return Signal(lo+i/RATE,e.resume_control_level(im),button,ribbon(e,im,rois))
    return [sample(i,im) for i,im in enumerate(frames)]


def card_changed(e,frames,i,roi):
    # Merely dismissing a selection leaves the same colored card under it.
    # Require a departure or clear spend animation on the linked card.
    from card_labels import empty_wordmark
    following=frames[i:i+5]
    if any(empty_wordmark(e.card_preview(im,roi,False)) for im in following):
        return True
    old=e.card_views(frames[i-1],roi,True)[0]
    ref=e.icon_feature(old)
    light=lambda im:float(np.percentile(np.asarray(im.convert('L')),70))
    bright=light(old)
    if bright<75:
        return False
    changes=0
    for im in following:
        now=e.card_views(im,roi,False)[0]
        f=e.icon_feature(now)
        if light(now)<bright*.76 and e.aligned_gray_score(ref[2],f[2])>=.74:
            changes+=1
    return changes>=2


def clock_reads(e,source,cfg,lo,frames,jump,normal,tess):
    from battle_clock_retry import source_clock_frames,read_variants,detail_timer_views
    first=max(0,(jump-16) if jump is not None else normal-2)
    stop=min(len(frames),(jump+1) if jump is not None else normal+3)
    floor=lo+first/RATE
    real=source_clock_frames(source,cfg,floor,lo+stop/RATE,rate=RATE)
    candidates=e.ocr_batch([im for _,im in real],False,tess)
    result=[None]*len(frames)
    for k,val in enumerate(candidates[:stop-first]):
        if val and 0<=val[1]<=360:
            result[first+k]=val
    if normal is not None and first<=normal<first+len(real):
        from collections import Counter
        votes=e.ocr_batch((*read_variants(real[normal-first][1]),*detail_timer_views(real[normal-first][1])),False,tess)
        scores=Counter(v for v in votes if v and 0<=v[1]<=360)
        ranked=scores.most_common(2)
        result[normal]=ranked[0][0] if ranked and ranked[0][1]>=2 and (len(ranked)<2 or ranked[0][1]>ranked[1][1]) else None
    return result


def anchor_cast_times(e,source,rows,cfg,start,end,out,tess,cursor):
    """Change the reader-facing time only. Keep every confirmation and its evidence."""
    out=Path(out)
    seq=sorted(rows,key=lambda row:row['video_seconds'])
    orig=[r['video_seconds'] for r in seq]
    rois=cfg['portrait_rois']
    moved=0
    for i,(payment,row) in enumerate(zip(orig,seq)):
        if row.get('status') in ('manual','reviewed'):
            continue
        # These already have dedicated, action-based detectors.
        if row.get('redraw_used') or row.get('skill_mode')=='stance_deactivate' or row.get('card_cost')==0:
            row.setdefault('timing_source','card_action')
            continue
        row.setdefault('timing_source','cost_drop')
        slot=row.get('portrait_slot')
        clock=e.parse_timer(str(row.get('battle_time') or ''))
        if (not row.get('portrait_certain') or type(slot) is not int or not 0<=slot<len(rois)
                or row.get('time_unclear') or clock is None or not row.get('frame')):
            continue
        # Do not cross the previous confirmed action (including a free one)
        # or retime to another card's play at the selected section boundary.
        floor=max(start,payment-.40,orig[i-1]+.008 if i else start)
        ceil=min(payment+.125,orig[i+1]-.004 if i+1<len(seq) else payment+.125,
                 end if end is not None else payment+.125)
        base=round(payment*RATE)/RATE if abs(round(payment*RATE)/RATE-payment)<=.002 else payment
        lo=base+math.ceil((floor-base)*RATE-1e-7)/RATE
        count=int(math.floor((ceil-lo)*RATE+1e-8))+1
        if (count<11 or lo>=payment-.055):
            continue
        try:
            frames=e.review_frames(source,{**cfg,'sample_fps':RATE},lo,count)
            sig=read_signals(e,frames,lo,rois)
            jump=queued_release(sig,payment,slot)
            normal=None
            if jump is None:
                normal=next((k for k in release_candidates(sig,payment,slot)
                             if card_changed(e,frames,k,rois[slot])),None)
            if jump is None and normal is None:
                continue
            if normal is not None and abs(sig[normal].at-payment)<=.018:
                # Both cues fall in the same sampled cast frame. Keep its
                # already verified clock and mark the card action as observed.
                row['timing_source']='card_action'
                continue
            clocks=clock_reads(e,source,cfg,lo,frames,jump,normal,tess)
            if jump is not None:
                match=paused_clock_anchor(sig,clocks,jump,clock[1])
                why='queued_at_resume'
            else:
                value=clocks[normal]
                match=(normal,value) if value and -.004<=value[1]-clock[1]<=.18 else None
                why='card_action'
            if not match:
                continue
            k,value=match
            at=sig[k].at
            # A paused hold is not a cast until the following independent
            # spend was accepted. Never move a row out of chronological order.
            if not floor-1e-8<=at<payment-.010:
                continue
            filename=row['frame']
            new_path=str(Path(filename).with_name(Path(filename).stem+'_action.jpg')).replace('\\','/')
            frame_path=out/new_path
            frames[k].save(frame_path,quality=91)
            nearby=[{'offset':0,'video_seconds':round(at,3),'frame':new_path}]
            stride=max(1,round(RATE/cfg['sample_fps']))
            for off in (-2,-1,1,2):
                x=k+stride*off
                if 0<=x<len(frames):
                    name=str(Path(new_path).with_name(Path(new_path).stem+f'_{off:+d}.jpg')).replace('\\','/')
                    frames[x].save(out/name,quality=90)
                    nearby.append({'offset':off,'video_seconds':round(sig[x].at,3),'frame':name})
            row.update(confirmation_video_seconds=payment,confirmation_battle_time=row['battle_time'],
                       video_seconds=round(at,3),battle_time=value[0],battle_seconds=value[1],
                       action_frame=new_path,action_nearby_frames=nearby,action_video_seconds=round(at,3),
                       timing_source=why)
            # Cost and proven card identity still come from confirmation.
            # Cursor uses the action image only when it really finds the tip.
            if row.get('track_cursor',True) and cursor:
                xy=e.locate_cursor(frames[k],cfg,cursor)
                if xy:
                    row.update(cursor_x=xy[0],cursor_y=xy[1],cursor_from_action=True)
            moved+=1
        except (OSError,ValueError,subprocess.TimeoutExpired):
            continue
    if moved:
        print(f'Anchored {moved} confirmed casts to visible card actions.',flush=True)
    return moved
