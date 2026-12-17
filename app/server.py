"""One local TCP request per connection. ASCII, percent-encoded UTF-8 fields."""
import logging, socket, socketserver, threading, time, sys, secrets, shutil
from pathlib import Path
from urllib.parse import quote, unquote

ROOT = Path(__file__).resolve().parents[1]
HOST, PORT = '127.0.0.1', 48371
VERSION = 'autocrop-bridge/0.2.39'
LIMIT = 8 * 1024 * 1024
IDLE = 900


def encode(fields):
    return ('\t'.join(quote(str(v), safe='') for v in fields) + '\n').encode('ascii')


def decode(line):
    if not line.endswith(b'\n'):
        raise ValueError('Incomplete request')
    return [unquote(x, encoding='utf-8', errors='strict') for x in line.rstrip(b'\r\n').decode('ascii').split('\t')]


def request(token, *fields):
    with socket.create_connection((HOST, PORT), timeout=3) as sock:
        sock.sendall(encode([token, *fields]))
        with sock.makefile('rb') as f:
            return decode(f.readline(LIMIT + 1))


class State:
    def __init__(self, token, root=ROOT, process=None):
        self.token = token
        self.root = root
        self.process = process
        self.lock = threading.RLock()
        self.last = time.monotonic()
        self.exit = False
        self.job = None
        self.preview_cache = {}
        self.preview_busy = False

    def parse_cfg(self, mode, ratio, top, bottom, side, threshold, device, flags):
        modes = ('full', 'knee', 'hips', 'waist', 'chest', 'head_shoulders')
        ratios = ('free', 'original', '2:3', '3:4', '4:5', '1:1')
        if mode not in modes or ratio not in ratios or device not in ('auto','cpu','cpu:0','cpu:1','cpu:2','cpu:4','cpu:6','cpu:8'):
            raise ValueError('Invalid settings')
        tilt = flags.endswith('T')
        if tilt: flags = flags[:-1]
        # Accept the optional marker in recorded 0.2.35 actions.
        center = not flags.endswith('D')
        if flags.endswith(('C','D')): flags = flags[:-1]
        margins = [float(x) for x in (top, bottom, side)]
        th = float(threshold)
        if not all(0 <= x <= 100 for x in margins) or not .05 <= th <= .95 or len(flags) != 3 or any(c not in '01' for c in flags):
            raise ValueError('Invalid numeric settings')
        cfg = dict(zip(('recursive', 'overwrite', 'strict'), [c == '1' for c in flags]))
        mode_names = {
            'full': 'Полностью',
            'knee': 'По колено',
            'hips': 'По бедра',
            'waist': 'По пояс',
            'chest': 'По грудь',
            'head_shoulders': 'Голова и плечи',
        }
        cfg.update(
            mode=mode_names[mode],
            ratio={'free': 'Свободные', 'original': 'Исходные'}.get(ratio, ratio),
            top=margins[0], bottom=margins[1], side=margins[2], threshold=th,
            center=center, tilt=tilt, device='cpu', workers=int(device.split(':')[1]) if ':' in device else 0,
        )
        return cfg

    def dispatch(self, args):
        if len(args) < 2 or not secrets.compare_digest(args[0], self.token):
            return ['ERR', 'Authentication failed']
        cmd, *a = args[1:]
        if cmd in ('preview','document_preview','document_crop'):
            if len(a)<9: return ['ERR','Invalid preview request']
            cfg=self.parse_cfg(*a[:8])
            with self.lock:
                if self.exit or self.preview_busy or (self.job and self.job['status']=='running'):
                    return ['ERR','Сервер занят']
                self.preview_busy=True
                self.last=time.monotonic()
            try:
                from engine import preview_one,iter_images
                preview_dir=self.root/'preview'
                if cmd == 'preview':
                    photo=next(iter_images(a[8:],cfg['recursive']),None)
                    if photo is None: return ['ERR','В выбранных папках нет подходящих фотографий']
                    out,detail=preview_one(photo,cfg,preview_dir,cache=self.preview_cache)
                    return ['OK',str(out),detail,str(photo)]
                if len(a)!=9:
                    return ['ERR','Ожидается один временный JPEG']
                photo=Path(a[8])
                if photo.suffix.lower() not in ('.jpg','.jpeg') or not photo.is_file():
                    return ['ERR','Временный JPEG Photoshop недоступен']
                if cmd == 'document_crop':
                    coords,detail=preview_one(photo,cfg,preview_dir,cache=self.preview_cache,
                                              document=True,geometry_only=True)
                    return ['OK','',detail,*coords]
                out,detail,coords=preview_one(photo,cfg,preview_dir,cache=self.preview_cache,document=True)
                return ['OK',str(out),detail,*coords]
            finally:
                with self.lock:
                    self.preview_busy=False
                    self.last=time.monotonic()
        with self.lock:
            self.last = time.monotonic()
            if cmd == 'ping':
                return ['OK', VERSION]
            request_id=None
            if cmd=='start_id':
                if not a or len(a[0])!=24 or any(c not in '0123456789abcdef' for c in a[0]):
                    return ['ERR','Invalid request ID']
                request_id=a.pop(0)
                if self.job and request_id==self.job['id']:
                    return ['OK',request_id]
                cmd='start'
            if cmd == 'active':
                return ['OK', self.job['id'] if self.job and self.job['status'] == 'running' else '']
            if cmd in ('shutdown','start') and self.preview_busy: return ['ERR','Выполняется предпросмотр']
            if cmd == 'shutdown':
                if self.job and self.job['status'] == 'running':
                    return ['ERR', 'Processing in progress; stop it first']
                self.exit = True
                return ['OK']
            if cmd == 'start':
                if self.exit:
                    return ['ERR', 'Server is stopping']
                if self.job and self.job['status'] == 'running':
                    return ['ERR', 'Другое задание ещё выполняется. Новое задание не запущено.']
                if len(a) < 9:
                    return ['ERR', 'Invalid start request']
                mode, ratio, top, bottom, side, threshold, device, flags, *paths = a
                if not paths:
                    raise ValueError('Source unavailable')
                cfg = self.parse_cfg(mode, ratio, top, bottom, side, threshold, device, flags)
                jid = request_id or secrets.token_hex(12)
                job = dict(id=jid, status='running', done=0, total=0, last='Подготовка…', summary='', stage='Запуск', current='', stop=threading.Event())
                self.job = job
                try:
                    threading.Thread(target=self.worker, args=(job, paths, cfg), daemon=True).start()
                except Exception:
                    self.job=None
                    raise
                return ['OK', jid]
            if cmd in ('poll', 'cancel'):
                j = self.job
                if not j or a != [j['id']]:
                    return ['ERR', 'Unknown job']
                if cmd == 'cancel':
                    j['stop'].set()
                    return ['OK']
                return ['OK', j['status'], j['done'], j['total'], j.get('stage', ''), j.get('current', ''), j['summary'], j.get('detail','')]
            return ['ERR', 'Unknown command']

    def worker(self, j, paths, cfg):
        def emit(k, v):
            with self.lock:
                if k == 'progress':
                    j['done'], j['total'] = v
                elif k == 'file':
                    j['stage'],j['current'],j['detail']=v
                elif k == 'log':
                    text=str(v)
                    j['last']=text
                    if text.startswith(('Поиск фотографий','Фотографий:', 'CPU:', 'Загрузка моделей:')):
                        j['stage']=text
                    logging.info('%s',text)
        status = 'done'
        summary = ''
        try:
            process = self.process
            if process is None:
                from engine import process
            result = process(paths, cfg, j['stop'], emit)
            status = result if result in ('done','cancelled') else ('cancelled' if j['stop'].is_set() and j['done']<j['total'] else 'done')
            with self.lock:
                summary = j['last']
        except Exception as e:
            logging.exception('Worker failed')
            status = 'error'
            summary = str(e)
        finally:
            with self.lock:
                j['status'] = status
                j['summary'] = summary
                self.last = time.monotonic()


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(8)
        try:
            line = self.rfile.readline(LIMIT + 1)
            if not line:
                return
            if len(line) > LIMIT:
                raise ValueError('Request too large')
            result = self.server.state.dispatch(decode(line))
        except Exception as e:
            result = ['ERR', str(e)]
        try:
            self.wfile.write(encode(result))
        except OSError:
            pass


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = False
    block_on_close = True
    allow_reuse_address = False
    def __init__(self, state, addr=(HOST, PORT)):
        self.state = state
        super().__init__(addr, Handler)
        self.timeout = .5


def main():
    token = (ROOT / 'token.txt').read_text('ascii').strip()
    if '--shutdown' in sys.argv:
        try:
            r = request(token, 'shutdown')
        except (ConnectionRefusedError, ConnectionResetError):
            return 0
        if r[0] != 'OK':
            print(r[1])
            return 1
        for _ in range(40):
            time.sleep(.25)
            try:
                with socket.create_connection((HOST, PORT), timeout=.5):
                    pass
            except OSError:
                return 0
        print('Server did not stop')
        return 1
    from logging.handlers import RotatingFileHandler
    logging.basicConfig(handlers=[RotatingFileHandler(ROOT/'autocrop_server.log',maxBytes=4194304,backupCount=2,encoding='utf-8')],level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    state = State(token)
    try:
        with Server(state) as server:
            shutil.rmtree(ROOT / 'preview', ignore_errors=True)
            while True:
                server.handle_request()
                with state.lock:
                    busy = state.preview_busy or (state.job and state.job['status'] == 'running')
                    if state.exit or (not busy and time.monotonic() - state.last > IDLE):
                        break
    except OSError:
        logging.exception('TCP startup failed')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
