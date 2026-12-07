import sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from engine import collect
from server import State

class Selection(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.dir=self.root/'Школа 1';self.sub=self.dir/'1А'/'Портреты'
        self.sub.mkdir(parents=True)
        self.empty=self.root/'Пусто';self.empty.mkdir()
        self.a=self.root/'Общее фото.jpg';self.b=self.dir/'Группа.CR3';self.c=self.sub/'001.NEF'
        for p in [self.a,self.b,self.c,self.sub/'001.xmp',self.root/'Лишнее.jpg']:p.touch()
    def test_overlap(self):
        for paths in [[self.a,self.dir,self.sub,self.c],[self.sub,self.c,self.dir,self.a,self.a]]:
            self.assertCountEqual(collect(paths,True),[self.a,self.b,self.c])
    def test_folder_switch(self):
        self.assertEqual(collect([self.dir],False),[self.b])
        self.assertEqual(collect([self.empty],True),[])
        self.assertCountEqual(collect([self.dir],True),[self.b,self.c])
    def test_folder_preview(self):
        state=State('t',self.root)
        args=['t','preview','full','free','8','5','8','.25','cpu:0','100',str(self.empty),str(self.sub.parent)]
        with patch('engine.preview_one',return_value=('preview.jpg','ok')) as show:
            result=state.dispatch(args)
            self.assertEqual(result[3],str(self.c))
            self.assertEqual(show.call_args.args[0],self.c)
            args[9]='000'
            self.assertEqual(state.dispatch(args)[0],'ERR')
    def test_no_temp(self):
        d=self.dir/'.autocrop-work';d.mkdir();(d/'temp.jpg').touch()
        self.assertCountEqual(collect([self.dir],True),[self.b,self.c])
