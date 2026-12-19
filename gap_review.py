"""Check for possible missed casts around one selected timeline entry."""
from __future__ import annotations

from base64 import b64encode
from dataclasses import dataclass
from io import BytesIO
import json
import math
from pathlib import Path
import sys

import row_check
import timeline as t

EDGE_SECONDS=5.


def seconds(value):
    if isinstance(value,bool):
        return None
    try:
        x=float(value)
        return x if math.isfinite(x) and x>=0 else None
    except (TypeError,ValueError,OverflowError):
        return None


@dataclass(frozen=True)
class ReviewRange:
    start: float
    end: float
    left_neighbor: float|None
    right_neighbor: float|None
    decode_start: float
    decode_end: float


def window_for(rows,index,selected,scan_start=None,scan_end=None):
    """Use the closest existing timestamps, including on unsorted timelines."""
    at=seconds(selected)
    if at is None:
        return None
    low=seconds(scan_start)
    high=seconds(scan_end)
    if low is not None and at<low or high is not None and at>=high:
        return None
    others=[value for i,row in enumerate(rows) if i!=index
            and (value:=seconds(row.get('video_seconds'))) is not None
            and (low is None or value>=low) and (high is None or value<high)]
    prev=max((value for value in others if value<at),default=None)
    nxt=min((value for value in others if value>at),default=None)
    begin=prev if prev is not None else max(low or 0.,at-EDGE_SECONDS)
    end=nxt if nxt is not None else min(high if high is not None else math.inf,at+EDGE_SECONDS)
    if end-begin<.025:
        return None
    # Decode a little context for the meter transition, but never report a
    # detection in that padding or outside the original analyzed range.
    return ReviewRange(begin,end,prev,nxt,max(low or 0.,begin-.22),
                       min(high if high is not None else math.inf,end+.24))


def references(rows,originals,selected):
    """Group the saved and edited times for the same cast, including removals."""
    groups={}
    for i,row in enumerate([*originals,*rows,*([selected] if selected else [])]):
        if not isinstance(row,dict):
            continue
        times=[row.get('video_seconds'),row.get('confirmation_video_seconds')]
        neighbors=row.get('nearby_frames')
        if isinstance(neighbors,list):
            times.extend(e.get('video_seconds') for e in neighbors if isinstance(e,dict) and e.get('offset')==0)
        valid={at for value in times if (at:=seconds(value)) is not None}
        name=row.get('frame')
        if valid:
            key=('frame',name) if isinstance(name,str) and name else ('row',i)
            groups.setdefault(key,set()).update(valid)
    # Old portable sessions sometimes lack frame links; collapse their exact
    # timestamps instead of letting the original and edited copies each match.
    merged=[]
    for group in groups.values():
        matching=[g for g in merged if group&g]
        for g in matching:
            group=group|g
            merged.remove(g)
        merged.append(group)
    return merged


def new_casts(scanned,rows,originals,selected,window,fps):
    groups=references(rows,originals,selected)
    times=[seconds(row.get('video_seconds')) for row in scanned]
    near=max(.045,min(.14,1.6/max(1,fps)))
    boundary=max(.035,min(.12,1/max(1,fps)))
    pairs=[]
    for i,at in enumerate(times):
        if at is None:
            continue
        confirmation=seconds(scanned[i].get('confirmation_video_seconds'))
        candidates=[at]+([confirmation] if confirmation is not None else [])
        for j,options in enumerate(groups):
            delta=min(abs(candidate-old) for candidate in candidates for old in options)
            if delta<=near+1e-8:
                pairs.append((delta,i,j))
    assigned=set()
    used=set()
    for _,i,j in sorted(pairs):
        if i not in assigned and j not in used:
            assigned.add(i)
            used.add(j)
    result=[]
    previously=[]
    for i in sorted(range(len(times)),key=lambda i:times[i] if times[i] is not None else math.inf):
        at=times[i]
        if i in assigned or at is None or not window.start<=at<window.end:
            continue
        # Boundary casts are excluded outright, even if OCR timestamp or
        # sampling phase moved their estimate just inside the review window.
        if any(edge is not None and abs(at-edge)<=boundary+1e-8
               for edge in (window.left_neighbor,window.right_neighbor)):
            continue
        # Reject the same visible cast twice, but allow closely spaced distinct
        # drops: only collapse nearly identical frame timestamps here.
        if any(abs(at-old)<=.020+1e-8 for old in previously):
            continue
        if any(abs(at-old)<=.020+1e-8 for group in groups for old in group):
            continue
        result.append(scanned[i])
        previously.append(at)
    return result


def run(task,out):
    window=ReviewRange(**task['window'])
    input_cfg=task['cfg']
    cfg={**input_cfg,'_base':Path(task['home']),'sample_fps':max(30,input_cfg['sample_fps']),
         'min_cast_spacing_seconds':min(.10,input_cfg['min_cast_spacing_seconds']),
         'skills':[],'track_cursor':False}
    source=Path(task['source'])
    if not source.is_file():
        raise ValueError('Choose the original local video to look for missed casts.')
    scratch=out.parent/'gap-frames'
    candidates=t.analyze(str(source.resolve()),cfg,scratch,window.decode_start,window.decode_end,True)
    possible=new_casts(candidates,task['rows'],task.get('originals',[]),task.get('selected'),window,input_cfg['sample_fps'])
    result=[]
    for r in possible:
        image=row_check.frame(scratch,r.get('frame'),cfg['analysis_size'])
        screenshot=None
        if image is not None:
            image.thumbnail((640,360),t.RESAMPLE)
            data=BytesIO()
            image.save(data,'JPEG',quality=85)
            screenshot=b64encode(data.getvalue()).decode('ascii')
        result.append({k:r.get(k) for k in ('video_seconds','battle_time','cost_before')} | {'image':screenshot})
    out.write_text(json.dumps(result,ensure_ascii=False),encoding='utf-8')


if __name__=='__main__':
    try:
        run(json.loads(Path(sys.argv[1]).read_text(encoding='utf-8-sig')),Path(sys.argv[2]))
    except (OSError,ValueError,KeyError) as exc:
        print('Gap check: '+str(exc),file=sys.stderr)
        raise SystemExit(1)
