"""Wall-clock summaries for normal and opt-in comparison scans."""
import math


def elapsed_label(seconds):
    if (not isinstance(seconds, (int, float)) or isinstance(seconds, bool)
            or not math.isfinite(seconds) or seconds < 0):
        return ''
    if seconds < 60:
        return f'{seconds:.1f} s'
    minutes, sec = divmod(round(seconds), 60)
    return f'{minutes}:{sec:02d}'


def live_elapsed_label(seconds):
    minutes, second = divmod(max(0,int(seconds)),60)
    return f'{minutes:02d}:{second:02d}'


def summary(timing):
    """Counts are raw scan rows, not a measure of accuracy."""
    if not isinstance(timing, dict) or not isinstance(timing.get('new'), dict):
        return ''
    new = timing['new']
    recent = elapsed_label(new.get('seconds'))
    if not recent:
        return ''
    old = timing.get('old')
    prior = elapsed_label(old.get('seconds')) if isinstance(old, dict) else ''
    if not prior:
        return f'Analysis time: {recent}'
    if type(new.get('casts')) is not int or type(old.get('casts')) is not int:
        return f'Old: {prior} · New: {recent}'
    delta = new['casts'] - old['casts']
    return (f"Old: {prior} / {old['casts']} rows · New: {recent} / {new['casts']} rows"
            + (f' ({delta:+d})' if delta else ' (same row count)'))
