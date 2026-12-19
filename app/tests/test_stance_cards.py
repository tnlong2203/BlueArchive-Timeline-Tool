import unittest
from unittest.mock import patch
from PIL import Image
import numpy as np

from blue_archive_timeline import timeline_cost_text
from charge_modes import mode_label
from stance_cards import Hold, Collector, change, price_match, zero_shape


class StanceTests(unittest.TestCase):
    def test_single_decimal_is_presentation_only(self):
        for raw,want in [(2.45,'2.5'),(2.44,'2.4'),(-2.45,'-2.5'),(0,'0.0'),
                         (None,''),('', ''),(11,'11.0')]:
            self.assertEqual(timeline_cost_text(raw),want)

    def test_signed_spending_is_not_repayment(self):
        def results(values):
            return change([(i/30,None,x) for i,x in enumerate(values)],.3)
        d=results([-1.05]*9+[-4.95]*5+[-4.8,-4.6])
        self.assertTrue(price_match(d[2]-d[3],4))
        self.assertIsNone(results([-4.95]*9+[-4.5]*7))
        self.assertIsNone(results([2.05]*8+[4.8]+[2.15]*7))
        self.assertFalse(price_match(3.9,2))

    def test_zero_badge_requires_interior(self):
        lines=['.........','....##...','..######.','.###..##.','.##...##.',
               '.##..###.','###..##..','###..##..','##...##..','##...##..',
               '######...','.####....','.........']
        zero=np.array([[240 if c=='#' else 45 for c in row] for row in lines])
        self.assertTrue(zero_shape(zero))
        two=np.zeros((13,9)); two[1:3,2:7]=240; two[3:6,6:8]=240
        two[6:8,3:7]=240; two[8:11,1:3]=240; two[11:13,1:8]=240
        self.assertFalse(zero_shape(two))

    def test_single_frame_selection_never_qualifies_as_hold(self):
        c=Collector(None,{'portrait_rois': [],'badge_rois': []})
        with patch('stance_cards.ribbon',side_effect=[0,None,1,1,None]):
            for at in (0,.10,.26,.31,.6): c.observe(at,Image.new('RGB',(1,1)))
        self.assertEqual(c.holds,[Hold(.26,.31,1,2)])

    def test_modes_without_changing_b_aris_labels(self):
        for mode, label in [('stance_activate','Activate'),('stance_deactivate','Deactivate'),
                            ('stance_shoot','Rapid Fire'),('charge_2','Charge'),('shoot','Shoot')]:
            self.assertEqual(mode_label({'skill_mode':mode}),label)

    def test_timeline_rebuild_does_not_overwrite_cost(self):
        import csv
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import Mock
        from blue_archive_timeline import Workbench, COLS
        from timeline import export_csv
        values=[2.45,2.44,-2.45,None]
        rows=[dict(student='Fixture',cost_before=v) for v in values]
        w=SimpleNamespace(table=Mock(),counter=Mock(),run_folder=None,rows=rows)
        w.table.get_children.return_value=[]
        Workbench.refresh_rows(w)
        i=[k for k,_,__ in COLS].index('cost_before')
        self.assertEqual([c.kwargs['values'][i] for c in w.table.insert.call_args_list],
                         ['2.5','2.4','-2.5',''])
        self.assertEqual([r['cost_before'] for r in rows],values)
        with TemporaryDirectory() as folder:
            p=Path(folder)/'test.csv'; export_csv(p,rows)
            with p.open(encoding='utf-8-sig') as f:
                self.assertEqual([r['Cost before cast'] for r in csv.DictReader(f)],
                                 ['2.45','2.44','-2.45',''])

    def test_natural_expiry_and_unreadable_zero(self):
        from stance_cards import automatic_expiry_possible, verified_zero
        self.assertTrue(automatic_expiry_possible(148.7,118.7))
        self.assertFalse(automatic_expiry_possible(168.7,163.5))
        self.assertFalse(verified_zero([None,7,4]))
        self.assertTrue(verified_zero([None,0]))

    def test_refill_wins_over_one_frame_twitch_and_ocr_dip_not_real_debit(self):
        from stance_cards import refill_contradicts_drop
        measured=[1.83,1.83,1.83,1.83,1.86,1.86,2.13,1.86,1.83,2.13,2.20,2.20,
                  2.20,2.24,2.24,2.28,2.32,2.36,2.36]
        estimates=[2]*6+[2.2]*3+[1]*6+[2.4]*4
        self.assertTrue(refill_contradicts_drop(measured,estimates))
        self.assertFalse(refill_contradicts_drop(measured[:9]+[.9]*10,estimates))
        self.assertFalse(refill_contradicts_drop(measured,[2.2]*19))

    def test_activation_clock_retry_has_samples_on_both_sides(self):
        from stance_cards import recover_activation_clock
        from types import SimpleNamespace
        sampler=[(i/30,object()) for i in range(30)]
        vals=[('fixture',148.9-i*.03) for i in range(15)]
        vals[7]=('bad',348.0)
        engine=SimpleNamespace(crop=lambda im,roi:im,ocr_batch=lambda *a:vals)
        self.assertAlmostEqual(recover_activation_clock(engine,{'timer_roi':None},
                                                        sampler,.46,None),148.69,delta=.08)
        engine.ocr_batch=lambda *a:[None]*15
        self.assertIsNone(recover_activation_clock(engine,{'timer_roi':None},sampler,.46,None))

    def test_readable_casts_bound_missing_activation_clock(self):
        from stance_cards import activation_clock_bounds
        rows=[
            {'video_seconds':119.733,'battle_seconds':152.600,'portrait_certain':True},
            {'video_seconds':128.867,'battle_seconds':None,'portrait_certain':True},
            {'video_seconds':133.967,'battle_seconds':147.466,'portrait_certain':True},
        ]
        self.assertEqual(activation_clock_bounds(rows,128.867),(147.466,152.600))
        self.assertIsNone(rows[1]['battle_seconds'])
        rows[-1]['battle_seconds']=179
        self.assertIsNone(activation_clock_bounds(rows,128.867))
        self.assertIsNone(activation_clock_bounds(rows[:2],128.867))

class StanceCopyChecks(unittest.TestCase):
    def test_both_pose_agreement_and_repeat_required(self):
        from stance_cards import confirmed_activation_copy
        from types import SimpleNamespace
        im=Image.new('RGB',(25,25))
        e=SimpleNamespace(raised_card=lambda *_:None)
        samples=[(1.85,im),(1.9,im),(1.95,im)]
        with patch('stance_cards.ribbon',return_value=None), \
             patch('copied_cards.border_tracks',side_effect=lambda i,r,raised:raised), \
             patch('copied_cards.copy_border',side_effect=bool):
            self.assertFalse(confirmed_activation_copy(e,samples,[(0,0,20,20)],0,2.))
            with patch('stance_cards.ribbon',return_value=0):
                self.assertTrue(confirmed_activation_copy(e,samples,[(0,0,20,20)],0,2.))
                self.assertFalse(confirmed_activation_copy(e,samples[:1],[(0,0,20,20)],0,2.))

class StanceClockSourceChecks(unittest.TestCase):
    def test_fallback_clock_is_not_marked_as_exact(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from stance_cards import saves
        im=Image.new('RGB',(20,20))
        roi=(0,0,10,10)
        e=SimpleNamespace(crop=lambda i,r:i,ocr_batch=lambda *_:[None,('02:15.666',135.666),None])
        with TemporaryDirectory() as temp, patch('stance_cards.ribbon',return_value=None):
            out=Path(temp)
            (out/'frames').mkdir()
            row=saves(e,out,{'timer_roi':roi,'portrait_rois':[roi],'sample_fps':30,'track_cursor':False},
                      [],0,3.067,(3.,im,5),(3.067,im),(3.,im),None,'stance_shoot')
        self.assertTrue(row['time_unclear'])
        self.assertTrue(row['_clock_not_from_cast'])
