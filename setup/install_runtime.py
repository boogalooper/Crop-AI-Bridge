"""Private Auto Crop runtime installer, invoked by managed CPython. No PS."""
import codecs
import hashlib
import logging
import os
from pathlib import Path
import queue
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import tempfile
import zipfile
from urllib.parse import quote, unquote

VERSION = 'autocrop-bridge/0.2.21'  # write-only protocol; matching JSX required
GEOCALIB_NAME = 'geocalib-up.onnx'
GEOCALIB_SHA256 = '1a1134acf3d20cf768a9a8d233c2fe676a79f9f32d8153ecc17ee354864b893c'
MODELS = (
    ('yolox_s.onnx', 'https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx', 'c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063'),
    ('pose_landmarker_lite.task', 'https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task', '59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a'),
)
EXIFTOOL_VERSION = '13.64'
EXIFTOOL_ZIP = 'exiftool-13.64_64.zip'
EXIFTOOL_URLS = (
    'https://downloads.sourceforge.net/project/exiftool/'+EXIFTOOL_ZIP,
    'https://sourceforge.net/projects/exiftool/files/'+EXIFTOOL_ZIP+'/download',
)
EXIFTOOL_SHA256 = '72c29c44d1e860eebcaefa71692d979af9858fe9a6d7d791a5e7f1dac77804af'
HEARTBEAT_SECONDS = 10
# Only packages installed by earlier Auto Crop AI GPU revisions.
LEGACY_CUDA_PACKAGES = (
    'nvidia-cudnn-cu12', 'nvidia-cublas-cu12', 'nvidia-cufft-cu12',
    'nvidia-curand-cu12', 'nvidia-nvjitlink-cu12',
    'nvidia-cuda-nvrtc-cu12', 'nvidia-cuda-runtime-cu12',
)
PIP_FLAGS = ('--only-binary=:all:', '--allow-insecure-host', 'pypi.org', '--allow-insecure-host', 'files.pythonhosted.org', '--index-url', 'https://pypi.org/simple')

def resolve_system_curl(system_root, pointer_size):
    # Sysnative is a virtual alias visible only to WOW64 (32-bit) callers.
    # The private Python is 64-bit, even when the parent CMD is 32-bit.
    root = Path(system_root)
    if pointer_size == 4:
        candidate = root / 'Sysnative' / 'curl.exe'
        if candidate.is_file():
            return candidate
    candidate = root / 'System32' / 'curl.exe'
    if not candidate.is_file():
        raise FileNotFoundError(f'System curl.exe not found: {candidate}')
    return candidate


def sha256(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()

SERVER_ADDRESS = ('127.0.0.1', 48371)
SERVER_REPLY_TIMEOUT = 15
SERVER_STOP_TIMEOUT = 30
SERVER_STOP_ATTEMPTS = 3


def windows_tcp_listener_rows():
    """Return IPv4 LISTEN rows directly from Windows IP Helper (no TCP probe)."""
    import ctypes
    from ctypes import wintypes
    api = ctypes.WinDLL('iphlpapi', use_last_error=True).GetExtendedTcpTable
    api.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD),
                    wintypes.BOOL, wintypes.ULONG, ctypes.c_int, wintypes.ULONG]
    api.restype = wintypes.DWORD
    size = wintypes.DWORD(0)
    # AF_INET, TCP_TABLE_OWNER_PID_LISTENER. Retry if the table grows.
    result = api(None, ctypes.byref(size), False, 2, 3, 0)
    if result not in (0, 122):
        raise OSError(f'GetExtendedTcpTable sizing failed: {result}')
    for _ in range(5):
        if not 4 <= size.value <= 64 * 1024 * 1024:
            raise OSError(f'Invalid TCP table size: {size.value}')
        buf = ctypes.create_string_buffer(size.value)
        result = api(buf, ctypes.byref(size), False, 2, 3, 0)
        if result == 122:
            continue
        if result != 0:
            raise OSError(f'GetExtendedTcpTable failed: {result}')
        return parse_tcp_listener_rows(buf.raw[:size.value])
    raise OSError('TCP listener table changed repeatedly')


def parse_tcp_listener_rows(data):
    # DWORD count followed by MIB_TCPROW_OWNER_PID (six DWORDs).
    if len(data) < 4:
        raise OSError('Truncated TCP table')
    count, = struct.unpack_from('<I', data)
    if count > (len(data) - 4) // 24:
        raise OSError('Truncated TCP listener rows')
    for i in range(count):
        state, addr, port, _, _, pid = struct.unpack_from('<6I', data, 4 + i * 24)
        if state == 2:  # MIB_TCP_STATE_LISTEN
            yield socket.inet_ntoa(struct.pack('<I', addr)), socket.ntohs(port & 0xffff), pid


def windows_server_is_listening():
    host, port = SERVER_ADDRESS
    owners = [pid for addr, p, pid in windows_tcp_listener_rows()
              if p == port and addr in (host, '0.0.0.0')]
    logging.info('Windows TCP listener check %s:%s: %s', host, port,
                 f'LISTEN PID(s) {owners}' if owners else 'no listener')
    return bool(owners)


def server_is_listening():
    # On Windows, query the OS table rather than interpreting a firewall timeout.
    # If the table cannot be read, use the conservative TCP fallback.
    if sys.platform == 'win32':
        try:
            return windows_server_is_listening()
        except (OSError, ValueError, AttributeError) as exc:
            logging.warning('Cannot read Windows TCP listener table: %s', exc)
    try:
        with socket.create_connection(SERVER_ADDRESS, timeout=1):
            return True
    except ConnectionRefusedError:
        return False
    except OSError as exc:
        logging.warning('Cannot verify server port: %s', exc)
        return True


def wait_for_server_stop(timeout):
    deadline = time.monotonic() + timeout
    while True:
        if not server_is_listening():
            time.sleep(.5)
            if not server_is_listening():
                return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(.5)


def stop_server(root):
    print('  Checking running Auto Crop AI server...', flush=True)
    if not server_is_listening():
        print('  Server is not running.', flush=True)
        return
    # Do not terminate an arbitrary process on this port. Request authenticated
    # shutdown, and never modify the environment while the port remains occupied.
    token_path = root / 'token.txt'
    try:
        token = token_path.read_text('ascii').strip()
    except (OSError, UnicodeError) as exc:
        raise RuntimeError('Cannot read server token. Close Bridge and stop only the Auto Crop AI server, then retry.') from exc
    if not token:
        raise RuntimeError('Server token is empty. Close Bridge and stop only the Auto Crop AI server, then retry.')
    for attempt in range(1, SERVER_STOP_ATTEMPTS + 1):
        print(f'  Stopping previous server (attempt {attempt}/{SERVER_STOP_ATTEMPTS})...', flush=True)
        try:
            with socket.create_connection(SERVER_ADDRESS, timeout=3) as sock:
                sock.settimeout(SERVER_REPLY_TIMEOUT)
                sock.sendall((quote(token, safe='') + '\tshutdown\n').encode('ascii'))
                with sock.makefile('rb') as f:
                    line = f.readline(4096)
            if line.endswith(b'\n'):
                fields = [unquote(x) for x in line.decode('ascii').rstrip('\r\n').split('\t')]
                if fields[0] == 'ERR':
                    raise RuntimeError('Server refused shutdown: ' + ' '.join(fields[1:]) + '. Stop processing in Bridge, close Bridge and retry.')
                if fields[0] != 'OK':
                    raise RuntimeError('Unexpected server reply. Close Bridge and stop only the Auto Crop AI server, then retry.')
                logging.info('Server acknowledged shutdown')
                print('  Waiting for server to exit...', flush=True)
                if wait_for_server_stop(SERVER_STOP_TIMEOUT):
                    print('  Previous server stopped.', flush=True)
                    return
                break  # Accepted shutdown: do not send another command.
            logging.warning('Server closed connection before complete shutdown reply')
        except (OSError, UnicodeError) as exc:
            logging.warning('Shutdown attempt %s: %s: %s', attempt, type(exc).__name__, exc)
            print(f'  No complete server reply: {exc}', flush=True)
        # Older daemon-thread servers may exit before sending the ACK.
        if wait_for_server_stop(3):
            print('  Previous server stopped.', flush=True)
            return
    raise RuntimeError('Auto Crop AI server did not stop (TCP 127.0.0.1:48371). Close Bridge, stop only its AutoCropAIRuntime pythonw.exe if still running, then retry. Existing runtime has not been changed.')

class Installer:
    def __init__(self, root, curl, source):
        self.root, self.curl, self.source = root, curl, source
        self.uv = root / 'tools' / 'uv' / 'uv.exe'
        self.venv = root / 'venv'
        self.py = self.venv / 'Scripts' / 'python.exe'
        self.log = root / 'autocrop_install.log'
    def run(self, *args, check=True, live=True):
        args = list(map(str, args))
        logging.info('Command: %s', subprocess.list2cmdline(args))
        if not live:
            with self.log.open('ab') as out:
                result = subprocess.run(args, stdout=out, stderr=subprocess.STDOUT, cwd=self.root)
            code = result.returncode
        else:
            code = self.run_live(args)
        logging.info('Exit code: %s', code)
        if check and code:
            raise RuntimeError(f'{Path(args[0]).name} exit code {code}; see log')
        return code == 0

    def run_live(self, args):
        """Tee child output, including curl's carriage-return progress, to the log.

        A reader thread allows a heartbeat even while a child is silent.
        Do not invent percentages for uv's parallel package downloads.
        """
        start = time.monotonic()
        messages = queue.Queue(maxsize=128)
        decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        env = os.environ.copy()
        env.update(PYTHONUNBUFFERED='1', UV_NO_COLOR='1')
        with self.log.open('ab') as out, subprocess.Popen(
            args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            cwd=self.root, env=env,
        ) as process:
            def read_output():
                try:
                    while True:
                        chunk = process.stdout.read1(8192)
                        if not chunk:
                            break
                        messages.put(chunk)
                except Exception as exc:
                    messages.put(exc)
                finally:
                    messages.put(None)

            reader = threading.Thread(target=read_output, daemon=True)
            reader.start()
            try:
                while True:
                    try:
                        chunk = messages.get(timeout=HEARTBEAT_SECONDS)
                    except queue.Empty:
                        elapsed = int(time.monotonic() - start)
                        msg = f'\n  Still working... {elapsed // 60}m {elapsed % 60:02d}s elapsed\n'
                        print(msg, end='', flush=True)
                        out.write(msg.encode('utf-8')); out.flush()
                        continue
                    if chunk is None:
                        tail = decoder.decode(b'', final=True)
                        if tail:
                            self.console_write(tail)
                        break
                    if isinstance(chunk, Exception):
                        raise chunk
                    out.write(chunk); out.flush()
                    self.console_write(decoder.decode(chunk))
                code = process.wait()
                reader.join()
            except BaseException:
                if process.poll() is None:
                    process.kill()
                process.wait()
                raise
        elapsed = int(time.monotonic() - start)
        print(f'\n  Finished in {elapsed // 60}m {elapsed % 60:02d}s (exit {code}).', flush=True)
        return code

    @staticmethod
    def console_write(text):
        # Avoid aborting installation if a legacy CMD code page cannot display
        # some character; the original bytes remain in the full log.
        try:
            sys.stdout.write(text)
        except UnicodeEncodeError:
            encoding = sys.stdout.encoding or 'utf-8'
            sys.stdout.write(text.encode(encoding, 'replace').decode(encoding))
        sys.stdout.flush()

    def download(self, name, url, expected):
        dest = self.root / 'models' / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists() and sha256(dest) == expected:
            logging.info('Verified existing %s', name)
            print(f'  {name}: already downloaded, SHA256 OK.', flush=True)
            return
        print(f'  Downloading {name}...', flush=True)
        part = dest.with_suffix(dest.suffix + '.part')
        try:
            self.run(self.curl, '--fail', '--location', '--retry', '4', '--retry-delay', '2', '--connect-timeout', '30', '--max-time', '600', '--proto', '=https', '--proto-redir', '=https', '--output', part, url)
            if sha256(part) != expected:
                raise RuntimeError('SHA256 mismatch: ' + name)
            os.replace(part, dest)
            print(f'  {name}: SHA256 OK.', flush=True)
        finally:
            part.unlink(missing_ok=True)
    def install_bundled_model(self,name,expected):
        source = self.source/'models'/name
        dest = self.root/'models'/name
        if dest.is_file() and sha256(dest)==expected:
            return
        if not source.is_file():
            raise RuntimeError(f'{name} is missing. Extract the full ZIP before installation.')
        dest.parent.mkdir(parents=True,exist_ok=True)
        part = dest.with_suffix('.onnx.part')
        try:
            shutil.copyfile(source,part)
            if sha256(part)!=expected:
                raise RuntimeError('SHA256 mismatch: '+name)
            os.replace(part,dest)
        finally:
            part.unlink(missing_ok=True)

    def install_exiftool(self):
        print('  ExifTool '+EXIFTOOL_VERSION+' (JPEG/TIFF/DNG metadata)...', flush=True)
        dest=self.root/'tools'/'exiftool'
        exe=dest/'exiftool.exe'
        def version_ok(path):
            if not path.is_file(): return False
            try:
                r=subprocess.run([str(path),'-ver'],capture_output=True,timeout=30)
                return r.returncode==0 and r.stdout.decode('ascii','replace').strip()==EXIFTOOL_VERSION
            except (OSError,subprocess.TimeoutExpired): return False
        if version_ok(exe) and (dest/'exiftool_files').is_dir():
            print('  ExifTool already installed.',flush=True);return
        with tempfile.TemporaryDirectory(prefix='exiftool-install-',dir=self.root/'tools') as tmp:
            work=Path(tmp); archive=work/EXIFTOOL_ZIP
            offline=self.source/EXIFTOOL_ZIP
            if offline.is_file(): shutil.copyfile(offline,archive)
            else:
                for url in EXIFTOOL_URLS:
                    try:
                        self.run(self.curl,'--fail','--location','--retry','2','--connect-timeout','30','--max-time','300','--proto','=https','--proto-redir','=https','--output',archive,url)
                        if sha256(archive)==EXIFTOOL_SHA256: break
                    except Exception as exc: logging.warning('ExifTool download: %s',exc)
                    archive.unlink(missing_ok=True)
                else: raise RuntimeError('ExifTool download failed. Download '+EXIFTOOL_ZIP+' manually to installer folder and retry.')
            if sha256(archive)!=EXIFTOOL_SHA256: raise RuntimeError('ExifTool SHA256 mismatch')
            unpack=work/'unpack';unpack.mkdir()
            with zipfile.ZipFile(archive) as z:
                for entry in z.infolist():
                    target=(unpack/entry.filename).resolve()
                    if not target.is_relative_to(unpack.resolve()): raise RuntimeError('Unsafe ZIP path')
                z.extractall(unpack)
            candidates=list(unpack.rglob('exiftool(-k).exe'))+list(unpack.rglob('exiftool.exe'))
            if len(candidates)!=1: raise RuntimeError('Unexpected ExifTool archive contents')
            src=candidates[0].parent
            if not (src/'exiftool_files').is_dir(): raise RuntimeError('ExifTool support files missing')
            candidate=src/'exiftool.exe'
            if candidates[0]!=candidate: candidates[0].rename(candidate)
            if not version_ok(candidate): raise RuntimeError('ExifTool version/self-test failed')
            # Replace only the dedicated tool after verifying the extracted copy.
            if dest.exists(): shutil.rmtree(dest)
            shutil.copytree(src,dest)
            if not version_ok(exe): raise RuntimeError('Installed ExifTool failed verification')
            print('  ExifTool installed; SHA256 and version OK.',flush=True)

    def pip(self, *args):
        self.run(self.uv, 'pip', 'install', '--python', self.py, *PIP_FLAGS, *args)
    def has(self, name):
        return self.run(self.py, '-I', '-c', 'import importlib.metadata as m,sys; sys.exit(0 if any(d.metadata.get("Name", "").lower().replace("_", "-")==sys.argv[1].lower().replace("_", "-") for d in m.distributions()) else 1)', name, check=False, live=False)
    def remove(self, name):
        if self.has(name):
            self.run(self.uv, 'pip', 'uninstall', '--python', self.py, name)
    def install_cpu_dependencies(self):
        print('  [4a] Removing legacy GPU packages (if installed)...', flush=True)
        # CPU and GPU wheels share the onnxruntime package directory.
        # If both exist, remove both before installing a clean CPU wheel.
        if self.has('onnxruntime-gpu'):
            self.remove('onnxruntime')
            self.remove('onnxruntime-gpu')
        for name in LEGACY_CUDA_PACKAGES:
            self.remove(name)
        print('  [4b] CPU dependencies...', flush=True)
        self.pip('-r', self.root / 'setup' / 'requirements.txt')
        for name in ('onnxruntime-gpu', *LEGACY_CUDA_PACKAGES):
            if self.has(name):
                raise RuntimeError(f'Legacy GPU package remains installed: {name}')

    def clean_private_cache(self):
        # Do not touch the user's global uv cache or other JazzyScripts runtimes.
        cache = self.root / 'tools' / 'cache'
        if cache.exists():
            if cache.is_symlink() or cache.resolve() != self.root.resolve() / 'tools' / 'cache':
                raise RuntimeError('Unexpected private cache location; refusing cleanup')
            print('  Cleaning private download cache...', flush=True)
            self.run(self.uv, 'cache', 'clean', '--cache-dir', cache)

    def validate_venv(self):
        return self.py.exists() and (self.venv / 'Scripts' / 'pythonw.exe').exists() and self.run(self.py, '-I', '-c', 'import sys,struct,pathlib; assert sys.version_info[:3]==(3,11,16); assert struct.calcsize("P")==8; assert pathlib.Path(sys.prefix).resolve()==pathlib.Path(sys.argv[1]).resolve(); assert pathlib.Path(sys.base_prefix).resolve()==pathlib.Path(sys.argv[2]).resolve()', self.venv, Path(sys.executable).parent, check=False, live=False)
    def install(self):
        stop_server(self.root)
        marker = self.root / 'runtime_version.txt'
        marker.unlink(missing_ok=True)
        print('[3/6] Virtual environment...', flush=True)
        if not self.validate_venv():
            print('  Creating or repairing environment...', flush=True)
            self.run(self.uv, 'venv', self.venv, '--python', sys.executable, '--relocatable', '--allow-existing', '--no-project', '--no-python-downloads')
        if not self.validate_venv():
            raise RuntimeError('Virtual environment validation failed')
        print('  Private Python environment verified.', flush=True)
        for name in ('app', 'setup'):
            src, dst = self.source / name, self.root / name
            if src.resolve() != dst.resolve():
                shutil.copytree(src, dst, dirs_exist_ok=True, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        for name in ('bootstrap.ps1', 'install.ps1', 'repair_venv.ps1'):
            (self.root / 'setup' / name).unlink(missing_ok=True)
        print('[4/6] Installing dependencies...', flush=True)
        self.install_cpu_dependencies()
        for obsolete in (self.root / 'setup' / 'gpu.txt', self.root / 'app' / 'cuda_runtime.py'):
            obsolete.unlink(missing_ok=True)
        print('[5/6] Model downloads and SHA256 checks...', flush=True)
        for i, model in enumerate(MODELS, 1):
            print(f'  Model {i}/{len(MODELS)}: {model[0]}', flush=True)
            self.download(*model)
        self.install_bundled_model(GEOCALIB_NAME,GEOCALIB_SHA256)
        self.install_exiftool()
        print('[6/6] Dependency and inference self-test...', flush=True)
        self.run(self.uv, 'pip', 'check', '--python', self.py)
        self.run(self.py, self.root / 'app' / 'check_install.py')
        if not self.validate_venv():
            raise RuntimeError('Final venv validation failed')
        token = self.root / 'token.txt'
        try:
            value=token.read_text('ascii').strip()
        except (FileNotFoundError,UnicodeError):
            value=''
        if len(value)!=64 or any(c not in '0123456789abcdef' for c in value):
            token.write_text(secrets.token_hex(32), encoding='ascii')
        shutil.copyfile(self.root / 'setup' / 'launcher.vbs', self.root / 'launcher.vbs')
        # Cache is disposable; a cleanup failure must not invalidate a tested runtime.
        try:
            self.clean_private_cache()
        except Exception as exc:
            logging.exception('Private cache cleanup failed')
            print(f'  Warning: private cache cleanup failed: {exc}', flush=True)
        marker.write_text(VERSION, encoding='ascii')
        logging.info('Runtime ready')

def main():
    root = Path(sys.argv[1])
    logging.basicConfig(filename=root / 'autocrop_install.log', level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s', encoding='utf-8')
    try:
        curl = resolve_system_curl(os.environ['SystemRoot'], struct.calcsize('P'))
        logging.info('Model downloader (Python %s-bit): %s', struct.calcsize('P') * 8, curl)
        Installer(root, curl, Path(__file__).resolve().parents[1]).install()
    except Exception as exc:
        logging.exception('Installation failed')
        print(f'Installation failed: {exc}', file=sys.stderr)
        return 1
    return 0

if __name__ == '__main__':
    sys.exit(main())
