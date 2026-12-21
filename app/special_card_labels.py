"""Small local library for manually confirmed charge and stance cards."""
import json
from pathlib import Path


FAMILIES = {
    'charge': 'charge',
    'charge_1': 'charge',
    'charge_2': 'charge',
    'shoot': 'charge',
    'stance_activate': 'stance_normal',
    'stance_direct': 'stance_normal',
    'stance_shoot': 'stance_active',
    'stance_deactivate': 'stance_active',
}
NAMES = {'charge': 'Charge/Shoot card', 'stance_normal': 'Normal stance card',
         'stance_active': 'Active stance card'}
LIMIT = 18


def family(row):
    observed=row.get('visual_special_family')
    if observed in NAMES:
        return observed
    return FAMILIES.get(row.get('skill_mode'), '') or ('stance_active' if row.get('_stance_card_seen') else '')


def reconcile(row, ranked):
    """A strong known portrait can contradict a mode, but cannot prove a cast."""
    if not ranked:
        return False
    kind,score=ranked[0]
    if (kind not in NAMES or score<.965 or
            (len(ranked)>1 and score-ranked[1][1]<.055)):
        return False
    current=family(row)
    if current==kind:
        return False
    row['visual_special_family']=kind
    if row.get('skill_mode'):
        row.pop('skill_mode',None)
        row.pop('mode_checked',None)
        row['mode_conflict']=True
    return True


def load(home):
    try:
        file=Path(home)/'special-card-labels.json'
        if file.stat().st_size>512_000:
            return []
        records=json.loads(file.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    if not isinstance(records,list):
        return []
    return [r for r in records[:LIMIT] if isinstance(r,dict) and
            isinstance(r.get('special_family'),str) and r['special_family'] in NAMES and isinstance(r.get('student'),str) and
            bool(r['student'].strip()) and isinstance(r.get('image_png'),str) and
            len(r['image_png'])<=24_000]


def eligible(row, metadata):
    """A permanent reference cannot migrate between mechanics or stances."""
    saved=metadata.get('special_family')
    return not saved or (not row.get('copied_card') and not row.get('redraw_used') and saved==family(row))


def updated(records, record, matches):
    """Replace a matching crop on manual confirmation, including a name correction."""
    family=record['special_family']
    name=record['student'].casefold()
    same=[r for r in records if r['special_family']==family and
          (r['student'].casefold()==name or matches(r))]
    if same and all(r['student']==record['student'] for r in same) and max(
            r.get('gray_reference_quality',0) for r in same)>=record.get('gray_reference_quality',0):
        return records
    return [record, *(r for r in records if r not in same)][:LIMIT]
