import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import row_check as r
import timeline as t
from test_timeline import fake, ROOT


class RowCheckTests(unittest.TestCase):
    def test_wrong_and_missing_entries_get_evidence_without_editing_them(self):
        cfg=t.profile(ROOT/'config.json')
        cfg['track_cursor']=False
        row=dict(frame='cast.png',before_frame='pre.png',battle_time='01:00.123',
                 video_seconds=29.9,cost_before=9.8,student='',track_cursor=False,
                 nearby_frames=[dict(offset=-2,frame='earlier.png')])
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            pic=fake([1,2,3],6.5,True,cfg)
            for name in ('cast.png','pre.png','earlier.png'):
                pic.save(folder/name)
            expect=copy.deepcopy(row)
            with patch.object(t,'executable',return_value='unused'), \
                 patch.object(t,'ocr_batch',return_value=[('02:54.550',174.55),('02:54.600',174.6),('02:54.600',174.6)]), \
                 patch.object(t,'read_cost_before',side_effect=[6.4,6.5,4.4]), \
                 patch.object(t,'analyze',side_effect=AssertionError('must not scan video')):
                report,notes=r.compare(folder,[row],0,row,cfg,evidence_time=29.9)
            self.assertEqual(report['Video time'],('0:29.900','0:29.900','Agrees'))
            self.assertEqual(report['Cost before cast'],('9.80','6.40','Check'))
            self.assertEqual(report['Battle time'],('01:00.123','02:54.550','Check'))
            self.assertEqual(report['Student'],('','','Missing'))
            self.assertEqual(report['Cursor'],('','','Tracking off'))
            self.assertIn('card departure unverified',notes[0])
            self.assertEqual(row,expect)

    def test_decodes_only_nearby_frames_for_manual_row(self):
        cfg={**t.profile(ROOT/'config.json'),'sample_fps':20}
        pic=fake([1,2,3],6.5,True,cfg)
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            with patch.object(t,'review_frames',return_value=[pic]*7) as decode:
                frames,warning=r.assemble_frames(folder,{},cfg,'source.mp4',2)
            self.assertEqual(list(frames),[-2,-1,0,1,2,3,4])
            self.assertFalse(warning)
            decode.assert_called_once_with('source.mp4',cfg,1.9,7)

    def test_card_departure_on_its_own_does_not_confirm_cast(self):
        cfg=t.profile(ROOT/'config.json')
        row=dict(frame='cast.png',before_frame='pre.png',video_seconds=1,student='Hina',
                 cost_before=6.6,track_cursor=False,nearby_frames=[dict(offset=1,frame='next.png'),
                                                                  dict(offset=2,frame='later.png')])
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            fake([1,2,3],6.6,True,cfg).save(folder/'pre.png')
            for name in ('cast.png','next.png','later.png'):
                fake([9,2,3],6.6,False,cfg).save(folder/name)
            with patch.object(t,'executable',return_value='unused'), \
                 patch.object(t,'ocr_batch',return_value=[None]*4), \
                 patch.object(t,'read_cost_before',return_value=6.6):
                _,notes=r.compare(folder,[row],0,row,cfg)
            self.assertIn('no cost drop confirmed; card left the hand',notes[0])

    def test_sustained_drop_supports_cast_even_when_card_remains_unknown(self):
        cfg=t.profile(ROOT/'config.json')
        row=dict(frame='cast.png',before_frame='pre.png',video_seconds=1,student='',
                 cost_before=6.6,track_cursor=False,nearby_frames=[dict(offset=1,frame='next.png'),
                                                                  dict(offset=2,frame='later.png')])
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            fake([1,2,3],6.6,True,cfg).save(folder/'pre.png')
            for name in ('cast.png','next.png','later.png'):
                fake([1,2,3],4.6,False,cfg).save(folder/name)
            with patch.object(t,'executable',return_value='unused'), \
                 patch.object(t,'ocr_batch',return_value=[None]*4), \
                 patch.object(t,'read_cost_before',side_effect=[6.6,4.6,4.6,4.6]):
                report,notes=r.compare(folder,[row],0,row,cfg)
            self.assertTrue(notes[0].startswith('Cast supported; student not verified:'),notes[0])
            self.assertEqual(report['Student'],('','','Missing'))

    def test_one_saved_frame_does_not_verify_a_row(self):
        cfg=t.profile(ROOT/'config.json')
        row={'frame':'cast.png','video_seconds':1,'battle_time':'02:54.600','cost_before':6.6,
             'student':'Hina','track_cursor':False,'cursor_x':None,'cursor_y':None}
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            fake([1,2,3],6.5,True,cfg).save(folder/'cast.png')
            with patch.object(t,'executable',return_value='unused'), \
                 patch.object(t,'ocr_batch',return_value=[('02:54.600',174.6)]), \
                 patch.object(t,'read_cost_before',return_value=6.5):
                report,_=r.compare(folder,[row],0,row,cfg,evidence_time=1)
            self.assertEqual(report['Battle time'],('02:54.600','02:54.600','Unclear'))
            self.assertEqual(report['Cost before cast'],('6.60','','Unclear'))
