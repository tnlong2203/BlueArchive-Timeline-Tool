"""Read the outgoing card after an already-confirmed debit, not a new cast detector."""
from dataclasses import dataclass, field
import card_labels
import timeline as engine


@dataclass
class Lane:
    anchors: tuple
    last_link: float
    initial_rim: int | None = None
    recent_rims: list = field(default_factory=list)
    empty_since: float | None = None
    not_linked_since: float | None = None
    movement_at: float | None = None
    has_link: bool = False
    closed: bool = False
    departed: bool = False
    candidates: list = field(default_factory=list)


def reference(im, roi, slot, rois):
    lifted=slot in (engine.raised_card(im,rois),engine.moving_cancel_strip_slot(im,rois))
    view=engine.card_views(im,roi,lifted)[0]
    if card_labels.portrait_occluded(view) or card_labels.portrait_quality(view)<15:
        return None
    return view


def matching_view(im,roi,rim,anchors):
    # Test the normal card position as well as the art translated along
    # the slanted edge while the border is visibly moving.
    x,y,w,h=roi
    positions={(x,y)}
    if rim is not None:
        for delta in (.26,.40,.52):
            top=min(y,rim+round(h*delta))
            positions.add((x+round((y-top)*.38),top))
    viable=[]
    for u,v in sorted(positions):
        view=engine.crop(im,(u,v,w,h))
        if card_labels.portrait_occluded(view):
            continue
        quality=card_labels.portrait_quality(view)
        if quality<14:
            continue
        f=engine.icon_feature(view)
        agreement=max(engine.icon_similarity(ref,f,allow_gray=False) for ref in anchors)
        viable.append((agreement,quality,view,f[3]))
    return max(viable,key=lambda item:(item[0],item[1]),default=None)


def _remember(lane,at,item):
    agreement,quality,view,chroma=item
    # Store a small set of distinct portraits, not a window of full frames.
    weight=quality*.45+min(chroma,.04)*560+12*agreement
    raw=view.tobytes()
    if any(raw==keep[2].tobytes() for keep in lane.candidates):
        return
    lane.candidates.append((weight,at,view))
    lane.candidates.sort(key=lambda x:(x[0],x[1]),reverse=True)
    del lane.candidates[5:]


def tracks(samples,at,before,known_slot,rois,period):
    """Scan until card transitions close; duration comes from continuity.

    samples ends immediately before the next confirmed debit. UI occlusion
    can bridge the short duration of a card rise; it cannot license a fresh
    portrait to join an already closed track or replace its anchor.
    """
    lanes={}
    for slot,roi in enumerate(rois):
        if known_slot is not None and slot!=known_slot:
            continue
        refs=[]
        for ts,im in before:
            v=reference(im,roi,slot,rois)
            if v is not None:
                f=engine.icon_feature(v)
                if not refs or max(engine.icon_similarity(f,r,allow_gray=False) for r in refs)>=.67:
                    refs.append(f)
        if not refs:
            continue
        lanes[slot]=Lane(tuple(refs),at,engine.upper_card_edge(before[-1][1],roi))
    if not lanes:
        return None
    last=at-period
    for ts,im in samples:
        if ts<at-period*.4:
            continue
        if ts-last>period*1.65:
            break
        last=ts
        if all(lane.closed for lane in lanes.values()):
            break
        for slot,lane in lanes.items():
            if lane.closed:
                continue
            roi=rois[slot]
            rim=engine.upper_card_edge(im,roi)
            if rim is None:
                lane.recent_rims.clear()
            else:
                if lane.recent_rims and rim>lane.recent_rims[-1][1]+2:
                    lane.recent_rims.clear()
                lane.recent_rims.append((ts,rim))
                prior=lane.recent_rims[0][1]
                if (len(lane.recent_rims)>=3 and prior-rim>=max(7,roi[3]*.16)
                        and (lane.initial_rim is None or rim<lane.initial_rim-4)
                        and lane.has_link and ts-lane.last_link<=.20):
                    lane.movement_at=ts
                # Only the start and latest two samples are needed.
                if len(lane.recent_rims)>3:
                    lane.recent_rims[1:-2]=[]
            # A motion-established lane can wait through a short highlight
            # but never revive after a sustained distinct replacement.
            value=matching_view(im,roi,rim,lane.anchors)
            # Once the wordmark first appears, no later view can teach that
            # slot's old portrait. Keep counting only consecutive EMPTYs.
            empty=(lane.empty_since is not None or value is None or value[0]<.69) and (
                card_labels.empty_wordmark(engine.card_preview(im,roi,False)))
            if empty:
                lane.empty_since=ts if lane.empty_since is None else lane.empty_since
                if ts-lane.empty_since>=max(.047,period*1.75):
                    lane.departed=lane.has_link
                    lane.closed=True
                continue
            if lane.empty_since is not None:
                lane.closed=True
                continue
            if value is not None and value[0]>=.69:
                lane.has_link=True
                lane.last_link=ts
                lane.empty_since=lane.not_linked_since=None
                _remember(lane,ts,value)
                continue
            if value is None:
                # An overlay is inconclusive, not a replacement. Once the
                # short visible card motion itself has ended, stop rather
                # than borrowing an unrelated later card.
                if lane.movement_at is None and ts-lane.last_link>.32:
                    lane.closed=True
                elif lane.movement_at is not None and rim is None and ts-lane.last_link>.38:
                    lane.closed=True
                continue
            # A sharply textured but different occupant is a stronger stop
            # than a few bad frames during a moving card's fade.
            start=ts if lane.not_linked_since is None else lane.not_linked_since
            lane.not_linked_since=start
            unfinished=lane.movement_at is not None and rim is not None
            if not unfinished and ts-start>=.23:
                lane.closed=True
        if known_slot is None:
            # A second independently departing lane is ambiguous; do not
            # pick whichever one supplied the brightest portrait.
            if sum(bool(lane.departed or lane.movement_at is not None) for lane in lanes.values())>=2:
                return None
    candidates=[(slot,lane) for slot,lane in lanes.items() if lane.candidates and
                (known_slot is not None or lane.departed or lane.movement_at is not None)]
    if len(candidates)!=1:
        return None
    slot,lane=candidates[0]
    return slot,[(ts,view) for _,ts,view in lane.candidates]


def recover(source,row,cfg,start,stop,previous):
    # A faster local retry captures steps between two 20 fps scan frames.
    sample_cfg={**cfg,'sample_fps':max(30,cfg['sample_fps'])}
    period=1/sample_cfg['sample_fps']
    at=row['video_seconds']
    begin=max(start,previous+period,at-.22)
    if begin>=at-period or (stop is not None and stop<=at):
        return None
    rois=cfg['portrait_rois']
    # Keep the original debit time exactly. Decode only its neighbor-bounded
    # interval, and close the subprocess early when the track terminates.
    from contextlib import closing, nullcontext
    reader=engine.read_frames(source,sample_cfg,begin,stop)
    with (closing(reader) if callable(getattr(reader,'close',None)) else nullcontext(reader)) as decoded:
        before=[]
        def following():
            for t,im in decoded:
                if stop is not None and t>=stop-period*.45:
                    return
                if t<at-period*.40:
                    before.append((t,im))
                else:
                    yield t,im
        tail=following()
        first=next(tail,None)
        if first is None or not before:
            return None
        # Shift to the beginning of the paid frame if resampling had to
        # round it to the adjacent source image.
        from itertools import chain
        return tracks(chain((first,),tail),first[0],before,
                      row.get('portrait_slot') if row.get('portrait_certain') else None,rois,period)


def add_outgoing_evidence(source,rows,cfg,out,start,end):
    if not rows or not cfg.get('portrait_rois'):
        return
    print('Checking outgoing card portraits…',flush=True)
    for i,row in enumerate(rows):
        if row.get('student') or row.get('cost_matching_clear_views'):
            continue
        after=rows[i+1]['video_seconds'] if i+1<len(rows) else end
        if end is not None and after is not None:
            after=min(end,after)
        prior=rows[i-1]['video_seconds'] if i else start-1.
        try:
            evidence=recover(source,row,cfg,start,after,prior)
        except (OSError,ValueError):
            continue
        if not evidence:
            continue
        slot,images=evidence
        if row.get('cost_matched_slot') and row.get('portrait_slot')!=slot:
            # Direct evidence of a different paying lane supersedes the price hint.
            for key in ('cost_matched_slot','card_cost','portrait_evidence','portrait_frame'):
                row.pop(key,None)
        row['portrait_slot']=slot
        row['portrait_certain']=True
        outgoing=[]
        for j,(at,image) in enumerate(images):
            path=f'frames/{i+1:03}_outgoing_{j+1}.jpg'
            image.save(out/path,quality=94)
            outgoing.append({'frame':path,'video_seconds':round(at,3)})
        row['outgoing_portrait_evidence']=outgoing


def _retry_assessment(candidates,assets,cfg):
    """Multiple distinct, physically linked pictures must agree on a name."""
    unique={}
    for ts,view in candidates:
        raw=view.tobytes()
        if raw not in unique:
            unique[raw]=(ts,engine.icon_feature(view))
    if len(unique)<2:
        return None
    values=list(unique.values())
    total=engine.portrait_assessment(tuple(feat for _,feat in values),assets,cfg)
    votes=[]
    for ts,feat in values:
        name,_,score,_=engine.portrait_assessment((feat,),assets,cfg)
        if name and score>=engine.STUDENT_AUTO_MATCH_MIN:
            votes.append((ts,name,score))
    names={name for _,name,_ in votes}
    if len(names)!=1 or len({ts for ts,_,_ in votes})<2:
        return None
    name=next(iter(names))
    if total[0] and total[0]!=name:
        return None
    if total[0] and (total[2] or 0)>=engine.STUDENT_AUTO_MATCH_MIN:
        return name,float(total[2])
    # Two genuinely distinct views may agree even when mixing their two
    # plausible crop geometries creates an ambiguous pooled comparison.
    strong=[(t,s) for t,_,s in votes if s>=.92]
    if len({t for t,_ in strong})>=2 and max(q for _,q in strong)>=.95:
        return name,min(q for _,q in strong)
    return None


def retry_student(source,row,cfg,start,stop,previous,assets):
    """Optional second decode for an unnamed, already-confirmed cast.

    Preserve the paid time. Alternate the sample phase instead of
    repeating the first pass, and keep the same continuity/next-debit
    guards. Known slots can also use stable incoming artwork immediately
    before payment; a different pre-cast face is never used as evidence.
    """
    if not assets or row.get('student'):
        return None
    at=row['video_seconds']
    rois=cfg['portrait_rois']
    known=row.get('portrait_slot') if row.get('portrait_certain') else None
    if known is not None and (type(known) is not int or not 0<=known<len(rois)):
        return None
    # A 20-fps phase with its centre on the saved paid frame differs from
    # the default 30-fps v120 retry. Native playback variation does not
    # change the recorded cast or select a new one.
    retry_rate=float(cfg['sample_fps'])
    if retry_rate==30:
        retry_rate=24.
    retry_rate=min(60.,max(16.,retry_rate))
    period=1/retry_rate
    lo=max(start,previous+period,at-.38)
    # Align the retry to the paid sample, not to the decode seek.
    from math import floor
    begin=at-floor((at-lo+1e-7)/period)*period
    if begin>=at-period or (stop is not None and stop<=at):
        return None
    from contextlib import closing, nullcontext
    from itertools import chain
    reader=engine.read_frames(source,{**cfg,'sample_fps':retry_rate},begin,stop)
    with (closing(reader) if callable(getattr(reader,'close',None)) else nullcontext(reader)) as decoded:
        before=[]
        def following():
            for t,im in decoded:
                if stop is not None and t>=stop-period*.45:
                    return
                if t<at-period*.40:
                    before.append((t,im))
                else:
                    yield t,im
        tail=following()
        first=next(tail,None)
        if first is None or len(before)<2:
            return None
        outgoing=tracks(chain((first,),tail),first[0],before,known,rois,period)
    slot,images=outgoing if outgoing else (known,[])
    if type(slot) is not int:
        return None
    roi=rois[slot]
    # Verify backwards from the last visible face, and stop on a definite
    # replacement. Compare the neutral crop independently: the raised-card
    # detector can choose the shifted crop a few samples before the face moves.
    pre=[]
    canonical=[]
    for t,im in reversed(before):
        if card_labels.empty_wordmark(engine.card_preview(im,roi,False)):
            break
        proposals=engine.card_views(im,roi,slot in (engine.raised_card(im,rois),
                                                    engine.moving_cancel_strip_slot(im,rois)))
        proposals=tuple(p for p in proposals if not card_labels.portrait_occluded(p)
                        and card_labels.portrait_quality(p)>=17)
        if not proposals:
            continue
        features=[engine.icon_feature(p) for p in proposals]
        if canonical and max(engine.icon_similarity(f,g,allow_gray=False) for f in features for g in canonical)<.68:
            break
        if not canonical:
            canonical=features
        # Neutral and shifted variants count as one physical sample.
        pre.extend((t,p) for p in proposals)
    alternatives=[r for r in (_retry_assessment(images,assets,cfg),
                               _retry_assessment(pre,assets,cfg)) if r is not None]
    if not alternatives or len({r[0] for r in alternatives})!=1:
        return None
    name,score=max(alternatives,key=lambda result:result[1])
    return slot,name,score


def _advisory_lane(before,after,rois,period):
    """A unique new rise immediately after payment is a *provisional* slot cue."""
    cues=[]
    for slot,roi in enumerate(rois):
        y,h=roi[1],roi[3]
        old=[engine.upper_card_edge(im,roi) for _,im in before[-4:]]
        trail=[]
        runs=[]
        for ts,im in after:
            edge=engine.upper_card_edge(im,roi)
            if edge is None or edge>y-.39*h or (trail and (
                    ts-trail[-1][0]>1.65*period or edge>trail[-1][1]+2)):
                if trail:
                    runs.append(trail)
                trail=[]
            if edge is not None and edge<=y-.39*h:
                trail.append((ts,edge))
        if trail:
            runs.append(trail)
        for run in runs:
            if len(run)<3 or run[0][0]-after[0][0]>.16:
                continue
            first,last=run[0][1],min(e for _,e in run)
            fresh=all(e is None or abs(e-last)>=5 for e in old)
            rising=first-last>=max(6,.13*h)
            held=all(e is None for e in old) and max(e for _,e in run[:3])<=y-.76*h
            if fresh and (rising or held):
                cues.append(slot)
                break
    return cues[0] if len(cues)==1 else None


def _advisory_match(views,assets,cfg):
    """Best guess requires robust same-name agreement at different source frames."""
    votes={}
    seen=set()
    for at,view in views:
        raw=view.tobytes()
        if raw in seen:
            continue
        seen.add(raw)
        feat=engine.icon_feature(view)
        result=engine.portrait_assessment((feat,),assets,cfg)
        if result[0] and (result[2] or 0)>=.91:
            votes.setdefault(result[0],[]).append((at,result[2]))
    qualified=[]
    for name,points in votes.items():
        if len({at for at,_ in points})<2 or max(score for _,score in points)<.94:
            continue
        # Groups with a competing independently strong student are not a
        # justified yellow candidate, even though they would remain blank.
        if any(other!=name and any(score>=.94 for _,score in stronger)
               for other,stronger in votes.items()):
            return None
        qualified.append((name,max(score for _,score in points)))
    return qualified[0] if len(qualified)==1 else None


def retry_student_guess(source,row,cfg,start,stop,previous,assets):
    """Advisory-only recheck for a blank Student field; does not edit the row.

    For an already-certain slot, use the contiguous paid transition. Otherwise
    require one fresh moving/raised border and two distinct views of the same
    outgoing portrait. Never cross a neighboring debit or an EMPTY.
    """
    if not assets or row.get('student'):
        return None
    at=row['video_seconds']
    rate=max(30.,float(cfg['sample_fps']))
    period=1/rate
    rois=cfg['portrait_rois']
    known=row.get('portrait_slot') if row.get('portrait_certain') else None
    if known is not None and (type(known) is not int or not 0<=known<len(rois)):
        return None
    from math import floor
    lo=max(start,previous+period,at-.28)
    begin=at-max(0,floor((at-lo+1e-7)/period))*period
    # This cue is explicitly the new rise at payment, not a later selection
    # after the meter settled. Other adaptive methods handle longer tracks.
    end=at+.36 if stop is None else min(at+.36,stop-period*.48)
    if begin>=at-period or end<=at:
        return None
    from contextlib import closing,nullcontext
    reader=engine.read_frames(source,{**cfg,'sample_fps':rate},begin,end)
    with (closing(reader) if callable(getattr(reader,'close',None)) else nullcontext(reader)) as decoded:
        samples=list(decoded)
    before=[(t,im) for t,im in samples if t<at-period*.38]
    after=[(t,im) for t,im in samples if t>=at-period*.38]
    if len(before)<2 or len(after)<3:
        return None
    slot=known if known is not None else _advisory_lane(before,after,rois,period)
    if slot is None:
        return None
    roi=rois[slot]
    clean=[]
    for at_frame,im in after:
        if card_labels.empty_wordmark(engine.card_preview(im,roi,False)):
            break
        # Keep separate geometry tracks: a shifted-but-plausible crop
        # must not compete with the same face's correctly centred crop.
        for pose in (False,True):
            view=engine.card_views(im,roi,pose)[0]
            if not card_labels.portrait_occluded(view) and card_labels.portrait_quality(view)>=16:
                clean.append((at_frame,pose,view))
    groups=[_advisory_match([(t,im) for t,flag,im in clean if flag==pose],assets,cfg)
            for pose in (False,True)]
    answers=[r for r in groups if r]
    if not answers or len({name for name,_ in answers})!=1:
        return None
    best=max(answers,key=lambda answer:answer[1])
    return slot,*best
