"""Re-read the frame evidence for exactly one selected cast, without editing it."""
from pathlib import Path
import math

from PIL import Image
import timeline as t


def frame(folder,name,size):
    if not isinstance(name,str) or not name:
        return None
    try:
        path=(folder/name).resolve()
        if not path.is_relative_to(folder):
            return None
        with Image.open(path) as im:
            w,h=size
            if abs(im.width/im.height-w/h)>.035:
                return None
            out=im.convert('RGB')
            return out if out.size==(w,h) else out.resize((w,h),t.RESAMPLE)
    except (OSError,ValueError):
        return None


def neighbors(row):
    entries=row.get('nearby_frames')
    return {n:r['frame'] for r in entries[:7] if isinstance(r,dict)
            and type(n:=r.get('offset')) is int and -3<=n<=3
            and isinstance(r.get('frame'),str)} if isinstance(entries,list) else {}


def assemble_frames(folder,row,cfg,source,anchor):
    nearby=neighbors(row)
    fps=cfg['sample_fps']
    last=max(4,round(.15*fps))
    extra=row.get('departure_frames')
    if isinstance(extra,list):
        for item in extra:
            if (isinstance(item,dict) and type(n:=item.get('offset')) is int
                    and 0<=n<=max(last,round(.30*fps)+1) and isinstance(item.get('frame'),str)):
                nearby.setdefault(n,item['frame'])
    early=row.get('early_card_frames')
    if isinstance(early,list):
        for item in early:
            if (isinstance(item,dict) and type(n:=item.get('offset')) is int
                    and -max(5,round(.38*fps))<=n<0 and isinstance(item.get('frame'),str)):
                nearby.setdefault(n,item['frame'])
    earliest=min(-3,min(nearby,default=0))
    names={n:nearby.get(n) for n in range(earliest,max(last,max(nearby,default=0))+1)}
    names[-1]=row.get('before_frame') or names[-1]
    names[0]=row.get('frame') or names[0]
    # Do not count one physical saved file as independent corroboration.
    seen=set()
    frames={}
    for offset in (0,*range(-1,earliest-1,-1),*range(1,max(names)+1)):
        name=names[offset]
        if name and name not in seen:
            seen.add(name)
            if (im:=frame(folder,name,cfg['analysis_size'])) is not None:
                frames[offset]=im
    problem=''
    if source and anchor is not None and not all(n in frames for n in (-2,-1,0,last)):
        first=max(-2,-math.floor(anchor*fps+1e-6))
        try:
            images=t.review_frames(source,cfg,max(0,anchor+first/fps),last-first+1)
            for i,im in enumerate(images):
                frames.setdefault(first+i,im)
        except (ValueError,OSError):
            problem='Could not read nearby frames from the local video.'
    return frames,problem


def departure_from_frames(frames,cfg,slot=None):
    """Use the same visual evidence as the analyzer, with no OCR or rescan."""
    if -1 not in frames:
        return None
    after=[(n,frames[n]) for n in sorted(frames) if n>=0]
    if len(after)<2:
        return None
    before=frames[-1]
    imgs=[im for _,im in after]
    found=t.cast_card_departure(before,imgs,cfg)
    if found is None and type(slot) is int:
        found=t.cast_card_departure(before,imgs,cfg,slot)
    if found is not None:
        return found
    pre=[(n,frames[n],None) for n in (-1,-2,-3) if n in frames]
    # A gap in the saved frames is not an adjacent pair. Only use the
    # contiguous post-cast strip for the short-window fallback.
    contiguous=[]
    for n,im in after:
        if n!=len(contiguous):
            break
        contiguous.append((n,im,t.bar_estimate(im,cfg)))
    found=t.recover_cast_card(before,contiguous,pre,cfg)
    if found is not None:
        return found
    # New sessions can save proof of a card already leaving before the meter
    # falls. Use that earlier hand and the same separate paid-window check.
    phase=cfg['sample_fps']
    if contiguous and sum(n<0 for n in frames)>=4:
        history=[(n/phase,frames[n],t.bar_estimate(frames[n],cfg)) for n in sorted(frames) if n<0]
        posts=[(n/phase,im,bar) for n,im,bar in contiguous]
        match=t.card_departed_before_drop(history[-1],posts[0],posts,history,cfg)
        if match is not None:
            return match[0]
    return None


def card_match(folder,rows,index,row,cfg,frames,departed):
    rois=cfg['portrait_rois']
    old_slot=row.get('portrait_slot')
    slot=departed if departed is not None else old_slot if row.get('portrait_certain') else None
    if type(slot) is not int or not 0<=slot<len(rois):
        return ''
    pic=frame(folder,row.get('portrait_frame'),cfg['analysis_size']) if slot==old_slot else None
    if pic is None:
        pic=frames.get(-1)
    if pic is None:
        return ''
    refs=[]
    counts={}
    for j,ref in enumerate(rows):
        other_slot=ref.get('portrait_slot')
        name=str(ref.get('student') or '').strip()
        if (j==index or not name or counts.get(name,0)>=4 or not ref.get('student_confirmed')
                or not ref.get('portrait_certain') or type(other_slot) is not int or not 0<=other_slot<len(rois)):
            continue
        # A duplicated row is not an independent example either.
        if row.get('frame') and ref.get('frame')==row['frame']:
            continue
        refpic=frame(folder,ref.get('portrait_frame') or ref.get('before_frame'),cfg['analysis_size'])
        if refpic is None:
            continue
        refs.extend(({'student':name},t.icon_feature(v))
                    for v in t.card_views(refpic,rois[other_slot],t.raised_card(refpic,rois)==other_slot))
        counts[name]=counts.get(name,0)+1
    if not refs:
        return ''
    features=[t.icon_feature(v) for v in t.card_views(pic,rois[slot],t.raised_card(pic,rois)==slot)]
    ranked=t.portrait_ranking(features,refs)
    if ranked and ranked[0][1]>=.88 and (len(ranked)==1 or ranked[0][1]-ranked[1][1]>=.11):
        return ranked[0][0]
    return ''


def state(entered,found,trusted,close):
    if entered is None or entered=='':
        return 'Missing'
    if found is None or found=='' or not trusted:
        return 'Unclear'
    return 'Agrees' if close(entered,found) else 'Check'


def compare(folder,rows,index,row,cfg,source=None,anchor=None,evidence_time=None):
    """Compare current editor values with saved or locally decoded nearby frames."""
    folder=Path(folder).resolve()
    frames,problem=assemble_frames(folder,row,cfg,source,anchor)
    shape={}
    notes=[]
    if problem:
        notes.append(problem)
    if not frames:
        notes.append('No saved cast frames or readable local video at this time.')
    clock=None
    clock_good=False
    pre=None
    pre_good=False
    later_cost=[]
    seen_cursor=None
    cursor_good=False
    can_check_card=-1 in frames and sum(n>=0 for n in frames)>=2
    hint=row.get('portrait_slot') if row.get('portrait_certain') else None
    departed=departure_from_frames(frames,cfg,hint)
    late=round(.30*cfg['sample_fps'])
    if departed is None and source and anchor is not None and -1 in frames and late not in frames:
        # Older sessions didn't retain the extra card-animation frames. Use
        # only this short continuation of the selected cast when available.
        start=next((n for n in range(late+1) if n not in frames),late)
        try:
            images=t.review_frames(source,cfg,anchor+start/cfg['sample_fps'],late-start+1)
            for j,im in enumerate(images):
                frames.setdefault(start+j,im)
            can_check_card=sum(n>=0 for n in frames)>=2
            departed=departure_from_frames(frames,cfg,hint)
        except (ValueError,OSError):
            pass
    label=card_match(folder,rows,index,row,cfg,frames,departed)
    if frames:
        try:
            tess=t.executable(cfg['tesseract'] or 'tesseract')
        except ValueError:
            tess=None
            notes.append('Tesseract unavailable. Battle time and cost were not re-read.')
        if tess:
            with t.OCRScan(t.worker_count(cfg)):
                order=[n for n in (0,-1,1,-2,2) if n in frames]
                clocks=dict(zip(order,t.ocr_batch([t.crop(frames[n],cfg['timer_roi']) for n in order],False,tess)))
                clock=clocks.get(0)
                if clock:
                    for n,reading in clocks.items():
                        if n and reading and -.06<=(reading[1]-clock[1])*(-1 if n>0 else 1)<=.35:
                            clock_good=True
                            break
                if row.get('action_frame'):
                    from battle_clock_retry import read_variants
                    act=frame(folder,row['action_frame'],cfg['analysis_size'])
                    if act is not None:
                        proof=t.ocr_batch(read_variants(t.crop(act,cfg['timer_roi'])),False,tess)
                        matches=[v for v in proof if v and 0<=v[1]<=360]
                        clock=next((v for v in matches if matches.count(v)>=2),None)
                        clock_good=bool(clock)
                    else:
                        clock=None
                        clock_good=False
                costs={n:t.read_cost_before(frames[n],cfg,tess) for n in (-1,-2,-3) if n in frames}
                pre=costs.get(-1)
                pre_good=pre is not None and any(
                    n!=-1 and v is not None and abs(pre-v)<=.30 for n,v in costs.items())
                later_cost=[val for n in (0,1,2,3) if n in frames
                            and (val:=t.read_cost_before(frames[n],cfg,tess)) is not None]
        if row.get('track_cursor',True) and 0 in frames and (cursor:=t.cursor_asset(cfg)) is not None:
            preview=frame(folder,row['action_frame'],cfg['analysis_size']) if row.get('cursor_from_action') and row.get('action_frame') else frames[0]
            seen_cursor=t.locate_cursor(preview,cfg,cursor) if preview is not None else None
            if seen_cursor is not None:
                ow,oh=cfg['output_size']
                def cursor_dist(a,b):
                    return math.hypot((a[0]-b[0])*1920/ow,(a[1]-b[1])*1080/oh)
                for n in (-1,1):
                    if n in frames and (other:=t.locate_cursor(frames[n],cfg,cursor)) and cursor_dist(seen_cursor,other)<=9:
                        cursor_good=True
                        break
    card_info=('card left the hand' if departed is not None else
               'no card departure confirmed' if can_check_card else 'card departure unverified')
    low=[v for v in later_cost if pre is not None and pre-v>=cfg['cast_drop_min']-.05]
    if len(low)>=2:
        cost_info=f'cost dropped ({pre:.2f} → {low[0]:.2f})'
    elif pre is not None and len(later_cost)>=2:
        cost_info='no cost drop confirmed'
    else:
        cost_info='cost drop unverified'
    if len(low)>=2:
        summary='Cast supported' if departed is not None else 'Cast supported; student not verified'
        notes.insert(0,f'{summary}: {cost_info}; {card_info}.')
    else:
        notes.insert(0,f'Cast not verified: {cost_info}; {card_info}. A card leaving alone is not a cast.')
    entered_time=row.get('video_seconds')
    shape['Video time']=(t.display_time(entered_time),t.display_time(evidence_time),
                        state(entered_time,evidence_time,True,lambda a,b:abs(a-b)<=.5/cfg['sample_fps']+.001))
    entered_clock=t.parse_timer(str(row.get('battle_time') or ''))
    shape['Battle time']=(entered_clock[0] if entered_clock else '',clock[0] if clock else '',
                         state(entered_clock,clock,clock_good,lambda a,b:abs(a[1]-b[1])<=.15))
    if t.is_time_unclear(row) and shape['Battle time'][2]=='Agrees':
        shape['Battle time']=(*shape['Battle time'][:2],'Marked unclear')
    entered_cost=row.get('cost_before')
    shape['Cost before cast']=(f'{entered_cost:.2f}' if entered_cost is not None else '',
                               f'{pre:.2f}' if pre is not None else '',
                               state(entered_cost,pre,pre_good,lambda a,b:abs(a-b)<=.30))
    student=str(row.get('student') or '')
    shape['Student']=(student,label,state(student,label,True,lambda a,b:a.casefold()==b.casefold()))
    if row.get('track_cursor',True):
        xy=(row.get('cursor_x'),row.get('cursor_y'))
        entered=xy if None not in xy else None
        status=state(entered,seen_cursor,cursor_good,
                     lambda a,b:cursor_dist(a,b)<=30)
        shape['Cursor']=(str(entered) if entered else '',str(seen_cursor) if seen_cursor else '',status)
    else:
        shape['Cursor']=(t.display_cursor(row),'','Tracking off')
    return shape,notes
