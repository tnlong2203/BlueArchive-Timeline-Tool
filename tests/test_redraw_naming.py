import unittest
from unittest.mock import patch
from blue_archive_timeline import Workbench
import timeline

class RedrawNamingTests(unittest.TestCase):
    def make_app(self):
        a=Workbench.__new__(Workbench)
        a.rows=[dict(frame='paid',student='Paid student',student_confirmed=True,portrait_certain=True),
                dict(frame='r1',student='Paid student',redraw_used=1,redraw_parent_frame='paid'),
                dict(frame='r2',student='Paid student',redraw_used=2,redraw_parent_frame='paid'),
                dict(frame='r3',student='Paid student',redraw_used=1,redraw_parent_frame='other'),
                dict(frame='diff',student='Someone',redraw_used=1,redraw_parent_frame='third'),
                dict(frame='manual',student='My edit',redraw_used=3,redraw_parent_frame='paid',status='manual')]
        a.redraw_feature=lambda r: 'different' if r['frame']=='diff' else 'same'
        a.redraw_matches=lambda x,y: x==y
        a.save_rows=lambda:None
        a.refresh_rows=lambda _:None
        a.sync_review=lambda:None
        a.notice=type('Notice',(),{'set':lambda self,text:None})()
        return a

    def test_redraw_alias_stays_out_of_paid_labels(self):
        a=self.make_app()
        self.assertTrue(a.learn_redraw_icon(1,'Separate icon'))
        self.assertEqual(a.rows[0]['student'],'Paid student')
        self.assertNotIn('redraw_icon_name',a.rows[0])
        self.assertEqual([a.rows[i].get('redraw_icon_name') for i in range(1,6)],
                         ['Separate icon']*3+[None,None])
        self.assertEqual(timeline.display_student(a.rows[1]),'Separate icon (0 cost, use 1/3)')
        self.assertEqual(a.rows[5]['student'],'My edit')

    def test_redraw_anchor_is_reserved_before_suggesting_unrelated_name(self):
        a=self.make_app()
        a.rows[0]['student']=''
        a.rows[0]['student_confirmed']=False
        a.row_card_feature=lambda i:('readable portrait',)
        self.assertEqual(a.redraw_parent_anchors(),{0})
        a.rows[0].update(student='New paid label',student_confirmed=True)
        self.assertEqual(a.redraw_parent_anchors(),set())

    def test_single_obscure_view_does_not_seed_a_duplicate_prompt(self):
        a=self.make_app()
        row={'portrait_slot':0,'portrait_evidence':[{'frame':'f'}]}
        with patch('card_labels.portrait_quality',return_value=25):
            self.assertTrue(a.poor_automatic_prompt(row,[object()]))
        with patch('card_labels.portrait_quality',return_value=55):
            self.assertFalse(a.poor_automatic_prompt(row,[object()]))
