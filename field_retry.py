"""A short, blank-only retry around previously confirmed casts."""
import math

import timeline as engine


def missing_fields(row, cursor_model):
    """An unreadable field is missing; numeric zero is a valid value."""
    return (not str(row.get('battle_time') or '').strip(),
            row.get('cost_before') in (None,''),
            cursor_model is not None and row.get('track_cursor',True) and not engine.display_cursor(row))


def window(rows,index,cfg,start,end):
    """Never borrow evidence across another confirmed cast or outside the selection."""
    at=rows[index]['video_seconds']
    phase=1./cfg['sample_fps']
    lower=max(start,at-.30)
    upper=at+.26
    if end is not None:
        upper=min(upper,end)
    if index:
        previous=rows[index-1]['video_seconds']
        lower=max(lower,previous+(at-previous)*.55)
    if index+1<len(rows):
        after=rows[index+1]['video_seconds']
        upper=min(upper,at+(after-at)*.45)
    if lower>at-phase*.55 or upper<=at:
        return None
    return lower,upper


def clock_at_cast(samples,at,cfg,tess):
    """Fill only a supported cast-frame clock or a countdown frozen across the cast."""
    if len(samples)<2:
        return None
    close=[(ts,im) for ts,im in samples if abs(ts-at)<=.16]
    if len(close)<2:
        return None
    found=engine.ocr_batch([engine.crop(im,cfg['timer_roi']) for _,im in close],False,tess)
    readings=[(ts,v) for (ts,_),v in zip(close,found) if v]
    pre=[(ts,v) for ts,v in readings if ts<at-.012]
    post=[(ts,v) for ts,v in readings if ts>at+.012]
    if pre and post and pre[-1][1]==post[0][1]:
        return pre[-1][1]  # exact frozen clock on either side
    exact=next(((ts,v) for ts,v in sorted(readings,key=lambda p:abs(p[0]-at)) if abs(ts-at)<=.024),None)
    if exact:
        t,v=exact
        # Require independent support close enough for the HUD countdown;
        # never infer game time from wall-clock elapsed (speed and pause vary).
        support=[(s,w) for s,w in readings if .025<=abs(t-s)<=.12]
        if any(-.035<=math.copysign(1.,t-s)*(w[1]-v[1])<=.50 for s,w in support):
            if not (pre and post) or post[0][1][1]-.035<=v[1]<=pre[-1][1][1]+.035:
                return v
    return None


def _balanced_drop(before,after,at,cfg):
    """Verify sequence/values once, for ordinary and geometry-assisted retries."""
    if len(before)<2 or len(after)<2:
        return None
    time,value=before[-1]
    prev_time,prev=before[-2]
    after1,after2=after[:2]
    threshold=max(.45,cfg['cast_drop_min']*.75)
    if min(time-prev_time,after2[0]-after1[0])<.024:
        return None
    if after1[0]-at>.125 or abs(after1[1]-after2[1])>.30:
        return None
    # A coarse first pass can timestamp a debit one native frame late.
    # Discard at most one already-paid reading mislabeled as "before",
    # only if both following frames agree with it and two earlier highs agree.
    early_paid=(len(before)>=3 and .024<=time-prev_time<=.075
                and at-time<=.056 and prev-value>=threshold
                and max(abs(value-after1[1]),abs(value-after2[1]))<=.20)
    if early_paid:
        time,value=before[-2]
        prev_time,prev=before[-3]
    if not .024<=time-prev_time<=.085 or at-time>(.118 if early_paid else .10):
        return None
    if abs(value-prev)>.20 or value<prev-.10:
        return None
    drop=value-max(after1[1],after2[1])
    return value if threshold<=drop<=cfg['cast_drop_max']+.5 else None


def _anchor_pre_meter_geometry(pre,before,cfg,tess):
    """Bridge missed OCR within one stable, independently anchored pre-spend bar."""
    if not before or len(before)==len(pre) or 'cost_digit_roi' not in cfg:
        return before
    confirmed=dict(before)
    geometry=[]
    anchors=[]
    for s,im in pre:
        value=engine.slash_meter_geometry(im,cfg)
        if value is None or not math.isfinite(value):
            continue
        geometry.append((s,value))
        # At least one nearby, agreeing whole HUD digit is independent of
        # the slash/edge measurements. Never use a cost from the skill card.
        if s in confirmed and abs(confirmed[s]-value)<=.13:
            digit=engine.ocr(engine.crop(im,cfg['cost_digit_roi']),True,tess)
            if digit is not None and digit-.035<=value<digit+1.04:
                anchors.append((s,value,digit))
    promoted={}
    for s,value in geometry:
        if s in confirmed:
            continue
        if not any(abs(s-t)<=.105 and abs(value-ref)<=.15 and digit-.035<=value<digit+1.04
                   for t,ref,digit in anchors):
            continue
        if not any(.024<=abs(s-t)<=.076 and abs(value-ref)<=.13
                   for t,ref in geometry):
            continue
        promoted[s]=round(value,2)
    if not promoted:
        return before
    completed=sorted((confirmed | promoted).items())
    time,value=completed[-1]
    if any(t>time and abs(ref-value)>.20 for t,ref in geometry):
        return before  # A newer contradictory pre-spend edge is not a missing glyph.
    return completed


def cost_at_cast(samples,at,cfg,tess):
    """Two recent pre-spend readings and a corroborating lower post-spend meter."""
    # Guard the subframe quantization boundary: a sample timestamped only a
    # few milliseconds before the debit may already contain the paid frame.
    pre=[(s,i) for s,i in samples if .024<=at-s<=.17][-4:]
    post=[(s,i) for s,i in samples if .020<=s-at<=.20][:4]
    if len(pre)<2 or len(post)<2:
        return None
    def with_reading(group):
        values=[]
        for s,im in group:
            raw=engine.bar_estimate(im,cfg)
            v=engine.read_cost_before(im,cfg,tess,raw=raw)
            if v is not None and math.isfinite(v) and 0<=v<=engine.meter_capacity(cfg):
                values.append((s,v))
        return values
    before,after=with_reading(pre),with_reading(post)
    value=_balanced_drop(before,after,at,cfg)
    if value is not None or len(after)<2:
        return value
    # The coarse fill can be distorted even when the precise slash/edge
    # measurements agree. Recover only supported missing pre-spend samples;
    # the same independent post-spend check still has to prove reduction.
    supported=_anchor_pre_meter_geometry(pre,before,cfg,tess)
    return _balanced_drop(supported,after,at,cfg) if supported!=before else None


def cursor_at_cast(samples,at,cfg,model):
    pre=[im for s,im in samples if -.130<=s-at<=-.018][-3:]
    post=[im for s,im in samples if .018<=s-at<=.130][:3]
    return engine.retry_cursor(pre,post,cfg,model)


def retry_missing_fields(source,rows,cfg,start,end,tess,cursor_model):
    """Recover only missing values; never add rows, relabel copies or edit manual cells."""
    work=[]
    for i,row in enumerate(rows):
        if row.get('status') in ('manual','reviewed'):
            continue
        flags=missing_fields(row,cursor_model)
        if any(flags) and (bounds:=window(rows,i,cfg,start,end)):
            work.append((row,flags,bounds))
    if not work:
        return 0,0
    print(f'Self-checking {len(work)} nearby cast window(s) for missing values…',flush=True)
    updated=0
    second={**cfg,'sample_fps':max(30,cfg['sample_fps'])}
    for row,(need_clock,need_cost,need_cursor),(lo,hi) in work:
        try:
            samples=list(engine.read_frames(source,second,lo,hi))
            at=row['video_seconds']
            if need_clock and (clock:=clock_at_cast(samples,at,cfg,tess)):
                row.update(battle_time=clock[0],battle_seconds=clock[1],time_unclear=False)
                updated+=1
            if need_cost and (cost:=cost_at_cast(samples,at,cfg,tess)) is not None:
                row['cost_before']=cost
                updated+=1
            if need_cursor and (point:=cursor_at_cast(samples,at,cfg,cursor_model)) is not None:
                coords=('cursor_x','cursor_y')
                if all(row.get(key) in (None,'') or abs(int(row[key])-v)<=4 for key,v in zip(coords,point)):
                    for key,v in zip(coords,point):
                        if row.get(key) in (None,''):
                            row[key]=v
                    updated+=1
        except (OSError,ValueError):
            # Bad or temporarily unreadable local window: keep the original row.
            continue
    print(f'Self-check filled {updated} additional field(s).',flush=True)
    return len(work),updated
