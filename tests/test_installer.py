import contextlib
import hashlib
import io
import sys
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('install_runtime', ROOT/'setup'/'install_runtime.py')
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.installer = mod.Installer(self.root, 'curl.exe', ROOT)
        self.data = b'test model'
        self.digest = hashlib.sha256(self.data).hexdigest()
    def tearDown(self):
        self.tmp.cleanup()
    def fake_download(self, *args, **kwargs):
        Path(args[args.index('--output')+1]).write_bytes(self.data)
    def test_existing_model_skipped(self):
        path = self.root/'models'/'test.onnx'
        path.parent.mkdir()
        path.write_bytes(self.data)
        with patch.object(self.installer,'run') as run:
            self.installer.download('test.onnx','https://example.com/model',self.digest)
            run.assert_not_called()
    def test_download_verified(self):
        with patch.object(self.installer,'run',side_effect=self.fake_download):
            self.installer.download('test.onnx','https://example.com/model',self.digest)
        self.assertEqual((self.root/'models'/'test.onnx').read_bytes(), self.data)
        self.assertFalse((self.root/'models'/'test.onnx.part').exists())
    def test_invalid_download_keeps_existing(self):
        path=self.root/'models'/'test.onnx'
        path.parent.mkdir();path.write_bytes(b'old')
        with patch.object(self.installer,'run',side_effect=self.fake_download):
            with self.assertRaisesRegex(RuntimeError,'SHA256 mismatch'):
                self.installer.download('test.onnx','https://example.com/model','0'*64)
        self.assertEqual(path.read_bytes(),b'old')
        self.assertFalse(path.with_suffix('.onnx.part').exists())
    def test_busy_server_preserves_marker(self):
        marker=self.root/'runtime_version.txt';marker.write_text(mod.VERSION)
        with patch.object(mod,'stop_server',side_effect=RuntimeError('busy')):
            with self.assertRaisesRegex(RuntimeError,'busy'):
                self.installer.install()
        self.assertEqual(marker.read_text(),mod.VERSION)
    def test_pip_tls_scope(self):
        with patch.object(self.installer,'run') as run:
            self.installer.pip('test==1')
        args=run.call_args.args
        self.assertEqual([args[i+1] for i,v in enumerate(args) if v=='--allow-insecure-host'],['pypi.org','files.pythonhosted.org'])

    def test_native_64bit_curl_ignores_sysnative(self):
        for folder in ('System32', 'Sysnative'):
            (self.root/folder).mkdir()
            (self.root/folder/'curl.exe').touch()
        self.assertEqual(mod.resolve_system_curl(self.root, 8), self.root/'System32'/'curl.exe')

    def test_wow64_prefers_sysnative(self):
        for folder in ('System32', 'Sysnative'):
            (self.root/folder).mkdir()
            (self.root/folder/'curl.exe').touch()
        self.assertEqual(mod.resolve_system_curl(self.root, 4), self.root/'Sysnative'/'curl.exe')

    def test_missing_native_curl_does_not_use_sysnative(self):
        (self.root/'Sysnative').mkdir()
        (self.root/'Sysnative'/'curl.exe').touch()
        with self.assertRaisesRegex(FileNotFoundError, 'System32'):
            mod.resolve_system_curl(self.root, 8)

    def test_bootstrap_does_not_pass_wow64_path(self):
        bat = (ROOT/'install_runtime.bat').read_text()
        line = next(s for s in bat.splitlines() if '"%BASE%" -I -u' in s)
        self.assertNotIn('%CURL%', line)
        self.assertNotIn('Kaspersky', bat)

    def test_live_output_and_log_include_stdout_stderr_and_cr(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertTrue(self.installer.run(sys.executable, '-u', '-c',
                "import sys; sys.stdout.write('one\\r'); sys.stdout.flush(); sys.stderr.write('two\\n')"))
        self.assertIn('one\rtwo\n', buf.getvalue())
        self.assertIn(b'one\rtwo\n', self.installer.log.read_bytes())

    def test_live_heartbeat_when_silent(self):
        buf = io.StringIO()
        with patch.object(mod, 'HEARTBEAT_SECONDS', .05), contextlib.redirect_stdout(buf):
            self.assertTrue(self.installer.run(sys.executable, '-u', '-c',
                "import time; time.sleep(.25); print('ready')"))
        self.assertIn('Still working...', buf.getvalue())
        self.assertIn('ready', buf.getvalue())
        self.assertIn(b'Still working...', self.installer.log.read_bytes())

    def test_live_nonzero_exit(self):
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, 'exit code 7'):
                self.installer.run(sys.executable, '-c', "import sys; sys.exit(7)")

    def test_quiet_probe_logs_without_console_noise(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertFalse(self.installer.run(sys.executable, '-c',
                "import sys; print('probe'); sys.exit(1)", check=False, live=False))
        self.assertEqual(buf.getvalue(), '')
        self.assertIn(b'probe', self.installer.log.read_bytes())

    def test_cpu_migration_removes_only_legacy_packages(self):
        installed = {'onnxruntime-gpu', 'onnxruntime', *mod.LEGACY_CUDA_PACKAGES, 'mediapipe'}
        actions = []
        def remove(name):
            if name in installed:
                actions.append(('remove',name)); installed.remove(name)
        def pip(*args):
            actions.append(('pip',args)); installed.add('onnxruntime')
        with patch.object(self.installer,'has',side_effect=lambda n:n in installed), patch.object(self.installer,'remove',side_effect=remove), patch.object(self.installer,'pip',side_effect=pip):
            self.installer.install_cpu_dependencies()
        self.assertEqual(installed, {'onnxruntime','mediapipe'})
        self.assertEqual(actions[:2], [('remove','onnxruntime'),('remove','onnxruntime-gpu')])
        self.assertEqual(actions[-1],('pip',('-r',self.root/'setup'/'requirements.txt')))

    def test_cpu_update_keeps_existing_cpu_package(self):
        with patch.object(self.installer,'has',side_effect=lambda n:n=='onnxruntime'), patch.object(self.installer,'remove') as remove, patch.object(self.installer,'pip') as pip:
            self.installer.install_cpu_dependencies()
        self.assertNotIn(('onnxruntime',), [c.args for c in remove.call_args_list])
        pip.assert_called_once_with('-r',self.root/'setup'/'requirements.txt')

    def test_cache_cleanup_is_private(self):
        cache=self.root/'tools'/'cache';cache.mkdir(parents=True)
        with patch.object(self.installer,'run') as run:
            self.installer.clean_private_cache()
        run.assert_called_once_with(self.installer.uv,'cache','clean','--cache-dir',cache)

    def test_cache_cleanup_missing(self):
        with patch.object(self.installer,'run') as run:
            self.installer.clean_private_cache()
        run.assert_not_called()

    def test_cache_cleanup_refuses_redirect(self):
        (self.root/'tools').mkdir()
        target=self.root/'other'; target.mkdir()
        (self.root/'tools'/'cache').symlink_to(target,target_is_directory=True)
        with patch.object(self.installer,'run') as run:
            with self.assertRaisesRegex(RuntimeError,'Unexpected private cache'):
                self.installer.clean_private_cache()
            run.assert_not_called()

    def test_requirements_cpu_only(self):
        req=(ROOT/'setup'/'requirements.txt').read_text()
        self.assertIn('onnxruntime==1.26.0',req)
        self.assertNotIn('onnxruntime-gpu',req)
        self.assertNotIn('nvidia-',req)
        self.assertFalse((ROOT/'setup'/'gpu.txt').exists())

    def test_exiftool_offline_zip(self):
        import zipfile,types
        source=self.root/'source';source.mkdir();(self.root/'tools').mkdir()
        archive=source/mod.EXIFTOOL_ZIP
        with zipfile.ZipFile(archive,'w') as z:
            z.writestr('exiftool-13.64_64/exiftool(-k).exe',b'test exe')
            z.writestr('exiftool-13.64_64/exiftool_files/lib/test.pm',b'test data')
        self.installer.source=source
        with patch.object(mod,'EXIFTOOL_SHA256',mod.sha256(archive)),patch.object(mod.subprocess,'run',return_value=types.SimpleNamespace(returncode=0,stdout=b'13.64\n')),patch.object(self.installer,'run') as download:
            self.installer.install_exiftool();self.installer.install_exiftool();download.assert_not_called()
        self.assertEqual((self.root/'tools'/'exiftool'/'exiftool.exe').read_bytes(),b'test exe')
        self.assertTrue((self.root/'tools'/'exiftool'/'exiftool_files'/'lib'/'test.pm').exists())

    def test_exiftool_bad_checksum(self):
        source=self.root/'source';source.mkdir();(self.root/'tools').mkdir()
        (source/mod.EXIFTOOL_ZIP).write_bytes(b'wrong archive');self.installer.source=source
        with self.assertRaisesRegex(RuntimeError,'SHA256 mismatch'): self.installer.install_exiftool()
        self.assertFalse((self.root/'tools'/'exiftool').exists())
