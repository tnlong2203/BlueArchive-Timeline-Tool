from pathlib import Path
import unittest
from unittest.mock import patch
from PIL import Image,ImageDraw
import timeline as t

class PaidRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.cfg=t.profile(Path(t.__file__).parent/'config.json')
        self.cfg['sample_fps']=20  # these timing fixtures use .05-second samples
        self.rois=self.cfg['portrait_rois']

    def test_gold_speed_button_is_not_auto_cast(self):
        p=Image.new('RGB',(1057,596),'white')
        ImageDraw.Draw(p).rectangle((1007,522,1044,533),fill='#ffc51a')
        self.assertFalse(t.auto_skill_enabled(p))
        ImageDraw.Draw(p).rectangle((1007,551,1044,578),fill='#ffc51a')
        self.assertTrue(t.auto_skill_enabled(p))

    def test_two_empty_frames_need_auto_and_two_surviving_cards(self):
        q={i:(1+i/20,i,5 if i<0 else 3) for i in range(-3,5)}
        def preview(im,roi,raised): return im,self.rois.index(roi)
        with patch.object(t,'auto_skill_enabled',return_value=True), \
             patch.object(t,'moving_cancel_strip_slot',return_value=None), \
             patch.object(t,'card_preview',side_effect=preview), \
             patch.object(t,'card_views',return_value=[1]), \
             patch.object(t,'has_portrait',return_value=True), \
             patch.object(t,'empty_wordmark',side_effect=lambda a:a in [(2,0),(3,0)]), \
             patch.object(t,'crop',return_value=1), \
             patch.object(t,'icon_feature',return_value=[1,1,1]), \
             patch.object(t,'aligned_gray_score',return_value=.87) as similar:
            self.assertEqual(t.auto_paid_departure(q,self.cfg)[0],0)
            similar.return_value=.5
            self.assertIsNone(t.auto_paid_departure(q,self.cfg))
            similar.return_value=.87
            self.assertIsNone(t.auto_paid_departure(q,self.cfg,next_debit_offset=3))
        with patch.object(t,'auto_skill_enabled',return_value=False):
            self.assertIsNone(t.auto_paid_departure(q,self.cfg))

    def test_rapid_candidate_only_different_late_lane(self):
        a=(10.25,'idle',9.1);b=(10.30,'held',8.0)
        with patch.object(t,'strict_front_fell',return_value=True), \
             patch.object(t,'moving_cancel_strip_slot',side_effect=lambda im,rois:2 if im=='held' else None):
            self.assertEqual(t.late_confirmed_rapid_slot(a,b,self.cfg,10.,1),2)
            self.assertIsNone(t.late_confirmed_rapid_slot(a,b,self.cfg,10.,2))
            self.assertIsNone(t.late_confirmed_rapid_slot(a,b,self.cfg,9.,1))

    def test_rapid_candidate_needs_lane_release_and_real_drop(self):
        a=(10.25,'idle',9.1)
        posts=[(10.3+i/20,'held' if i<3 else 'idle',8.0) for i in range(5)]
        with patch.object(t,'strict_front_fell',return_value=True) as fell, \
             patch.object(t,'moving_cancel_strip_slot',side_effect=lambda im,rois:2 if im=='held' else None), \
             patch.object(t,'card_preview',return_value=True), \
             patch.object(t,'card_views',return_value=[1]), \
             patch.object(t,'has_portrait',return_value=True), \
             patch.object(t,'icon_feature',return_value=[1,1,1]), \
             patch.object(t,'aligned_gray_score',return_value=.91):
            self.assertTrue(t.confirm_late_rapid_payment(a,posts,2,self.cfg))
            self.assertFalse(t.confirm_late_rapid_payment(a,[(s,'held',b) for s,_,b in posts],2,self.cfg))
            fell.return_value=False
            self.assertFalse(t.confirm_late_rapid_payment(a,posts,2,self.cfg))

class AutoVariantNamingTests(unittest.TestCase):
    def test_dim_followup_uses_corroboration_but_does_not_train_roster(self):
        from blue_archive_timeline import Workbench
        a=Workbench.__new__(Workbench)
        a.name_suggestions={1:('Unrelated',)}
        a.rows=[{'student':'One','student_confirmed':True,'auto_cast':True},
                {'student':'','portrait_certain':True,'portrait_slot':0,'portrait_evidence':[{}]},
                {'student':'One','portrait_slot':1,'portrait_certain':True,'portrait_evidence':[{},{}],
                 'student_match_score':.98}]
        a.card_icons=lambda row,all_views=False: ((),(Image.new('RGB',(30,30)),)) if all_views else [1]
        a.poor_automatic_prompt=lambda row,views: not row.get('student')
        a.match_dim_cast=lambda row,assets: ('One',(),.925,False) if len(assets)>1 else None
        original=[({'student':'One'},object())]
        with patch('card_labels.portrait_quality',return_value=45), \
             patch('card_labels.portrait_occluded',return_value=False),patch.object(t,'icon_feature',return_value=(1,)):
            self.assertEqual(a.recover_dim_auto_variants(original),1)
        self.assertEqual(a.rows[1]['student'],'One')
        self.assertEqual(a.rows[1]['student_match_score'],.925)
        self.assertNotIn(1,a.name_suggestions)
        self.assertEqual(len(original),1)
