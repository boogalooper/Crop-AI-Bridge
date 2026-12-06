#target bridge
(function () {
    if (BridgeTalk.appName != 'bridge') return;
    var G=$.global, ID='JazzyAutoCropAI', VERSION='autocrop-bridge/0.2.5';
    if (G[ID]) return;
    var root=$.getenv('LOCALAPPDATA')+'/JazzyScripts/AutoCropAIRuntime';
    var token='', session=null, task=0;
    var supported=/\.(cr2|cr3|nef|nrw|arw|srf|sr2|raf|orf|rw2|dng|pef|srw|3fr|fff|iiq|mos|mrw|rwl|x3f|jpg|jpeg|tif|tiff)$/i;
    function read(name){var f=new File(root+'/'+name); if(!f.exists||!f.open('r'))return ''; try{return f.read().replace(/^\uFEFF/,'').replace(/[\r\n]+$/,'');}finally{f.close();}}
    function save(s){var f=new File(root+'/bridge_settings.txt'); if(f.open('w')){try{f.write(s);}finally{f.close();}}}
    function ready(){return read('runtime_version.txt')===VERSION && new File(root+'/launcher.vbs').exists && new File(root+'/venv/Scripts/pythonw.exe').exists && new File(root+'/app/server.py').exists;}
    function rpc(a){
        var s=new Socket(), fields=[token].concat(a), out=[], i,line;
        for(i=0;i<fields.length;i++)out.push(encodeURIComponent(String(fields[i])));
        s.timeout=2;
        try{
            if(!s.open('127.0.0.1:48371','ASCII'))throw new Error('TCP: сервер недоступен');
            if(!s.write(out.join('\t')+'\n'))throw new Error('TCP: ошибка отправки');
            line=s.readln(); if(!line)throw new Error('TCP: пустой ответ');
            var r=line.replace(/[\r\n]+$/,'').split('\t');for(i=0;i<r.length;i++)r[i]=decodeURIComponent(r[i]);
            if(r[0]!='OK')throw new Error(r[1]||'Ошибка сервера');return r;
        }finally{try{s.close();}catch(e){}}
    }
    function selected(doc){var a=[],s=doc.selections||[];for(var i=0;i<s.length;i++){try{var f=new File(s[i].spec);if(f.exists&&supported.test(f.name))a.push(f.fsName);}catch(e){}}return a;}
    function currentFolder(doc){try{var f=new Folder(doc.thumbnail.spec);if(f.exists)return f.fsName;}catch(e){}return '';}
    function settings(doc){
        var files=selected(doc), folder=currentFolder(doc), cfg=read('bridge_settings.txt').split('|');
        var w=new Window('dialog','Auto Crop AI'), src=w.add('panel',undefined,'Источник фотографий');w.orientation='column';w.alignChildren='fill';src.alignChildren='left';
        var sel=src.add('radiobutton',undefined,'Выделенные фото ('+files.length+')');sel.enabled=files.length>0;sel.value=files.length>0;
        var all=src.add('radiobutton',undefined,'Текущая папка');all.enabled=!!folder;all.value=!sel.value&&all.enabled;
        var path=src.add('statictext',undefined,folder||'Папка недоступна');path.characters=55;
        var recursive=src.add('checkbox',undefined,'Включая вложенные папки');recursive.value=cfg[7]==='1';recursive.enabled=all.value;
        sel.onClick=all.onClick=function(){recursive.enabled=all.value;};
        var p=w.add('panel',undefined,'Кадрирование');p.alignChildren='fill';
        function row(label){var g=p.add('group');var t=g.add('statictext',undefined,label);t.preferredSize.width=185;return g;}
        function dd(label,items,n){var c=row(label).add('dropdownlist',undefined,items);c.preferredSize.width=180;c.selection=(n>=0&&n<items.length)?n:0;return c;}
        function num(label,value){var c=row(label).add('edittext',undefined,value);c.characters=8;return c;}
        var mode=dd('Одиночный портрет',['Полностью','По пояс','По грудь'],Number(cfg[0]||0));
        p.add('statictext',undefined,'Два и более человека — всегда целиком.');
        var ratio=dd('Пропорции',['Свободные','Исходные','2:3','3:4','4:5','1:1'],Number(cfg[1]||0));
        var top=num('Отступ сверху, %',cfg[2]||'8'),bottom=num('Отступ снизу, %',cfg[3]||'5'),side=num('Отступ сбоку, %',cfg[4]||'8');
        var threshold=num('Порог детектора',cfg[5]||'0.25');
        var workerValues=[0,1,2,4,6,8];
        var workers=dd('Параллельная обработка',['Авто','1','2','4','6','8'],Number(cfg[12]||0));
        workers.helpTip='Количество одновременно анализируемых фотографий. Авто: до 4, с учётом числа логических процессоров. 1 — последовательный анализ. Запись XMP всегда по одному файлу.';
        var o=w.add('panel',undefined,'Параметры записи');o.alignChildren='left';
        function check(label,idx,def){var c=o.add('checkbox',undefined,label);c.value=cfg[idx]===undefined?def:cfg[idx]==='1';return c;}
        var overwrite=check('Заменять существующий кроп',8,false),strict=check('Точное RAW-превью (медленнее)',11,false);
        o.add('statictext',undefined,'DNG / JPEG / TIFF: XMP внутри файла.');
        var b=w.add('group');b.alignment='right';var go=b.add('button',undefined,'Начать',{name:'ok'}),cancel=b.add('button',undefined,'Отмена',{name:'cancel'});var result=null;go.enabled=sel.enabled||all.enabled;
        function flag(v){return v?'1':'0';}
        function start(){
            var fields=[top,bottom,side,threshold],values=[],i;
            for(i=0;i<fields.length;i++){var text=fields[i].text.replace(',','.');var v=Number(text);if(!/^[0-9]+(?:\.[0-9]+)?$/.test(text)||!isFinite(v)||(i<3?(v<0||v>100):(v<.05||v>.95))){alert('Проверьте числовые настройки.');return;}values.push(v);}
            var flags=[flag(all.value&&recursive.value),flag(overwrite.value),flag(strict.value)];
            var paths=sel.value?files:[folder];if(!paths.length||!paths[0]){alert('Нет источника фотографий.');return;}
            result=['start',['full','waist','chest'][mode.selection.index],['free','original','2:3','3:4','4:5','1:1'][ratio.selection.index],values[0],values[1],values[2],values[3],'cpu:'+workerValues[workers.selection.index],flags.join('')].concat(paths);
            save([mode.selection.index,ratio.selection.index,values[0],values[1],values[2],values[3],1,flag(recursive.value),flags[1],0,0,flags[2],workers.selection.index].join('|'));w.close(1);
        };go.onClick=start;w.center();w.show();return result;
    }
    function schedule(ms){task=app.scheduleTask('$.global.JazzyAutoCropAI.tick()',ms,false);}
    function finish(message){var q=session;if(!q)return;q.finished=true;q.label.text=message;q.stop.text='Закрыть';q.stop.enabled=true;q.w.layout.layout(true);try{q.doc.refresh();}catch(e){} }
    function stopJob(){var q=session;if(!q)return;if(q.finished){q.w.close();return;}if(!q.jid){finish('Запуск отменён.');return;}if(!q.stop.enabled)return;try{rpc(['cancel',q.jid]);q.label.text='Остановка: завершение текущих операций…';q.stop.enabled=false;}catch(e){q.label.text=String(e);}}
    function tick(){
        task=0;var q=session;if(!q||q.finished)return;
        if(!q.jid){
            var ping;
            try{ping=rpc(['ping']);}catch(e){if(!q.launched){q.launched=true;if(!new File(root+'/launcher.vbs').execute()){finish('Не удалось запустить Python.');return;}}if((new Date()).getTime()-q.started>30000){finish('Сервер не запустился. См. autocrop_server.log.');return;}schedule(400);return;}
            if(ping[1]!==VERSION){finish('Несовместимая версия сервера.');return;}
            try{var active=rpc(['active'])[1];if(active){q.jid=active;q.label.text='Подключение к уже запущенной задаче…';}else{q.jid=rpc(q.args)[1];}}catch(e){try{q.jid=rpc(['active'])[1];}catch(ignored){}if(!q.jid){finish(String(e));return;}}
        }
        try{
            var r=rpc(['poll',q.jid]);q.failures=0;var n=Number(r[2]),total=Number(r[3]);q.bar.maxvalue=Math.max(1,total);q.bar.value=n;q.label.text=n+' / '+total+' — '+r[4];
            if(r[1]!=='running'){finish(r[5]||r[4]);return;}
        }catch(e){q.failures++;q.label.text='Связь с сервером: '+String(e);if(q.failures>=10){finish('Связь потеряна. Проверьте журнал: autocrop_server.log');return;}}
        schedule(400);
    }
    function open(){
        if(session){session.w.show();return;}
        if(!ready()){alert('Установите Auto Crop AI: запустите install_runtime.bat из архива.');return;}
        token=read('token.txt');if(!/^[0-9a-f]{64}$/.test(token)){alert('Некорректный runtime. Повторите установку.');return;}
        if(!app.documents.length){alert('Откройте папку в Bridge.');return;}var doc=app.document,args=settings(doc);if(!args)return;
        var w=new Window('palette','Auto Crop AI — обработка');w.alignChildren='fill';var label=w.add('statictext',undefined,'Запуск сервера…',{multiline:true});label.preferredSize=[460,108];var bar=w.add('progressbar',undefined,0,1);bar.preferredSize.width=460;var stop=w.add('button',undefined,'Стоп');
        session={w:w,doc:doc,args:args,jid:null,started:(new Date()).getTime(),launched:false,finished:false,failures:0,label:label,bar:bar,stop:stop};
        stop.onClick=stopJob;w.onClose=function(){if(session&&!session.finished){stopJob();return false;}if(task){try{app.cancelTask(task);}catch(e){}task=0;}session=null;return true;};
        w.addEventListener('keydown',function(e){if(e.keyName==='Escape')stopJob();});w.center();w.show();schedule(10);
    }
    G[ID]={tick:tick,open:open};
    var m=MenuElement.create('command','Auto Crop AI…','at the end of Tools','jazzy.autocrop.tools');m.onSelect=open;
    try{var c=MenuElement.create('command','Auto Crop AI…','at the end of Thumbnail','jazzy.autocrop.context');c.onSelect=open;}catch(e){}
}());
