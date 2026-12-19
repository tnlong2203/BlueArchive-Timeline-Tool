"""Verify the Windows setup flow without a native Windows install."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import bootstrap_windows as b
import timeline


class SetupTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.home=self.root/"AppData"/"BlueArchiveTimeline"
        self.base=self.root/"Studio with spaces"
        self.base.mkdir()
        (self.base/"requirements.txt").write_text("numpy>=1.26\n",encoding="ascii")
        self.home.mkdir(parents=True)
        self.env={"LOCALAPPDATA":str(self.home.parent),"ProgramFiles":str(self.root/"Program Files"),"PATH":""}
        with patch.object(b,"win_paths",return_value=[]):
            self.setup=b.WindowsSetup(self.base,self.home,self.env)

    def test_package_install_only_if_missing_and_rechecks(self):
        exe=self.root/"Tools"/"ffmpeg.exe"
        self.setup.find_tool=Mock(side_effect=[None,exe,exe])
        self.setup.find_winget=Mock(return_value=self.root/"winget.exe")
        with patch.object(b,"invoke",return_value=0) as invoke, patch.object(b,"win_paths",return_value=[]):
            self.assertEqual(self.setup.ensure_tool("ffmpeg",b.FFMPEG),exe)
            self.assertEqual(self.setup.ensure_tool("ffmpeg",b.FFMPEG),exe)
            invoke.assert_called_once()
        flags=invoke.call_args.args[0]
        self.assertEqual(flags[1:7],["install","--id","Gyan.FFmpeg.Essentials","--exact","--source","winget"])
        self.assertIn("--no-upgrade",flags)
        self.assertNotIn("--ignore-security-hash",flags)

    def test_already_installed_opens_picker_and_remembers_choice_without_reinstall(self):
        exe=self.root/'custom install'/'tesseract.exe'
        self.setup.find_tool=Mock(return_value=None)
        self.setup.find_winget=Mock(return_value=self.root/'winget.exe')
        self.setup.tesseract_data=Mock(return_value=None)
        with patch.object(b,'invoke',return_value=-1978335135) as invoke, \
             patch.object(b,'choose_tesseract_exe',return_value=exe),patch.object(b,'win_paths',return_value=[]):
            self.assertEqual(self.setup.ensure_tesseract(),(exe,None))
        invoke.assert_called_once()
        self.assertEqual(b.json.loads((self.home/'launcher-tools.json').read_text())['tesseract'],str(exe))

    def test_existing_binary_uses_bundled_english_without_winget(self):
        exe=self.root/'tesseract.exe'
        self.setup.base=b.BASE
        self.setup.find_tool=Mock(return_value=exe)
        self.setup.find_winget=Mock()
        with patch.object(b,'tesseract_version',return_value=5), \
             patch.object(b,'ocr_probe',side_effect=lambda path,data=None: data==b.BASE/'tessdata') as probe:
            self.assertEqual(self.setup.ensure_tesseract(),(exe,b.BASE/'tessdata'))
        self.setup.find_winget.assert_not_called()
        self.assertEqual(probe.call_count,2)

    def test_uses_registered_custom_install(self):
        exe=self.root/'custom location'/'tesseract.exe'
        exe.parent.mkdir()
        exe.touch()
        with patch.object(b,'tesseract_registry_paths',return_value=iter([exe])), \
             patch.object(b,'tesseract_version',return_value=5),patch.object(b.shutil,'which',return_value=None):
            self.assertEqual(self.setup.find_tool('tesseract'),exe)

    @unittest.skipUnless(__import__('shutil').which('tesseract'),'requires an installed Tesseract for model smoke test')
    def test_bundled_english_passes_real_ocr_with_bad_system_data_override(self):
        actual=__import__('shutil').which('tesseract')
        with patch.dict(os.environ,{'TESSDATA_PREFIX':str(self.root/'missing'), 'BA_STUDIO_TESSDATA':''}):
            self.assertTrue(b.ocr_probe(actual,b.BASE/'tessdata'))
            from test_timeline import fake, ROOT, FONT
            if not Path(FONT).exists():
                self.skipTest('Synthetic HUD check needs the fixture font')
            cfg=timeline.profile(ROOT/'config.json')
            rendered=fake([1,2,3],5.6,True,cfg)
            self.assertEqual(timeline.ocr(timeline.crop(rendered,cfg['cost_digit_roi']),True,actual),5)

    def test_finds_portable_binary_and_tesseract_in_default_folders(self):
        ff=self.home.parent/"Microsoft"/"WinGet"/"Packages"/"Gyan.FFmpeg.Essentials_Microsoft.Winget.Source"/"ffmpeg-essentials_build"/"bin"/"ffmpeg.exe"
        tes=self.root/"Program Files"/"Tesseract-OCR"/"tesseract.exe"
        for path in (ff,tes):
            path.parent.mkdir(parents=True)
            path.touch()
        def reply(argv, flags=0):
            output="ffmpeg version x" if argv[1]=="-version" else "tesseract v5.5.0"
            return subprocess.CompletedProcess(argv,0,stdout=output,stderr="")
        with patch.object(b,"quiet",side_effect=reply), patch.object(b.shutil,"which",return_value=None):
            self.assertEqual(self.setup.find_tool("ffmpeg"),ff)
            self.assertEqual(self.setup.find_tool("tesseract"),tes)

    def test_runtime_install_and_second_launch_without_package_download(self):
        exe=self.home/"runtime-v1"/"Scripts"/"python.exe"
        def run(argv):
            if argv[2:4]==["-m","venv"]:
                exe.parent.mkdir(parents=True)
                exe.touch()
            return 0
        good=subprocess.CompletedProcess([],0,stdout="",stderr="")
        with patch.object(b,"invoke",side_effect=run) as call, patch.object(b,"quiet",return_value=good):
            self.assertEqual(self.setup.ensure_runtime(),exe)
            self.assertEqual(self.setup.ensure_runtime(),exe)
        self.assertEqual(call.call_count,2)
        self.assertIn("venv",call.call_args_list[0].args[0])
        self.assertIn("pip",call.call_args_list[1].args[0])

    def test_start_detaches_app_and_keeps_verified_paths_for_next_launch(self):
        ff=self.root/"bin"/"ffmpeg.exe"
        tes=self.root/"OCR"/"tesseract.exe"
        py=self.root/"Runtime"/"python.exe"
        gui=py.with_name('pythonw.exe')
        gui.parent.mkdir()
        gui.touch()
        launch=self.base/'launch_blue_archive_timeline.pyw'
        launch.touch()
        self.setup.ensure_tool=Mock(return_value=ff)
        self.setup.ensure_tesseract=Mock(return_value=(tes,self.root/"bundled model"))
        self.setup.ensure_runtime=Mock(return_value=py)
        from contextlib import nullcontext
        with patch.object(b,"setup_lock",return_value=nullcontext()), \
             patch.object(b,"create_windowed_shortcut",return_value="desktop") as shortcut, \
             patch.object(b,"start_windowed") as start:
            self.assertEqual(self.setup.start(),0)
        self.setup.ensure_tool.assert_called_once_with("ffmpeg","Gyan.FFmpeg.Essentials")
        self.setup.ensure_tesseract.assert_called_once_with()
        shortcut.assert_called_once_with(gui,launch,self.setup.env)
        start.assert_called_once_with(gui,launch,self.setup.env)
        state=b.json.loads((self.home/'windowed-tools.json').read_text(encoding='utf-8'))
        self.assertEqual(state,{'ffmpeg':str(ff),'tesseract':str(tes),'tessdata':str(self.root/'bundled model')})

    def test_gui_launch_explicitly_detaches_and_does_not_wait(self):
        gui=self.root/'App Files'/'pythonw.exe'
        launch=self.base/'launch_blue_archive_timeline.pyw'
        with patch.object(b.subprocess,'DETACHED_PROCESS',8,create=True), patch.object(b.subprocess,'Popen') as popen:
            b.start_windowed(gui,launch,self.env)
        self.assertEqual(popen.call_args.args[0],[str(gui),'-E','-s',str(launch)])
        self.assertEqual(popen.call_args.kwargs['creationflags'],8)
        self.assertTrue(popen.call_args.kwargs['close_fds'])
        self.assertEqual(popen.call_args.kwargs['stderr'],subprocess.DEVNULL)
        popen.return_value.wait.assert_not_called()

    def test_shortcut_uses_absolute_windowed_interpreter_and_quoted_launch_script(self):
        ps=self.root/'Win'/'System32'/'WindowsPowerShell'/'v1.0'/'powershell.exe'
        ps.parent.mkdir(parents=True)
        ps.touch()
        gui=self.root/'App Runtime'/'pythonw.exe'
        launch=self.base/'launch_blue_archive_timeline.pyw'
        with patch.object(b.subprocess,'run',return_value=subprocess.CompletedProcess([],0,'desktop\n','')) as run:
            self.assertEqual(b.create_windowed_shortcut(gui,launch,{**self.env,'SystemRoot':str(self.root/'Win')}),'desktop')
        args=run.call_args.args[0]
        self.assertEqual(args[0],str(ps))
        self.assertNotIn('-ExecutionPolicy',args)
        self.assertNotIn(str(launch),args[-1]) # Values are not injected into the PowerShell source.
        self.assertEqual(run.call_args.kwargs['env']['BA_LINK_ARGS'],f'-E -s "{launch}"')
        self.assertEqual(run.call_args.kwargs['env']['BA_LINK_PYTHON'],str(gui))

    def test_split_package_keeps_folder_shortcut_beside_root_launcher(self):
        package=self.root/'Package with spaces'
        src=package/'app'
        src.mkdir(parents=True)
        (package/'Start Blue Archive Timeline.bat').touch()
        ps=self.root/'Win'/'System32'/'WindowsPowerShell'/'v1.0'/'powershell.exe'
        ps.parent.mkdir(parents=True)
        ps.touch()
        launch=src/'launch_blue_archive_timeline.pyw'
        with patch.object(b.subprocess,'run',return_value=subprocess.CompletedProcess([],0,'folder\n','')) as run:
            self.assertEqual(b.create_windowed_shortcut(self.root/'pythonw.exe',launch,
                             {**self.env,'SystemRoot':str(self.root/'Win')}),'folder')
        passed=run.call_args.kwargs['env']
        self.assertEqual(passed['BA_LINK_FOLDER'],str(package))
        self.assertEqual(passed['BA_LINK_WORKDIR'],str(src))

    def test_windowed_entry_restores_tools_without_reinstalling(self):
        import runpy
        ff=self.root/'ffmpeg.exe'
        tess=self.root/'tesseract.exe'
        ff.touch();tess.touch()
        model=self.base/'tessdata'
        model.mkdir()
        (model/'eng.traineddata').touch()
        (self.home/'windowed-tools.json').write_text(
            b.json.dumps({'ffmpeg':str(ff),'tesseract':str(tess),'bundled_english':True}),encoding='utf-8')
        entry=runpy.run_path(str(b.BASE/'launch_blue_archive_timeline.pyw'))
        env=entry['load_launch_tools'](self.home,self.base)
        self.assertEqual(env['BA_STUDIO_TESSERACT'],str(tess))
        self.assertEqual(env['BA_STUDIO_TESSDATA'],str(model))

    def test_gui_uses_console_sibling_for_cli_workers(self):
        cli=self.root/'python.exe'
        gui=self.root/'pythonw.exe'
        cli.touch();gui.touch()
        self.assertEqual(timeline.worker_python(gui),str(cli))
        self.assertEqual(timeline.worker_python(cli),str(cli))

    def test_fallback_does_not_override_existing_custom_executable(self):
        old=self.root/"custom-ffmpeg.exe"
        alternate=self.root/"tool-ffmpeg.exe"
        old.touch()
        alternate.touch()
        with patch.dict(os.environ,{"BA_STUDIO_FFMPEG":str(alternate)},clear=False):
            self.assertEqual(timeline.apply_launcher_tools({"ffmpeg":str(old)})["ffmpeg"],str(old))
            self.assertEqual(timeline.apply_launcher_tools({"ffmpeg":str(self.root/"missing-ffmpeg.exe")})["ffmpeg"],str(alternate))


if __name__=="__main__":
    unittest.main()
