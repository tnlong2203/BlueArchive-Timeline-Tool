import unittest
from unittest.mock import patch

import adaptive_portrait as adaptive
from blue_archive_timeline import Workbench
from PIL import Image


class Photo:
    def __init__(self,name):self.name=name
    def tobytes(self):return self.name.encode()


class OutgoingPortraitTest(unittest.TestCase):
    def setUp(self):
        self.rois=[(10,70,55,47)]
        self.anchor=[(-.10,'old'),(-.05,'old')]
        self.fakes=[]
        for method, target, val in (
            ('reference',adaptive,lambda im,*_:Photo(im)),
            ('matching_view',adaptive,lambda im,*_:(.9,60.,Photo(im),.03)
             if im.startswith('old') else ((.20,46.,Photo(im),.03) if im=='replacement' else None)),
            ('upper_card_edge',adaptive.engine,lambda *args:None),
            ('icon_feature',adaptive.engine,lambda photo:photo),
            ('icon_similarity',adaptive.engine,lambda *a,**k:1.),
            ('card_preview',adaptive.engine,lambda im,*_:im),
            ('empty_wordmark',adaptive.card_labels,lambda im:im=='empty'),
        ):
            p=patch.object(target,method,val);p.start();self.addCleanup(p.stop)
    def scan(self,names,known=0):
        return adaptive.tracks(((n*.05,name) for n,name in enumerate(names)),0.,self.anchor,known,self.rois,.05)
    def test_tracks_beyond_six_frames_before_departure(self):
        names=['old']*17+['old_confident','empty','empty','empty','replacement']
        slot,evidence=self.scan(names,None)
        self.assertEqual(slot,0)
        self.assertIn('old_confident',[photo.name for _,photo in evidence])
        self.assertGreater(max(at for at,_ in evidence),.60)
    def test_never_uses_same_lane_replacement(self):
        _,views=self.scan(['old','old_sharp','empty','replacement','old_lookalike'])
        self.assertEqual({v.name for _,v in views},{'old','old_sharp'})
    def test_unknown_without_positive_departure_is_not_guessed(self):
        self.assertIsNone(self.scan(['old','old','replacement','replacement'],None))
    def test_does_not_cross_supplied_next_cast_boundary(self):
        allowed=[(0.,'old'),(.05,'old_sharp'),(.1,'old')]
        later=[(.15,'empty'),(.20,'empty'),(.25,'empty')]
        out=adaptive.tracks(iter(allowed),0.,self.anchor,None,self.rois,.05)
        self.assertIsNone(out)
        self.assertIsNotNone(adaptive.tracks(iter(allowed+later),0.,self.anchor,None,self.rois,.05))
    def test_gap_does_not_take_late_replacement(self):
        _,views=adaptive.tracks(iter([(0.,'old'),(.05,'old'),(1.,'old_lookalike')]),
                               0.,self.anchor,0,self.rois,.05)
        self.assertEqual({v.name for _,v in views},{'old'})

class OutgoingPopupTest(unittest.TestCase):
    def test_outgoing_crop_only_displays_in_confirmed_slot(self):
        app=Workbench.__new__(Workbench)
        app.session_portrait_rois=((1,1,20,20),(21,1,20,20),(41,1,20,20))
        app.portrait_frame_candidates=lambda _:iter(())
        expected=Image.new('RGB',(25,22))
        app.saved_image=lambda item,key: expected
        row={'portrait_slot':1,'portrait_certain':True,'outgoing_portrait_evidence':[{'frame':'crop.jpg'}]}
        self.assertEqual(app.card_icons(row,display=True),[None,expected,None])
        self.assertEqual(app.card_icons(row,all_views=True),[(),(expected,),()])
        row['portrait_certain']=False
        self.assertEqual(app.card_icons(row,display=True),[])

if __name__=='__main__':unittest.main()
