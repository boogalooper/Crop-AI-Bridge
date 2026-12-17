// Auto Crop AI 0.2.39
/*
// BEGIN__HARVEST_EXCEPTION_ZSTRING
<javascriptresource>
<name>Auto Crop AI</name>
<eventid>2f174fb4-158c-402c-981f-64422956961e</eventid>
<terminology><![CDATA[<< /Version 1
/Events <<
/2f174fb4-158c-402c-981f-64422956961e [(Auto Crop AI) <<
/autoCropAISettings [(crop settings) /string]
>>]
>>
>> ]]></terminology>
</javascriptresource>
// END__HARVEST_EXCEPTION_ZSTRING
*/
(function () {
    var inPhotoshop = BridgeTalk.appName === 'photoshop';
    if (!inPhotoshop && BridgeTalk.appName !== 'bridge') return;
    var G = $.global, ID = 'JazzyAutoCropAI', PROTOCOL_VERSION = 'autocrop-bridge/0.2.39';
    if (!inPhotoshop && G[ID]) return;

    var root = $.getenv('LOCALAPPDATA') + '/JazzyScripts/AutoCropAIRuntime';
    var token = '', session = null, task = 0;
    var supported = /\.(cr2|cr3|nef|nrw|arw|srf|sr2|raf|orf|rw2|dng|pef|srw|3fr|fff|iiq|mos|mrw|rwl|x3f|jpg|jpeg|tif|tiff)$/i;

    var settingsFile = 'crop_settings.txt';
    var modeCodes = ['head_shoulders', 'chest', 'waist', 'hips', 'knee', 'full'];
    var ratioCodes = ['free', 'original', '2:3', '3:4', '4:5', '1:1'];
    var workerValues = [0, 1, 2, 4, 6, 8];

    function flag(value) { return value ? '1' : '0'; }
    function makeRequest(command, options, paths) { return [command].concat(options, paths); }

    function read(name) {
        var f = new File(root + '/' + name);
        if (!f.exists || !f.open('r')) return '';
        try { return f.read().replace(/^\uFEFF/, '').replace(/[\r\n]+$/, ''); }
        finally { f.close(); }
    }
    function loadSettings() {
        var shared = read(settingsFile);
        if (shared) return shared.split('|');

        // Preserve Bridge-only options when migrating the most recent shared values.
        var bridgeName = 'bridge_settings.txt', photoshopName = 'photoshop_settings.txt';
        var bridge = read(bridgeName), photoshop = read(photoshopName);
        var cfg = bridge ? bridge.split('|') : [];
        if (photoshop && (!bridge || modifiedTime(photoshopName) > modifiedTime(bridgeName))) {
            var previous = photoshop.split('|'), indices = [0,1,2,3,4,5,13];
            for (var i = 0; i < indices.length; i++) {
                var index = indices[i];
                if (previous[index] !== undefined) cfg[index] = previous[index];
            }
        }
        return cfg;
    }
    function modifiedTime(name) {
        var modified = new File(root + '/' + name).modified;
        return modified ? modified.getTime() : 0;
    }
    function saveSettings(options, bridge) {
        var cfg = loadSettings();
        cfg[0] = findIndex(modeCodes,options[0]);
        cfg[1] = findIndex(ratioCodes,options[1]);
        for (var i=2; i<=5; i++) cfg[i] = options[i];
        cfg[13] = flag(/T$/.test(options[7]));
        cfg[15] = flag(!/DT?$/.test(options[7]));
        if (bridge) {
            cfg[7] = flag(bridge.recursive);
            cfg[8] = flag(bridge.overwrite);
            cfg[11] = flag(bridge.strict);
            cfg[12] = bridge.workers;
        }
        var f = new File(root + '/' + settingsFile);
        if (!f.open('w')) throw new Error('Не удалось открыть общие настройки для записи.');
        try {
            if (!f.write(cfg.join('|'))) throw new Error('Не удалось сохранить общие настройки.');
        } finally { f.close(); }
    }
    function findIndex(values, value) {
        for (var i = 0; i < values.length; i++) if (values[i] === value) return i;
        return -1;
    }
    function actionSettings(options) {
        var cfg = [];
        cfg[0] = findIndex(modeCodes,options[0]);
        cfg[1] = findIndex(ratioCodes,options[1]);
        if (cfg[0]<0 || cfg[1]<0) throw new Error('Некорректный режим кадрирования в экшене.');
        for (var i=2; i<=5; i++) cfg[i] = options[i];
        cfg[13] = flag(/T$/.test(options[7]));
        cfg[15] = flag(!/DT?$/.test(options[7]));
        return cfg;
    }
    // Связь с Python и запуск сервера.
    function connect() {
        if (read('runtime_version.txt') !== PROTOCOL_VERSION || !new File(root + '/launcher.vbs').exists ||
            !new File(root + '/venv/Scripts/pythonw.exe').exists || !new File(root + '/app/server.py').exists)
            throw new Error('Распакуйте архив целиком и запустите install_runtime.bat.');
        token = read('token.txt');
        if (!/^[0-9a-f]{64}$/.test(token))
            throw new Error('Некорректные настройки подключения. Повторите установку.');
    }
    function rpc(args) {
        var socket = new Socket(),
            fields = [token].concat(args),
            encoded = [];
        for (var i = 0; i < fields.length; i++) {
            encoded.push(encodeURIComponent(String(fields[i])));
        }
        socket.timeout = /^(preview|document_preview|document_crop)$/.test(args[0]) ? 60 : 4;
        try {
            if (!socket.open('127.0.0.1:48371', 'ASCII'))
                throw new Error('TCP: сервер недоступен');
            var payload = encoded.join('\t') + '\n';
            if (payload.length > 8388608)
                throw new Error('Слишком большое выделение. Выберите папки или разделите задание.');
            if (!socket.write(payload)) throw new Error('TCP: ошибка отправки');

            var line = socket.readln();
            if (!line) throw new Error('TCP: пустой ответ');
            var reply = line.replace(/[\r\n]+$/, '').split('\t');
            for (i = 0; i < reply.length; i++) reply[i] = decodeURIComponent(reply[i]);
            if (reply[0] !== 'OK') throw new Error(reply[1] || 'Ошибка сервера');
            return reply;
        } finally {
            try { socket.close(); } catch (_) { }
        }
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
    function startup() { return {started: (new Date()).getTime(), launched: false}; }
    function checkServer(state) {
        var reply;
        try { reply = rpc(['ping']); }
        catch (e) {
            if (!state.launched) {
                state.launched = true;
                if (!new File(root + '/launcher.vbs').execute()) throw new Error('Не удалось запустить Python.');
            }
            if ((new Date()).getTime() - state.started >= 30000)
                throw new Error('Сервер не запустился. См. autocrop_server.log.');
            return false;
        }
        if (reply[1] !== PROTOCOL_VERSION)
            throw new Error('Версии JSX и сервера различаются. Обновите оба компонента.');
        return true;
    }
    function ensureServer() {
        var state = startup();
        while (!checkServer(state)) $.sleep(250);
    }

    function documentSource(panel, doc, snapshot) {
        var label = panel.add('statictext', undefined, doc.name);
        label.characters = 43;
        var paths = [snapshot.fsName];
        return {
            available: function () { return true; },
            paths: function () { return paths; },
            preview: function () { return paths; },
            includeNested: function () { return false; }
        };
    }

    function bridgeSource(panel, doc, cfg) {
        var choice = selected(doc), folder = currentFolder(doc);
        var src = panel.add('panel', undefined, 'Источник фотографий');
        src.alignChildren = 'left';
        var sel = src.add('radiobutton', undefined, 'Выделено в Bridge — фото: ' +
                          choice.files.length + ', папок: ' + choice.dirs.length);
        sel.enabled = choice.paths.length > 0;
        sel.value = sel.enabled;
        var all = src.add('radiobutton', undefined, 'Текущая папка');
        all.enabled = !!folder;
        var blocked = !sel.enabled && doc.selections && doc.selections.length > 0;
        all.value = !blocked && !sel.value && all.enabled;
        if (blocked) src.add('statictext', undefined, 'Нет подходящих файлов или папок.');
        var path = src.add('statictext', undefined, folder || 'Папка недоступна');
        path.characters = 48;
        var recursive = src.add('checkbox', undefined, 'Включая вложенные папки');
        var folderRecursive = cfg[7] === '1', previewPath = '', source = {};
        recursive.helpTip = 'Выделенные папки всегда обрабатываются со всеми подпапками.';
        source.available = function () { return sel.value || all.value; };
        source.paths = function () { return sel.value ? choice.paths : [folder]; };
        source.includeNested = function () { return sel.value ? choice.dirs.length > 0 : folderRecursive; };
        source.folderRecursive = function () { return folderRecursive; };
        source.preview = function () {
            var paths = source.paths(), result = [];
            if (previewPath) result.push(previewPath);
            for (var i = 0; i < paths.length; i++) {
                if (paths[i] !== previewPath) result.push(paths[i]);
            }
            return result;
        };
        source.rememberPreview = function (path) { previewPath = path; };
        function updateSource() {
            recursive.enabled = all.value;
            recursive.value = source.includeNested();
            path.text = sel.value && choice.dirs.length ? 'Выделенные папки включают все подпапки' :
                        (folder || 'Папка недоступна');
            previewPath = sel.value && choice.files.length ? choice.files[0] : '';
        }
        updateSource();
        sel.onClick = all.onClick = function () {
            updateSource();
            source.onChange();
        };
        recursive.onClick = function () {
            folderRecursive = recursive.value;
            previewPath = '';
            source.onChange();
        };
        return source;
    }

    // Общее окно для Bridge, Photoshop и просмотра параметров экшена.
    function settings(doc, snapshot, recorded) {
        var cfg = recorded ? actionSettings(recorded) : loadSettings();
        var w = new Window('dialog', 'Auto Crop AI');
        w.orientation = 'row';
        w.alignChildren = ['fill', 'fill'];

        var left = w.add('group');
        left.orientation = 'column';
        left.alignChildren = 'fill';

        var source = snapshot ? documentSource(left,doc,snapshot) : bridgeSource(left,doc,cfg);
        var previewCommand = snapshot ? 'document_preview' : 'preview';
        var applyCommand = snapshot ? 'document_crop' : 'start';

        var p = left.add('panel', undefined, 'Кадрирование');
        p.alignChildren = 'fill';
        function row(label) {
            var group = p.add('group'),
                text = group.add('statictext', undefined, label);
            text.preferredSize.width = 180;
            return group;
        }

        function dropdown(label, items, index) {
            var control = row(label).add('dropdownlist', undefined, items);
            control.preferredSize.width = 190;
            control.selection = index >= 0 && index < items.length && index === Math.floor(index) ? index : 0;
            return control;
        }

        function numberField(label, value) {
            var field = row(label).add('edittext', undefined, value);
            field.characters = 8;
            return field;
        }

        var mode = dropdown('Одиночный портрет', ['Голова и плечи', 'По грудь', 'По пояс', 'По бедра', 'По колено', 'Полностью'], Number(cfg[0] || 2));
        var center = check('Центрировать объект в рамке кадрирования', 15, true, p);
        center.helpTip = 'Для одного человека учитывать положение головы и корпуса. Без галочки рамка строится по границам фигуры.';
        var tilt = check('Компенсировать наклон корпуса', 13, false, p);
        tilt.helpTip = 'Небольшой поворот рамки одиночного портрета по сцене (GeoCalib) и оси корпуса.';
        var ratio = dropdown('Пропорции', ['Свободные', 'Исходные', '2:3', '3:4', '4:5', '1:1'], Number(cfg[1] || 0));
        var top = numberField('Отступ сверху, %', cfg[2] || '8'), bottom = numberField('Отступ снизу, %', cfg[3] || '5'), side = numberField('Отступ сбоку, %', cfg[4] || '8');
        var threshold = numberField('Порог детектора', cfg[5] || '0.25');
        threshold.helpTip = threshold.parent.children[0].helpTip =
            'Минимальная уверенность при обнаружении человека.\n' +
            'Допустимые значения: 0.05–0.95. По умолчанию: 0.25.\n' +
            'Ниже — выше чувствительность, возможны ложные обнаружения.\n' +
            'Выше — меньше ложных обнаружений, но возможен пропуск людей.\n' +
            'Для групповых фото рекомендуется 0.25.';
        var workers = inPhotoshop ? null : dropdown('Параллельная обработка', ['Авто', '1', '2', '4', '6', '8'], Number(cfg[12] || 0));
        var o, overwrite, strict;
        function check(label, idx, def, panel) { var c = (panel || o).add('checkbox', undefined, label); c.value = cfg[idx] === undefined ? def : cfg[idx] === '1'; return c; }
        if (!inPhotoshop) {
            o = left.add('panel', undefined, 'Параметры записи');
            o.alignChildren = 'left';
            overwrite = check('Заменять существующий кроп', 8, false);
            strict = check('Точное RAW-превью (медленнее)', 11, false);
            o.add('statictext', undefined, 'DNG / JPEG / TIFF: XMP внутри файла.');
        }

        var buttons = left.add('group'); buttons.alignment = 'right';
        var go = buttons.add('button', undefined, inPhotoshop ? 'Кадрировать' : 'Начать', { name: 'ok' }), cancel = buttons.add('button', undefined, 'Отмена', { name: 'cancel' });

        var right = w.add('panel', undefined, inPhotoshop ? 'Предпросмотр документа' : 'Предпросмотр первого файла');
        right.orientation = 'column'; right.alignChildren = 'fill'; right.preferredSize = [470, 620];
        var img = right.add('image', undefined, undefined); img.preferredSize = [440, 520];
        var info = right.add('statictext', undefined, source.available() ? 'Подготовка предпросмотра…' : 'Нет подходящего файла для предпросмотра.', { multiline: true });
        info.preferredSize = [440, 80];
        go.enabled = source.available();
        var busy = false;

        var fields = [top, bottom, side, threshold];
        if (recorded) {
            mode.enabled = ratio.enabled = center.enabled = tilt.enabled = false;
            for (var i = 0; i < fields.length; i++) fields[i].enabled = false;
        }
        function validated() {
            var values = [], i;
            for (i = 0; i < fields.length; i++) {
                var text = String(fields[i].text).replace(/^\s+|\s+$/g, '').replace(',', '.').replace(/^\./, '0.');
                var v = Number(text);
                if (!/^[0-9]+(?:\.[0-9]+)?$/.test(text) || !isFinite(v) || (i < 3 ? (v < 0 || v > 100) : (v < .05 || v > .95))) return null;
                values.push(v);
            }
            return values;
        }
        function cropOptions(values) {
            if (recorded) return recorded;
            var flags = flag(source.includeNested()) + flag(overwrite && overwrite.value) +
                        flag(strict && strict.value) + (center.value ? '' : 'D') + (tilt.value ? 'T' : '');
            var base = [modeCodes[mode.selection.index], ratioCodes[ratio.selection.index]];
            return base.concat(values, ['cpu:' + (workers ? workerValues[workers.selection.index] : 0), flags]);
        }
        function refreshPreview() {
            if (busy) return;
            img.visible = false;
            if (!source.available()) { info.text = 'Нет подходящего файла для предпросмотра.'; return; }
            var vals = validated();
            if (!vals) { info.text = 'Проверьте числовые настройки, чтобы обновить предпросмотр.'; return; }
            busy = true;
            info.text = 'Обновление предпросмотра…';
            try {
                ensureServer();
                var r = rpc(makeRequest(previewCommand,cropOptions(vals),source.preview()));
                if (source.rememberPreview) source.rememberPreview(r[3]);
                img.image = ScriptUI.newImage(new File(r[1]).fsName);
                img.visible = true;
                info.text = 'Зелёная рамка — объект. Красная рамка — итоговый кроп.\n' + r[2];
            } catch (e) {
                info.text = 'Предпросмотр недоступен: ' + String(e);
            }
            busy = false;
        }
        top.onChange = bottom.onChange = side.onChange = threshold.onChange = mode.onChange = ratio.onChange = center.onClick = tilt.onClick = refreshPreview;
        if (strict) strict.onClick = refreshPreview;
        source.onChange = function () {
            go.enabled = source.available();
            refreshPreview();
        };
        w.onShow = function () { if (source.available()) refreshPreview(); };

        function start() {
            var vals = validated();
            if (!vals) { alert('Проверьте числовые настройки.'); return; }
            if (!source.available()) { alert('Выберите источник.'); return; }
            var paths = source.paths();
            if (!paths.length || !paths[0]) { alert('Нет источника фотографий.'); return; }
            var options = cropOptions(vals);
            if (!recorded) {
                try {
                    saveSettings(options,inPhotoshop ? null : {
                        recursive: source.folderRecursive(), overwrite: overwrite.value,
                        strict: strict.value, workers: workers.selection.index
                    });
                } catch (e) { alert(String(e)); return; }
            }
            w._result = makeRequest(applyCommand,options,paths);
            w.close(1);
        }
        go.onClick = start;
        w.center();
        return w.show() ? w._result : null;
    }

    // Пакетная обработка в Bridge.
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
            try {
                if (!checkServer(q.startup)) { schedule(400); return; }
            } catch (e) { finish(String(e)); return; }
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
        try { connect(); } catch (e) { alert(String(e)); return; }
        if (!app.documents.length) { alert('Откройте папку в Bridge.'); return; }
        var doc = app.document, args = settings(doc); if (!args) return;
        var w = new Window('palette', 'Auto Crop AI — обработка'); w.alignChildren = 'fill';
        var stage = w.add('statictext', undefined, 'Состояние: запуск сервера…'); stage.preferredSize.width = 520;
        var file = w.add('statictext', undefined, 'Файл: '); file.preferredSize.width = 520;
        var counter = w.add('statictext', undefined, 'Прогресс: 0 из 0'); counter.preferredSize.width = 520;
        var extra = w.add('statictext', undefined, '', { multiline: true }); extra.preferredSize = [520, 145];
        var bar = w.add('progressbar', undefined, 0, 1); bar.preferredSize.width = 520;
        var stop = w.add('button', undefined, 'Стоп');
        session = { w: w, doc: doc, args: args, jid: null, startup: startup(), finished: false, failures: 0, stage: stage, file: file, counter: counter, extra: extra, bar: bar, stop: stop };
        stop.onClick = stopJob;
        w.onClose = function () {
            if (session && !session.finished) { stopJob(); return false; }
            if (task) { try { app.cancelTask(task); } catch (e) { } task = 0; }
            session = null; return true;
        };
        w.addEventListener('keydown', function (e) { if (e.keyName === 'Escape') stopJob(); });
        w.center(); w.show(); schedule(10);
    }

    // Команды Photoshop сгруппированы по образцу AM из img2img helper.
    function AM() {
        var s2t = stringIDToTypeID,
            c2t = charIDToTypeID;

        this.documentId = function () {
            var ref = new ActionReference(),
                key = s2t('documentID');
            ref.putProperty(c2t('Prpr'), key);
            ref.putEnumerated(c2t('Dcmn'), c2t('Ordn'), c2t('Trgt'));
            return executeActionGet(ref).getInteger(key);
        };

        this.saveACopy = function (file) {
            var jpeg = new ActionDescriptor(),
                desc = new ActionDescriptor();
            jpeg.putInteger(s2t('extendedQuality'), 8);
            jpeg.putEnumerated(s2t('matteColor'), s2t('matteColor'), s2t('none'));
            desc.putObject(s2t('as'), s2t('JPEG'), jpeg);
            desc.putPath(s2t('in'), file);
            desc.putBoolean(s2t('copy'), true);
            executeAction(s2t('save'), desc, DialogModes.NO);
        };

        this.makeSelection = function (bounds) {
            var rect = new ActionDescriptor(),
                desc = new ActionDescriptor(),
                ref = new ActionReference();
            rect.putUnitDouble(s2t('top'), s2t('pixelsUnit'), bounds.top);
            rect.putUnitDouble(s2t('left'), s2t('pixelsUnit'), bounds.left);
            rect.putUnitDouble(s2t('bottom'), s2t('pixelsUnit'), bounds.bottom);
            rect.putUnitDouble(s2t('right'), s2t('pixelsUnit'), bounds.right);
            ref.putProperty(s2t('channel'), s2t('selection'));
            desc.putReference(s2t('null'), ref);
            desc.putObject(s2t('to'), s2t('rectangle'), rect);
            executeAction(s2t('set'), desc, DialogModes.NO);
        };

        this.crop = function (deletePixels) {
            var desc = new ActionDescriptor();
            desc.putBoolean(s2t('delete'), !!deletePixels);
            executeAction(s2t('crop'), desc, DialogModes.NO);
        };
    }

    function photoshopHistory(doc, title, restoreAfter, work) {
        var before = doc.activeHistoryState, failure = null;
        var callback = 'JazzyAutoCropAIHistory';
        G[callback] = function () {
            try { work(); } catch (e) { failure = e; }
        };
        try {
            doc.suspendHistory(title,'$.global.JazzyAutoCropAIHistory()');
            if (failure) throw failure;
        } catch (e) {
            failure = e;
            throw e;
        } finally {
            delete G[callback];
            if (restoreAfter || failure) {
                try { doc.activeHistoryState = before; }
                catch (restoreError) {
                    throw new Error('Не удалось восстановить историю Photoshop: ' + String(restoreError));
                }
            }
        }
    }

    function exportPhotoshopPreview(doc, file, am) {
        var dialogs = app.displayDialogs;
        app.displayDialogs = DialogModes.NO;
        try {
            photoshopHistory(doc,'Auto Crop AI — анализ',true,function () {
                if (doc.layers.length !== 1 || !doc.layers[0].isBackgroundLayer) doc.flatten();
                if (doc.mode !== DocumentMode.RGB) doc.changeMode(ChangeMode.RGB);
                var width = doc.width.as('px'), height = doc.height.as('px');
                var longEdge = Math.max(width,height), analysisLimit = 1280;
                if (longEdge > analysisLimit) {
                    var scale = analysisLimit/longEdge;
                    doc.resizeImage(UnitValue(Math.max(1,Math.round(width*scale)),'px'),
                                    UnitValue(Math.max(1,Math.round(height*scale)),'px'),
                                    undefined, ResampleMethod.BILINEAR);
                }
                if (doc.bitsPerChannel !== BitsPerChannelType.EIGHT)
                    doc.bitsPerChannel = BitsPerChannelType.EIGHT;
                am.saveACopy(file);
                if (!file.exists || !file.length) throw new Error('Не удалось создать временное превью.');
            });
        } finally {
            app.displayDialogs = dialogs;
        }
    }

    function readPhotoshopFrame(reply, width, height) {
        var values = [], i;
        if (reply.length !== 8) throw new Error('Сервер не вернул координаты рамки.');
        for (i = 3; i < reply.length; i++) {
            var value = Number(reply[i]);
            if (reply[i] === '' || !isFinite(value)) throw new Error('Некорректные координаты кропа.');
            values.push(value);
        }
        var l = values[0], t = values[1], r = values[2], b = values[3], angle = values[4];
        if (l < 0 || t < 0 || r > 1 || b > 1 || (r-l)*width < 1 || (b-t)*height < 1 || Math.abs(angle)>8)
            throw new Error('Рамка выходит за пределы документа или имеет недопустимый размер.');

        return {left:l*width, top:t*height, right:r*width, bottom:b*height, angle:angle};
    }

    function straightenPhotoshopFrame(doc, frame, width, height) {
        if (!frame.angle) return frame;
        var radians = frame.angle * Math.PI / 180;
        var c = Math.cos(radians), s = Math.sin(radians);
        var cx = (frame.left + frame.right)/2, cy = (frame.top + frame.bottom)/2;
        var hw = (frame.right - frame.left)/2, hh = (frame.bottom - frame.top)/2;

        // Leave room for Photoshop's integer canvas and pixel rounding, only at the edges.
        var maxX = Math.min(cx,width-cx)-1.5, maxY = Math.min(cy,height-cy)-1.5;
        var scale = Math.min(1, maxX/(hw*c+hh*Math.abs(s)), maxY/(hw*Math.abs(s)+hh*c));
        if (scale<=0 || hw*scale<0.5 || hh*scale<0.5)
            throw new Error('Выровненная рамка слишком мала.');
        hw *= scale;
        hh *= scale;

        // In the preview a positive angle tilts the frame clockwise.
        // Rotate the whole image counterclockwise, then crop in the new canvas.
        doc.rotateCanvas(-frame.angle);
        var dx = cx-width/2, dy = cy-height/2;
        var newX = doc.width.as('px')/2 + c*dx + s*dy;
        var newY = doc.height.as('px')/2 - s*dx + c*dy;
        return {left:newX-hw,top:newY-hh,right:newX+hw,bottom:newY+hh};
    }

    function cropPhotoshopSelection(doc, frame, am) {
        var width = doc.width.as('px'), height = doc.height.as('px');
        var left = Math.max(0,Math.round(frame.left));
        var top = Math.max(0,Math.round(frame.top));
        var right = Math.min(width,Math.round(frame.right));
        var bottom = Math.min(height,Math.round(frame.bottom));
        if (right <= left || bottom <= top) throw new Error('Пустая рамка кадрирования.');

        am.makeSelection({left: left, top: top, right: right, bottom: bottom});
        am.crop(false);
        var selection = doc.selection;
        try {
            // Photoshop may already have cleared the selection during Crop.
            if (!selection.bounds) return;
        } catch (_) { return; }
        selection.deselect();
    }

    function applyPhotoshopCrop(doc, reply, width, height, am) {
        var frame = readPhotoshopFrame(reply,width,height);
        photoshopHistory(doc,'Auto Crop AI',false,function () {
            // A fixed Background layer cannot keep pixels outside the canvas.
            var background;
            try { background = doc.backgroundLayer; } catch (missingBackground) { background = null; }
            if (background && background.isBackgroundLayer) background.isBackgroundLayer = false;
            cropPhotoshopSelection(doc, straightenPhotoshopFrame(doc, frame, width, height), am);
        });
    }

    // Активный документ и параметры экшена Photoshop.
    function runPhotoshop() {
        var am = new AM(),
            key = stringIDToTypeID('autoCropAISettings');
        var descriptor = app.playbackParameters;
        var saved = descriptor && descriptor.hasKey(key) ? descriptor.getString(key).split('|') : null;
        var silent = saved && app.playbackDisplayDialogs !== DialogModes.ALL;
        var temp = null, snapshot = null;
        try {
            if (saved && saved.length !== 8) throw new Error('Некорректные настройки Auto Crop AI в экшене.');
            if (!app.documents.length) throw new Error('Откройте фотографию в Photoshop.');
            connect();
            var doc = app.activeDocument;
            var id = am.documentId();
            var width = doc.width.as('px'), height = doc.height.as('px');
            if (doc.pixelAspectRatio && doc.pixelAspectRatio !== 1)
                throw new Error('Для этого скрипта документ должен иметь квадратные пиксели.');

            var nonce = (new Date()).getTime() + '-' + Math.floor(Math.random()*1000000000);
            temp = new Folder(Folder.temp.fsName + '/autocrop-photoshop-' + nonce);
            if (temp.exists || !temp.create()) throw new Error('Не удалось создать временную папку.');
            snapshot = new File(temp.fsName + '/preview.jpg');
            exportPhotoshopPreview(doc, snapshot, am);

            var request;
            if (silent) {
                request = makeRequest('document_crop',saved,[snapshot.fsName]);
            } else {
                request = settings(doc,snapshot,saved);
                if (!request) return 'cancel';
            }
            ensureServer();
            var result = rpc(request);
            if (am.documentId() !== id || doc.width.as('px') !== width || doc.height.as('px') !== height)
                throw new Error('Активный документ изменился во время анализа.');
            applyPhotoshopCrop(doc, result, width, height, am);
            if (!saved) {
                var record = new ActionDescriptor();
                record.putString(key,request.slice(1,9).join('|'));
                playbackParameters = record;
            }
        } catch (e) {
            if (silent) throw e;
            alert(String(e),'Auto Crop AI',true);
            return 'cancel';
        } finally {
            if (snapshot && snapshot.exists) snapshot.remove();
            if (temp && temp.exists) temp.remove();
        }
    }

    if (inPhotoshop) return runPhotoshop();

    G[ID] = { tick: tick, open: open };
    var m = MenuElement.create('command', 'Auto Crop AI…', 'at the end of Tools', 'jazzy.autocrop.tools'); m.onSelect = open;
    try { var c = MenuElement.create('command', 'Auto Crop AI…', 'at the end of Thumbnail', 'jazzy.autocrop.context'); c.onSelect = open; } catch (e) { }
}());
