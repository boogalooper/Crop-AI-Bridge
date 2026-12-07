#target bridge
(function () {
    if (BridgeTalk.appName != 'bridge') return;
    var G = $.global, ID = 'JazzyAutoCropAI', VERSION = 'autocrop-bridge/0.2.11';
    if (G[ID]) return;

    var root = $.getenv('LOCALAPPDATA') + '/JazzyScripts/AutoCropAIRuntime';
    var token = '', session = null, task = 0;
    var supported = /\.(cr2|cr3|nef|nrw|arw|srf|sr2|raf|orf|rw2|dng|pef|srw|3fr|fff|iiq|mos|mrw|rwl|x3f|jpg|jpeg|tif|tiff)$/i;

    function read(name) {
        var f = new File(root + '/' + name);
        if (!f.exists || !f.open('r')) return '';
        try { return f.read().replace(/^\uFEFF/, '').replace(/[\r\n]+$/, ''); }
        finally { f.close(); }
    }
    function save(s) {
        var f = new File(root + '/bridge_settings.txt');
        if (f.open('w')) { try { f.write(s); } finally { f.close(); } }
    }
    function ready() {
        return read('runtime_version.txt') === VERSION && new File(root + '/launcher.vbs').exists && new File(root + '/venv/Scripts/pythonw.exe').exists && new File(root + '/app/server.py').exists;
    }
    function rpc(a) {
        var s = new Socket(), fields = [token].concat(a), out = [], i, line;
        for (i = 0; i < fields.length; i++) out.push(encodeURIComponent(String(fields[i])));
        s.timeout = a[0] === 'preview' ? 45 : 4;
        try {
            if (!s.open('127.0.0.1:48371', 'ASCII')) throw new Error('TCP: сервер недоступен');
            var payload = out.join('\t') + '\n';
            if (payload.length > 8388608) throw new Error('Слишком большое выделение. Выберите папки или разделите задание.');
            if (!s.write(payload)) throw new Error('TCP: ошибка отправки');
            line = s.readln();
            if (!line) throw new Error('TCP: пустой ответ');
            var r = line.replace(/[\r\n]+$/, '').split('\t');
            for (i = 0; i < r.length; i++) r[i] = decodeURIComponent(r[i]);
            if (r[0] != 'OK') throw new Error(r[1] || 'Ошибка сервера');
            return r;
        } finally { try { s.close(); } catch (e) { } }
    }
    function selected(doc) {
        var files = [], dirs = [], s = doc.selections || [];
        for (var i = 0; i < s.length; i++) {
            try {
                var spec = s[i].spec;
                if (!spec) continue;
                var name = spec.fsName || String(spec);
                if (spec instanceof Folder || s[i].type === 'folder') {
                    var d = new Folder(name);
                    if (d.exists) dirs.push(d.fsName);
                } else {
                    var f = new File(name);
                    if (f.exists) { if (supported.test(f.name)) files.push(f.fsName); }
                    else {
                        var dir = new Folder(name);
                        if (dir.exists) dirs.push(dir.fsName);
                    }
                }
            } catch (e) { }
        }
        return { files: files, dirs: dirs, paths: files.concat(dirs) };
    }
    function currentFolder(doc) {
        try { var f = new Folder(doc.thumbnail.spec); if (f.exists) return f.fsName; } catch (e) { }
        return '';
    }
    function ensureServer() {
        var started = false, t0 = (new Date()).getTime();
        while ((new Date()).getTime() - t0 < 30000) {
            try { var p = rpc(['ping']); if (p[1] === VERSION) return true; }
            catch (e) {
                if (!started) {
                    started = true;
                    if (!(new File(root + '/launcher.vbs')).execute()) throw new Error('Не удалось запустить Python.');
                }
            }
            if (p && p[1] !== VERSION) throw new Error('Версии JSX и сервера различаются. Обновите оба компонента и перезапустите Bridge.');
            $.sleep(250);
        }
        throw new Error('Сервер не запустился. См. autocrop_server.log.');
    }

    function settings(doc) {
        var chosen = selected(doc), files = chosen.paths, folder = currentFolder(doc), cfg = read('bridge_settings.txt').split('|');
        var blocked = !files.length && doc.selections && doc.selections.length > 0;
        var previewPath = '';

        var w = new Window('dialog', 'Auto Crop AI');
        w.orientation = 'row';
        w.alignChildren = ['fill', 'fill'];

        var left = w.add('group');
        left.orientation = 'column';
        left.alignChildren = 'fill';

        var src = left.add('panel', undefined, 'Источник фотографий');
        src.alignChildren = 'left';
        var sel = src.add('radiobutton', undefined, 'Выделено в Bridge — фото: ' + chosen.files.length + ', папок: ' + chosen.dirs.length);
        sel.enabled = files.length > 0; sel.value = files.length > 0;
        var all = src.add('radiobutton', undefined, 'Текущая папка');
        all.enabled = !!folder; all.value = !blocked && !sel.value && all.enabled;
        if (blocked) src.add('statictext', undefined, 'Нет подходящих файлов или папок.');
        var path = src.add('statictext', undefined, folder || 'Папка недоступна');
        path.characters = 48;
        var recursive = src.add('checkbox', undefined, 'Включая вложенные папки');
        var folderRecursive = cfg[7] === '1';
        function includeNested() { return sel.value ? chosen.dirs.length > 0 : folderRecursive; }
        function updateSource() {
            recursive.enabled = all.value;
            recursive.value = includeNested();
            recursive.helpTip = 'Выделенные папки всегда обрабатываются со всеми подпапками.';
            path.text = sel.value && chosen.dirs.length ? 'Выделенные папки включают все подпапки' : (folder || 'Папка недоступна');
            previewPath = sel.value && chosen.files.length ? chosen.files[0] : '';
        }
        updateSource();
        sel.onClick = all.onClick = function () {
            updateSource();
            go.enabled = sel.value || all.value;
            refreshPreview();
        };
        recursive.onClick = function () {
            folderRecursive = recursive.value;
            previewPath = '';
            refreshPreview();
        };

        var p = left.add('panel', undefined, 'Кадрирование');
        p.alignChildren = 'fill';
        function row(label) { var g = p.add('group'); var t = g.add('statictext', undefined, label); t.preferredSize.width = 180; return g; }
        function dd(label, items, n) { var c = row(label).add('dropdownlist', undefined, items); c.preferredSize.width = 190; c.selection = (n >= 0 && n < items.length && n === Math.floor(n)) ? n : 0; return c; }
        function num(label, value) { var c = row(label).add('edittext', undefined, value); c.characters = 8; return c; }

        var mode = dd('Одиночный портрет', ['Голова и плечи', 'По грудь', 'По пояс', 'По бедра', 'По колено', 'Полностью'], Number(cfg[0] || 2));
        p.add('statictext', undefined, 'Два и более человека — всегда целиком.');
        var ratio = dd('Пропорции', ['Свободные', 'Исходные', '2:3', '3:4', '4:5', '1:1'], Number(cfg[1] || 0));
        var top = num('Отступ сверху, %', cfg[2] || '8'), bottom = num('Отступ снизу, %', cfg[3] || '5'), side = num('Отступ сбоку, %', cfg[4] || '8');
        var threshold = num('Порог детектора', cfg[5] || '0.25');
        var workerValues = [0, 1, 2, 4, 6, 8];
        var workers = dd('Параллельная обработка', ['Авто', '1', '2', '4', '6', '8'], Number(cfg[12] || 0));

        var o = left.add('panel', undefined, 'Параметры записи');
        o.alignChildren = 'left';
        function check(label, idx, def) { var c = o.add('checkbox', undefined, label); c.value = cfg[idx] === undefined ? def : cfg[idx] === '1'; return c; }
        var overwrite = check('Заменять существующий кроп', 8, false), strict = check('Точное RAW-превью (медленнее)', 11, false);
        o.add('statictext', undefined, 'DNG / JPEG / TIFF: XMP внутри файла.');

        var buttons = left.add('group'); buttons.alignment = 'right';
        var go = buttons.add('button', undefined, 'Начать', { name: 'ok' }), cancel = buttons.add('button', undefined, 'Отмена', { name: 'cancel' });

        var right = w.add('panel', undefined, 'Предпросмотр первого файла');
        right.orientation = 'column'; right.alignChildren = 'fill'; right.preferredSize = [470, 620];
        var img = right.add('image', undefined, undefined); img.preferredSize = [440, 520];
        var info = right.add('statictext', undefined, (sel.value || all.value) ? 'Подготовка предпросмотра…' : 'Нет подходящего файла для предпросмотра.', { multiline: true });
        info.preferredSize = [440, 80];
        go.enabled = sel.value || all.value;
        var busy = false;

        function flag(v) { return v ? '1' : '0'; }
        function currentModeCode() { return ['head_shoulders', 'chest', 'waist', 'hips', 'knee', 'full'][mode.selection.index]; }
        function currentRatioCode() { return ['free', 'original', '2:3', '3:4', '4:5', '1:1'][ratio.selection.index]; }
        function currentWorkers() { return 'cpu:' + workerValues[workers.selection.index]; }
        function validated() {
            var fields = [top, bottom, side, threshold], values = [], i;
            for (i = 0; i < fields.length; i++) {
                var text = String(fields[i].text).replace(/^\s+|\s+$/g, '').replace(',', '.').replace(/^\./, '0.');
                var v = Number(text);
                if (!/^[0-9]+(?:\.[0-9]+)?$/.test(text) || !isFinite(v) || (i < 3 ? (v < 0 || v > 100) : (v < .05 || v > .95))) return null;
                values.push(v);
            }
            return values;
        }
        function refreshPreview() {
            if (busy) return;
            img.visible = false;
            if (!sel.value && !all.value) { info.text = 'Нет подходящего файла для предпросмотра.'; return; }
            var vals = validated();
            if (!vals) { info.text = 'Проверьте числовые настройки, чтобы обновить предпросмотр.'; return; }
            busy = true;
            info.text = 'Обновление предпросмотра…';
            try {
                ensureServer();
                var sources = previewPath ? [previewPath] : (sel.value ? chosen.dirs : [folder]);
                var r = rpc(['preview', currentModeCode(), currentRatioCode(), vals[0], vals[1], vals[2], vals[3], currentWorkers(), flag(includeNested()) + flag(overwrite.value) + flag(strict.value)].concat(sources));
                previewPath = r[3];
                img.image = ScriptUI.newImage(new File(r[1]));
                img.visible = true;
                info.text = 'Зелёная рамка — объект. Красная рамка — итоговый кроп.\n' + r[2];
            } catch (e) {
                info.text = 'Предпросмотр недоступен: ' + String(e);
            }
            busy = false;
        }
        top.onChange = bottom.onChange = side.onChange = threshold.onChange = mode.onChange = ratio.onChange = strict.onClick = refreshPreview;
        w.onShow = function () { if (sel.value || all.value) refreshPreview(); };

        function start() {
            var vals = validated();
            if (!vals) { alert('Проверьте числовые настройки.'); return; }
            var flags = [flag(includeNested()), flag(overwrite.value), flag(strict.value)];
            if (!sel.value && !all.value) { alert('Выберите источник.'); return; }
            var paths = sel.value ? files : [folder];
            if (!paths.length || !paths[0]) { alert('Нет источника фотографий.'); return; }
            save([mode.selection.index, ratio.selection.index, vals[0], vals[1], vals[2], vals[3], 1, flag(folderRecursive), flags[1], 0, 0, flags[2], workers.selection.index].join('|'));
            w._result = ['start', currentModeCode(), currentRatioCode(), vals[0], vals[1], vals[2], vals[3], currentWorkers(), flags.join('')].concat(paths);
            w.close(1);
        }
        go.onClick = start;
        w.center();
        return w.show() ? w._result : null;
    }

    function schedule(ms) { task = app.scheduleTask('$.global.JazzyAutoCropAI.tick()', ms, false); }
    function finish(message, status) {
        var q = session; if (!q) return;
        q.finished = true;
        q.stage.text = 'Состояние: ' + (status === 'lost' ? 'связь потеряна' : status === 'done' ? 'завершено' : status === 'cancelled' ? 'остановлено' : 'обработка прервана');
        q.file.text = '';
        if (!q.jid) q.counter.text = '';
        q.extra.text = message; q.extra.helpTip = message;
        q.stop.text = 'Закрыть'; q.stop.enabled = true;
        q.w.update();
        try { q.doc.refresh(); } catch (e) { }
    }
    function stopJob() {
        var q = session; if (!q) return;
        if (q.finished) { q.w.close(); return; }
        if (!q.jid) { finish('Запуск отменён.', 'cancelled'); return; }
        if (!q.stop.enabled) return;
        try { rpc(['cancel', q.jid]); q.stage.text = 'Состояние: остановка…'; q.file.text = 'Файл: завершение текущих операций…'; q.stop.enabled = false; }
        catch (e) { q.file.text = 'Файл: ' + String(e); }
    }
    function tick() {
        task = 0; var q = session; if (!q || q.finished) return;
        if (!q.jid) {
            var ping;
            try { ping = rpc(['ping']); }
            catch (e) {
                if (!q.launched) { q.launched = true; if (!(new File(root + '/launcher.vbs')).execute()) { finish('Не удалось запустить Python.'); return; } }
                if ((new Date()).getTime() - q.started > 30000) { finish('Сервер не запустился. См. autocrop_server.log.'); return; }
                schedule(400); return;
            }
            if (ping[1] !== VERSION) { finish('Несовместимая версия сервера.'); return; }
            try {
                var id = '';
                for (var k = 0; k < 24; k++) id += Math.floor(Math.random() * 16).toString(16);
                q.jid = rpc(['start_id', id].concat(q.args.slice(1)))[1];
            } catch (e) {
                try { rpc(['poll', id]); q.jid = id; }
                catch (ignored) { finish(String(e)); return; }
            }
        }
        try {
            var r = rpc(['poll', q.jid]);
            q.failures = 0;
            var n = Number(r[2]), total = Number(r[3]);
            q.bar.maxvalue = Math.max(1, total || 1); q.bar.value = n;
            q.stage.text = 'Состояние: ' + (q.stop.enabled ? (r[4] || 'Обработка') : 'остановка…');
            q.file.helpTip = r[5] || '';
            q.file.text = 'Файл: ' + (q.file.helpTip.length > 58 ? q.file.helpTip.slice(0, 32) + '…' + q.file.helpTip.slice(-22) : q.file.helpTip);
            q.counter.text = total ? 'Прогресс: ' + n + ' из ' + total : '';
            q.extra.text = r[7] || '';
            if (r[1] !== 'running') { finish(r[6] || r[5] || 'Готово', r[1]); return; }
        } catch (e) {
            q.failures++;
            q.file.text = 'Файл: связь с сервером: ' + String(e);
            if (q.failures >= 10) { finish('Связь потеряна. Обработка может продолжаться. Проверьте autocrop_server.log.', 'lost'); return; }
        }
        schedule(400);
    }
    function open() {
        if (session) { session.w.show(); return; }
        if (!ready()) { alert('Установите Auto Crop AI: запустите install_runtime.bat из архива.'); return; }
        token = read('token.txt');
        if (!/^[0-9a-f]{64}$/.test(token)) { alert('Некорректный runtime. Повторите установку.'); return; }
        if (!app.documents.length) { alert('Откройте папку в Bridge.'); return; }
        var doc = app.document, args = settings(doc); if (!args) return;
        var w = new Window('palette', 'Auto Crop AI — обработка'); w.alignChildren = 'fill';
        var stage = w.add('statictext', undefined, 'Состояние: запуск сервера…'); stage.preferredSize.width = 520;
        var file = w.add('statictext', undefined, 'Файл: '); file.preferredSize.width = 520;
        var counter = w.add('statictext', undefined, 'Прогресс: 0 из 0'); counter.preferredSize.width = 520;
        var extra = w.add('statictext', undefined, '', { multiline: true }); extra.preferredSize = [520, 145];
        var bar = w.add('progressbar', undefined, 0, 1); bar.preferredSize.width = 520;
        var stop = w.add('button', undefined, 'Стоп');
        session = { w: w, doc: doc, args: args, jid: null, started: (new Date()).getTime(), launched: false, finished: false, failures: 0, stage: stage, file: file, counter: counter, extra: extra, bar: bar, stop: stop };
        stop.onClick = stopJob;
        w.onClose = function () {
            if (session && !session.finished) { stopJob(); return false; }
            if (task) { try { app.cancelTask(task); } catch (e) { } task = 0; }
            session = null; return true;
        };
        w.addEventListener('keydown', function (e) { if (e.keyName === 'Escape') stopJob(); });
        w.center(); w.show(); schedule(10);
    }

    G[ID] = { tick: tick, open: open };
    var m = MenuElement.create('command', 'Auto Crop AI…', 'at the end of Tools', 'jazzy.autocrop.tools'); m.onSelect = open;
    try { var c = MenuElement.create('command', 'Auto Crop AI…', 'at the end of Thumbnail', 'jazzy.autocrop.context'); c.onSelect = open; } catch (e) { }
}());
