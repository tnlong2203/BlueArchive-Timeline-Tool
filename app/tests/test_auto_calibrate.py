import shutil
import unittest
from pathlib import Path

from PIL import Image

import auto_calibrate as ac
import timeline as t


ROOT=Path(__file__).resolve().parents[1]


def fixture(name):
    with Image.open(ROOT/'tests'/'fixtures'/f'hud-{name}.png') as im:
        return im.copy()


class AutoCalibration(unittest.TestCase):
    def setUp(self):
        self.cfg=t.profile(ROOT/'config.json')

    def test_empty_scene_is_not_a_calibration(self):
        self.assertEqual(ac.propose(Image.new('RGB',(1057,596),(30,52,80)),self.cfg,'unused'),{})

    @unittest.skipUnless(shutil.which('tesseract'),'requires Tesseract')
    def test_stock_and_no_shortcut_cards(self):
        for name in ('keys','mobile'):
            with self.subTest(name=name):
                result=ac.propose(fixture(name),self.cfg,'tesseract')
                self.assertEqual(set(result),set(ac.BOX_GROUPS))
                self.assertEqual(result['Cost meter']['cost_bar_roi'],self.cfg['cost_bar_roi'])
                boxes=result['Skill cards']['portrait_rois']
                for measured,expected in zip(boxes,self.cfg['portrait_rois']):
                    self.assertLessEqual(max(abs(a-b) for a,b in zip(measured,expected)),3)

    @unittest.skipUnless(shutil.which('tesseract'),'requires Tesseract')
    def test_each_group_can_move_or_scale_independently(self):
        src=fixture('keys')
        frame=Image.new('RGB',src.size,(36,42,50))
        cases=[
            ('Battle clock', (885,14,993,44), (720,39),.90,('timer_roi',)),
            ('Skill cards', (690,464,958,561), (590,391),.80,('portrait_rois','badge_rois')),
            ('Cost meter', (634,537,959,586), (545,492),.90,('cost_digit_roi','cost_bar_roi')),
        ]
        for _, rect, dest, scale, _ in cases:
            art=src.crop(rect)
            frame.paste(art.resize((round(art.width*scale),round(art.height*scale)),Image.Resampling.LANCZOS),dest)
        result=ac.propose(frame,self.cfg,'tesseract')
        self.assertEqual(set(result),set(ac.BOX_GROUPS))
        expected={**self.cfg,'cost_bar_roi':[682,565,264,12]}
        for group, rect, dest, scale, keys in cases:
            for key in keys:
                boxes=result[group][key]
                old=expected[key]
                for got, before in zip(boxes if isinstance(boxes[0],list) else [boxes],
                                       old if isinstance(old[0],list) else [old]):
                    x,y,w,h=before
                    want=[dest[0]+round((x-rect[0])*scale),dest[1]+round((y-rect[1])*scale),
                          round(w*scale),round(h*scale)]
                    self.assertLessEqual(max(abs(a-b) for a,b in zip(got,want)),6,(key,got,want))

    def test_scaled_meter_keeps_first_ten_cells_at_all_caps(self):
        frame=Image.new('RGB',(1057,596))
        r=[620,537,224,10]
        for cap,factor in [('Auto',1.1),(10,1),(10.5,1.05),(11,1.1)]:
            cfg={**self.cfg,'cost_meter_cap':cap,'cost_bar_roi':r,'_auto_meter_roi':list(r)}
            self.assertEqual(t.base_meter_roi(cfg),tuple(r))
            self.assertAlmostEqual(t.extended_meter_roi(frame,cfg)[2],r[2]*factor,delta=1)
        cfg['cost_bar_roi']=[621,537,224,10]
        self.assertFalse(t.auto_ten_unit_meter(cfg))
        self.assertLess(t.base_meter_roi(cfg)[2],224)
