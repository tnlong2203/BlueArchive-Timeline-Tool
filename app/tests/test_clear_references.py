"""Reference quality upgrades must be based on verified artwork, not yellow guesses."""
import unittest
from unittest.mock import patch
from PIL import Image
import numpy as np
from blue_archive_timeline import ReferenceViews,Workbench
import timeline as engine


def photo(seed,strong_color):
    rng=np.random.default_rng(seed)
    y=rng.integers(35,195,(47,55),dtype=np.uint8).astype(float)
    if strong_color:
        rgb=np.stack((y+38,y*.72,y*.82+7),axis=2)
    else:
        rgb=np.stack((y,y,y),axis=2)
    return Image.fromarray(rgb.clip(0,255).astype(np.uint8))


class ClearReferenceTests(unittest.TestCase):
    def app(self):
        app=Workbench.__new__(Workbench)
        app.cfg={'skills':[]}
        return app

    def test_clear_gray_anchor_is_primary_until_a_verified_color_view(self):
        a=self.app()
        g=photo(5,False)
        with patch('card_labels.portrait_occluded',return_value=False):
            assets=[]
            a.remember_portrait('Student',ReferenceViews((g,),g),assets)
            m=next(x for x in a.cfg['skills'] if x.get('gray_reference'))
            self.assertEqual(m['reference_kind'],'gray')
            a.remember_portrait('Student',(photo(3,True),),assets)
            markers=[x for x in a.cfg['skills'] if x.get('gray_reference')]
            self.assertEqual(len(markers),1)
            self.assertEqual(markers[0]['reference_kind'],'color')
            self.assertTrue(any(x.get('reference_kind')=='gray' for x in a.cfg['skills']))

    def test_distinct_variant_survives_a_full_set_of_existing_backup_views(self):
        a=self.app()
        original=photo(5,True)
        changed=photo(24,True)
        assets=[]
        with patch('card_labels.portrait_occluded',return_value=False):
            a.remember_portrait('Student',(original,),assets)
            for seed in range(100,105):
                m={'student':'Student'}
                a.cfg['skills'].append(m)
                assets.append((m,engine.icon_feature(photo(seed,True))))
            a.remember_portrait('Student',(changed,),assets,allow_variant=True)
            a.remember_portrait('Student',(changed,),assets,allow_variant=True)
        self.assertEqual(len(assets),7)
        self.assertTrue(assets[0][0].get('gray_reference'))
        self.assertTrue(assets[-1][0].get('visual_variant'))
        for image in (original,changed):
            self.assertEqual(engine.portrait_assessment(
                (engine.icon_feature(image),),assets,{'portrait_match_min':.72,'portrait_match_margin':.06})[0],'Student')

    def test_gray_primary_does_not_lower_automatic_acceptance_threshold(self):
        f=engine.icon_feature(photo(11,False))
        assets=[({'student':'Only','gray_reference':True,'reference_kind':'gray'},f)]
        with patch.object(engine,'grayscale_portrait_ranking',return_value=[('Only',.89)]), \
             patch.object(engine,'portrait_ranking',return_value=[('Only',.66)]):
            result=engine.portrait_assessment((f,),assets,{'portrait_match_min':.72})
        self.assertEqual(result[0],'')
        self.assertTrue(result[3])
        self.assertEqual(result.best_guess,('Only',.89))

    def test_gray_primary_does_not_hide_older_verified_geometry(self):
        improved=engine.icon_feature(photo(5,False))
        original=engine.icon_feature(photo(7,False))
        sample=engine.icon_feature(photo(9,False))
        assets=[({'student':'One','gray_reference':True,'reference_kind':'gray'},improved),
                ({'student':'One'},original)]
        def score(_,ref):
            return .94 if ref is original[2] else .71
        self.assertEqual(engine.grayscale_portrait_ranking([sample],assets,score),[('One',.94)])

    def test_guard_requires_two_clean_distinct_timestamps(self):
        app=self.app()
        im=Image.new('RGB',(1057,596))
        face=photo(7,False)
        roi=(0,0,55,47)
        app.session_portrait_rois=[roi]
        app.session_analysis_size=im.size
        app.rows=[{'video_seconds':9.,'nearby_frames':[{'video_seconds':9.,'frame':'one'}]}]
        app.saved_image=lambda *a:im
        app.cached_portrait_gray=lambda *a:.97
        with patch.object(engine,'card_views',return_value=(face,)), \
             patch.object(engine,'raised_card',return_value=None), \
             patch.object(engine,'cancel_strip_slot',return_value=None), \
             patch('card_labels.empty_wordmark',return_value=False):
            self.assertEqual(app.departing_reference_views(0,0,(face,)),())
            app.rows[0]['nearby_frames'].append({'video_seconds':9.05,'frame':'two'})
            self.assertEqual(len(app.departing_reference_views(0,0,(face,))),2)
            # A neighboring payment cannot supply the second crop.
            app.rows.append({'video_seconds':9.05})
            self.assertEqual(app.departing_reference_views(0,0,(face,)),())
