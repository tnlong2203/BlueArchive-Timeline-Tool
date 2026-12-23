import hashlib
from io import BytesIO
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

import app_updates as u


V='1.0.58'
TAG='v'+V
NAME=u.asset_name(V)
PREFIX=NAME[:-4]
URL=f'https://github.com/{u.REPO}/releases/download/{TAG}/{NAME}'


def listing(data=b'payload'):
    return dict(draft=False,prerelease=False,tag_name=TAG,assets=[
        dict(name=NAME,state='uploaded',size=len(data),browser_download_url=URL,
             digest='sha256:'+hashlib.sha256(data).hexdigest())])


def archive(extra=None,version=V):
    buf=BytesIO()
    with zipfile.ZipFile(buf,'w') as z:
        for name in u.REQUIRED:
            content=f"APP_VERSION = '{version}'\n" if name=='blue_archive_timeline.py' else 'fixture'
            z.writestr(PREFIX+'/app/'+name,content)
        if extra:
            z.writestr(*extra)
    return buf.getvalue()


class UpdateTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix='Blue Archive update ')
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)

    def test_only_new_stable_release_with_verified_asset(self):
        data=listing()
        self.assertEqual(u.release_info(data,'1.0.9').version,V)
        self.assertIsNone(u.release_info(data,V))
        self.assertIsNone(u.release_info(data,'1.1.0'))
        for change in ({'draft':True},{'prerelease':True},{'tag_name':'v1.0.58-beta'},{'assets':[]}):
            self.assertIsNone(u.release_info(dict(data,**change),'1.0.57'))
        for change in ({'digest':None},{'browser_download_url':'https://another.example/a.zip'},
                       {'size':u.MAX_ZIP+1}):
            asset=dict(data['assets'][0],**change)
            self.assertIsNone(u.release_info(dict(data,assets=[asset]),'1.0.57'))

    def test_redirect_requires_exact_trusted_https_host(self):
        handler=u.ReleaseRedirects({'release-assets.githubusercontent.com'})
        for url in ('http://release-assets.githubusercontent.com/file','https://release-assets.githubusercontent.com.evil.test/file','https://release-assets.githubusercontent.com@evil.test/file'):
            with self.assertRaises(ValueError):
                handler.redirect_request(None,None,302,None,{},url)

    def stage(self,data,info=None):
        with patch.object(u,'_open',return_value=BytesIO(data)):
            return u.stage(self.root,u.release_info(info or listing(data),'1.0.57'))

    def test_staging_checks_hash_and_keeps_install_untouched(self):
        data=archive()
        with self.assertRaisesRegex(ValueError,'verification'):
            self.stage(data[:-1]+bytes([data[-1]^1]),listing(data))
        with self.assertRaisesRegex(ValueError,'larger'):
            self.stage(data+b'a',listing(data))
        self.assertEqual(list((self.root/u.DEPOT).iterdir()),[])
        (self.root/'settings.json').write_text('keep me')
        version=self.stage(data)
        self.assertTrue((version.package/'app'/'timeline.py').is_file())
        self.assertIsNone(u.load_active(self.root))
        self.assertEqual((self.root/'settings.json').read_text(),'keep me')

    def test_accepts_the_windows_launcher_name_in_full_archive(self):
        full=archive((PREFIX+'/Start Blue Archive Timeline.bat','setup'))
        staged=self.stage(full)
        self.assertTrue((staged.package/'app'/'timeline.py').is_file())
        self.assertFalse((staged.package/'Start Blue Archive Timeline.bat').exists())

    def test_unsafe_and_case_colliding_names_rejected(self):
        unsafe=('../outside.py','app/../outside.py','app/Bad:thing','app/CON.txt','app/CON .txt','app/with-space ','app/timeline.PY',
                'app/trailing.','app\\bad')
        for name in unsafe:
            with self.subTest(name=name),self.assertRaises(ValueError):
                self.stage(archive((PREFIX+'/'+name,'no')))
        link=zipfile.ZipInfo(PREFIX+'/app/symlink')
        link.create_system=3
        link.external_attr=(stat.S_IFLNK | 0o777)<<16
        with self.assertRaises(ValueError):
            self.stage(archive((link,'../../elsewhere')))
        with self.assertRaisesRegex(ValueError,'do not match'):
            self.stage(archive(version='1.0.57'))

    def test_failed_start_keeps_old_active_then_good_start_switches(self):
        active=self.stage(archive())
        (active.package.parent/'active.txt').write_text(active.package.name,encoding='ascii')
        newer=self.root/u.DEPOT/('v1.0.59-'+'f'*32)
        newer.mkdir()
        staged=u.Staged(newer,'1.0.59')
        child=Mock()
        child.poll.return_value=1
        with patch.object(u.subprocess,'Popen',return_value=child),self.assertRaisesRegex(ValueError,'did not start'):
            u.activate(self.root,staged)
        self.assertEqual(u.load_active(self.root),active)
        (newer/'app').mkdir()
        (newer/'app'/'launch_blue_archive_timeline.pyw').touch()
        (newer/'startup.ready').touch()
        child.poll.return_value=None
        with patch.object(u.subprocess,'Popen',return_value=child):
            u.activate(self.root,staged)
        self.assertEqual(u.load_active(self.root),staged)
        self.assertTrue(active.package.is_dir())
        with self.assertRaisesRegex(ValueError,'already'):
            u.activate(self.root,active)

    def test_bad_pointer_is_ignored(self):
        staged=self.stage(archive())
        (staged.package.parent/'active.txt').write_text('../somewhere',encoding='ascii')
        self.assertIsNone(u.load_active(self.root))
