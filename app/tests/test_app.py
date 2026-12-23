from pathlib import Path
import gc
import json
import csv
import os
import shutil
import sys
import subprocess
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from blue_archive_timeline import Workbench, validate_row, DEMO, read_json, put_json, new_profile, portrait_record
from test_timeline import fake, pointer, t, ROOT
from PIL import Image
from jobs import ScanCancelled, ScanProcess

class InputValidation(unittest.TestCase):
    def test_upgrade_removes_only_legacy_managed_portrait_files(self):
        with tempfile.TemporaryDirectory() as directory:
            home=Path(directory)
            profile=new_profile(home)
            cfg=read_json(profile)
            old=home/'templates'/'portrait-abcdef123456.png'
            cursor=home/'templates'/'cursor-abcdef123456.png'
            custom=home/'templates'/'portrait-family.png'
            old.parent.mkdir()
            for p in (old,cursor,custom):
                p.write_bytes(b'fixture')
            cfg['skills']=[{'student':'Fixture','template':str(old)}]
            cfg['cursor']['template']=str(cursor)
            put_json(profile,cfg)
            new_profile(home)
            self.assertFalse(old.exists())
            self.assertTrue(cursor.exists())
            self.assertTrue(custom.exists())
            self.assertEqual(read_json(profile)['skills'],[])
            self.assertEqual(read_json(profile)['cursor']['template'],str(cursor))

    def test_coordinate_validation_and_countdown(self):
        row=validate_row(dict(video_seconds='0:30.125',battle_time='01:50.333',cost_before='3.25',
                              cursor='(1919, 1079)'),(1920,1080))
        self.assertEqual(row['video_seconds'],30.125)
        self.assertEqual(row['battle_seconds'],110.333)
        self.assertEqual(row['cost_before'],3.25)
        self.assertEqual(row['cursor_x'],1919)
        for invalid in ({'cursor':'(1920, 3)'},{'cursor':'(2,)'},
                        {'battle_time':'10:62.123'},{'cost_before':'nan'}):
            with self.assertRaises(ValueError):
                validate_row(invalid,(1920,1080))

class DesktopSmoke(unittest.TestCase):
    def setUp(self):
        # Dispose of previous Tk objects on the Tk thread, not during a worker
        # thread's automatic GC while multiple test windows are opened in a run.
        gc.collect()
        try:
            self.root=tk.Tk()
        except tk.TclError:
            self.skipTest('requires Windows desktop or an X display')
        self.addCleanup(self.root.destroy)
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)
        self.app=Workbench(self.root,self.path/'appdata')
        self.root.update()

    def test_version_is_read_only_and_refresh_checks_even_when_update_is_known(self):
        from blue_archive_timeline import APP_VERSION, UPDATE_INTERVAL_MS
        from app_updates import Release
        a=self.app
        self.assertEqual(a.version_label.winfo_class(),'TLabel')
        self.assertEqual(a.version_label.cget('text'),'v'+APP_VERSION)
        self.assertGreater(a.refresh_update_button.winfo_rootx(),a.version_label.winfo_rootx())
        self.assertEqual(a.update_dot.winfo_manager(),'')
        release=Release('1.0.99','https://github.com/fixture','digest',123)
        a.receive_update_check(release,True)
        self.assertEqual(a.update_dot.winfo_manager(),'place')
        self.assertEqual(a.version_label.cget('text'),'v'+APP_VERSION)
        a.receive_update_check(None,False)
        self.assertEqual(a.update_dot.winfo_manager(),'place')
        a.update_root=self.path
        with patch.object(a,'check_app_update') as check, patch.object(a,'offer_app_update') as offer:
            a.refresh_update_button.invoke()
            check.assert_called_once_with(manual=True)
            offer.assert_not_called()
            a.manual_update_check=True
            a.receive_update_check(release,True)
            offer.assert_called_once_with()
        a.receive_update_check(None,True)
        self.assertEqual(a.update_dot.winfo_manager(),'')
        with patch.object(a,'check_app_update') as check, patch.object(self.root,'after',return_value=None) as schedule:
            a.scheduled_update_check()
            check.assert_called_once_with()
            schedule.assert_called_once_with(UPDATE_INTERVAL_MS,a.scheduled_update_check)

    def test_sessions_default_to_the_launcher_folder_and_custom_paths_survive(self):
        from blue_archive_timeline import session_output_override
        a=self.app
        self.assertEqual(a.default_output,ROOT.parent/'Timeline Sessions')
        self.assertEqual(a.output.get(),str(a.default_output))
        a.store_settings()
        self.assertIsNone(read_json(a.settings_path)['session_output'])
        existing=Path.home()/'Documents'/'Blue Archive Timelines'
        self.assertIsNone(session_output_override({'output':str(existing)}))
        custom=str(self.path/'my sessions')
        self.assertEqual(session_output_override({'output':custom}),custom)
        a.output.set(custom)
        a.store_settings()
        self.assertEqual(session_output_override(read_json(a.settings_path)),custom)
        self.assertEqual(session_output_override({'session_output':str(existing)}),str(existing))

    def test_auto_calibration_preview_can_cancel_or_apply_only_detected_fields(self):
        a=self.app
        a.tabs.select(a.cal)
        frame=Image.new("RGB", (1057,596))
        a.set_cal_frame(frame,False,"preview.mp4",30)
        before=a.config_path.read_bytes()
        groups={"Battle clock":{"timer_roi":[901,22,85,21]}}
        def choose(label):
            def walk(parent):
                for child in parent.winfo_children():
                    if child.winfo_class()=="TButton" and child.cget("text")==label:
                        return child
                    found=walk(child)
                    if found is not None:
                        return found
            button=walk(self.root)
            self.assertIsNotNone(button)
            button.invoke()
        a.show_auto_calibration(frame,groups)
        self.assertEqual(a.config_path.read_bytes(),before)
        choose("Cancel")
        self.assertEqual(a.config_path.read_bytes(),before)
        a.show_auto_calibration(frame,groups)
        choose("Apply selected")
        old=json.loads(before)
        new=read_json(a.config_path)
        self.assertEqual(new["timer_roi"],[901,22,85,21])
        for key in ("cost_bar_roi","portrait_rois","viewport","cursor","output_size"):
            self.assertEqual(new[key],old[key])

    def test_compact_controls_keep_cursor_setup_cost_retry_and_range_fields(self):
        a=self.app
        def all_buttons(widget):
            if widget.winfo_class()=='TButton':
                yield widget.cget('text')
            for child in widget.winfo_children():
                yield from all_buttons(child)
        labels=set(all_buttons(self.root))
        for removed in ('Pick coordinate','Find cursors','Set as start','Set as end','Open demo','Check setup'):
            self.assertNotIn(removed,labels)
        self.assertTrue({'Analyze video','Open saved session…','Save row','Inspect frames…'}<=labels)
        self.assertNotIn('Set up cursor…',labels)
        self.assertNotIn('Fill missing costs…',labels)
        actions={a.row_actions_menu.entrycget(i,'label') for i in range(a.row_actions_menu.index('end')+1)
                 if a.row_actions_menu.type(i)=='command'}
        self.assertTrue({'Set up cursor…','Fill missing costs…','Remove selected row','Undo removal'}<=actions)
        exports={a.export_menu.entrycget(i,'label') for i in range(a.export_menu.index('end')+1)}
        self.assertEqual(exports,{'CSV spreadsheet…','Plain text…'})
        self.assertEqual([a.tabs.tab(i,'text') for i in a.tabs.tabs()],['Video','Timeline','Calibrate'])
        self.assertFalse(a.log_visible)
        a.log_toggle.invoke()
        self.assertTrue(a.log_visible)
        a.log_toggle.invoke()
        self.assertFalse(a.log_visible)
        self.assertFalse(a.stop.winfo_manager())
        a.start.set('0:33')
        a.end.set('4:20')
        self.assertEqual((a.start.get(),a.end.get()),('0:33','4:20'))
        self.assertIsNone(a.evidence.pick)

    def test_next_to_review_wraps_and_protects_unsaved_edits(self):
        a=self.app
        folder=self.path/'review-nav'
        folder.mkdir()
        rows=[dict(video_seconds=n,battle_time='00:15.000',student='Hina',
                   cost_before=4,track_cursor=False) for n in (1,2,3,4)]
        rows[1]['student']=''
        rows[3]['time_unclear']=True
        put_json(folder/'timeline.json',rows)
        a.open_session(folder)
        a.refresh_rows(0,False)
        self.root.update()
        a.next_issue.invoke()
        self.assertEqual(a.current(),1)
        a.review_vars['student'].set('Unsaved')
        with patch('blue_archive_timeline.messagebox.askyesno',return_value=False):
            a.next_issue.invoke()
        self.assertEqual(a.current(),1)
        self.assertEqual(a.review_vars['student'].get(),'Unsaved')
        with patch('blue_archive_timeline.messagebox.askyesno',return_value=True):
            a.next_issue.invoke()
        self.assertEqual(a.current(),3)
        a.next_issue.invoke()
        self.assertEqual(a.current(),1)
        self.assertEqual(read_json(folder/'timeline.json'),rows)

    def test_sidebar_preview_and_editor_fit_compact_window(self):
        a=self.app
        folder=self.path/'compact-view'
        folder.mkdir()
        Image.new('RGB',(1057,596),'navy').save(folder/'cast.jpg')
        row=dict(video_seconds=60.25,battle_time='02:29.500',cost_before=2.17,
                 track_cursor=True,portrait_certain=True,portrait_slot=2,frame='cast.jpg',
                 confirmation_video_seconds=60.267,timing_source='queued_at_resume',card_cost=2)
        put_json(folder/'timeline.json',[row])
        a.open_session(folder)
        self.root.geometry('920x650')
        self.root.update()
        self.assertGreaterEqual(a.evidence.winfo_height(),60)
        self.assertLessEqual(a.save_button.winfo_rooty()+a.save_button.winfo_height(),a.review.winfo_rooty()+a.review.winfo_height())
        self.assertFalse(a.inspect_button.instate(['disabled']))

    def test_readable_paid_card_price_is_separate_from_meter_balance(self):
        a=self.app
        a.rows=[dict(student='Fixture',video_seconds=125.35,battle_time='01:47.000',
                     cost_before=10.0,card_cost=4,track_cursor=False)]
        a.refresh_rows(0)
        a.sync_review()
        self.assertIn('Card price: 4',a.missing_hint.get())
        self.assertEqual(a.review_vars['cost_before'].get(),'10.0')

    def test_fresh_naming_offers_each_redraw_group_once_and_never_trains_paid(self):
        a=self.app
        folder=self.path/'redraw-wizard'; folder.mkdir()
        for name in ('paid','redraw1','redraw2','redraw3','other1','other2'):
            Image.new('RGB',(1057,596),'gray').save(folder/(name+'.png'))
        rows=[dict(video_seconds=1,student='Paid',frame='paid.png',student_confirmed=False)]
        for n, name in enumerate(('redraw1','redraw2','redraw3','other1','other2'),2):
            rows.append(dict(video_seconds=n,student='Paid',frame=name+'.png',
                             before_frame=name+'.png',redraw_used=1,
                             redraw_parent_frame='parent-'+str(n) if n<5 else 'different-parent',
                             portrait_slot=0))
        put_json(folder/'timeline.json',rows)
        # Real modal controls, controlled icon features to test all queue paths.
        def feature(row):
            return 'one' if row['frame'].startswith('redraw') else 'two'
        with patch.object(a,'redraw_feature',side_effect=feature), patch.object(
                a,'redraw_matches',side_effect=lambda l,r:l==r), patch.object(
                a,'verify_prompt_slot',side_effect=lambda r:r['frame']=='paid.png'):
            # Fresh scan may write edited JSON during validation before the
            # wizard starts. That is not a saved-session reopen.
            a.open_session(folder,prompt=True)
            self.assertTrue((folder/'timeline-edited.json').exists())
            self.root.update()
            self.assertTrue(a.pending_table)
            self.assertIsNone(a.naming)
            first=a.redraw_naming
            self.assertIsNotNone(first)
            from tkinter import ttk
            def find(win,type,text=None):
                queue=list(win.winfo_children())
                while queue:
                    w=queue.pop(0)
                    if isinstance(w,type) and (text is None or w.cget('text')==text):
                        return w
                    queue.extend(w.winfo_children())
                self.fail(f'No control {text}')
            find(first,ttk.Combobox).set('Redraw alias')
            find(first,ttk.Button,'Save name').invoke()
            self.root.update()
            self.assertFalse(first.winfo_exists())
            self.assertEqual([row.get('redraw_icon_name') for row in a.rows],[None]+['Redraw alias']*3+[None]*2)
            self.assertEqual(a.roster_names(),[])
            self.assertEqual(a.rows[0]['student'],'Paid')
            second=a.redraw_naming
            find(second,ttk.Button,'Skip').invoke()
            self.root.update()
            self.assertFalse(a.pending_table)
            self.assertIsNone(a.redraw_naming)
            self.assertTrue((folder/'timeline.csv').exists())
            a.open_session(folder)
            self.assertIsNone(a.redraw_naming)
            self.assertEqual(a.rows[1]['redraw_icon_name'],'Redraw alias')
            a.refresh_rows(4)
            manual=a.name_redraw_icon(4)
            self.assertIsNotNone(manual)
            find(manual,ttk.Button,'Cancel').invoke()
            self.assertIsNone(a.redraw_naming)

    def test_fresh_session_without_usable_redraw_does_not_prompt(self):
        a=self.app
        folder=self.path/'redraw-unusable'; folder.mkdir()
        put_json(folder/'timeline.json',[
            dict(video_seconds=1,student='Paid',frame='paid.png'),
            dict(video_seconds=2,student='Paid',frame='hidden.png',redraw_used=1,portrait_slot=0),
        ])
        a.open_session(folder,prompt=True)
        self.assertIsNone(a.redraw_naming)
        self.assertFalse(a.pending_table)
        self.assertTrue((folder/'timeline.csv').exists())

    def test_open_demo_calibrate_edit_export_and_reopen(self):
        a=self.app
        a.open_session(DEMO,True)
        self.root.update()
        self.assertEqual(len(a.table.get_children()),3)
        self.assertEqual(a.review_vars['student'].get(),'Demo student A')
        b=self.path/'session'
        shutil.copytree(DEMO,b)
        a.open_session(b)
        self.root.update()
        a.review_vars['student'].set('Verified fixture')
        a.review_vars['cost_before'].set('5.75')
        a.review_vars['manual_note'].set('  Wait for the shield  ')
        self.assertIsNotNone(a.evidence_image)
        a.review_vars['cursor'].set(str((t.scale_pixel(529,1057,1920),t.scale_pixel(298,596,1080))))
        a.timing_flag.set(True)
        a.save_row()
        self.root.update()
        a.open_session(b)
        self.root.update()
        self.assertEqual(a.review_vars['student'].get(),'Verified fixture')
        self.assertEqual(a.review_vars['manual_note'].get(),'Wait for the shield')
        csvout=self.path/'rows.csv'
        a.export_to(csvout)
        with csvout.open(encoding='utf-8-sig') as f:
            reader=csv.DictReader(f)
            self.assertEqual(list(reader.fieldnames),t.CSV_HEADERS)
            row=next(reader)
            self.assertEqual(row['Cost before cast'],'5.75')
            self.assertNotIn('Card',row)
            self.assertEqual(row['Notes'],'Time unclear; Wait for the shield')
            self.assertEqual(row['Cursor'],str((t.scale_pixel(529,1057,1920),t.scale_pixel(298,596,1080))))
            self.assertEqual(next(reader)['Notes'],'')
        cfg=t.profile(ROOT/'config.json')
        im=fake([1,2,3],5.6,True,cfg)
        a.set_cal_frame(im,False,'fixture',0)
        a.selection.set('Battle clock')
        a.cal_select((903,19,86,21))
        self.assertEqual(read_json(a.config_path)['timer_roi'],[903,19,86,21])
        a.selection.set('Cursor template')
        a.cal_select((610,290,19,22))
        a.cal_select((612,292,1,1))
        self.assertEqual(read_json(a.config_path)['cursor']['hotspot'],[2,2])
        with patch('blue_archive_timeline.simpledialog.askinteger',return_value=2), patch('blue_archive_timeline.simpledialog.askstring',return_value='Fixture student'):
            a.label_card()
        self.assertEqual(len(a.roster.get_children()),1)
        self.assertEqual(a.cfg['skills'][0]['student'],'Fixture student')
        self.assertEqual(read_json(a.config_path)['skills'],[])

    def test_timeline_click_opens_zoomable_frame_viewer_with_keyboard_navigation(self):
        a=self.app
        folder=self.path/'frame-viewer'
        folder.mkdir()
        evidence=[]
        for offset in range(-3,4):
            name=f'cast_{offset:+d}.png'
            Image.new('RGB',(640,360),(40+offset*7,82,130)).save(folder/name)
            evidence.append(dict(offset=offset,video_seconds=round(12+offset/30,3),frame=name))
        put_json(folder/'timeline.json',[dict(video_seconds=12,battle_time='02:32.500',cost_before=6.5,
                                               frame='cast_+0.png',before_frame='cast_-1.png',nearby_frames=evidence,
                                               student='Fixture student',track_cursor=False)])
        a.open_session(folder)
        self.root.update()
        x,y,w,h=a.evidence.bounds
        a.evidence.event_generate('<Button-1>',x=x+w//2,y=y+h//2)
        self.root.update()
        viewer=a.frame_viewer
        self.assertIsNotNone(viewer)
        self.assertEqual(len(viewer.frames),7)
        self.assertEqual(viewer.index,3)
        self.assertIn('Cast frame · 0:12.000',viewer.position.get())
        self.assertIsNone(viewer.win.grab_current())
        viewer.canvas.focus_force()
        self.root.update()
        x,y,w,h=viewer.canvas.bounds
        viewer.canvas.event_generate('<MouseWheel>',x=x+w//2,y=y+h//2,state=4,delta=120)
        self.root.update()
        z=viewer.canvas.zoom
        self.assertGreater(z,1)
        for _ in range(4):
            viewer.canvas.event_generate('<KeyPress-Left>')
            self.root.update()
        self.assertEqual(viewer.index,0)
        self.assertIn('3 frames before',viewer.position.get())
        self.assertEqual(viewer.canvas.zoom,z)
        self.assertTrue(viewer.prev.instate(['disabled']))
        for _ in range(7):
            viewer.canvas.event_generate('<KeyPress-Right>')
            self.root.update()
        self.assertEqual(viewer.index,6)
        self.assertIn('3 frames after',viewer.position.get())
        self.assertTrue(viewer.next.instate(['disabled']))
        self.assertEqual(a.review_vars['cost_before'].get(),'6.5')
        viewer.canvas.event_generate('<KeyPress-Escape>')
        self.root.update()
        self.assertIsNone(a.frame_viewer)

    def test_older_session_viewer_only_uses_its_saved_evidence(self):
        a=self.app
        folder=self.path/'legacy-viewer'
        shutil.copytree(DEMO,folder)
        a.open_session(folder,demo=True)
        self.root.update()
        a.open_frame_viewer()
        viewer=a.frame_viewer
        self.assertIsNotNone(viewer)
        self.assertEqual([offset for offset,_,_ in viewer.frames],[-1,0])
        self.assertEqual(viewer.index,1)
        self.assertTrue(viewer.next.instate(['disabled']))
        viewer.close()

    @unittest.skipUnless(shutil.which('ffmpeg'),'requires FFmpeg')
    def test_viewer_walks_past_saved_frames_in_both_directions_without_rescanning(self):
        a=self.app
        folder=self.path/'extended'
        folder.mkdir()
        video=self.path/'original.mkv'
        # Each source frame has a unique brightness, so this also detects incorrect seeks.
        raw=b''.join(bytes((10+n*5,25,45))*(64*36) for n in range(40))
        subprocess.run([shutil.which('ffmpeg'),'-y','-loglevel','error','-f','rawvideo',
                        '-pixel_format','rgb24','-video_size','64x36','-framerate','20',
                        '-i','pipe:0','-c:v','ffv1','-threads','1',str(video)],input=raw,check=True)
        cast=18
        evidence=[]
        for offset in range(-3,4):
            name=f'frame-{offset}.png'
            Image.new('RGB',(64,36),(10+(cast+offset)*5,25,45)).save(folder/name)
            evidence.append(dict(offset=offset,video_seconds=(cast+offset)/20,frame=name))
        original=dict(video_seconds=.9,frame='frame-0.png',nearby_frames=evidence,
                      student='Fixture',cost_before=4.6,track_cursor=False)
        put_json(folder/'timeline.json',[original])
        put_json(folder/'timeline-edited.json',[dict(original,video_seconds=1.25)])
        put_json(folder/'session.json',dict(source=str(video),analysis_size=[64,36],
                                            sample_fps=20,viewport=[0,0,1,1],start=.75,end=1.1))
        saved=sorted(folder.iterdir())
        a.open_session(folder)
        self.root.update()
        a.open_frame_viewer()
        self.root.update()
        viewer=a.frame_viewer
        viewer.canvas.zoom=2

        def settle():
            deadline=time.monotonic()+4
            while viewer.inflight is not None and time.monotonic()<deadline:
                time.sleep(.01)
                self.root.update()
            self.assertIsNone(viewer.inflight)

        def advance(sign):
            viewer.step(sign)
            settle()

        viewer.back10.invoke()
        settle()
        self.assertEqual(viewer.offset,-10)
        viewer.back10.invoke()
        settle()
        self.assertEqual(viewer.offset,-18)
        self.assertTrue(viewer.back10.instate(['disabled']))
        viewer.back_to_cast()
        viewer.forward10.invoke()
        settle()
        self.assertEqual(viewer.offset,10)
        viewer.forward10.invoke()
        settle()
        self.assertEqual(viewer.offset,20)
        viewer.forward10.invoke()
        settle()
        self.assertEqual(viewer.offset,21)
        self.assertTrue(viewer.forward10.instate(['disabled']))
        viewer.back_to_cast()
        viewer.canvas.focus_force()
        self.root.update()
        viewer.canvas.event_generate('<KeyPress-Right>',state=1)
        settle()
        self.assertEqual(viewer.offset,10)
        viewer.back_to_cast()

        for i in range(1,cast+1):
            advance(-1)
            self.assertEqual(viewer.offset,-i)
            self.assertEqual(viewer.canvas.original.getpixel((0,0)),(10+(cast-i)*5,25,45))
        self.assertTrue(viewer.prev.instate(['disabled']))
        self.assertIn('0:00.000',viewer.position.get())
        viewer.back_to_cast()
        self.assertEqual(viewer.offset,0)
        for i in range(1,40-cast):
            advance(1)
            self.assertEqual(viewer.offset,i)
            self.assertEqual(viewer.canvas.original.getpixel((0,0)),(10+(cast+i)*5,25,45))
        advance(1)  # The first explicit attempt past EOF disables forward navigation.
        self.assertTrue(viewer.next.instate(['disabled']))
        self.assertEqual(viewer.offset,39-cast)
        self.assertEqual(viewer.canvas.zoom,2)
        self.assertEqual(a.review_vars['video_seconds'].get(),'0:01.250')
        self.assertEqual(sorted(folder.iterdir()),saved)
        self.assertLessEqual(len(viewer.cache),viewer.CACHE)
        viewer.back_to_cast()
        self.assertIn('Cast frame · 0:00.900',viewer.position.get())

    def test_viewer_can_relink_original_when_saved_session_has_no_source(self):
        a=self.app
        folder=self.path/'missing-source'
        shutil.copytree(DEMO,folder)
        a.open_session(folder,demo=True)
        self.root.update()
        a.open_frame_viewer()
        viewer=a.frame_viewer
        self.assertIsNone(viewer.path)
        self.assertTrue(viewer.next.instate(['disabled']))
        original=self.path/'moved.mp4'
        original.touch()
        with patch('blue_archive_timeline.filedialog.askopenfilename',return_value=str(original)):
            viewer.choose_video()
        self.assertEqual(viewer.path,str(original))
        self.assertFalse(viewer.next.instate(['disabled']))
        viewer.close()
        a.open_frame_viewer()
        self.assertEqual(a.frame_viewer.path,str(original))

    def test_remove_false_cast_can_undo_and_exclude_from_both_exports(self):
        a=self.app
        folder=self.path/'remove'
        folder.mkdir()
        original=[
            dict(video_seconds=595.767,battle_time='09:08.100',cost_before=9.4,student='Hina'),
            dict(video_seconds=600,battle_time='09:02.123',cost_before=0.5,student='Wrong cast'),
            dict(video_seconds=607.2,battle_time='08:55.099',cost_before=10.5,student='Asuna')]
        put_json(folder/'timeline.json',original)
        a.open_session(folder)
        a.refresh_rows(1,False)
        self.root.update()
        self.assertFalse(a.remove_button.instate(['disabled']))
        with patch('blue_archive_timeline.messagebox.askyesno',return_value=True):
            a.remove_button.invoke()
        self.assertEqual(read_json(folder/'timeline.json'),original)
        self.assertEqual([r['student'] for r in read_json(folder/'timeline-edited.json')],['Hina','Asuna'])
        self.assertEqual(a.current(),1)
        self.assertEqual(a.review_vars['student'].get(),'Asuna')
        a.export_to(self.path/'checked.csv')
        self.assertNotIn('Wrong cast',(self.path/'checked.csv').read_text(encoding='utf-8-sig'))
        outfile=self.path/'checked.txt'

        def pick_columns_and_save():
            win=next(w for w in self.root.winfo_children() if isinstance(w,tk.Toplevel))
            panel=win.winfo_children()[0]
            for widget in panel.winfo_children():
                if widget.winfo_class()=='TCheckbutton' and widget.cget('text') in ('Student','Cursor (X, Y)','Notes'):
                    widget.invoke()
            buttons=panel.winfo_children()[-1]
            next(w for w in buttons.winfo_children() if w.cget('text')=='Save text…').invoke()

        with patch('blue_archive_timeline.filedialog.asksaveasfilename',return_value=str(outfile)):
            a.export_text_dialog()
            self.root.after_idle(pick_columns_and_save)
            self.root.update()
        self.assertEqual(outfile.read_text(encoding='utf-8'),
                         '09:55.767  09:08.100   9.40\n10:07.200  08:55.099  10.50\n')
        a.undo_remove.invoke()
        self.assertEqual([r['student'] for r in read_json(folder/'timeline-edited.json')],
                         ['Hina','Wrong cast','Asuna'])
        self.assertTrue(a.undo_remove.instate(['disabled']))
        with patch('blue_archive_timeline.messagebox.askyesno',return_value=True):
            a.remove_button.invoke()
        a.open_session(folder)
        self.assertEqual([r['student'] for r in a.rows],['Hina','Asuna'])

    def test_check_row_uses_only_the_selection_and_keeps_unsaved_edits(self):
        a=self.app
        folder=self.path/'row-check'
        folder.mkdir()
        rows=[dict(video_seconds=12,battle_time='02:54.123',student='Hina',cost_before=6.4),
              dict(video_seconds=15,battle_time='02:52.123',student='',cost_before=None)]
        put_json(folder/'timeline.json',rows)
        put_json(folder/'session.json',{'track_cursor':False})
        a.open_session(folder)
        a.refresh_rows(1,False)
        self.root.update()
        a.review_vars['student'].set('Unsaved')
        a.review_vars['cost_before'].set('9.40')
        with patch('blue_archive_timeline.row_check.compare',return_value=(
                {'Cost before cast':('9.40','6.10','Check')},[])) as work:
            self.assertFalse(a.check_selected.instate(['disabled']))
            a.check_selected.invoke()
            deadline=time.monotonic()+4
            while a.busy and time.monotonic()<deadline:
                self.root.update()
                time.sleep(.025)
            self.assertFalse(a.busy)
            self.assertEqual(work.call_args.args[2],1)
            self.assertEqual(work.call_args.args[3]['student'],'Unsaved')
            self.assertEqual(work.call_args.args[3]['cost_before'],9.4)
        self.assertEqual(a.current(),1)
        self.assertEqual(a.row_check_window.title(),'Check row')
        self.assertEqual(a.review_vars['student'].get(),'Unsaved')
        self.assertEqual(read_json(folder/'timeline.json'),rows)
        self.assertFalse((folder/'timeline-edited.json').exists())

    def test_check_row_shows_gap_results_separately_without_adding_rows(self):
        a=self.app
        folder=self.path/'row-gap'
        folder.mkdir()
        source=self.path/'recording.mkv'
        source.touch()
        rows=[dict(video_seconds=12,battle_time='02:54.123',student='Hina',cost_before=6.4),
              dict(video_seconds=15,battle_time='02:52.123',student='Asuna',cost_before=4.8),
              dict(video_seconds=19,battle_time='02:50.123',student='Maki',cost_before=6.5)]
        put_json(folder/'timeline.json',rows)
        put_json(folder/'session.json',{'track_cursor':False,'source':str(source),'start':10,'end':25})
        a.open_session(folder)
        a.refresh_rows(1,False)
        self.root.update()
        snapshot=[]
        def fake_run(job,cmd,log):
            snapshot.append(read_json(cmd[-2]))
            put_json(cmd[-1],[dict(video_seconds=17,battle_time='02:51.123',cost_before=6.0)])
        with patch('blue_archive_timeline.row_check.compare',return_value=(
                {'Cost before cast':('4.80','4.80','Agrees')},[])), \
             patch('blue_archive_timeline.ScanProcess.run',autospec=True,side_effect=fake_run):
            a.check_selected.invoke()
            deadline=time.monotonic()+4
            while a.busy and time.monotonic()<deadline:
                self.root.update()
                time.sleep(.02)
        self.assertFalse(a.busy)
        self.assertEqual(snapshot[0]['window']['start'],12)
        self.assertEqual(snapshot[0]['window']['end'],19)
        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)
        widgets=list(descendants(a.row_check_window))
        table=next(w for w in widgets if w.winfo_class()=='Treeview')
        self.assertEqual(table.item('0','values'),('0:17.000','02:51.123','6.00'))
        headings=[w.cget('text') for w in widgets if w.winfo_class()=='TLabel']
        self.assertIn('This row: 2 · 0:15.000',headings)
        self.assertIn('Possible missed casts',headings)
        self.assertEqual(read_json(folder/'timeline.json'),rows)
        self.assertFalse((folder/'timeline-edited.json').exists())

    def test_name_students_recovers_blank_slot_in_saved_session_without_touching_names(self):
        a=self.app
        folder=self.path/'student-recovery'
        folder.mkdir()
        cfg=t.profile(ROOT/'config.json')
        fake([1,2,3],5.6,True,cfg).save(folder/'before.png')
        fake([1,4,3],3.6,False,cfg).save(folder/'cast.png')
        rows=[
            dict(video_seconds=11,student='Already named',portrait_slot=None,portrait_certain=False,
                 before_frame='before.png',nearby_frames=[{'offset':0,'frame':'cast.png'}]),
            dict(video_seconds=12,student='',portrait_slot=None,portrait_certain=False,before_frame='before.png',
                 frame='cast.png',nearby_frames=[{'offset':0,'frame':'cast.png'}])]
        put_json(folder/'timeline.json',rows)
        a.open_session(folder)
        a.refresh_rows(1,False)
        self.root.update()
        with patch('blue_archive_timeline.row_check.departure_from_frames',return_value=1) as retry, \
             patch('blue_archive_timeline.engine.review_frames',side_effect=AssertionError('unexpected video decode')):
            a.name_students()
            deadline=time.monotonic()+5
            while a.busy and time.monotonic()<deadline:
                self.root.update()
                time.sleep(.02)
        retry.assert_called_once()
        saved=read_json(folder/'timeline-edited.json')
        self.assertEqual(saved[0]['student'],'Already named')
        self.assertIsNone(saved[0]['portrait_slot'])
        self.assertEqual(saved[1]['portrait_slot'],1)
        self.assertTrue(saved[1]['portrait_certain'])
        self.assertFalse(saved[1]['student'])
        self.assertIsNotNone(a.naming)
        self.assertEqual(a.naming.detected_slot,1)
        a.naming.close()

    def test_calibration_ctrl_scroll_keeps_source_coordinates(self):
        from types import SimpleNamespace
        a=self.app
        a.tabs.select(a.cal)
        cfg=t.profile(ROOT/'config.json')
        a.set_cal_frame(fake([1,2,3],5.6,True,cfg),False,'',0)
        self.root.update()
        preview=a.preview
        x,y,w,h=preview.bounds
        px,py=round(x+w*.78),round(y+h*.73)
        point=preview.source_point((px,py))
        preview.event_generate('<MouseWheel>',x=px,y=py,state=4,delta=120)
        self.root.update()
        self.assertGreater(preview.zoom,1)
        shifted=preview.source_point((px,py))
        self.assertLessEqual(max(abs(i-j) for i,j in zip(point,shifted)),3)
        a.render_cal()
        self.assertGreater(preview.zoom,1)
        # Source-pixel mapping on the zoomed canvas still agrees with its rendered bounds.
        x,y,w,h=preview.bounds
        iw,ih=preview.original.size
        p=(round(x+.64*w),round(y+.58*h))
        got=preview.source_point(p)
        self.assertLessEqual(max(abs(got[0]-.64*iw),abs(got[1]-.58*ih)),3)
        preview.wheel(SimpleNamespace(x=px,y=py,num=5,delta=0))
        self.assertEqual(preview.zoom,1)
        self.assertEqual(validate_row({'cost_before':'10.50'},(1920,1080))['cost_before'],10.5)
        with self.assertRaises(ValueError):
            validate_row({'cost_before':'11.1'},(1920,1080))

    def test_cursor_opt_out_and_completed_edits_use_normal_style(self):
        a=self.app
        folder=self.path/'no-cursor'
        folder.mkdir()
        row=dict(video_seconds=12,student='',battle_time='02:54.550',cost_before=None,status='review')
        put_json(folder/'timeline.json',[row,{**row,'student':'Known','cost_before':0}])
        put_json(folder/'session.json',{'track_cursor':False})
        a.open_session(folder)
        self.root.update()
        self.assertNotIn('card',a.table.cget('columns'))
        self.assertEqual(a.table.item('0','tags'),('missing',))
        self.assertEqual(a.missing_hint.get(),'Missing: Cost, Student')
        self.assertFalse(a.table.item('1','tags'))
        a.review_vars['student'].set('Another student')
        a.review_vars['cost_before'].set('4.2')
        a.save_row()
        self.assertEqual(a.table.item('0','tags'),a.table.item('1','tags'))
        self.assertFalse(a.missing_hint.get())
        a.track_cursor.set(False)
        a.store_settings()
        self.assertFalse(read_json(a.settings_path)['track_cursor'])

    def test_empty_cast_stays_in_timeline_without_a_naming_prompt(self):
        from test_card_labels import hand_with_empty
        a=self.app
        folder=self.path/'empty-slot'
        folder.mkdir()
        cfg=t.profile(ROOT/'config.json')
        frame=fake([1,2,3],5.6,True,cfg)
        hand_with_empty(cfg,frame,2).save(folder/'before.png')
        rows=[dict(video_seconds=883.35,student='',cost_before=5.6,
                   before_frame='before.png',portrait_slot=2,portrait_certain=True)]
        put_json(folder/'timeline.json',rows)
        put_json(folder/'session.json',{'analysis_size':cfg['analysis_size'],
                                        'portrait_rois':cfg['portrait_rois'],'label_before_table':True})
        a.open_session(folder)
        self.root.update()
        self.assertIsNone(a.naming)
        self.assertEqual(len(a.table.get_children()),1)
        self.assertEqual(a.rows[0]['student'],'')
        self.assertEqual(a.rows[0]['cost_before'],5.6)
        self.assertIsNone(a.card_icons(a.rows[0])[2])
        a.refresh_rows(0,rebuild=False)
        a.name_students()
        self.assertIsNone(a.naming)
        a.review_vars['student'].set('Manually verified')
        a.save_row()
        self.assertEqual(a.rows[0]['student'],'Manually verified')
        self.assertFalse(a.cfg['skills'])

    def test_change_card_does_not_offer_empty_slots(self):
        from test_card_labels import hand_with_empty
        a=self.app
        cfg=t.profile(ROOT/'config.json')
        folder=self.path/'choose-nonempty'
        folder.mkdir()
        hand_with_empty(cfg,fake([1,2,3],5.6,True,cfg),2).save(folder/'before.png')
        put_json(folder/'timeline.json',[dict(video_seconds=10,student='',before_frame='before.png',
                                            portrait_slot=1,portrait_certain=True)])
        put_json(folder/'session.json',{'analysis_size':cfg['analysis_size'],
                                        'portrait_rois':cfg['portrait_rois'],'label_before_table':True})
        a.open_session(folder)
        namer=a.naming
        self.assertIsNotNone(namer)
        self.assertEqual(len(namer.photos),1)
        namer.show_cards()
        self.assertEqual(len(namer.photos),2)
        namer.choice.set(2)
        namer.name.set('Do not save')
        namer.save()
        self.assertEqual(a.rows[0]['student'],'')
        namer.close()

    def test_popup_learns_once_and_defers_csv_for_matched_rows(self):
        a=self.app
        cfg=t.profile(ROOT/'config.json')
        folder=self.path/'pending'
        folder.mkdir()
        fake([1,2,3],5.6,True,cfg).save(folder/'before.png')
        from PIL import ImageEnhance
        moved=fake([2,4,3],5.6,True,cfg)
        x,y,w,h=cfg['portrait_rois'][0]
        original=t.crop(moved,(x,y,w,h))
        moved.paste('#333c45',(x,y,x+w,y+h))
        moved.paste(ImageEnhance.Brightness(original).enhance(.6),(x+3,y-5))
        moved.save(folder/'repeat.png')
        fake([2,4,3],2.6,False,cfg).save(folder/'cast.png')
        rows=[
            dict(video_seconds=12,student='',before_frame='before.png',frame='cast.png',portrait_slot=1,portrait_certain=True),
            dict(video_seconds=15,student='',before_frame='repeat.png',frame='cast.png',portrait_slot=0,portrait_certain=True),
            dict(video_seconds=17,student='',before_frame='before.png',frame='cast.png'),
        ]
        put_json(folder/'timeline.json',rows)
        put_json(folder/'session.json',{'analysis_size':cfg['analysis_size'],
                                        'portrait_rois':cfg['portrait_rois'],'label_before_table':True})
        a.open_session(folder)
        self.root.update()
        namer=a.naming
        self.assertIsNotNone(namer)
        self.assertEqual(namer.choice.get(),1)
        self.assertEqual(len(namer.photos),1)
        change=next(w for w in namer.cards.winfo_children() if w.cget('text')=='Change card')
        change.invoke()
        self.assertEqual(len(namer.photos),3)
        buttons=namer.cards.winfo_children()
        buttons[0].invoke()
        self.assertEqual(namer.choice.get(),0)
        buttons[1].invoke()
        self.assertEqual(namer.choice.get(),1)
        self.assertFalse(a.table.get_children())
        self.assertFalse((folder/'timeline.csv').exists())
        namer.name.set('Fixture (Variant)')
        namer.save()
        self.assertEqual(a.rows[1]['student'],'Fixture (Variant)')
        self.assertIsNone(a.naming)  # An ambiguous cast should not interrupt.
        self.root.update()
        a.refresh_rows(2,rebuild=False)
        a.name_students()
        self.root.update()
        review=a.naming
        self.assertIsNotNone(review)
        self.assertEqual(review.index,2)
        self.assertEqual(review.choice.get(),-1)
        self.assertEqual(len(review.photos),3)
        review.save()
        self.assertEqual(review.index,2)
        self.assertIn('Fixture (Variant)',review.entry.cget('values'))
        self.assertEqual(review.candidates[1],'Fixture (Variant)')
        review.close()
        self.assertIsNone(a.naming)
        self.assertEqual(a.tabs.select(),str(a.review))
        self.assertTrue((folder/'timeline.csv').exists())
        self.assertEqual(len(a.table.get_children()),3)
        self.assertEqual(a.rows[2]['student'],'')
        self.assertEqual(a.evidence_image.getpixel((0,0)),a.saved_image(a.rows[0],'frame').getpixel((0,0)))
        self.assertEqual(len(a.cfg['skills']),1)
        self.assertEqual(read_json(a.config_path)['skills'],[])
        self.assertEqual(read_json(folder/'timeline-edited.json')[0]['student'],'Fixture (Variant)')
        a.open_session(folder)
        self.assertEqual(a.rows[1]['student'],'Fixture (Variant)')
        assets=t.student_assets({**a.cfg,'_base':a.home})
        self.assertEqual(t.match_name(t.icon_feature(a.card_icons(a.rows[0])[1]),assets,cfg),'Fixture (Variant)')
        self.assertTrue(all('Time unclear' not in r['notes'] for r in a.rows))

    def test_linked_artwork_honors_explicit_unraised_crop(self):
        a=self.app
        cfg=t.profile(ROOT/'config.json')
        a.run_folder=self.path
        a.session_analysis_size=cfg['analysis_size']
        a.session_portrait_rois=cfg['portrait_rois']
        fake([1,2,3],5.,True,cfg).save(self.path/'frame.png')
        row=dict(before_frame='frame.png',portrait_slot=1,portrait_certain=True,
                 portrait_evidence=[{'frame':'frame.png','offset':-1,'raised':False}])
        with patch.object(t,'raised_card',return_value=1):
            views=list(a.portrait_frame_candidates(row))
        self.assertEqual(len(views),1)
        self.assertIsNone(views[0][2])

    def test_popup_uses_verified_lifted_evidence_when_main_crop_is_empty(self):
        a=self.app
        cfg=t.profile(ROOT/'config.json')
        folder=self.path/'lifted-evidence'
        folder.mkdir()
        from test_card_labels import hand_with_empty
        main=hand_with_empty(cfg,fake([11,12,13],5.6,True,cfg),1)
        main.save(folder/'before.png')
        x,y,w,h=cfg['portrait_rois'][1]
        lifted=fake([7,12,8],5.6,True,cfg)
        art=t.crop(lifted,(x,y,w,h))
        lifted.paste('#333c45',(x,y,x+w,y+h))
        lifted.paste(art,(x+round(w*.18),y-round(h*.43)))
        lifted.save(folder/'lifted.png')
        fake([9,10,12],5.6,True,cfg).save(folder/'repeat.png')
        rows=[
            dict(video_seconds=12,student='',before_frame='before.png',frame='before.png',
                 portrait_slot=1,portrait_certain=True,
                 portrait_evidence=[{'frame':'lifted.png','offset':-2,'raised':True}]),
            dict(video_seconds=15,student='',before_frame='repeat.png',frame='repeat.png',
                 portrait_slot=2,portrait_certain=True),
        ]
        put_json(folder/'timeline.json',rows)
        put_json(folder/'session.json',{'analysis_size':cfg['analysis_size'],
                                        'portrait_rois':cfg['portrait_rois'],'label_before_table':True})
        a.open_session(folder)
        self.root.update()
        namer=a.naming
        self.assertIsNotNone(namer)
        self.assertEqual(namer.index,0)
        self.assertEqual(namer.choice.get(),1)
        self.assertEqual(len(namer.photos),1)
        namer.name.set('Fixture B')
        namer.save()
        self.assertIsNone(a.naming)
        self.assertEqual([row['student'] for row in a.rows],['Fixture B','Fixture B'])
        self.assertEqual(a.cfg['skills'][0]['student'],'Fixture B')

    def test_change_card_does_not_learn_alternates_from_old_slot(self):
        a=self.app
        cfg=t.profile(ROOT/'config.json')
        folder=self.path/'reassigned-slot'
        folder.mkdir()
        fake([1,2,3],6.3,True,cfg).save(folder/'first.png')
        fake([2,4,7],6.3,True,cfg).save(folder/'other.png')
        rows=[
            dict(video_seconds=7,student='',before_frame='first.png',frame='first.png',
                 portrait_slot=1,portrait_certain=True,
                 portrait_evidence=[{'frame':'first.png','raised':False}]),
            dict(video_seconds=10,student='',before_frame='other.png',frame='other.png',
                 portrait_slot=0,portrait_certain=True),
        ]
        put_json(folder/'timeline.json',rows)
        put_json(folder/'session.json',{'analysis_size':cfg['analysis_size'],
                                        'portrait_rois':cfg['portrait_rois'],'label_before_table':True})
        a.open_session(folder)
        self.root.update()
        namer=a.naming
        self.assertIsNotNone(namer)
        namer.show_cards()
        namer.choice.set(2)
        namer.name.set('Fixture C')
        namer.save()
        self.assertEqual(a.rows[0]['student'],'Fixture C')
        self.assertEqual(a.rows[1]['student'],'')
        self.assertNotIn('portrait_evidence',a.rows[0])
        a.naming.close()

    def test_fresh_naming_skips_covered_face_and_uses_linked_clear_preview(self):
        from PIL import ImageDraw
        import card_labels
        a=self.app
        cfg=t.profile(ROOT/'config.json')
        folder=self.path/'naming-clear';folder.mkdir()
        frame=fake([1,13,3],5.6,True,cfg)
        frame.save(folder/'clear.png')
        hidden=frame.copy()
        x,y,w,h=cfg['portrait_rois'][1]
        ImageDraw.Draw(hidden).rectangle((x,y,x+w-1,y+24), fill='#d5dbdf')
        hidden.save(folder/'hidden.png')
        assert card_labels.portrait_occluded(t.crop(hidden,cfg['portrait_rois'][1]))
        rows=[dict(video_seconds=2,cost_before=5.6,student='',before_frame='hidden.png',
                   frame='hidden.png',portrait_slot=1,portrait_certain=True,track_cursor=False),
              dict(video_seconds=8,cost_before=5.6,student='',before_frame='hidden.png',
                   frame='hidden.png',portrait_slot=1,portrait_certain=True,track_cursor=False,
                   portrait_evidence=[dict(frame='hidden.png',raised=False),dict(frame='clear.png',raised=False)])]
        put_json(folder/'timeline.json',rows)
        put_json(folder/'session.json',{'analysis_size':cfg['analysis_size'],'portrait_rois':cfg['portrait_rois']})
        a.open_session(folder,prompt=True)
        namer=a.naming
        self.assertIsNotNone(namer)
        self.assertEqual(namer.index,1)
        self.assertEqual(namer.preview_icons[1].tobytes(),t.card_preview(frame,cfg['portrait_rois'][1],False).tobytes())
        self.assertFalse(card_labels.portrait_occluded(namer.icons[1]))
        namer.name.set('Verified Student')
        namer.save()
        self.root.update()
        self.assertFalse(a.pending_table)
        self.assertEqual(a.rows[1]['student'],'Verified Student')
        self.assertTrue(a.rows[1]['student_confirmed'])
        self.assertNotEqual(a.rows[0].get('student_confirmed'),True)
        self.assertEqual([r['video_seconds'] for r in a.rows],[2,8])

    def test_weak_suggestion_does_not_hide_new_student_from_initial_dialog(self):
        a=self.app
        cfg=t.profile(ROOT/'config.json')
        folder=self.path/'weak-suggestion'
        folder.mkdir()
        fake([7,2,3],5.6,True,cfg).save(folder/'first.png')
        fake([1,8,5],5.6,True,cfg).save(folder/'novel.png')
        rows=[
            dict(video_seconds=12,student='',before_frame='first.png',frame='first.png',
                 portrait_slot=1,portrait_certain=True),
            dict(video_seconds=15,student='',before_frame='novel.png',frame='novel.png',
                 portrait_slot=2,portrait_certain=True),
        ]
        put_json(folder/'timeline.json',rows)
        put_json(folder/'session.json',{'analysis_size':cfg['analysis_size'],
                                        'portrait_rois':cfg['portrait_rois'],'label_before_table':True})
        a.open_session(folder)
        self.root.update()
        namer=a.naming
        self.assertEqual(namer.index,0)
        with patch.object(t,'portrait_assessment',return_value=('',('Fixture A',),.737,True)):
            namer.name.set('Fixture A')
            namer.save()
        self.assertIs(a.naming,namer)
        self.assertEqual(namer.index,1)
        self.assertNotIn(1,a.name_suggestions)
        namer.close()

    def test_fresh_naming_continues_after_six_and_reuses_distinct_same_name_art(self):
        a=self.app
        cfg=t.profile(ROOT/'config.json')
        folder=self.path/'unlimited-naming'; folder.mkdir()
        # Eight clean portraits, with art 108 intentionally sharing the name
        # of art 101. Both recur and should reuse the label with no extra pop-up.
        cards=(101,102,103,104,105,106,107,108,108,101)
        for icon in set(cards):
            fake([1,icon,3],5.6,True,cfg).save(folder/f'{icon}.png')
        rows=[dict(video_seconds=12+i*4,battle_seconds=120.-i*4,
                   battle_time=f'01:{60-i*4:02d}.000' if i else '02:00.000',
                   cost_before=5.6,student='',before_frame=f'{icon}.png',frame=f'{icon}.png',
                   portrait_slot=1,portrait_certain=True,track_cursor=False)
              for i,icon in enumerate(cards)]
        put_json(folder/'timeline.json',rows)
        put_json(folder/'session.json',{'analysis_size':cfg['analysis_size'],
                                        'portrait_rois':cfg['portrait_rois']})
        a.open_session(folder,prompt=True)
        expect=[f'Fixture {i+1}' for i in range(7)]+['Fixture 1']
        for i,name in enumerate(expect):
            self.assertIsNotNone(a.naming,f'No prompt for icon {i+1}')
            self.assertEqual(a.naming.index,i)
            if i==7:
                self.assertIn(name,a.naming.entry.cget('values'))
            a.naming.name.set(name)
            a.naming.save()
        self.root.update()
        self.assertIsNone(a.naming)
        self.assertFalse(a.pending_table)
        self.assertEqual([r['student'] for r in a.rows],expect+['Fixture 1']*2)
        self.assertEqual(len(a.roster_names()),7)
        self.assertEqual(sum(m.get('visual_variant',False) for m in a.cfg['skills']),1)
        self.assertTrue(a.rows[7]['student_confirmed'])
        self.assertFalse(a.rows[8].get('student_confirmed',False))
        self.assertFalse(a.rows[9].get('student_confirmed',False))
        with (folder/'timeline.csv').open(encoding='utf-8-sig',newline='') as source:
            self.assertEqual([r['Student'] for r in csv.DictReader(source)],expect+['Fixture 1']*2)
        a.open_session(folder)
        self.assertIsNone(a.naming)
        self.assertEqual([r['student'] for r in a.rows],expect+['Fixture 1']*2)

    def test_low_grayscale_similarity_is_yellow_not_an_assigned_name(self):
        a=self.app
        a.rows=[dict(video_seconds=12,student='',portrait_slot=1,portrait_certain=True)]
        with patch.object(a,'row_card_feature',return_value=(object(),)), \
             patch.object(t,'portrait_assessment',return_value=('',(),.69,True)):
            self.assertEqual(a.reuse_student_names([({'student':'Fixture A'},None)]),0)
        a.refresh_rows()
        self.assertEqual(a.rows[0]['student'],'')
        self.assertEqual(a.rows[0]['student_match_score'],.69)
        self.assertIn('student_review',a.table.item('0','tags'))

    def test_90_percent_name_is_saved_while_just_below_is_yellow(self):
        a=self.app
        a.rows=[dict(video_seconds=12+i,battle_time='00:41.000',cost_before=3,
                     student='',track_cursor=False,portrait_slot=1,portrait_certain=True)
                for i in range(2)]
        feat=t.icon_feature(pointer())
        with patch.object(a,'row_card_feature',return_value=(feat,)), \
             patch.object(t,'grayscale_portrait_ranking',side_effect=[
                 [('Mari',.89999),('Rio',.891)], [('Mari',.90),('Rio',.891)]]), \
             patch.object(t,'portrait_ranking',return_value=[('Mari',.98)]), \
             patch.object(t,'aligned_gray_score',return_value=.89999):
            self.assertEqual(a.reuse_student_names([({'student':'Mari'},feat),({'student':'Rio'},feat)]),1)
        a.refresh_rows(0)
        self.assertEqual(a.rows[0]['student'],'')
        self.assertIn('Mari? · 89.99%',a.table.item('0','values'))
        self.assertIn('student_review',a.table.item('0','tags'))
        self.assertEqual(a.rows[1]['student'],'Mari')
        self.assertNotIn('student_review',a.table.item('1','tags'))
        path=self.path/'threshold.csv'
        t.export_csv(path,a.rows)
        with path.open(encoding='utf-8-sig',newline='') as source:
            self.assertEqual([row['Student'] for row in csv.DictReader(source)],['','Mari'])

    def test_top_weak_suggestion_is_visible_but_not_exported(self):
        a=self.app
        a.rows=[dict(video_seconds=12,battle_time='00:41.000',cost_before=3,
                     student='',track_cursor=False,portrait_slot=1,portrait_certain=True)]
        result=t.PortraitAssessment('',(),.541,True,('Mari',.541))
        with patch.object(a,'row_card_feature',return_value=(object(),)), \
             patch.object(t,'portrait_assessment',return_value=result):
            self.assertEqual(a.reuse_student_names([({'student':'Mari'},None)]),0)
        a.refresh_rows(0)
        self.assertEqual(a.rows[0]['student'],'')
        self.assertIn('Mari? · 54.1%',a.table.item('0','values'))
        self.assertIn('student_review',a.table.item('0','tags'))
        self.assertEqual(a.student_review_names(0),('Mari',))
        path=self.path/'uncertain.csv'
        t.export_csv(path,a.rows)
        with path.open(encoding='utf-8-sig',newline='') as source:
            self.assertEqual(list(csv.DictReader(source))[0]['Student'],'')
        with patch.object(a,'card_icons',return_value=[None,pointer(),None]), \
             patch.object(a,'learn_student') as confirm:
            a.confirm_known(0,'Mari')
            confirm.assert_called_once_with(0,1,'Mari')

    def test_yellow_review_candidate_without_confirming_cast_slot(self):
        a=self.app
        a.card_feature_cache={}  # Normally initialized on opening a scan.
        a.rows=[dict(video_seconds=12,battle_time='00:41.000',cost_before=3,
                     student='',track_cursor=False,portrait_slot=None,portrait_certain=False,
                     student_review_guess='Fuyu',student_review_similarity=.89,
                     student_match_review=True,student_review_slot=1)]
        a.refresh_rows(0)
        self.assertIn('Fuyu? · 89.0%',a.table.item('0','values'))
        self.assertIn('student_review',a.table.item('0','tags'))
        self.assertFalse(a.rows[0]['portrait_certain'])
        a.sync_review()
        self.assertEqual(a.review_vars['student'].get(),'')
        a.confirm_known(0,'Fuyu')
        self.assertEqual(a.rows[0]['student'],'Fuyu')
        self.assertFalse(a.rows[0]['portrait_certain'])
        self.assertNotIn('student_review_slot',a.rows[0])

    def test_keeps_real_colored_portrait_as_first_reference(self):
        from PIL import ImageDraw
        a=self.app
        color=Image.new('RGB',(55,47),'#674234')
        d=ImageDraw.Draw(color)
        d.rectangle((9,8,43,36),fill='#ef9976')
        d.ellipse((18,20,34,26),fill='#143c67')
        gray=color.convert('L').convert('RGB')
        assets=[]
        a.remember_portrait('One student',(gray,color),assets)
        first=a.cfg['skills'][0]
        self.assertTrue(first['gray_reference'])
        self.assertGreater(assets[0][1][3],.017)
        self.assertIsNone(a.color_reference_rank(gray,t.icon_feature(gray)))

    def test_gray_alignment_cache_does_not_repeat_the_same_score(self):
        import numpy as np
        from blue_archive_timeline import Workbench
        a=Workbench.__new__(Workbench)
        left=np.full((56,48),30,dtype=np.float32)
        right=np.full((56,48),60,dtype=np.float32)
        with patch.object(t,'aligned_gray_score',return_value=.91) as scorer:
            self.assertEqual(a.cached_portrait_gray(left,right),.91)
            self.assertEqual(a.cached_portrait_gray(right.copy(),left.copy()),.91)
        self.assertEqual(scorer.call_count,1)

    def test_repeat_suggestion_is_nonmodal_blank_in_csv_and_one_click_to_confirm(self):
        a=self.app
        cfg=t.profile(ROOT/'config.json')
        folder=self.path/'name-suggestions'
        folder.mkdir()
        fake([1,2,3],5.6,True,cfg).save(folder/'first.png')
        fake([4,5,3],5.6,True,cfg).save(folder/'repeat.png')
        rows=[
            dict(video_seconds=12,student='',before_frame='first.png',frame='first.png',portrait_slot=1,portrait_certain=True),
            dict(video_seconds=15,student='',before_frame='repeat.png',frame='repeat.png',portrait_slot=1,portrait_certain=True),
        ]
        put_json(folder/'timeline.json',rows)
        put_json(folder/'session.json',{'source':'game.mp4','analysis_size':cfg['analysis_size'],
                                        'portrait_rois':cfg['portrait_rois'],'label_before_table':True})
        a.open_session(folder,prompt=True)
        self.root.update()
        namer=a.naming
        self.assertIsNotNone(namer)
        self.assertEqual(namer.index,0)
        with patch.object(t,'portrait_assessment',return_value=('',('Fixture A',),.83,True)):
            namer.name.set('Fixture A')
            namer.save()
            self.root.update()
        self.assertIsNone(a.naming)
        self.assertEqual(a.rows[1]['student'],'')
        self.assertEqual(a.name_suggestions[1],('Fixture A',))
        self.assertIn('student_review',a.table.item('1','tags'))
        with (folder/'timeline.csv').open(encoding='utf-8-sig') as handle:
            self.assertEqual(list(csv.DictReader(handle))[1]['Student'],'')
        a.refresh_rows(1,rebuild=False)
        a.sync_review()
        buttons=[widget for widget in a.student_choices.winfo_children() if widget.winfo_class()=='TButton']
        self.assertEqual([button.cget('text') for button in buttons],['Fixture A'])
        buttons[0].invoke()
        self.assertEqual(a.rows[1]['student'],'Fixture A')
        self.assertTrue(a.rows[1]['student_confirmed'])
        self.assertNotIn('student_review',a.table.item('1','tags'))
        self.assertNotIn('student_match_score',a.rows[1])
        self.assertEqual(a.cfg['skills'][0]['student'],'Fixture A')
        self.assertFalse(list(a.home.rglob('portrait-*.png')))
        a.use_portraits_for('different.mp4')
        self.assertEqual(a.roster_names(),[])
        a.open_session(folder)
        self.assertEqual(a.roster_names(),['Fixture A'])
        self.assertEqual(read_json(a.config_path)['skills'],[])

    @unittest.skipUnless(shutil.which('tesseract'),'requires Tesseract')
    def test_find_costs_updates_incomplete_row_and_preserves_filled_values(self):
        a=self.app
        folder=self.path/'cost-session'
        folder.mkdir()
        cfg=t.profile(ROOT/'config.json')
        fake([1,2,3],5.6,True,cfg).save(folder/'before.png')
        fake([2,4,3],2.6,False,cfg).save(folder/'cast.png')
        base=dict(video_seconds=12,student='Fixture',battle_time='02:54.550',before_frame='before.png',
                  frame='cast.png',portrait_slot=1,portrait_certain=True,cursor_x=0,cursor_y=0)
        put_json(folder/'timeline.json',[{**base,'cost_before':None},{**base,'cost_before':0},
                                         {**base,'cost_before':None,'before_frame':None}])
        put_json(folder/'session.json',{'resolution':[1920,1080]})
        a.open_session(folder)
        self.root.update()
        self.assertIn('missing',a.table.item('0','tags'))
        self.assertNotIn('missing',a.table.item('1','tags'))
        self.assertEqual(a.missing_hint.get(),'Missing: Cost')
        a.find_costs()
        limit=time.monotonic()+10
        while a.busy and time.monotonic()<limit:
            self.root.update()
            time.sleep(.02)
        self.assertFalse(a.busy)
        self.assertIn('Filled 1 costs. 1 still blank.',a.notice.get())
        self.assertAlmostEqual(a.rows[0]['cost_before'],5.6,delta=.25)
        self.assertEqual(a.rows[1]['cost_before'],0)
        self.assertNotIn('missing',a.table.item('0','tags'))
        self.assertIn('missing',a.table.item('2','tags'))
        self.assertIsNone(read_json(folder/'timeline.json')[0]['cost_before'])

    def test_saving_cursor_template_updates_all_existing_cast_frames(self):
        a=self.app
        folder=self.path/'cursor-session'
        folder.mkdir()
        for i,pt in enumerate(((200,225),(731,511),None,(240,270))):
            im=Image.new('RGB',(1057,596),'#333c45')
            if pt:
                im.paste(pointer(),pt)
            im.save(folder/f'cast{i}.png')
        rows=[dict(video_seconds=10+i,frame=f'cast{i}.png',student=f'Fixture {i}') for i in range(4)]
        rows[3].update(cursor_x=7,cursor_y=8)
        put_json(folder/'timeline.json',rows)
        put_json(folder/'session.json',{'resolution':[1920,1080]})
        a.open_session(folder)
        self.root.update()
        a.cursor_setup_from_cast()
        a.cal_select((200,225,19,22))
        a.cal_select((202,227,1,1))
        limit=time.monotonic()+8
        while a.busy and time.monotonic()<limit:
            self.root.update()
            time.sleep(.02)
        self.assertFalse(a.busy)
        self.assertIn('Found 2 new cursor positions. 1 still blank.',a.notice.get())
        self.assertEqual(a.tabs.select(),str(a.review))
        self.assertEqual((a.rows[0]['cursor_x'],a.rows[0]['cursor_y']),
                         (t.scale_pixel(202,1057,1920),t.scale_pixel(227,596,1080)))
        self.assertEqual((a.rows[1]['cursor_x'],a.rows[1]['cursor_y']),
                         (t.scale_pixel(733,1057,1920),t.scale_pixel(513,596,1080)))
        self.assertIsNone(a.rows[2].get('cursor_x'))
        self.assertEqual((a.rows[3]['cursor_x'],a.rows[3]['cursor_y']),(7,8))
        edited=read_json(folder/'timeline-edited.json')
        self.assertEqual(edited[1]['student'],'Fixture 1')
        self.assertEqual(edited[1]['cursor_y'],a.rows[1]['cursor_y'])
        self.assertNotIn('cursor_x',read_json(folder/'timeline.json')[1])

    def test_portraits_are_memory_only_and_change_with_source(self):
        a=self.app
        a.use_portraits_for('first.mp4')
        a.cfg['skills'].append(portrait_record('Fixture A',pointer()))
        a.update_roster()
        self.assertTrue(a.persist_cfg())
        self.assertEqual(read_json(a.config_path)['skills'],[])
        self.assertFalse(list(a.home.rglob('portrait-*.png')))
        a.use_portraits_for('first.mp4')
        self.assertEqual(a.roster_names(),['Fixture A'])
        a.use_portraits_for('second.mp4')
        self.assertEqual(a.roster_names(),[])
        self.assertFalse(a.roster.get_children())

    def test_cancel_stops_worker_and_preserves_existing_sessions(self):
        a=self.app
        out=self.path/'output'
        prior=out/'old-timeline'
        prior.mkdir(parents=True)
        sentinel=prior/'keep.txt'
        sentinel.write_text('untouched')
        a.source.set('fixture.mp4');a.output.set(str(out))
        signaled=self.path/'child_started'
        original_run=ScanProcess.run
        def fake_run(job,cmd,log,extra_env):
            script=f'from pathlib import Path; import time; Path({str(signaled)!r}).write_text("ready"); time.sleep(45)'
            return original_run(job,[sys.executable,'-u','-c',script],log,extra_env)
        with patch.object(ScanProcess,'run',fake_run), patch('blue_archive_timeline.messagebox.showerror') as err:
            a.go.invoke()
            limit=time.monotonic()+6
            while not signaled.exists() and time.monotonic()<limit:
                self.root.update();time.sleep(.02)
            self.assertTrue(signaled.exists())
            self.assertTrue(a.stop.instate(['!disabled']))
            a.stop.invoke()
            limit=time.monotonic()+8
            while a.busy and time.monotonic()<limit:
                self.root.update();time.sleep(.02)
            self.assertFalse(a.busy)
            self.assertTrue(a.stop.instate(['disabled']))
            self.assertTrue(a.go.instate(['!disabled']))
            self.assertIn('Analysis canceled',a.notice.get())
            self.assertFalse(err.called,err.call_args)
        self.assertEqual(list(out.iterdir()),[prior])
        self.assertEqual(sentinel.read_text(),'untouched')

    def test_video_tab_scans_once_and_keeps_elapsed_time(self):
        a=self.app
        source=self.path/'fixture.mp4'
        source.touch()
        out=self.path/'output'
        a.source.set(str(source))
        a.output.set(str(out))
        a.start.set('0:01');a.end.set('0:02')
        self.assertFalse(hasattr(a,'compare_control'))
        calls=[]
        def fake_run(job,cmd,log,extra_env):
            calls.append(cmd)
            log('Analyzing only 0:01.000 to 0:02.000 (video time).')
            log('SCAN_PROGRESS 37')
            log('SCAN_PHASE checking')
            stage=Path(cmd[cmd.index('--out')+1])
            put_json(stage/'timeline.json',[dict(video_seconds=1.2,student='Fixture',
                     battle_time='00:05.000',cost_before=5,track_cursor=False)])
            log('SCAN_PROGRESS 100')
        with patch.object(ScanProcess,'run',fake_run), patch('blue_archive_timeline.messagebox.showerror') as err:
            a.go.invoke()
            limit=time.monotonic()+8
            while a.busy and time.monotonic()<limit:
                self.root.update();time.sleep(.01)
            self.assertFalse(a.busy)
            self.assertFalse(err.called,err.call_args)
        self.assertEqual(len(calls),1)
        self.assertNotIn('--legacy-cast-matching',calls[0])
        self.assertEqual(list(out.iterdir()),[a.run_folder])
        self.assertEqual(len(a.rows),1)
        self.assertFalse((a.run_folder/'scratch').exists())
        timing=read_json(a.run_folder/'session.json')['analysis_timing']
        self.assertNotIn('old',timing)
        self.assertEqual(timing['new']['casts'],1)
        self.assertIn('Analysis time:',a.scan_summary.get())
        a.open_session(a.run_folder)
        self.assertIn('Analysis time:',a.scan_summary.get())

    def test_analysis_progress_switches_from_frames_to_indeterminate_checks(self):
        a=self.app
        updates=[(('Analysis','Scanning frames',37),'determinate','37%'),
                 (('Analysis','Checking casts',None),'indeterminate','Checking casts'),
                 (('Analysis','Scan complete',100),'determinate','100%')]
        for event,mode,notice in updates:
            a.message_queue.put(('scan_progress',event))
            self.root.after_cancel(a.poll_id)
            a.poll()
            self.assertEqual(str(a.progress['mode']),mode)
            self.assertIn(notice,a.notice.get())
        self.assertFalse(a.automatic_student_blank({'inferred_cast_group':'combined'}))

    def test_live_analysis_timer_runs_through_checking_and_clears(self):
        a=self.app

        def poll_at(now):
            self.root.after_cancel(a.poll_id)
            with patch('blue_archive_timeline.time.perf_counter',return_value=now):
                a.poll()

        self.assertEqual(a.scan_elapsed.get(),'')
        a.message_queue.put(('scan_started',100.0))
        a.message_queue.put(('scan_progress',('Analysis','Scanning frames',42)))
        poll_at(101.8)
        self.assertEqual(a.scan_elapsed.get(),'Elapsed: 00:01')
        a.message_queue.put(('scan_progress',('Analysis','Checking casts',None)))
        poll_at(161.0)
        self.assertEqual(a.scan_elapsed.get(),'Elapsed: 01:01')
        self.assertIn('Checking casts',a.notice.get())
        a.message_queue.put(('done',(None,None,ScanCancelled())))
        poll_at(165)
        self.assertEqual(a.scan_elapsed.get(),'')
        self.assertIsNone(a.scan_started_at)
        self.assertIn('Analysis canceled',a.notice.get())

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('tesseract'),'requires video/OCR executables')
    def test_analyze_from_desktop_entry_point(self):
        a=self.app
        cfg=t.profile(ROOT/'config.json')
        x=fake([1,2,3],5.6,True,cfg)
        y=fake([1,3,4],2.6,False,cfg)
        # A cast before the chosen range and another after it must not enter
        # the results even though they're in the same input video.
        for i in range(75):
            is_low=8<=i<15 or 30<=i<40 or 52<=i
            (y if is_low else x).save(self.path/f'frame{i:03}.png')
        import subprocess
        vid=self.path/'fixture.mp4'
        subprocess.run(['ffmpeg','-v','error','-y','-framerate','20','-i',str(self.path/'frame%03d.png'),
                        '-vf','pad=1058:596:0:0','-c:v','libx264','-crf','15','-threads','1','-pix_fmt','yuv420p',str(vid)],check=True)
        a.cfg['viewport']=[0,0,1057/1058,1]
        a.track_cursor.set(False)
        a.cpu_workers.set('2')
        a.source.set(str(vid));a.output.set(str(self.path/'out'));a.start.set('0:01.000');a.end.set('0:02.250')
        with patch('blue_archive_timeline.messagebox.showerror') as err:
            a.go.invoke()
            limit=time.monotonic()+60
            while a.busy and time.monotonic()<limit:
                self.root.update()
                time.sleep(.02)
            self.assertFalse(a.busy)
            self.assertFalse(err.called,err.call_args)
        self.assertEqual(len(a.rows),1)
        self.assertIsNotNone(a.run_folder)
        self.assertTrue((a.run_folder/'session.json').exists())
        manifest=read_json(a.run_folder/'session.json')
        self.assertEqual((manifest['start'],manifest['end']),(1.0,2.25))
        self.assertEqual(set(manifest['analysis_timing']),{'new'})
        self.assertEqual(manifest['analysis_timing']['new']['casts'],1)
        self.assertGreater(manifest['analysis_timing']['new']['seconds'],0)
        self.assertIn('Analysis time:',a.scan_summary.get())
        self.assertFalse(manifest['track_cursor'])
        self.assertEqual(read_json(a.config_path)['ocr_workers'],2)
        self.assertIn('CPU workers for OCR:',a.log.get('1.0','end'))
        self.assertFalse(a.rows[0]['track_cursor'])
        self.assertNotIn('cursor_neighbors',a.rows[0])
        evidence=a.rows[0]['nearby_frames']
        self.assertEqual([p['offset'] for p in evidence],list(range(-3,4)))
        self.assertEqual(evidence[2]['frame'],a.rows[0]['before_frame'])
        self.assertEqual(evidence[3]['frame'],a.rows[0]['frame'])
        self.assertTrue(all((a.run_folder/p['frame']).exists() for p in evidence))
        self.assertEqual(manifest['sample_fps'],30)
        self.assertEqual([p['video_seconds'] for p in evidence],[1.4,1.433,1.467,1.5,1.533,1.567,1.6])

        self.assertEqual(read_json(a.settings_path)['end'],'0:02.250')
        self.assertIn('Analyzing only 0:01.000 to 0:02.250',a.log.get('1.0','end'))
        self.assertAlmostEqual(a.rows[0]['video_seconds'],1.5,delta=.06)
        self.assertIsNotNone(a.naming)
        self.assertFalse((a.run_folder/'timeline.csv').exists())
        a.naming.name.set('Fixture student')
        a.naming.save()
        self.root.update()
        self.assertEqual(a.rows[0]['student'],'Fixture student')
        self.assertNotIn('card',a.review_vars)
        self.assertEqual(t.display_card(a.rows[0]),'2')
        self.assertTrue((a.run_folder/'timeline.csv').exists())
        self.assertEqual(a.tabs.select(),str(a.review))

if __name__=='__main__':
    unittest.main()
