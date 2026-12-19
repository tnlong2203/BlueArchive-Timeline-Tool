"""Regression tests for the grayscale name assessment used by the timeline."""
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

import timeline as app


class GrayPortraitTests(unittest.TestCase):
    C = {'portrait_match_min': .72, 'portrait_match_margin': .06}

    @staticmethod
    def photo(seed):
        pixels=np.random.default_rng(seed).integers(0,255,(56,48),dtype=np.uint8)
        gray=np.asarray(Image.fromarray(pixels).filter(ImageFilter.GaussianBlur(1.1)),dtype=float)
        rgb=np.stack([gray+41,gray*.85,gray*.90+14],axis=2)
        return Image.fromarray(rgb.clip(0,255).astype(np.uint8))

    def test_real_cross_color_shift_and_dim(self):
        ref=self.photo(114)
        faded=ImageEnhance.Brightness(ImageOps.grayscale(ref)).enhance(.60)
        moved=Image.new('RGB',ref.size,(51,51,51))
        moved.paste(faded,(4,12))
        labels=[({'student':'Correct','gray_reference':True},app.icon_feature(ref)),
                ({'student':'Other','gray_reference':True},app.icon_feature(self.photo(953)))]
        outcome=app.portrait_assessment([app.icon_feature(moved)],labels,self.C)
        self.assertEqual(outcome[:2],('Correct',()))
        self.assertGreater(outcome[2],.85)
        self.assertFalse(outcome[3])

    def test_two_identical_gray_references_do_not_assign(self):
        a=app.icon_feature(self.photo(114))
        labels=[({'student':name,'gray_reference':True},a) for name in ('One','Two')]
        name,options,score,review=app.portrait_assessment([a],labels,self.C)
        self.assertFalse(name)
        self.assertEqual(set(options),{'One','Two'})
        self.assertGreater(score,.95)
        self.assertTrue(review)

    def test_sub_seventy_is_review_even_when_legacy_would_accept(self):
        a=app.icon_feature(self.photo(114))
        labels=[({'student':'One','gray_reference':True},a)]
        with patch.object(app,'portrait_ranking',return_value=[('One',.99)]):
            self.assertEqual(app.portrait_assessment([a],labels,self.C,lambda *_: .69),
                             ('',('One',),.69,True))

    def test_very_weak_top_is_available_for_review_only(self):
        feat=app.icon_feature(self.photo(123))
        labels=[({'student':'Stronger'},feat),({'student':'Weaker'},feat)]
        with patch.object(app,'grayscale_portrait_ranking',return_value=[('Stronger',.541),('Weaker',.49)]), \
             patch.object(app,'portrait_ranking',return_value=[('Stronger',.49),('Weaker',.45)]):
            verdict=app.portrait_assessment([feat],labels,self.C,lambda *_:.54)
        self.assertEqual(verdict,('',(),.541,True))
        self.assertEqual(verdict.best_guess,('Stronger',.541))

    def test_verified_same_name_alternate_can_corroborate_legacy_match(self):
        clear_crop=app.icon_feature(self.photo(114))
        irrelevant_part=app.icon_feature(self.photo(999))
        labels=[({'student':'One'},clear_crop),({'student':'One','gray_reference':True},irrelevant_part)]
        name,options,score,review=app.portrait_assessment([clear_crop],labels,self.C)
        self.assertEqual((name,options,review),('One',(),False))
        self.assertGreater(score,.99)

    def test_preferred_color_ref_is_used_for_gray_only(self):
        a=app.icon_feature(self.photo(114))
        b=app.icon_feature(self.photo(999))
        labels=[({'student':'One'},a),({'student':'One','gray_reference':True},b)]
        called=[]
        def scorer(_query,reference):
            called.append(reference is b[2])
            return .77
        self.assertEqual(app.grayscale_portrait_ranking([a],labels,scorer),[('One',.77)])
        self.assertEqual(called,[True])

if __name__=='__main__':
    unittest.main()
