import unittest
from PIL import Image
from blue_archive_timeline import card_display_box


class CardGuideTest(unittest.TestCase):
    def test_fixed_guide_extends_above_resting_roi_without_rewriting_it(self):
        roi=[714,497,55,47]
        dark=Image.new('RGB',(1057,596))
        bright=Image.new('RGB',dark.size,'white')
        a=card_display_box(dark,roi)
        self.assertEqual(a,card_display_box(bright,roi))
        x,y,w,h=a
        self.assertLessEqual(y,roi[1]-int(roi[3]*1.20))
        self.assertGreater(y+h,roi[1]+roi[3])
        self.assertLess(x,roi[0])
        self.assertEqual(roi,[714,497,55,47])

    def test_guide_is_clipped_to_frame(self):
        im=Image.new('RGB',(100,100))
        x,y,w,h=card_display_box(im,[2,4,20,100])
        self.assertEqual((x,y,y+h),(0,0,100))
        self.assertLessEqual(x+w,100)
