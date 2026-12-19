import unittest
from PIL import Image,ImageDraw
import cost_debt
import timeline
from blue_archive_timeline import validate_row

class CostDebtTests(unittest.TestCase):
    bar=(40,28,250,12)
    badge=(8,14,24,27)

    def image(self,orange=True,badge=True):
        im=Image.new('RGB',(320,90),(31,40,77))
        d=ImageDraw.Draw(im)
        d.rectangle((8,14,31,40),fill=(137,75,65) if badge else (10,66,136))
        d.rectangle((12,24,17,25),fill='white')
        d.rectangle((20,19,27,34),fill='white')
        if orange:
            for i in range(3):
                d.rectangle((41+i*25,29,61+i*25,38),fill=(243,152,12))
        return im

    def test_orange_meter_requires_matching_badge(self):
        debt=cost_debt.orange_balance(self.image(),self.bar,self.badge,10)
        self.assertTrue(-3.1<debt<-2.7)
        self.assertIsNone(cost_debt.orange_balance(self.image(badge=False),self.bar,self.badge,10))
        self.assertIsNone(cost_debt.orange_balance(self.image(orange=False),self.bar,self.badge,10))

    def test_signed_badge(self):
        im=self.image()
        self.assertTrue(cost_debt.has_minus_sign(im,self.badge))
        ImageDraw.Draw(im).rectangle((12,24,17,25),fill=(137,75,65))
        self.assertFalse(cost_debt.has_minus_sign(im,self.badge))

    def test_signed_spending_and_repayment(self):
        for a,b in [(1.8,-2.6),(-.95,-4.9),(0.1,-4.95)]:
            self.assertTrue(cost_debt.verified_signed_change(a,b))
        for a,b in [(-4.9,-2.0),(-.4,0),(-2.8,-3.37),(None,-4.9)]:
            self.assertFalse(cost_debt.verified_signed_change(a,b))

    def test_negative_manual_value_and_mode_export(self):
        self.assertEqual(validate_row({'cost_before':'-3.2'},(1920,1080))['cost_before'],-3.2)
        with self.assertRaises(ValueError):
            validate_row({'cost_before':'-5.01'},(1920,1080))
        self.assertEqual(timeline.display_student({'student':'B.Aris','skill_mode':'charge_2'}),'B.Aris (Charge)')
        self.assertEqual(timeline.display_student({'student':'Other'}),'Other')
