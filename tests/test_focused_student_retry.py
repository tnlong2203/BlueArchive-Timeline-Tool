from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import adaptive_portrait
from blue_archive_timeline import Workbench


class StudentRetryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder=Path(self.tmp.name)
        self.source=self.folder/'source.mp4'
        self.source.touch()
        app=self.app=Workbench.__new__(Workbench)
        app.busy=app.is_demo=False
        app.run_folder=self.folder
        app.session_review_video=str(self.source)
        app.session_scan_start=30
        app.session_scan_end=75
        app.session_frame_cfg=app.session_meter_profile={}
        app.session_portrait_rois=((1,1,20,20),(22,1,20,20))
        app.cfg={}
        app.original_cast_times={'frames/a.jpg':34,'frames/b.jpg':40,'frames/deleted.jpg':50}
        app.rows=[
            {'video_seconds':34,'frame':'frames/a.jpg','student':'First','cost_before':4},
            {'video_seconds':42,'frame':'frames/b.jpg','student':'','cost_before':6.2,'copied_card':True,
             'card_cost':2,'notes':'my edit','cursor_x':11,'cursor_y':12,'student_match_review':True},
        ]
        app.name_suggestions={1:('First','Second')}
        app.card_feature_cache={1:'old'}
        app.current=lambda:1
        app.refresh_rows=lambda *a,**k:None
        app.sync_review=lambda:None
        app.notice=type('Notice',(),{'set':lambda self,*args:None})()
        app.pending_table=False
        app.portrait_assets=lambda:[({'student':'First'},None),({'student':'Second'},None)]
        self.staged=[]
        self.saved=[]
        app.background=lambda label,worker,done:self.staged.append((worker,done))
        app.save_rows=lambda rows:self.saved.append(rows)

    def test_only_blank_row_uses_original_time_and_neighbor(self):
        completed=[]
        self.assertTrue(self.app.retry_missing_students(lambda:completed.append(True)))
        worker,done=self.staged.pop()
        with patch.object(adaptive_portrait,'retry_student',return_value=(1,'Second',.955)) as retry:
            done(worker())
        retry.assert_called_once()
        _,row,_,start,stop,previous,_=retry.call_args.args
        self.assertEqual((row['video_seconds'],start,stop,previous),(40,30,50,34))
        result=self.app.rows[1]
        self.assertEqual(result['student'],'Second')
        self.assertEqual(result['video_seconds'],42)
        self.assertEqual(result['cost_before'],6.2)
        self.assertEqual((result['copied_card'],result['card_cost']),(True,2))
        self.assertEqual((result['notes'],result['cursor_x'],result['cursor_y']),('my edit',11,12))
        self.assertEqual(self.app.rows[0]['student'],'First')
        self.assertEqual(completed,[True])
        self.assertEqual(len(self.saved),1)
        self.assertNotIn(1,self.app.card_feature_cache)

    def test_new_manual_name_wins_before_background_completes(self):
        self.app.retry_missing_students()
        worker,done=self.staged.pop()
        with patch.object(adaptive_portrait,'retry_student',return_value=(1,'Second',.955)):
            result=worker()
        self.app.rows[1]['student']='My manual correction'
        done(result)
        self.assertEqual(self.app.rows[1]['student'],'My manual correction')
        self.assertEqual(self.saved,[])

    def test_no_local_media_or_labels_no_additional_decode(self):
        self.source.unlink()
        self.assertFalse(self.app.retry_missing_students())
        self.source.touch()
        self.app.portrait_assets=lambda:[]
        self.assertFalse(self.app.retry_missing_students())

    def test_reviewed_or_explicitly_cleared_blank_is_preserved(self):
        self.app.rows[1]['status']='reviewed'
        self.assertFalse(self.app.retry_missing_students())
        self.app.rows[1]['status']='review'
        self.app.rows[1]['student_manually_cleared']=True
        self.assertFalse(self.app.retry_missing_students())

    def test_unresolved_is_not_retried_for_the_same_roster(self):
        self.app.retry_missing_students()
        worker,done=self.staged.pop()
        with patch.object(adaptive_portrait,'retry_student',return_value=None):
            done(worker())
        self.assertFalse(self.app.retry_missing_students())
        self.assertEqual(self.app.rows[1]['student'],'')
        self.assertEqual(self.saved,[])


    def test_lane_guess_below_threshold_is_review_only(self):
        self.app.cfg['sample_fps']=20
        self.assertTrue(self.app.retry_missing_students())
        worker,done=self.staged.pop()
        with patch.object(adaptive_portrait,'retry_student',return_value=None), \
             patch.object(adaptive_portrait,'retry_student_guess',return_value=(1,'Fuyu',.89)):
            done(worker())
        row=self.app.rows[1]
        self.assertEqual(row.get('student'),'')
        self.assertEqual(row.get('student_review_slot'),1)
        self.assertEqual(self.app.visible_student_guess(row),('Fuyu',.89))
        self.assertTrue(row.get('student_match_review'))
        self.assertFalse(row.get('portrait_certain',False))
        self.assertTrue(row['copied_card'])


    def test_lane_guess_above_threshold_saves_name_but_does_not_verify_slot(self):
        self.app.cfg['sample_fps']=20
        self.assertTrue(self.app.retry_missing_students())
        worker,done=self.staged.pop()
        with patch.object(adaptive_portrait,'retry_student',return_value=None), \
             patch.object(adaptive_portrait,'retry_student_guess',return_value=(1,'Fuyu',.94)):
            done(worker())
        row=self.app.rows[1]
        self.assertEqual(row.get('student'),'Fuyu')
        self.assertEqual(row.get('student_match_score'),.94)
        self.assertNotIn('student_match_review',row)
        self.assertNotIn('student_review_slot',row)
        self.assertFalse(row.get('portrait_certain',False))
        self.assertTrue(row['copied_card'])


if __name__=='__main__':unittest.main()
