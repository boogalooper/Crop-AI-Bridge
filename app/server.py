"""One local TCP request per connection. ASCII, percent-encoded UTF-8 fields."""
import logging, socket, socketserver, threading, time, sys, secrets, shutil
from pathlib import Path
from urllib.parse import quote, unquote
ROOT=Path(__file__).resolve().parents[1]
HOST,PORT='127.0.0.1',48371
VERSION='autocrop-bridge/0.2.5'
LIMIT=8*1024*1024
IDLE=900

def encode(fields):
    return ('\t'.join(quote(str(v),safe='') for v in fields)+'\n').encode('ascii')
def decode(line):
    if not line.endswith(b'\n'): raise ValueError('Incomplete request')
    return [unquote(x,encoding='utf-8',errors='strict') for x in line.rstrip(b'\r\n').decode('ascii').split('\t')]

def request(token,*fields):
    with socket.create_connection((HOST,PORT),timeout=3) as sock:
        sock.sendall(encode([token,*fields]))
        with sock.makefile('rb') as f: return decode(f.readline(LIMIT+1))

class State:
    def __init__(self, token, root=ROOT, process=None):
        self.token=token; self.root=root; self.process=process; self.lock=threading.RLock()
        self.last=time.monotonic(); self.exit=False; self.job=None
    def dispatch(self, args):
        if len(args)<2 or not secrets.compare_digest(args[0],self.token): return ['ERR','Authentication failed']
        cmd,*a=args[1:]
        with self.lock:
            self.last=time.monotonic()
            if cmd=='ping': return ['OK',VERSION]
            if cmd=='active':
                return ['OK',self.job['id'] if self.job and self.job['status']=='running' else '']
            if cmd=='shutdown':
                if self.job and self.job['status']=='running': return ['ERR','Processing in progress; stop it first']
                self.exit=True; return ['OK']
            if cmd=='start':
                if self.exit: return ['ERR','Server is stopping']
                if self.job and self.job['status']=='running': return ['ERR','Another job is running']
                if len(a)<9: return ['ERR','Invalid start request']
                mode,ratio,top,bottom,side,threshold,device,flags,*paths=a
                if mode not in ('full','waist','chest') or ratio not in ('free','original','2:3','3:4','4:5','1:1') or device not in ('auto','cpu','cpu:0','cpu:1','cpu:2','cpu:4','cpu:6','cpu:8'): raise ValueError('Invalid settings')
                margins=[float(x) for x in (top,bottom,side)]; th=float(threshold)
                if not all(0<=x<=100 for x in margins) or not .05<=th<=.95 or len(flags)!=3 or any(c not in '01' for c in flags): raise ValueError('Invalid numeric settings')
                if not paths: raise ValueError('Source unavailable')
                cfg=dict(zip(('recursive','overwrite','strict'),[c=='1' for c in flags]))
                cfg.update(mode={'full':'Полностью','waist':'По пояс','chest':'По грудь'}[mode],ratio={'free':'Свободные','original':'Исходные'}.get(ratio,ratio),top=margins[0],bottom=margins[1],side=margins[2],threshold=th,device='cpu',workers=int(device.split(':')[1]) if ':' in device else 0)
                jid=secrets.token_hex(12)
                job=dict(id=jid,status='running',done=0,total=0,last='Подготовка…',summary='',stop=threading.Event())
                self.job=job; threading.Thread(target=self.worker,args=(job,paths,cfg),daemon=True).start()
                return ['OK',jid]
            if cmd in ('poll','cancel'):
                j=self.job
                if not j or a!=[j['id']]: return ['ERR','Unknown job']
                if cmd=='cancel': j['stop'].set(); return ['OK']
                return ['OK',j['status'],j['done'],j['total'],j['last'],j['summary']]
            return ['ERR','Unknown command']
    def worker(self,j,paths,cfg):
        def emit(k,v):
            if k=='progress':
                with self.lock: j['done'],j['total']=v
            elif k=='log':
                with self.lock: j['last']=str(v)
                logging.info('%s',v)
        status='done'; summary=''
        try:
            if any(not Path(p).exists() for p in paths): raise ValueError('Source unavailable')
            process=self.process
            if process is None:
                from engine import process
            process(paths,cfg,j['stop'],emit)
            if j['stop'].is_set(): status='cancelled'
            with self.lock: summary=j['last']
        except Exception as e:
            logging.exception('Worker failed'); status='error'; summary=str(e)
        finally:
            with self.lock: j['status']=status;j['summary']=summary;self.last=time.monotonic()

class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(8)
        try:
            line=self.rfile.readline(LIMIT+1)
            if not line: return
            if len(line)>LIMIT: raise ValueError('Request too large')
            result=self.server.state.dispatch(decode(line))
        except Exception as e: result=['ERR',str(e)]
        try: self.wfile.write(encode(result))
        except OSError: pass

class Server(socketserver.ThreadingTCPServer):
    # Wait for the shutdown acknowledgement to be written before exiting.
    daemon_threads=False
    block_on_close=True
    allow_reuse_address=False
    def __init__(self,state,addr=(HOST,PORT)):
        self.state=state; super().__init__(addr,Handler); self.timeout=.5

def main():
    token=(ROOT/'token.txt').read_text('ascii').strip()
    if '--shutdown' in sys.argv:
        try: r=request(token,'shutdown')
        except (ConnectionRefusedError,ConnectionResetError): return 0
        if r[0]!='OK': print(r[1]); return 1
        for _ in range(40):
            time.sleep(.25)
            try:
                with socket.create_connection((HOST,PORT),timeout=.5): pass
            except OSError: return 0
        print('Server did not stop'); return 1
    logging.basicConfig(filename=ROOT/'autocrop_server.log',level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s',encoding='utf-8')
    state=State(token)
    try:
        with Server(state) as server:
            # Clean only after acquiring exclusive server port.
            shutil.rmtree(ROOT/'preview',ignore_errors=True)
            while True:
                server.handle_request()
                with state.lock:
                    busy=state.job and state.job['status']=='running'
                    if state.exit or (not busy and time.monotonic()-state.last>IDLE): break
    except OSError: logging.exception('TCP startup failed');return 1
    return 0
if __name__=='__main__': sys.exit(main())
