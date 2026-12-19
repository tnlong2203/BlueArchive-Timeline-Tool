import unittest
from unittest.mock import patch

from PIL import Image, ImageEnhance
import timeline as t
from test_timeline import ROOT, draw_extended_bar, fake


class DimCostTests(unittest.TestCase):
    def setUp(self):
        self.cfg=t.profile(ROOT/'config.json')

    def test_pause_veil_preserves_measured_slash_spacing_and_edge(self):
        for amount in (6.55,8.54,9.85,10.44):
            lit=draw_extended_bar(self.cfg,amount)
            dim=ImageEnhance.Brightness(lit).enhance(.45)
            with self.subTest(balance=amount):
                clean=t.read_cost_before(lit,self.cfg,'unused',digit=int(amount),raw=amount)
                paused=t.read_cost_before(dim,self.cfg,'unused',digit=int(amount),raw=amount)
                self.assertIsNotNone(paused)
                self.assertAlmostEqual(paused,clean,delta=.10)
                self.assertAlmostEqual(paused,amount,delta=.15)

    def test_hidden_meter_is_not_zero_but_visible_zero_can_confirm_drop(self):
        cfg={**self.cfg,'track_cursor':False}
        before=fake([1,2,3],3.6,True,cfg)
        after=fake([4,2,3],0.,False,cfg)
        tm=('02:54.550',174.55)
        prev=('02:54.600',174.60)
        posts=[(1.00,after,0.),(1.05,after,0.),(1.10,after,0.)]
        def event():
            return t.build_event((.95,before,3.6),posts[0],posts,cfg,'unused',[],None)
        with patch.object(t,'ocr_batch',side_effect=[[tm,prev],[3,None],[None,None]]):
            self.assertIsNone(event())
        with patch.object(t,'ocr_batch',side_effect=[[tm,prev],[3,0]]), \
             patch.object(t,'read_cost_before',side_effect=[3.6,0.]):
            self.assertIsNotNone(event())

    def test_uniform_dark_blue_does_not_invent_cost_slashes(self):
        im=Image.new('RGB',tuple(self.cfg['analysis_size']),(0,68,105))
        self.assertIsNone(t.slash_meter_geometry(im,self.cfg))
        self.assertIsNone(t.read_cost_before(im,self.cfg,'unused',digit=8,raw=None))
