import unittest
from unittest.mock import patch
from types import SimpleNamespace
from redraw_cards import Tracker
import timeline

class ZeroCostRedrawTest(unittest.TestCase):
    def setUp(self):
        self.tr=Tracker([0,1],.05,lambda f,rois: f.selected,lambda f,i: i in f.empty)
        self.tr.dim_cancel=lambda f,i: False
        self.tr.normal_card=lambda f,i,raised=False: i in f.replacement
        self.time=10.
        p=patch('redraw_cards.badges',lambda f,i,raised=False: f.counts[i])
        p.start();self.addCleanup(p.stop)

    def frames(self,n=0,*,selected=False,empty=False,replacement=False,count=2):
        f=SimpleNamespace(counts=(n,0),selected=0 if selected else None,
                          empty={0} if empty else set(),replacement={0} if replacement else set())
        for _ in range(count):
            self.tr.observe((self.time,f,9.5))
            self.time+=.05

    def spend(self,n):
        self.frames(n,selected=True,count=3)
        self.frames(n)
        self.frames(empty=True)

    def test_three_uses_keep_one_parent_anchor(self):
        self.frames(3,count=5)
        self.assertEqual(self.tr.results,[])
        for n in (3,2,1):
            self.spend(n)
            self.frames(n-1,replacement=n==1)
        self.assertEqual([ev.uses for ev in self.tr.results],[3,2,1])
        self.assertEqual([ev.chain_start for ev in self.tr.results],[10]*3)
        self.assertEqual(len({ev.cast[0] for ev in self.tr.results}),3)

    def test_cancel_and_overlays_are_not_casts(self):
        self.frames(3)
        self.frames(3,selected=True)
        self.frames(3,count=40)
        self.frames(count=10)
        self.frames(3,count=3)
        self.assertEqual(self.tr.results,[])

    def test_requires_count_drop_and_last_card_replacement(self):
        self.frames(3)
        self.spend(3)
        self.frames(3,count=20)
        self.assertEqual(self.tr.results,[])
        self.frames(2)
        self.assertEqual(len(self.tr.results),1)
        tr=self.tr
        self.spend(2)
        self.frames(1)
        self.spend(1)
        self.frames(empty=True,count=20)
        self.assertEqual(len(tr.results),2)
        self.frames(replacement=True)
        self.assertEqual(len(tr.results),3)

    def test_last_use_keeps_pending_through_a_long_paused_animation(self):
        self.frames(3)
        self.spend(3)
        self.frames(2)
        self.spend(2)
        self.frames(1)
        self.frames(1,selected=True)
        self.frames(1,count=176)  # Paused in the launch animation for 8.8 seconds.
        self.assertEqual(len(self.tr.results),2)
        self.frames(empty=True)
        self.frames(replacement=True)
        self.assertEqual([event.uses for event in self.tr.results],[3,2,1])

    def test_interleaved_card_and_partial_hud_dimming_preserve_redraw_chain(self):
        self.frames(3)
        self.spend(3)
        self.frames(2)
        # Another lane is selected while the remaining redraw badge is dim.
        other=SimpleNamespace(counts=(0,0),selected=1,empty={1},replacement=set())
        for _ in range(160):
            self.tr.observe((self.time,other,8.))
            self.time+=.05
        self.frames(2)
        self.spend(2)
        self.frames(1)
        self.spend(1)
        self.frames(replacement=True)
        self.assertEqual([event.uses for event in self.tr.results],[3,2,1])
        self.assertEqual([event.chain_start for event in self.tr.results],[10.]*3)

    def test_repeated_counter_step_recovers_shot_without_empty_wordmark(self):
        self.frames(3,count=4)
        self.frames(3,selected=True,count=5)
        self.frames(3,count=8)
        self.frames(2,count=3)
        self.assertEqual(self.tr.results,[])
        self.frames(2,count=4)
        self.assertEqual([ev.uses for ev in self.tr.results],[3])

    def test_mirrored_counter_does_not_count_an_unselected_lane(self):
        def add(counts,selected=None,count=6):
            frame=SimpleNamespace(counts=counts,selected=selected,empty=set(),replacement=set())
            for _ in range(count):
                self.tr.observe((self.time,frame,8.))
                self.time+=.05
        add((3,3))
        add((3,3),selected=0)
        add((3,3))
        add((2,2))
        self.assertEqual([(event.slot,event.uses) for event in self.tr.results],[(0,3)])

    def test_copied_redraw_preserves_both_annotations(self):
        row=dict(student='Example',copied_card=True,redraw_used=2)
        self.assertEqual(timeline.display_student(row),'Example (c) (0 cost, use 2/3)')

    def test_inheritance_never_overwrites_existing_or_cleared_names(self):
        rows=[dict(frame='paid',student='D.Hina'),
              dict(redraw_used=1,redraw_parent_frame='paid'),
              dict(redraw_used=2,redraw_parent_frame='paid',student='User override'),
              dict(redraw_used=3,redraw_parent_frame='paid',student_manually_cleared=True),
              dict(redraw_used=1,redraw_parent_frame='other')]
        self.assertEqual(timeline.inherit_redraw_names(rows),1)
        self.assertEqual(timeline.display_student(rows[1]),'D.Hina (0 cost, use 1/3)')
        self.assertEqual(rows[2]['student'],'User override')
        self.assertNotIn('student',rows[3])
        self.assertNotIn('student',rows[4])

if __name__=='__main__':
    unittest.main()
