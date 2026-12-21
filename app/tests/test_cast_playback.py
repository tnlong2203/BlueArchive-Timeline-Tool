"""Real-time cast preview checks: a local video and the normal Tk controls."""
from pathlib import Path
import gc
import shutil
import subprocess
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from PIL import Image

from blue_archive_timeline import Workbench, put_json
from cast_playback import clip_bounds, playhead_caption, row_markers


class PreviewBounds(unittest.TestCase):
    def test_uses_row_video_time_not_battle_clock_and_clamps_start(self):
        self.assertEqual(clip_bounds(600.25,10,700),(595.25,700))
        self.assertEqual(clip_bounds(600.25,598,700),(598,700))
        self.assertEqual(clip_bounds(1.5),(0,None))
        self.assertIsNone(clip_bounds(30,10,20))
        self.assertIsNone(clip_bounds(2,10,20))
        for invalid in (None,'1:10.000',True,-1,float('nan'),float('inf')):
            self.assertIsNone(clip_bounds(invalid))


    def test_label_advances_by_video_time_not_selected_row_or_battle_clock(self):
        rows=[{'video_seconds':5.4,'battle_time':'00:00.200'},
              {'video_seconds':.2,'battle_time':'00:09.000'},
              {'video_seconds':.2}, {'video_seconds':None}]
        markers=row_markers(rows)
        self.assertEqual(playhead_caption(markers,0),'Before first cast · 0:00.000')
        self.assertEqual(playhead_caption(markers,.4),'Rows 2, 3 · 0:00.400')
        self.assertEqual(playhead_caption(markers,5.4),'Row 1 · 0:05.400')


@unittest.skipUnless(shutil.which('ffmpeg'),'requires FFmpeg')
class DesktopPlayback(unittest.TestCase):
    def setUp(self):
        gc.collect()
        try:
            self.root=tk.Tk()
        except tk.TclError:
            self.skipTest('requires a Windows desktop or an X display')
        self.addCleanup(self.destroy_root)
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)
        self.app=Workbench(self.root,self.path/'appdata')
        self.root.update()

    def destroy_root(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass  # The window-close test has already destroyed it.

    def wait_for(self,predicate,seconds=4):
        until=time.monotonic()+seconds
        while time.monotonic()<until:
            self.root.update()
            if predicate():
                return
            time.sleep(.01)
        self.fail('Timed out: '+self.app.notice.get())

    def open_fixture(self,source,*,times=(5.4,.2),start=None,end=None):
        a=self.app
        folder=self.path/'history'
        folder.mkdir()
        colors=((10,128,80),(126,28,49))
        rows=[]
        for i,(t,color) in enumerate(zip(times,colors)):
            frame=f'cast-{i}.png'
            Image.new('RGB',(96,54),color).save(folder/frame)
            rows.append(dict(video_seconds=t,student='Fixture',battle_time='00:10.000',frame=frame,
                             cost_before=3,track_cursor=False))
        put_json(folder/'timeline.json',rows)
        put_json(folder/'session.json',{
            'source':str(source),'analysis_size':[96,54],'track_cursor':False,'start':start,'end':end})
        a.open_session(folder)
        self.root.update()
        return folder,colors

    def make_video(self,duration=1.2):
        video=self.path/'source.mp4'
        subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i',
                        f'color=c=0x2950c0:s=96x54:r=20:d={duration}','-an',
                        '-c:v','libx264','-threads','1','-pix_fmt','yuv420p',str(video)],check=True)
        return video

    def test_play_preroll_pause_resume_and_stop_on_paused_selection_tab_and_escape(self):
        a=self.app
        folder,colors=self.open_fixture(self.make_video())
        self.assertEqual(a.current(),0)
        self.assertEqual(a.cast_preview_title.get(),'Cast frame')
        self.assertEqual(a.evidence.original.getpixel((0,0)),colors[0])
        self.assertIsNone(a.cast_clip)  # Selecting/opening a row never auto-plays.
        self.assertFalse(a.inspect_button.instate(['disabled']))
        a.play_cast_button.invoke()
        self.assertEqual(a.cast_preview_title.get(),'Row 2 · 0:00.400')
        self.wait_for(lambda:a.cast_clip_position is not None)
        self.assertAlmostEqual(a.cast_clip_position,.4,delta=.15)
        self.assertEqual(a.current(),0)
        self.assertIn('Row 2 · ',a.cast_preview_title.get())
        self.assertGreater(a.evidence.original.getpixel((0,0))[2],170)
        self.assertEqual(a.evidence_image.getpixel((0,0)),colors[0])
        first=a.cast_clip
        a.play_cast_button.invoke()
        self.assertTrue(first.cancelled.is_set())
        self.assertEqual(a.play_cast_button.cget('text'),'Resume preview')
        paused=a.cast_clip_next
        a.play_cast_button.invoke()
        self.assertIsNotNone(a.cast_clip)
        self.assertEqual(a.cast_clip_next,paused)
        a.play_cast_button.invoke()  # Selecting while paused still shows the new cast still.
        a.table.selection_set('1')
        self.root.update()
        self.assertIsNone(a.cast_clip)
        self.assertEqual(a.evidence.original.getpixel((0,0)),colors[1])
        self.assertEqual(a.cast_preview_title.get(),'Cast frame')
        self.assertEqual(a.play_cast_button.cget('text'),'Play preview')
        a.play_cast_button.invoke()
        self.assertEqual(a.cast_preview_title.get(),'Before first cast · 0:00.000')
        self.wait_for(lambda:a.cast_clip_position is not None and a.cast_clip_position>=.2)
        self.assertIn('Row 2 · 0:00.',a.cast_preview_title.get())
        self.assertEqual(a.current(),1)
        a.tabs.select(a.input)
        self.wait_for(lambda:a.cast_clip is None)
        self.assertEqual(a.evidence.original.getpixel((0,0)),colors[1])
        self.assertEqual(a.play_cast_button.cget('text'),'Play preview')
        a.tabs.select(a.review)
        self.root.update()
        self.assertIsNone(a.cast_clip)
        a.play_cast_button.invoke()
        self.wait_for(lambda:a.cast_clip_position is not None)
        self.assertEqual(a.cancel_cast_preview(),'break')
        self.assertIsNone(a.cast_clip)
        self.assertEqual(a.evidence.original.getpixel((0,0)),colors[1])
        self.assertFalse((folder/'timeline-edited.json').exists())

    def test_end_and_replay_restore_still_without_changing_selection(self):
        a=self.app
        _,colors=self.open_fixture(self.make_video())
        a.table.selection_set('1')
        self.root.update()
        a.play_cast_button.invoke()
        self.wait_for(lambda:a.cast_clip is None)
        self.assertIn('Preview finished',a.notice.get())
        self.assertEqual(a.current(),1)
        self.assertEqual(a.evidence.original.getpixel((0,0)),colors[1])
        self.assertFalse(a.inspect_button.instate(['disabled']))
        a.play_cast_button.invoke()
        self.assertIsNotNone(a.cast_clip)
        self.assertEqual(a.cast_clip_next,0)
        a.cancel_cast_preview()

    def test_playback_continues_past_the_old_limit_until_video_eof(self):
        a=self.app
        self.open_fixture(self.make_video(4.1),times=(.2,3.35))
        a.play_cast_button.invoke()
        self.assertIn('end of video',a.notice.get())
        self.wait_for(lambda:a.cast_clip_position is not None and a.cast_clip_position>=3.4,seconds=7)
        self.assertIn('Row 2 · ',a.cast_preview_title.get())
        self.assertEqual(a.current(),0)
        self.wait_for(lambda:a.cast_clip is None,seconds=4)
        self.assertIn('Preview finished',a.notice.get())

    def test_explicit_range_stops_even_when_the_video_has_more_frames(self):
        a=self.app
        self.open_fixture(self.make_video(2.5),times=(.65,.80),start=.5,end=1.05)
        rendered=[]
        present=a.evidence.set

        def record(image,*args):
            if a.cast_clip is not None and a.cast_clip_position is not None:
                rendered.append(a.cast_clip_position)
            return present(image,*args)

        with patch.object(a.evidence,'set',record):
            a.play_cast_button.invoke()
            self.assertEqual(a.cast_clip_next,.5)
            self.assertEqual(a.cast_clip_end,1.05)
            self.wait_for(lambda:a.cast_clip is None)
        self.assertGreater(max(rendered),.95)
        self.assertLess(max(rendered),1.05)
        self.assertIn('Preview finished',a.notice.get())

    def seek_with_mouse(self,fraction,drag_from=None):
        bar=self.app.cast_seek_bar
        self.root.update()
        x0,y=bar.coords(0)
        x1,_=bar.coords(1)
        x=round(x0+(x1-x0)*fraction)
        initial=x if drag_from is None else round(x0+(x1-x0)*drag_from)
        bar.event_generate('<Button-1>',x=initial,y=y)
        if drag_from is not None:
            bar.event_generate('<B1-Motion>',x=x,y=y)
        bar.event_generate('<ButtonRelease-1>',x=x,y=y)

    def test_seek_by_dragging_before_play_then_click_while_playing(self):
        a=self.app
        folder,_=self.open_fixture(self.make_video(4.1),times=(.6,1.8),start=.5,end=3.5)
        self.wait_for(lambda:a.cast_seek_bar.instate(['!disabled']))
        self.seek_with_mouse(2/3,drag_from=0)
        self.wait_for(lambda:a.cast_clip is None and a.cast_clip_position is not None)
        self.assertAlmostEqual(a.cast_clip_position,2.5,delta=.08)
        self.assertTrue(a.cast_preview_title.get().startswith('Row 2'))
        self.assertIn('playing',a.table.item('1','tags'))
        self.assertNotIn('playing',a.table.item('0','tags'))
        self.assertEqual(a.current(),0)
        self.assertEqual(a.play_cast_button.cget('text'),'Resume preview')
        a.play_cast_button.invoke()
        self.wait_for(lambda:a.cast_clip_position>2.53)
        prev=a.cast_clip
        self.seek_with_mouse(.10)
        self.wait_for(lambda:a.cast_clip is not prev and .72<=a.cast_clip_position<1.2)
        self.assertTrue(prev.cancelled.is_set())
        self.assertTrue(a.cast_preview_title.get().startswith('Row 1'))
        self.assertEqual(a.play_cast_button.cget('text'),'Pause preview')
        self.assertFalse((folder/'timeline-edited.json').exists())

    def test_whole_video_takes_seek_end_from_source_duration(self):
        a=self.app
        self.open_fixture(self.make_video(4.1),times=(.2,3.5))
        self.wait_for(lambda:a.cast_seek_bar.instate(['!disabled']))
        self.assertEqual(a.cast_seek_bounds(),(0,4.1))
        self.seek_with_mouse(1)
        self.wait_for(lambda:a.cast_clip is None and a.cast_clip_position is not None)
        self.assertGreater(a.cast_clip_position,4)
        self.assertTrue(a.cast_preview_title.get().startswith('Row 2'))
        self.assertEqual(a.play_cast_button.cget('text'),'Resume preview')

    def test_playhead_scrolls_without_selecting_or_discarding_an_edit(self):
        a=self.app
        self.open_fixture(self.make_video(),times=(.2,.4))
        for i in range(2,100):
            a.table.insert('','end',iid=str(i),tags=('missing',),values=(i,))
        self.root.update()
        self.assertFalse(a.table.bbox('99'))
        a.review_vars['manual_note'].set('Unsaved test note')
        a.highlight_playing_rows((100,))
        self.root.update()
        self.assertTrue(a.table.bbox('99'))
        self.assertEqual(a.table.item('99','tags'),('playing','missing'))
        self.assertEqual(a.current(),0)
        self.assertEqual(a.review_vars['manual_note'].get(),'Unsaved test note')
        a.highlight_playing_rows((2,))
        self.assertEqual(a.table.item('99','tags'),('missing',))
        self.assertIn('playing',a.table.item('1','tags'))
        a.stop_cast_preview()
        self.assertNotIn('playing',a.table.item('1','tags'))
        self.assertEqual(a.current(),0)

    def test_selecting_a_row_during_playback_seeks_exactly_and_keeps_playing(self):
        a=self.app
        self.open_fixture(self.make_video(4.1),times=(.2,2.5))
        a.play_cast_button.invoke()
        self.wait_for(lambda:a.cast_clip_position is not None)
        first=a.cast_clip
        a.table.selection_set('1')
        self.root.update()
        self.assertTrue(first.cancelled.is_set())
        self.assertIsNotNone(a.cast_clip)
        self.assertIsNot(first,a.cast_clip)
        self.assertEqual(a.current(),1)
        self.assertEqual(a.cast_clip_next,2.5)
        self.assertEqual(a.play_cast_button.cget('text'),'Pause preview')
        self.wait_for(lambda:a.cast_clip_position is not None and a.cast_clip_position>=2.55)
        self.assertIn('playing',a.table.item('1','tags'))
        a.cancel_cast_preview()

    def test_closing_window_cancels_active_decoder(self):
        a=self.app
        self.open_fixture(self.make_video())
        a.play_cast_button.invoke()
        self.wait_for(lambda:a.cast_clip_position is not None)
        worker=a.cast_clip
        a.close()
        self.assertTrue(worker.cancelled.is_set())
        self.assertIsNone(a.cast_clip)
        worker._thread.join(timeout=2)
        self.assertFalse(worker._thread.is_alive())

    def test_missing_remote_source_keeps_saved_image_and_does_not_import(self):
        a=self.app
        _,colors=self.open_fixture('https://example.invalid/source')
        with patch('blue_archive_timeline.engine.resolve_video') as resolve:
            a.play_cast_button.invoke()
        resolve.assert_not_called()
        self.assertIsNone(a.cast_clip)
        self.assertEqual(a.evidence.original.getpixel((0,0)),colors[0])
        self.assertIn('Link a local copy',a.notice.get())
        self.assertFalse(a.inspect_button.instate(['disabled']))
