import json
from dataclasses import asdict
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import gap_review as g
import timeline as t
from test_timeline import fake, ROOT


def row(at,frame=None,**other):
    return dict(video_seconds=at,frame=frame,**other)


class GapReviewTests(unittest.TestCase):
    def test_window_is_bounded_by_closest_times_even_if_rows_unsorted(self):
        rows=[row(12),row(9),row(8),row(10),row(11),row(None)]
        w=g.window_for(rows,3,10,0,30)
        self.assertEqual((w.start,w.end,w.left_neighbor,w.right_neighbor),(9,11,9,11))
        self.assertLess(w.decode_start,9)
        self.assertGreater(w.decode_end,11)
        self.assertIsNone(g.window_for(rows,3,None,0,30))
        self.assertIsNone(g.window_for(rows,3,31,0,30))

    def test_at_timeline_edges_use_short_fallback_inside_scan_bounds(self):
        w=g.window_for([row(11),row(70)],0,11,10,72)
        self.assertEqual((w.start,w.end,w.decode_start),(10,70,10))
        w=g.window_for([row(11),row(70)],1,70,10,72)
        self.assertEqual((w.start,w.end,w.decode_end),(11,72,72))
        w=g.window_for([row(500)],0,500)
        self.assertEqual((w.start,w.end),(495,505))

    def test_both_neighbor_rows_and_selected_row_are_excluded_after_sampling_shift(self):
        rows=[row(1,'left.jpg'),row(2,'selected.jpg'),row(3,'right.jpg')]
        w=g.window_for(rows,1,2)
        scanned=[row(1.034),row(1.12),row(2.045),row(2.165),row(2.966),row(3.04)]
        found=g.new_casts(scanned,rows,[],rows[1],w,20)
        self.assertEqual([r['video_seconds'] for r in found],[1.12,2.165])

    def test_original_removed_and_edited_alias_not_reported_but_distinct_close_cast_is(self):
        rows=[row(1,'left.jpg'),row(2.07,'edited.jpg'),row(3,'right.jpg')]
        originals=[row(2.00,'edited.jpg'),row(2.5,'removed.jpg')]
        w=g.window_for(rows,1,2.07)
        scans=[row(2.006),row(2.14),row(2.507),row(2.71),row(2.718)]
        found=g.new_casts(scans,rows,originals,rows[1],w,30)
        self.assertEqual([r['video_seconds'] for r in found],[2.14,2.71])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('tesseract'),'needs FFmpeg and Tesseract')
    def test_bounded_pass_finds_only_missing_row_with_real_decoder(self):
        cfg=t.profile(ROOT/'config.json')
        cfg.update(sample_fps=30,track_cursor=False)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            video=p/'fight.mkv'
            w,h=cfg['analysis_size']
            amounts=(9.6,7.6,5.6,3.6,1.6)
            # Keep all three cards the same: an unknown student cannot hide a genuine cost drop.
            clips=[fake([1,2,3],cost,n==0,cfg).tobytes() for n,cost in enumerate(amounts)]
            raw=b''.join(clips[0 if n<10 else 1 if n<16 else 2 if n<22 else 3 if n<28 else 4]
                         for n in range(37))
            subprocess.run([shutil.which('ffmpeg'),'-y','-loglevel','error','-f','rawvideo','-pix_fmt','rgb24',
                            '-s',f'{w}x{h}','-r','30','-i','pipe:0','-c:v','ffv1','-threads','1',str(video)],
                           input=raw,check=True)
            refs=[row(.310,'left.jpg'),row(.535,'checked.jpg'),row(.960,'right.jpg')]
            interval=g.window_for(refs,1,.535,0,1.2)
            out=p/'found.json'
            g.run(dict(source=str(video),window=asdict(interval),rows=refs,selected=refs[1],
                       cfg={k:v for k,v in cfg.items() if k!='_base'},home=str(cfg['_base'])),out)
            found=json.loads(out.read_text())
            self.assertEqual(len(found),1,[(r['video_seconds'],r['cost_before']) for r in found])
            self.assertAlmostEqual(found[0]['video_seconds'],.733,delta=.058)
            self.assertTrue(found[0]['image'])
