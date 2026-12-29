/* 工具区增能：只向 #page-tools .wb-tools-grid 末尾追加 4 个独立面板 */
(function () {
  'use strict';

  var $ = function (sel, root) {
    var scope = root && root.querySelector ? root : document;
    return scope.querySelector(sel);
  };
  function el(tag, attrs) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        var v = attrs[k];
        if (v === undefined || v === null || v === false) return;
        if (k === 'class') node.className = String(v);
        else if (k === 'text') node.textContent = String(v);
        else if (k === 'value') node.value = String(v);
        else if (k.toLowerCase().indexOf('on') === 0 && typeof v === 'function') {
          node.addEventListener(k.slice(2).toLowerCase(), v);
        } else if (v === true) node.setAttribute(k, '');
        else node.setAttribute(k, String(v));
      });
    }
    for (var i = 2; i < arguments.length; i++) {
      var kid = arguments[i];
      if (kid === null || kid === undefined || kid === false) continue;
      if (Array.isArray(kid)) {
        kid.forEach(function (c) {
          if (c !== null && c !== undefined && c !== false) {
            node.appendChild(c && c.nodeType ? c : document.createTextNode(String(c)));
          }
        });
      } else {
        node.appendChild(kid && kid.nodeType ? kid : document.createTextNode(String(kid)));
      }
    }
    return node;
  }
  function btn(label, cls, onClick, extra) {
    return el('button', Object.assign({ type: 'button', class: 'btn ' + (cls || ''), onclick: onClick }, extra || {}), label);
  }
  function panel(id, title, sub) {
    return el('section', { class: 'wb-panel wb-extra', id: id },
      el('h3', null, title, sub ? el('small', { text: sub }) : null));
  }
  function msgNode(id) {
    return el('p', { class: 'hint wb-extra-msg', id: id, role: 'status', 'aria-live': 'polite' });
  }
  function setMsg(node, text, kind) {
    if (!node) return;
    node.textContent = text || '';
    if (kind) node.setAttribute('data-kind', kind);
    else node.removeAttribute('data-kind');
  }
  function copyText(text, msg, okLabel) {
    var value = String(text == null ? '' : text);
    var done = function (ok) {
      setMsg(msg, ok ? (okLabel || '已复制到剪贴板。') : '复制失败，请手动选择结果复制。', ok ? 'ok' : 'err');
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(value).then(function () { done(true); }, function () { fallback(); });
    } else fallback();
    function fallback() {
      try {
        var ta = el('textarea', { readonly: true, style: 'position:fixed;left:-9999px;top:0' , value: value });
        document.body.appendChild(ta);
        ta.select();
        var ok = document.execCommand('copy');
        ta.remove();
        done(ok);
      } catch (e) { done(false); }
    }
  }
  function fmtNum(n) {
    var v = Number(n || 0);
    if (!isFinite(v)) return '0';
    return v.toLocaleString('zh-CN');
  }

  /* ================= 1. 开发者文本工具箱 ================= */
  function buildDevBox() {
    var box = panel('wbToolDevBox', '开发者文本工具箱', '本地计算 · 不上传内容');
    var tabs = el('div', { class: 'wb-extra-tabs', role: 'tablist', 'aria-label': '文本工具' });
    var panes = {};

    var defs = [
      ['json', 'JSON'], ['base64', 'Base64'], ['url', 'URL'],
      ['case', '命名转换'], ['time', '时间戳'], ['regex', '正则']
    ];
    defs.forEach(function (d) {
      var id = 'wbToolTab' + d[0];
      var pane = el('div', { class: 'wb-extra-pane', id: 'wbToolPane' + d[0], role: 'tabpanel', 'aria-labelledby': id });
      if (d[0] !== 'json') pane.hidden = true;
      panes[d[0]] = pane;
      tabs.appendChild(btn(d[1], 'wb-extra-tab', function () {
        Object.keys(panes).forEach(function (key) { panes[key].hidden = key !== d[0]; });
        Array.prototype.forEach.call(tabs.children, function (t) {
          t.setAttribute('aria-selected', t.id === id ? 'true' : 'false');
        });
      }, { id: id, role: 'tab', 'aria-selected': d[0] === 'json' ? 'true' : 'false' }));
    });
    box.appendChild(tabs);
    Object.keys(panes).forEach(function (k) { box.appendChild(panes[k]); });

    function io(idIn, idOut, rows) {
      var m = msgNode(idIn.replace('In', 'Msg'));
      var input = el('textarea', { id: idIn, class: 'wb-extra-input', rows: rows || 5, placeholder: '在此输入文本…', spellcheck: 'false' });
      var output = el('textarea', { id: idOut, class: 'wb-extra-out', readonly: true, rows: rows || 5, spellcheck: 'false' });
      return { input: input, output: output, msg: m };
    }
    function copyBtn(out, msg, label) {
      return btn(label || '复制结果', '', function () { copyText(out.value, msg, '结果已复制。'); });
    }

    /* --- JSON --- */
    (function () {
      var p = panes.json, ioObj = io('wbToolJsonIn', 'wbToolJsonOut', 6), m = ioObj.msg;
      function parse() {
        var raw = ioObj.input.value.trim();
        if (!raw) throw new Error('请先输入 JSON 文本。');
        return JSON.parse(raw);
      }
      function run(mode) {
        try {
          var value = parse();
          if (mode === 'validate') {
            var kind = Array.isArray(value) ? 'array (' + value.length + ' 项)' : (value && typeof value === 'object' ? 'object (' + Object.keys(value).length + ' 个键)' : typeof value);
            ioObj.output.value = '校验通过 · 类型：' + kind;
            setMsg(m, 'JSON 合法。', 'ok');
          } else {
            ioObj.output.value = JSON.stringify(value, null, mode === 'format' ? 2 : 0);
            setMsg(m, mode === 'format' ? '已格式化。' : '已压缩。', 'ok');
          }
        } catch (err) {
          ioObj.output.value = '';
          setMsg(m, '解析失败：' + (err && err.message ? err.message : String(err)), 'err');
        }
      }
      p.appendChild(el('label', { class: 'f', for: 'wbToolJsonIn', text: 'JSON 文本' }));
      p.appendChild(ioObj.input);
      p.appendChild(el('div', { class: 'toolbar' },
        btn('格式化', 'blue', function () { run('format'); }),
        btn('压缩', '', function () { run('minify'); }),
        btn('校验', '', function () { run('validate'); }),
        copyBtn(ioObj.output, m)));
      p.appendChild(el('label', { class: 'f', for: 'wbToolJsonOut', text: '结果' }));
      p.appendChild(ioObj.output);
      p.appendChild(m);
    })();

    /* --- Base64（UTF-8 中文安全） --- */
    (function () {
      var p = panes.base64, ioObj = io('wbToolB64In', 'wbToolB64Out', 5), m = ioObj.msg;
      function encodeText(text) {
        var bytes = new TextEncoder().encode(text);
        var bin = '';
        for (var i = 0; i < bytes.length; i += 0x8000) {
          bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
        }
        return btoa(bin);
      }
      function decodeText(text) {
        var clean = text.replace(/\s+/g, '');
        if (!clean || clean.length % 4 === 1 || !/^[A-Za-z0-9+/]*={0,2}$/.test(clean)) {
          throw new Error('不是有效的 Base64 字符串。');
        }
        var bin = atob(clean);
        var bytes = new Uint8Array(bin.length);
        for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        return new TextDecoder('utf-8', { fatal: true }).decode(bytes);
      }
      function run(mode) {
        try {
          ioObj.output.value = mode === 'encode' ? encodeText(ioObj.input.value) : decodeText(ioObj.input.value);
          setMsg(m, mode === 'encode' ? '已按 UTF-8 编码。' : '已按 UTF-8 解码。', 'ok');
        } catch (err) {
          ioObj.output.value = '';
          setMsg(m, (mode === 'encode' ? '编码失败：' : '解码失败：') + (err && err.message ? err.message : String(err)), 'err');
        }
      }
      p.appendChild(el('label', { class: 'f', for: 'wbToolB64In', text: '原文 / Base64' }));
      p.appendChild(ioObj.input);
      p.appendChild(el('div', { class: 'toolbar' },
        btn('编码（UTF-8）', 'blue', function () { run('encode'); }),
        btn('解码（UTF-8）', '', function () { run('decode'); }),
        copyBtn(ioObj.output, m)));
      p.appendChild(el('label', { class: 'f', for: 'wbToolB64Out', text: '结果' }));
      p.appendChild(ioObj.output);
      p.appendChild(m);
    })();

    /* --- URL --- */
    (function () {
      var p = panes.url, ioObj = io('wbToolUrlIn', 'wbToolUrlOut', 4), m = ioObj.msg;
      function run(mode) {
        try {
          var text = ioObj.input.value;
          if (!text) throw new Error('请先输入文本。');
          ioObj.output.value = mode === 'encode' ? encodeURIComponent(text) : decodeURIComponent(text.replace(/\+/g, ' '));
          setMsg(m, mode === 'encode' ? '已 URL 编码。' : '已 URL 解码。', 'ok');
        } catch (err) {
          ioObj.output.value = '';
          setMsg(m, (mode === 'encode' ? '编码失败：' : '解码失败：') + (err && err.message ? err.message : String(err)), 'err');
        }
      }
      p.appendChild(el('label', { class: 'f', for: 'wbToolUrlIn', text: '原文 / 编码串' }));
      p.appendChild(ioObj.input);
      p.appendChild(el('div', { class: 'toolbar' },
        btn('编码', 'blue', function () { run('encode'); }),
        btn('解码', '', function () { run('decode'); }),
        copyBtn(ioObj.output, m)));
      p.appendChild(el('label', { class: 'f', for: 'wbToolUrlOut', text: '结果' }));
      p.appendChild(ioObj.output);
      p.appendChild(m);
    })();

    /* --- 命名风格互转 --- */
    (function () {
      var p = panes.case, m = msgNode('wbToolCaseMsg');
      var input = el('input', { id: 'wbToolCaseIn', type: 'text', maxlength: '300', placeholder: '例如：userHTTPServerId / user_name / user-name' });
      var select = el('select', { id: 'wbToolCaseStyle', 'aria-label': '输入风格' },
        el('option', { value: 'auto', text: '自动识别' }),
        el('option', { value: 'camel', text: 'camelCase' }),
        el('option', { value: 'snake', text: 'snake_case' }),
        el('option', { value: 'kebab', text: 'kebab-case' }),
        el('option', { value: 'pascal', text: 'PascalCase' }));
      var results = el('div', { class: 'wb-extra-cases', id: 'wbToolCaseResults' });

      function splitWords(text) {
        var s = String(text || '').trim();
        if (!s) return [];
        s = s.replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/([A-Z]+)([A-Z][a-z])/g, '$1 $2');
        return s.split(/[^\p{L}\p{N}]+/u).filter(Boolean);
      }
      function cap(w) { return w.charAt(0).toUpperCase() + w.slice(1).toLowerCase(); }
      function convert() {
        var words = splitWords(input.value);
        results.textContent = '';
        if (!words.length) {
          setMsg(m, '请输入要转换的标识符。', 'err');
          return;
        }
        var lower = words.map(function (w) { return w.toLowerCase(); });
        var out = [
          ['camelCase', lower[0] + lower.slice(1).map(cap).join('')],
          ['snake_case', lower.join('_')],
          ['kebab-case', lower.join('-')],
          ['PascalCase', lower.map(cap).join('')]
        ];
        out.forEach(function (row) {
          results.appendChild(el('div', { class: 'wb-extra-case' },
            el('span', { text: row[0] }),
            el('code', { text: row[1] }),
            btn('复制', '', function () { copyText(row[1], m, '已复制 ' + row[1]); })));
        });
        setMsg(m, '已按 ' + select.value + ' 识别并生成 4 种风格。', 'ok');
      }
      p.appendChild(el('label', { class: 'f', for: 'wbToolCaseIn', text: '标识符' }));
      p.appendChild(input);
      p.appendChild(el('div', { class: 'toolbar' }, select, btn('转换', 'blue', convert), btn('清空', '', function () { input.value = ''; results.textContent = ''; setMsg(m, ''); })));
      p.appendChild(results);
      p.appendChild(m);
    })();

    /* --- 时间戳 ↔ 本地日期 --- */
    (function () {
      var p = panes.time, ioObj = io('wbToolTimeIn', 'wbToolTimeOut', 3), m = ioObj.msg;
      ioObj.input.placeholder = '时间戳（秒/毫秒）或 2026-12-28 10:30:00';
      function show(date) {
        if (isNaN(date.getTime())) throw new Error('无法识别的日期或时间戳。');
        ioObj.output.value = [
          '本地时间：' + date.toLocaleString('zh-CN', { hour12: false }),
          'ISO 8601：' + date.toISOString(),
          'Unix 秒：' + Math.floor(date.getTime() / 1000),
          'Unix 毫秒：' + date.getTime()
        ].join('\n');
        setMsg(m, '转换完成（本地时区：' + (Intl.DateTimeFormat().resolvedOptions().timeZone || '系统时区') + '）。', 'ok');
      }
      function fromStamp() {
        try {
          var raw = ioObj.input.value.trim();
          if (!/^\d+(\.\d+)?$/.test(raw)) throw new Error('请输入纯数字时间戳（秒或毫秒）。');
          var num = Number(raw);
          var ms = Math.abs(num) < 1e11 ? num * 1000 : num;
          show(new Date(ms));
        } catch (err) { ioObj.output.value = ''; setMsg(m, '转换失败：' + err.message, 'err'); }
      }
      function fromDate() {
        try {
          var raw = ioObj.input.value.trim();
          if (!raw) throw new Error('请输入日期时间文本。');
          var iso = raw.replace(' ', 'T');
          if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(iso)) iso += ':00';
          show(new Date(iso));
        } catch (err) { ioObj.output.value = ''; setMsg(m, '转换失败：' + err.message, 'err'); }
      }
      p.appendChild(el('label', { class: 'f', for: 'wbToolTimeIn', text: '时间戳 / 日期' }));
      p.appendChild(ioObj.input);
      p.appendChild(el('div', { class: 'toolbar' },
        btn('时间戳 → 日期', 'blue', fromStamp),
        btn('日期 → 时间戳', '', fromDate),
        btn('当前时间', '', function () { ioObj.input.value = String(Date.now()); fromStamp(); }),
        copyBtn(ioObj.output, m)));
      p.appendChild(el('label', { class: 'f', for: 'wbToolTimeOut', text: '结果' }));
      p.appendChild(ioObj.output);
      p.appendChild(m);
    })();

    /* --- 正则匹配测试 --- */
    (function () {
      var p = panes.regex, m = msgNode('wbToolRegexMsg');
      var pat = el('input', { id: 'wbToolRegexPat', type: 'text', value: '\\d+', maxlength: '300', spellcheck: 'false', placeholder: '正则表达式' });
      var flags = el('input', { id: 'wbToolRegexFlags', type: 'text', value: 'g', maxlength: '8', spellcheck: 'false', placeholder: 'flags，如 gi' });
      var text = el('textarea', { id: 'wbToolRegexText', rows: 4, spellcheck: 'false', placeholder: '待匹配文本' });
      text.value = '订单 A-1024，订单 B-2048，数量 3。';
      var matches = el('div', { class: 'wb-extra-matches', id: 'wbToolRegexMatches' });
      var lastMatches = [];

      function run() {
        var f = flags.value.trim();
        if (!/^[dgimsuvy]*$/.test(f)) {
          matches.textContent = ''; lastMatches = [];
          setMsg(m, '无效 flags：仅支持 d g i m s u v y。', 'err');
          return;
        }
        if (f.indexOf('g') < 0 && f.indexOf('y') < 0) f += 'g';
        try {
          var re = new RegExp(pat.value, f);
          var sample = text.value, found = [];
          var guard = 0;
          while (guard++ < 500) {
            var hit = re.exec(sample);
            if (!hit) break;
            found.push({ text: hit[0], index: hit.index, end: hit.index + hit[0].length });
            if (!hit[0].length) re.lastIndex++;
            if (found.length >= 100) break;
          }
          lastMatches = found;
          matches.textContent = '';
          found.forEach(function (hit) {
            var start = Math.max(0, hit.index - 16), stop = Math.min(sample.length, hit.end + 16);
            var row = el('div', { class: 'wb-extra-match' },
              el('em', { text: '#' + hit.index + ' ' }),
              document.createTextNode((start ? '…' : '') + sample.slice(start, hit.index)),
              el('mark', { text: hit.text }),
              document.createTextNode(sample.slice(hit.end, stop) + (stop < sample.length ? '…' : '')));
            matches.appendChild(row);
          });
          setMsg(m, found.length ? ('匹配到 ' + found.length + ' 处' + (found.length >= 100 ? '（最多显示 100 处）' : '') + '。')
            : '没有匹配项。', found.length ? 'ok' : '');
        } catch (err) {
          matches.textContent = ''; lastMatches = [];
          setMsg(m, '正则错误：' + (err && err.message ? err.message : String(err)), 'err');
        }
      }
      p.appendChild(el('label', { class: 'f', for: 'wbToolRegexPat', text: '正则与 flags' }));
      p.appendChild(el('div', { class: 'wb-extra-inline' },
        pat,
        el('div', null, el('label', { class: 'f', for: 'wbToolRegexFlags', text: 'flags' }), flags),
        btn('匹配', 'blue', run)));
      p.appendChild(el('label', { class: 'f', for: 'wbToolRegexText', text: '测试文本' }));
      p.appendChild(text);
      p.appendChild(el('div', { class: 'toolbar' },
        btn('复制匹配片段', '', function () { copyText(lastMatches.map(function (x) { return x.text; }).join('\n'), m, '已复制匹配片段。'); }),
        btn('清空片段', '', function () { matches.textContent = ''; lastMatches = []; setMsg(m, ''); })));
      p.appendChild(matches);
      p.appendChild(m);
    })();

    return box;
  }

  /* ================= 2. 代码片段 / 命令速查库 ================= */
  function buildSnippets() {
    var box = panel('wbToolSnippets', '代码片段 / 命令速查库', '持久化保存');
    box.appendChild(el('p', { class: 'hint wb-extra-sub', text: '存常用命令、SQL、配置片段；按标题、标签或内容搜索，一键复制。' }));

    var items = [], editingId = null;
    var status = msgNode('wbToolSnipStatus');
    var title = el('input', { id: 'wbToolSnipTitle', type: 'text', maxlength: '80', placeholder: '标题，例如：git 清理已合并分支' });
    var tags = el('input', { id: 'wbToolSnipTags', type: 'text', maxlength: '120', placeholder: '分类/标签，逗号分隔，例如：git, 清理' });
    var content = el('textarea', { id: 'wbToolSnipContent', rows: 3, maxlength: '4000', spellcheck: 'false', placeholder: '命令或代码片段' });
    var saveBtn = btn('保存片段', 'blue', save);
    var cancelBtn = btn('取消编辑', '', clearForm, { hidden: true, id: 'wbToolSnipCancel' });
    var search = el('input', { id: 'wbToolSnipSearch', type: 'search', placeholder: '搜索标题、标签或内容…' });
    var catSelect = el('select', { id: 'wbToolSnipCat', 'aria-label': '按分类筛选' }, el('option', { value: '', text: '全部分类' }));
    var countHint = el('span', { class: 'hint', id: 'wbToolSnipCount' });
    var list = el('div', { class: 'wb-extra-list', id: 'wbToolSnipList' });

    function clearForm() {
      editingId = null;
      title.value = ''; tags.value = ''; content.value = '';
      saveBtn.textContent = '保存片段';
      cancelBtn.hidden = true;
      setMsg(status, '');
    }
    function categories() {
      var seen = {}, out = [];
      items.forEach(function (it) {
        String(it.tags || '').split(/[,，]/).forEach(function (t) {
          t = t.trim();
          var key = t.toLowerCase();
          if (t && !seen[key]) { seen[key] = 1; out.push(t); }
        });
      });
      return out.sort(function (a, b) { return a.localeCompare(b, 'zh-CN'); });
    }
    function renderCats() {
      var current = catSelect.value;
      catSelect.textContent = '';
      catSelect.appendChild(el('option', { value: '', text: '全部分类' }));
      categories().forEach(function (c) { catSelect.appendChild(el('option', { value: c, text: c })); });
      catSelect.value = categories().indexOf(current) >= 0 ? current : '';
    }
    function render() {
      var q = search.value.trim().toLowerCase();
      var cat = catSelect.value.toLowerCase();
      var shown = items.filter(function (it) {
        var t = String(it.title || '').toLowerCase(), g = String(it.tags || '').toLowerCase(), c = String(it.content || '').toLowerCase();
        var matchQ = !q || t.indexOf(q) >= 0 || g.indexOf(q) >= 0 || c.indexOf(q) >= 0;
        var matchC = !cat || g.split(/[,，]/).some(function (x) { return x.trim().toLowerCase() === cat; });
        return matchQ && matchC;
      });
      countHint.textContent = shown.length + ' / ' + items.length + ' 条';
      list.textContent = '';
      if (!shown.length) {
        list.appendChild(el('div', { class: 'wb-extra-empty', text: items.length ? '没有匹配的代码片段，换个关键词试试。' : '还没有代码片段，先在上方保存一条常用命令吧。' }));
        return;
      }
      shown.forEach(function (it) {
        var tagRow = el('div', { class: 'wb-extra-tags' });
        String(it.tags || '').split(/[,，]/).forEach(function (t) {
          t = t.trim();
          if (t) tagRow.appendChild(el('span', { class: 'wb-extra-tag', text: t }));
        });
        list.appendChild(el('div', { class: 'wb-extra-card', 'data-snip-id': it.id },
          el('div', { class: 'wb-extra-card-head' },
            el('div', { class: 'wb-extra-card-title', text: it.title || '未命名' }),
            el('span', { class: 'hint', text: String(it.updated || '').slice(0, 16) })),
          tagRow,
          el('pre', { class: 'wb-extra-code', text: it.content || '' }),
          el('div', { class: 'wb-extra-ops' },
            btn('复制', '', null, { 'data-snip-act': 'copy' }),
            btn('编辑', '', null, { 'data-snip-act': 'edit' }),
            btn('删除', '', null, { 'data-snip-act': 'del' }))));
      });
    }
    function load() {
      setMsg(status, '加载中…');
      fetch('/api/tools/snippets', { cache: 'no-store' }).then(function (r) {
        if (r.status === 401) throw new Error('需要登录才能读取代码片段。');
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      }).then(function (d) {
        if (!d || !d.ok) throw new Error((d && d.error) || '读取失败');
        items = Array.isArray(d.items) ? d.items : [];
        renderCats(); render();
        setMsg(status, '已同步 ' + items.length + ' 条片段。', 'ok');
      }).catch(function (err) {
        setMsg(status, '加载失败：' + (err && err.message ? err.message : String(err)), 'err');
      });
    }
    function save() {
      var payload = {
        action: editingId ? 'update' : 'add',
        title: title.value.trim(),
        tags: tags.value.trim(),
        content: content.value.trim()
      };
      if (editingId) payload.id = editingId;
      if (!payload.title || !payload.content) {
        setMsg(status, '标题和内容不能为空。', 'err');
        return;
      }
      saveBtn.disabled = true;
      setMsg(status, '保存中…');
      fetch('/api/tools/snippets', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload)
      }).then(function (r) {
        if (r.status === 401) throw new Error('需要登录才能保存。');
        return r.json().then(function (d) { return { ok: r.ok, d: d }; });
      }).then(function (res) {
        if (!res.ok || !res.d.ok) throw new Error((res.d && res.d.error) || '保存失败');
        items = Array.isArray(res.d.items) ? res.d.items : items;
        clearForm(); renderCats(); render();
        setMsg(status, payload.action === 'add' ? '已保存新片段。' : '已更新片段。', 'ok');
      }).catch(function (err) {
        setMsg(status, '保存失败：' + (err && err.message ? err.message : String(err)), 'err');
      }).finally(function () { saveBtn.disabled = false; });
    }
    function remove(id) {
      var found = items.find(function (x) { return x.id === id; });
      if (!confirm('确定删除「' + (found ? found.title : '这条片段') + '」？')) return;
      setMsg(status, '删除中…');
      fetch('/api/tools/snippets', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'delete', id: id })
      }).then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
        .then(function (res) {
          if (!res.ok || !res.d.ok) throw new Error((res.d && res.d.error) || '删除失败');
          items = Array.isArray(res.d.items) ? res.d.items : [];
          if (editingId === id) clearForm();
          renderCats(); render();
          setMsg(status, '已删除片段。', 'ok');
        }).catch(function (err) {
          setMsg(status, '删除失败：' + (err && err.message ? err.message : String(err)), 'err');
        });
    }
    list.addEventListener('click', function (e) {
      var b = e.target && e.target.closest ? e.target.closest('[data-snip-act]') : null;
      if (!b || !list.contains(b)) return;
      var card = b.closest('[data-snip-id]');
      var id = card && card.getAttribute('data-snip-id');
      var it = items.find(function (x) { return x.id === id; });
      if (!it) return;
      var act = b.getAttribute('data-snip-act');
      if (act === 'copy') copyText(it.content, status, '已复制「' + (it.title || '片段') + '」。');
      else if (act === 'edit') {
        editingId = it.id;
        title.value = it.title || ''; tags.value = it.tags || ''; content.value = it.content || '';
        saveBtn.textContent = '保存修改'; cancelBtn.hidden = false;
        setMsg(status, '正在编辑「' + (it.title || '片段') + '」。');
        title.focus();
      } else if (act === 'del') remove(it.id);
    });
    search.addEventListener('input', render);
    catSelect.addEventListener('change', render);

    box.appendChild(el('div', { class: 'wb-extra-snip-form' },
      el('label', { class: 'f', for: 'wbToolSnipTitle', text: '标题' }), title,
      el('label', { class: 'f', for: 'wbToolSnipTags', text: '分类 / 标签（逗号分隔）' }), tags,
      el('label', { class: 'f', for: 'wbToolSnipContent', text: '内容' }), content,
      el('div', { class: 'toolbar' }, saveBtn, cancelBtn)));
    box.appendChild(el('div', { class: 'wb-extra-search' }, search, catSelect));
    box.appendChild(el('div', { class: 'toolbar', style: 'margin-top:0' }, countHint));
    box.appendChild(list);
    box.appendChild(status);
    load();
    return box;
  }

  /* ================= 3. 倒计时器（独立于现有专注计时） ================= */
  function buildCountdown() {
    var box = panel('wbToolCountdown', '倒计时器', '独立计时');
    var minIn = el('input', { id: 'wbToolCdMin', type: 'number', min: '0', max: '180', step: '1', value: '5', 'aria-label': '分钟' });
    var secIn = el('input', { id: 'wbToolCdSec', type: 'number', min: '0', max: '59', step: '1', value: '0', 'aria-label': '秒' });
    var clock = el('div', { id: 'wbToolCdClock', class: 'wb-extra-clock', 'aria-live': 'off', text: '05:00' });
    var alert = el('div', { id: 'wbToolCdAlert', class: 'wb-extra-alert', role: 'alert', hidden: true });
    var status = msgNode('wbToolCdMsg');
    var startBtn = btn('开始', 'blue', start, { id: 'wbToolCdStart' });
    var pauseBtn = btn('暂停', '', pause, { id: 'wbToolCdPause' });
    var resumeBtn = btn('继续', '', resume, { id: 'wbToolCdResume' });
    var resetBtn = btn('重置', '', reset, { id: 'wbToolCdReset' });
    var notifyBtn = btn('开启到期通知', '', requestNotify, { id: 'wbToolCdNotify' });

    var state = 'idle', endAt = 0, remainMs = 0, timer = null;

    function fmt(ms) {
      var total = Math.max(0, Math.ceil(ms / 1000));
      var h = Math.floor(total / 3600), m = Math.floor((total % 3600) / 60), s = total % 60;
      var pad = function (n) { return n < 10 ? '0' + n : String(n); };
      return (h ? pad(h) + ':' : '') + pad(m) + ':' + pad(s);
    }
    function setInputsDisabled(disabled) {
      minIn.disabled = disabled; secIn.disabled = disabled;
    }
    function showClock(ms) {
      clock.textContent = fmt(ms);
      clock.setAttribute('data-state', state);
    }
    function inputMs() {
      var mins = Math.min(180, Math.max(0, parseInt(minIn.value, 10) || 0));
      var secs = Math.min(59, Math.max(0, parseInt(secIn.value, 10) || 0));
      return (mins * 60 + secs) * 1000;
    }
    function stopTimer() { if (timer) { clearInterval(timer); timer = null; } }
    function finish() {
      stopTimer(); state = 'done'; remainMs = 0;
      showClock(0); setInputsDisabled(false);
      alert.textContent = '倒计时结束！'; alert.hidden = false;
      setMsg(status, '倒计时结束。', 'ok');
      startBtn.disabled = false; pauseBtn.disabled = true; resumeBtn.disabled = true;
      if (typeof Notification !== 'undefined' && Notification.permission === 'granted') {
        try { new Notification('工作台倒计时结束', { body: '你设置的倒计时已到时。' }); } catch (e) {}
      }
    }
    function tick() {
      remainMs = Math.max(0, endAt - Date.now());
      showClock(remainMs);
      if (remainMs <= 0) finish();
    }
    function begin(ms) {
      remainMs = ms; endAt = Date.now() + ms; state = 'running';
      alert.hidden = true; setInputsDisabled(true);
      showClock(remainMs); setMsg(status, '倒计时进行中…', 'ok');
      startBtn.disabled = true; pauseBtn.disabled = false; resumeBtn.disabled = true;
      stopTimer(); timer = setInterval(tick, 200);
    }
    function start() {
      if (state === 'running') return;
      var ms = inputMs();
      if (ms <= 0) { setMsg(status, '请先设置大于 0 的分钟或秒数。', 'err'); return; }
      begin(ms);
    }
    function pause() {
      if (state !== 'running') return;
      remainMs = Math.max(0, endAt - Date.now());
      stopTimer(); state = 'paused'; showClock(remainMs);
      setMsg(status, '已暂停，点「继续」恢复。');
      startBtn.disabled = true; pauseBtn.disabled = true; resumeBtn.disabled = false;
    }
    function resume() {
      if (state !== 'paused' || remainMs <= 0) return;
      begin(remainMs);
    }
    function reset() {
      stopTimer(); state = 'idle'; remainMs = 0;
      alert.hidden = true; setInputsDisabled(false);
      showClock(inputMs()); setMsg(status, '已重置。');
      startBtn.disabled = false; pauseBtn.disabled = true; resumeBtn.disabled = true;
    }
    function requestNotify() {
      if (typeof Notification === 'undefined') { setMsg(status, '当前浏览器不支持桌面通知。', 'err'); return; }
      Notification.requestPermission().then(function (p) {
        setMsg(status, p === 'granted' ? '已授权桌面通知，倒计时结束时会提醒。' : '未授权桌面通知，仍会显示页面内提示。', p === 'granted' ? 'ok' : '');
      }).catch(function () { setMsg(status, '通知授权失败，仍会显示页面内提示。', 'err'); });
    }
    pauseBtn.disabled = true; resumeBtn.disabled = true;
    showClock(inputMs());

    box.appendChild(el('p', { class: 'hint wb-extra-sub', text: '与「专注计时」互不影响；到时后显示页面内提示，授权后可弹桌面通知。' }));
    box.appendChild(el('div', { class: 'wb-extra-inline' },
      el('div', null, el('label', { class: 'f', for: 'wbToolCdMin', text: '分钟' }), minIn),
      el('div', null, el('label', { class: 'f', for: 'wbToolCdSec', text: '秒' }), secIn),
      btn('设定', '', function () {
        if (state === 'idle' || state === 'done') { reset(); setMsg(status, '已更新倒计时时长。', 'ok'); }
      })));
    box.appendChild(clock);
    box.appendChild(alert);
    box.appendChild(el('div', { class: 'toolbar' }, startBtn, pauseBtn, resumeBtn, resetBtn, notifyBtn));
    box.appendChild(status);
    return box;
  }

  /* ================= 4. 今日效率一览（只读） ================= */
  function buildToday() {
    var box = panel('wbToolToday', '今日效率一览', '只读');
    var grid = el('div', { class: 'wb-extra-kpis', id: 'wbToolTodayKpis' });
    var status = msgNode('wbToolTodayMsg');
    var keys = [
      ['schedule', '今日日程'], ['done', '已完成'], ['undone', '未完成'],
      ['unread', '未读资讯'], ['tokens', '今日 Token'], ['cost', '今日费用'],
      ['turns', '今日对话/记录'], ['overdue', '逾期项']
    ];
    var values = {};
    keys.forEach(function (k) {
      var b = el('b', { text: '0' });
      values[k[0]] = b;
      grid.appendChild(el('div', { class: 'wb-extra-kpi', 'data-kpi': k[0] },
        el('span', { text: k[1] }), b));
    });
    function set(key, val, hi) {
      values[key].textContent = String(val);
      if (hi) values[key].parentNode.setAttribute('data-hi', '1');
      else values[key].parentNode.removeAttribute('data-hi');
    }
    function update(d) {
      var events = (d && d.cal && d.cal.todayEvents) || [];
      var done = events.filter(function (e) { return !!e.done; }).length;
      var overdue = (d && d.cal && d.cal.overdue) || [];
      var cost = Number((d && d.todayCost) || 0);
      set('schedule', fmtNum(events.length));
      set('done', fmtNum(done), done > 0);
      set('undone', fmtNum(events.length - done));
      set('unread', fmtNum(d && d.inboxCount), Number(d && d.inboxCount) > 0);
      set('tokens', fmtNum(d && d.todayTokens));
      set('cost', cost ? '$' + cost.toFixed(4).replace(/0+$/, '').replace(/\.$/, '') : '$0');
      set('turns', fmtNum(d && d.todayTurns));
      set('overdue', fmtNum(overdue.length), overdue.length > 0);
      setMsg(status, '统计日期 ' + ((d && d.today) || '—') + ' · 每 30 秒轻量同步，只读不写入。', 'ok');
    }
    function fetchToday() {
      if (document.visibilityState === 'hidden') return;
      fetch('/api/data', { cache: 'no-store' }).then(function (r) {
        if (r.status === 401) throw new Error('需要登录');
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      }).then(update).catch(function (err) {
        setMsg(status, '数据同步失败：' + (err && err.message ? err.message : String(err)), 'err');
      });
    }
    box.appendChild(grid);
    box.appendChild(status);
    setTimeout(fetchToday, 0);
    setInterval(fetchToday, 30000);
    document.addEventListener('click', function (e) {
      var b = e.target && e.target.closest ? e.target.closest('#refreshBtn') : null;
      if (b) setTimeout(fetchToday, 600);
    });
    return box;
  }

  function mount() {
    var grid = $('#page-tools .wb-tools-grid');
    if (!grid || $('#wbToolDevBox')) return;
    grid.appendChild(buildDevBox());
    grid.appendChild(buildSnippets());
    grid.appendChild(buildCountdown());
    grid.appendChild(buildToday());
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount);
  else mount();
})();
