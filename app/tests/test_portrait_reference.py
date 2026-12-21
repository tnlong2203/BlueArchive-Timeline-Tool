import unittest
from unittest.mock import patch
from PIL import Image,ImageDraw,ImageEnhance,ImageOps

import portrait_reference as ref
import timeline as engine
from blue_archive_timeline import Workbench


class ReferenceTests(unittest.TestCase):
    def art(self):
        im=Image.new('RGB',(55,47),'#d787bd')
        d=ImageDraw.Draw(im)
        d.ellipse((12,4,46,43),fill='#fbf5f9')
        d.arc((10,11,26,31),5,175,fill='#37243e',width=3)
        d.arc((32,11,45,29),10,175,fill='#382749',width=3)
        d.line((24,31,29,34,35,29),fill='#544052',width=2)
        return im

    def test_white_hair_with_face_detail_is_not_a_click_flash(self):
        good=self.art()
        blue=good.copy()
        ImageDraw.Draw(blue).ellipse((7,5,53,44),fill='#77beff')
        self.assertIsNotNone(ref.frame_quality(good))
        self.assertIsNone(ref.frame_quality(blue))
        self.assertIsNone(ref.frame_quality(Image.new('RGB',good.size,'white')))

    def test_split_prompt_needs_two_distinct_linked_outgoing_views(self):
        prior=self.art()
        gray=ImageOps.grayscale(prior).convert('RGB')
        dark=ImageEnhance.Brightness(gray).enhance(.72)
        dim=ImageEnhance.Brightness(gray).enhance(.88)
        face=ref.corroborate_split(engine,[(prior,prior)],[(10.02,dark),(10.08,dim)],
                                   engine.aligned_gray_score)
        self.assertIsNotNone(face)
        self.assertIs(face[2][0],prior)
        self.assertIsNone(ref.corroborate_split(engine,[(prior,prior)],[(10.02,dark),(10.08,dark)],
                                                engine.aligned_gray_score))
        wrong=dim.rotate(90,expand=True).resize(prior.size)
        self.assertIsNone(ref.corroborate_split(engine,[(prior,prior)],[(10.02,dark),(10.08,wrong)],
                                                engine.aligned_gray_score))
        self.assertIsNone(ref.corroborate_split(engine,[(prior,prior)],[(10.02,dark),(10.02,dim)],
                                                engine.aligned_gray_score))

    def test_stance_reference_pools_are_separate(self):
        a=Workbench.__new__(Workbench)
        assets=[({'student':'Hanako'},None),
                ({'student':'Mika','portrait_family':'stance_normal'},None),
                ({'student':'Mika','portrait_family':'stance_active'},None)]
        for mode,expected in [(None,0),('charge',0),('stance_activate',1),
                              ('stance_shoot',2),('stance_deactivate',2)]:
            self.assertEqual(a.name_assets({'skill_mode':mode},assets),[assets[expected]])

    def test_search_does_not_reach_previous_cast_in_same_slot(self):
        cfg={'portrait_rois':[(0,0,55,47)], '_enrichment_end':10.05}
        rows=[({'frame':'a','portrait_slot':0,'portrait_certain':False},9.6),
              ({'frame':'b','portrait_slot':0,'portrait_certain':True},10.)]
        with patch.object(engine,'review_frames',return_value=[]) as read:
            self.assertEqual(ref.find(engine,'video.mp4',cfg,rows,0),{})
            self.assertAlmostEqual(read.call_args.args[2],9.78)
            self.assertLessEqual(read.call_args.args[2]+(read.call_args.args[3]-1)/15,10.)

    def test_user_picked_other_slot_does_not_train_stance_from_wrong_lane(self):
        a=Workbench.__new__(Workbench)
        a.rows=[{'frame':'shot','portrait_slot':1,'portrait_certain':True,'skill_mode':'stance_shoot'}]
        clear=self.art()
        a.clear_portraits={'shot':(90.,clear,(clear,))}
        a.reference_views=lambda index,slot,views:views
        other=ImageOps.grayscale(clear)
        with patch.object(a,'remember_portrait') as record:
            a.learn_reference(0,2,'Other',(other,),[])
            self.assertEqual(record.call_args.args[1],(other,))
            self.assertEqual(record.call_args.kwargs['family'],'')
