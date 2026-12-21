import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
import price_matching as pm
from timeline import scan_percent


class PriceMatchingTests(unittest.TestCase):
    def test_unique_price_identifies_slot_without_portrait(self):
        self.assertEqual(pm.agreement(2.92,[(2,),(3,),(4,)]),(1,(1,3)))
        self.assertEqual(pm.agreement(3.,[(3,),(3,),(4,)]),(1,None))
        self.assertIsNone(pm.agreement(3.,[(1,),(2,),(3,)]))  # one or two casts
        self.assertIsNone(pm.agreement(3.,[(2,),(3,),None]))  # unreadable is not an empty lane
        self.assertEqual(pm.agreement(3.,[(2,),(3,),()]),(1,(1,3)))

    def test_combined_drop_only_infers_count_if_every_explanation_agrees(self):
        self.assertEqual(pm.agreement(5.,[(2,),(3,),(4,)]),(2,None))
        self.assertEqual(pm.agreement(5.,[(2,),(3,),(3,)]),(2,None))
        self.assertIsNone(pm.agreement(5.,[(2,),(3,),(5,)]))
        self.assertIsNone(pm.agreement(5.,[(1,),(2,),(2,4)]))  # 1+4 or 1+2+2
        self.assertIsNone(pm.agreement(5.,[(2,),(2,),(2,)]))
        self.assertIsNone(pm.agreement(4.51,[(2,),(3,),(4,)]))

    def test_group_keeps_exact_times_and_order_unknown(self):
        r={'video_seconds':10.123,'frame':'frames/cast.jpg','before_frame':'frames/before.jpg',
           'cost_before':7.14,'battle_time':'00:25.233','student':'old','track_cursor':False}
        a,b=pm.infer_rows(r,2,5)
        self.assertEqual(a['video_seconds'],b['video_seconds'])
        self.assertEqual(a['cost_before'],7.14)
        self.assertIsNone(b['cost_before'])
        for row in (a,b):
            self.assertTrue(row['time_unclear'])
            self.assertFalse(row['student'])
            self.assertFalse(row['battle_time'])
            self.assertFalse(row['portrait_certain'])

    def test_group_uses_existing_paid_event_and_requires_hud_corroboration(self):
        im=Image.new('RGB',(20,20))
        e=SimpleNamespace(resume_control_level=lambda im:110,crop=lambda im,roi:im,
                          ocr_batch=lambda ims,number,tess:[('00:25.000',25.)]*len(ims))
        cfg={'sample_fps':30,'timer_roi':None}
        row={'video_seconds':10.,'frame':'frames/cast.jpg','before_frame':'frames/before.jpg'}
        pre=[(-3,im,7.),(-2,im,7.),(-1,im,7.)]
        post=[(2,im,2.),(3,im,2.),(4,im,2.)]
        with TemporaryDirectory() as tmp, patch.object(pm,'saved_frames'), \
                patch.object(pm,'plateau',return_value=(pre,post,5.)), \
                patch.object(pm,'observed_hand',return_value=([(2,),(3,),(4,)],{})), \
                patch.object(pm,'digit_change',return_value=5) as digits:
            self.assertEqual(len(pm.recover(e,cfg,[row],Path(tmp),'tess')[id(row)]),2)
            digits.return_value=None
            self.assertEqual(pm.recover(e,cfg,[row],Path(tmp),'tess'),{})
            digits.return_value=5
            neighbor={**row,'video_seconds':10.05}
            self.assertEqual(pm.recover(e,cfg,[row,neighbor],Path(tmp),'tess'),{})

    def test_unique_price_assigns_slot_even_if_portrait_is_not_recognizable(self):
        im=Image.new('RGB',(20,20))
        engine=SimpleNamespace(card_preview=lambda *args:im,
                               card_views=lambda *args:[im],has_portrait=lambda *args:False)
        row={'video_seconds':10.,'frame':'frames/1_cast.jpg','before_frame':'frames/before.jpg'}
        cfg={'sample_fps':30,'portrait_rois':[None,None,None]}
        evidence={1:[(-2,im,False),(-1,im,False)]}
        with TemporaryDirectory() as tmp, patch.object(pm,'saved_frames'), \
                patch.object(pm,'plateau',return_value=(None,None,3.)), \
                patch.object(pm,'observed_hand',return_value=([(2,),(3,),(4,)],evidence)):
            out=Path(tmp)
            (out/'frames').mkdir()
            self.assertEqual(pm.recover(engine,cfg,[row],out,'tess'),{})
            self.assertEqual(row['portrait_slot'],1)
            self.assertEqual(row['card_cost'],3)
            self.assertTrue(row['cost_matched_slot'])
            self.assertTrue((out/row['portrait_frame']).is_file())
            self.assertFalse(row.get('student'))

    def test_progress_is_capped_until_checking_finishes(self):
        self.assertEqual(scan_percent(5.,10.),50)
        self.assertEqual(scan_percent(10.,10.),99)
        self.assertIsNone(scan_percent(3.,None))
