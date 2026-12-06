import sys,unittest,tempfile,threading,socket,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from server import State,Server,encode,decode,VERSION
class TCP(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.photo=self.root/'Фото с пробелами & % 1.CR3'; self.photo.touch();self.seen=[];self.enter=threading.Event()
        def fake(paths,cfg,stop,emit):
            self.seen.append((paths,cfg));emit('progress',(1,2));self.enter.set();stop.wait(3);emit('log','Остановлено.' if stop.is_set() else 'Завершено.')
        self.state=State('token',self.root,fake);self.server=Server(self.state,('127.0.0.1',0));self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
    def tearDown(self):
        if self.state.job:self.state.job['stop'].set()
        self.server.shutdown();self.server.server_close();self.thread.join();self.tmp.cleanup()
    def rpc(self,*a,token='token'):
        with socket.create_connection(self.server.server_address,timeout=2) as s:
            s.sendall(encode([token,*a]));return decode(s.makefile('rb').readline())
    def start(self,*over):return self.rpc('start','waist','4:5','8','5','8','0.25','auto','000',str(self.photo),*over)
    def test_roundtrip(self):self.assertEqual(decode(encode(['Фото\t%\n😀',''])),['Фото\t%\n😀',''])
    def test_auth(self):self.assertEqual(self.rpc('ping',token='wrong')[0],'ERR');self.assertEqual(self.rpc('ping'),['OK',VERSION])
    def test_job(self):
        res=self.start();self.assertEqual(res[0],'OK');jid=res[1];self.assertTrue(self.enter.wait(2));self.assertEqual(self.seen[0][0],[str(self.photo)]);self.assertEqual(self.seen[0][1]['mode'],'По пояс');self.assertNotIn('dry',self.seen[0][1]);self.assertNotIn('backup',self.seen[0][1]);self.assertNotIn('dng_sidecar',self.seen[0][1]);self.assertFalse((self.root/'preview').exists());self.assertEqual(self.seen[0][1]['device'],'cpu');self.assertEqual(self.rpc('poll',jid)[1:4],['running','1','2']);self.assertEqual(self.start()[0],'ERR');self.assertEqual(self.rpc('shutdown')[0],'ERR');self.assertEqual(self.rpc('cancel',jid)[0],'OK');
        for _ in range(50):
            r=self.rpc('poll',jid)
            if r[1]!='running':break
            time.sleep(.02)
        self.assertEqual(r[1],'cancelled');self.assertIn('Остановлено',r[5]);self.assertEqual(self.rpc('shutdown')[0],'OK')
    def test_validation(self):self.assertEqual(self.rpc('start','full','free','NaN','5','8','.25','auto','000',str(self.photo))[0],'ERR');self.assertEqual(self.rpc('poll','bad')[0],'ERR')
    def test_parallel_setting(self):
        self.assertEqual(self.rpc('start','full','free','8','5','8','.25','cpu:3','000',str(self.photo))[0],'ERR')
        r=self.rpc('start','full','free','8','5','8','.25','cpu:6','000',str(self.photo));self.assertEqual(r[0],'OK');self.assertTrue(self.enter.wait(2));self.assertEqual(self.seen[0][1]['workers'],6);self.rpc('cancel',r[1])
    def test_old_protocol_rejected(self):self.assertEqual(self.rpc('start','full','free','8','5','8','.25','auto','00110',str(self.photo))[0],'ERR');self.assertEqual(self.rpc('start','full','free','8','5','8','.25','auto','0000',str(self.photo))[0],'ERR');self.assertIsNone(self.state.job)
if __name__=='__main__':unittest.main()
