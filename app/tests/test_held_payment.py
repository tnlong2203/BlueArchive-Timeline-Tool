import unittest
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
from held_payment import prices


class HeldPaymentTest(unittest.TestCase):
    def test_prices_need_distinct_frames_and_match_the_paid_option_only(self):
        first=Image.new('RGB',(150,160))
        next_frame=Image.new('RGB',(150,160),'blue')
        engine=SimpleNamespace(crop=lambda im,roi:im,
                               ocr_batch=lambda pics,kind,tess:[4,4,4,6])
        cfg={'badge_rois':[(36,35,16,16)],'portrait_rois':[(39,57,55,47)]}
        with patch('held_payment.locate_badge',return_value=((43,39,1),True)),              patch('held_payment.badges',return_value=[]):
            self.assertEqual(prices(engine,cfg,[(0,first),(.033,next_frame)],0,'tesseract'),{4})
            self.assertEqual(prices(engine,cfg,[(0,first),(0,first)],0,'tesseract'),set())
