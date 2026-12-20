"Ghost text as you type: `editor.inlineSuggest` in `focus.js`, driven in node with a stub editor."

import shutil, subprocess
import pytest
from fastcore.all import Path

ROOT = Path(__file__).resolve().parents[1]

HARNESS = r'''
const vm = require('vm'), fs = require('fs');
const sleep = ms => new Promise(r => setTimeout(r, ms));
const noop = () => {};
function view(text, lang = 'python') {
  const lines = text.split('\n');
  const doc = {toString: () => lines.join('\n'),
    line: n => { const from = lines.slice(0, n - 1).reduce((a, l) => a + l.length + 1, 0); return {number: n, from, text: lines[n - 1]}; },
    lineAt: pos => { let from = 0; for (let i = 0; i < lines.length; i++) { if (pos <= from + lines[i].length) return {number: i + 1, from, text: lines[i]}; from += lines[i].length + 1; } }};
  const h = {}, v = {ghostText: '', hasFocus: true, dom: {isConnected: true},
    contentDOM: {addEventListener: (k, f) => { h[k] = f; }},
    state: {readOnly: false, doc, selection: {ranges: [0], main: {head: text.length, empty: true}}}};
  v.type = (ch, more = '') => { h.keydown({key: ch, ctrlKey: false, metaKey: false, isComposing: false});
    lines[lines.length - 1] += ch + more; v.state.selection.main.head = doc.toString().length; v.changed(doc.toString()); };
  v.press = key => h.keydown({key, ctrlKey: false, metaKey: false, isComposing: false});
  v.paste = s => { lines[lines.length - 1] += s; v.state.selection.main.head = doc.toString().length; v.changed(doc.toString()); };
  v.blur = () => h.blur(); v._lang = lang;
  return v;
}
const asks = [], said = [];
const ctx = {console, setTimeout, clearTimeout, AbortController, Date, Set, Promise,
  document: {addEventListener: noop}, addEventListener: noop, $: () => null, $$: () => [],
  status: (m, k) => said.push(m), pyOffset: (code, pos) => pos,
  lee: {editorPrefs: {inlineSuggest: false, inlineSuggestDelay: 150}, editors: new Map(), tabKey: 'a.py', kind: 'file', scope: 'editor'},
  reply: async d => ({text: 'x = 1', note: '', ready: true, model: 'm'}),
  post: (url, body, signal) => { const a = {url, body, signal}; asks.push(a); return ctx.reply(a); },
  prefSet: async (s, k, v) => { ctx.saved = [s, k, v]; },
  loadSettings: async () => { ctx.lee.editorPrefs.inlineSuggest = ctx.saved[2]; },
  LeeCM: {cursor: v => v.state.selection.main.head, getDoc: v => v.state.doc.toString(), ghost: v => v.ghostText,
          setGhost: (v, t) => { v.ghostText = t; }, clearGhost: v => { v.ghostText = ''; }, acceptGhost: noop, focus: noop,
          columnMode: v => !!v.column, holdsEscape: v => !!v.ghostText || !!v.listOpen || !!v.column, startCompletion: noop}};
ctx.window = ctx; vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
// What createEditor does for an editor that completes from the kernel.
const make = (text, lang) => { const v = view(text, lang); ctx.ghostWatch(v, lang); v.changed = () => ctx.ghostTyped(v);
  ctx.lee.editors.set('file', v); ctx.curEditor = () => v; return v; };
const check = (ok, what) => { if (!ok) throw Error(what + ' ' + JSON.stringify({asks: asks.map(a => a.body), said})); };
const wait = () => sleep(260);
'''

def _run(body):
    node = shutil.which('node')
    if not node: pytest.skip('node is not installed')
    script = HARNESS + '(async () => {\n' + body + '\nctx.ghostCancel();\n})().catch(e => { console.error(e.stack || e); process.exitCode = 1; });'
    r = subprocess.run([node, '-e', script, str(ROOT/'leela/static/js/focus.js')], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr

def test_off_by_default_typing_asks_nothing():
    _run('''const v = make('import os\\nos.pa'); v.type('t'); await wait();
check(asks.length === 0, 'asked while off');''')

def test_on_a_pause_asks_once_and_shows_ghost_text():
    _run('''ctx.lee.editorPrefs.inlineSuggest = true;
const v = make('import os\\nos.pa'); v.type('t'); v.type('h'); await wait();
check(asks.length === 1 && asks[0].body.auto === true && asks[0].body.code.endsWith('os.path'), 'one auto ask after the pause');
check(v.ghostText === 'x = 1', 'ghost shown');
check(!said.length, 'an auto ask is silent');''')

def test_a_change_with_no_key_press_asks_nothing():
    _run('''ctx.lee.editorPrefs.inlineSuggest = true;
const v = make('import os\\nos.pa'); v.changed(); await wait();
check(asks.length === 0, 'a sync or undo asked');''')

def test_a_keystroke_aborts_the_ask_in_flight_and_its_answer_is_dropped():
    _run('''ctx.lee.editorPrefs.inlineSuggest = true;
let release; ctx.reply = () => new Promise(r => { release = () => r({text: 'late', ready: true}); });
const v = make('import os\\nos.pa'); v.type('t'); await wait();
check(asks.length === 1, 'first ask');
v.type('h'); check(asks[0].signal.aborted, 'the next keystroke aborts the ask');
release(); await sleep(10);
check(v.ghostText === '', 'stale answer not shown');
check(!said.length, 'a drop the person caused by typing is silent');
v.type('x'); v.blur(); await wait();
check(asks.length === 2 || asks[asks.length - 1].signal.aborted, 'blur cancels');''')

def test_no_ask_mid_line_in_markdown_with_a_list_open_or_a_selection():
    _run('''ctx.lee.editorPrefs.inlineSuggest = true;
let v = make('foo(bar)'); v.state.selection.main.head = 3; v.type = ch => { v.changed(); };
ctx.ghostWatch(v); v.contentDOM; // keydown mark then a change
v._leeTyped = Date.now(); v.changed(); await wait(); check(asks.length === 0, 'asked mid-line before code');
v = make('# Title\\nso', 'markdown'); v.type('m'); await wait(); check(asks.length === 0, 'asked in markdown');
v = make('x = os.'); v.listOpen = true; v.type('p'); await wait(); check(asks.length === 0, 'asked with the list open'); ctx.ghostCancel();
v = make('x = os.'); v.column = true; v.type('p'); await wait(); check(asks.length === 0, 'asked in column mode');
v = make('x = os.'); v.state.selection.main.empty = false; v.type('p'); await wait(); check(asks.length === 0, 'asked with a selection');
v = make('x = os.'); v.type('p', ')'); v.state.selection.main.head -= 1; await wait(); check(asks.length === 1, 'a closer after the caret still asks');''')

def test_an_answer_that_lands_on_an_open_list_or_moved_caret_is_dropped():
    _run('''ctx.lee.editorPrefs.inlineSuggest = true;
let v = make('x = os.'); ctx.reply = async () => { v.listOpen = true; return {text: 'path', ready: true}; };
v.type('p'); await wait(); check(v.ghostText === '', 'ghost over an open list would take its Tab');
check(said.length === 1 && said[0] === 'AI suggestions: suggestion dropped: the editor is busy', 'a busy drop is said');
v = make('x = os.'); ctx.reply = async () => { v.state.selection.main.head = 0; return {text: 'path', ready: true}; };
v.type('p'); await wait(); check(v.ghostText === '', 'ghost after the caret moved');''')

def test_a_pause_over_the_kernel_list_asks_once_the_list_closes():
    _run('''ctx.lee.editorPrefs.inlineSuggest = true;
const v = make('x = os.'); v.listOpen = true; v.type('p'); await wait();
check(asks.length === 0, 'asked over the open list');
v.listOpen = false; await sleep(400);
check(asks.length === 1 && asks[0].body.code === 'x = os.p' && v.ghostText === 'x = 1', 'asks once the list closes');
check(!said.length, 'the wait is silent');''')

def test_the_wait_for_the_list_restarts_on_a_keystroke():
    _run('''ctx.lee.editorPrefs.inlineSuggest = true;
const v = make('x = os.'); v.listOpen = true; v.type('p'); await wait(); v.type('a'); await wait();
v.listOpen = false; await sleep(400);
check(asks.length === 1 && asks[0].body.code === 'x = os.pa', 'one ask, on the latest text');''')

def test_the_wait_ends_on_escape_blur_or_text_changed_without_a_key():
    _run('''ctx.lee.editorPrefs.inlineSuggest = true;
let v = make('x = os.'); v.listOpen = true; v.type('p'); await wait(); v.press('Escape'); v.listOpen = false; await sleep(400);
check(asks.length === 0, 'asked after Escape dismissed the list');
v = make('x = os.'); v.listOpen = true; v.type('p'); await wait(); v.blur(); v.listOpen = false; await sleep(400);
check(asks.length === 0, 'asked after blur');
v = make('x = os.'); v.listOpen = true; v.type('p'); await sleep(500); v.paste('ath'); v.listOpen = false; await sleep(400);
check(asks.length === 0, 'asked on text accepted from the list');''')

def test_a_busy_model_quiets_auto_asks():
    _run('''ctx.lee.editorPrefs.inlineSuggest = true;
ctx.reply = async () => ({text: '', busy: true, note: 'model busy'});
const v = make('x = os.'); v.type('p'); await wait(); v.type('a'); await wait();
check(asks.length === 1, 'asked again while the agent holds the model');''')

def test_a_missing_model_is_said_once():
    _run('''ctx.lee.editorPrefs.inlineSuggest = true;
ctx.reply = async () => ({text: '', ready: false, note: 'no completion model available'});
const v = make('x = os.'); v.type('t'); await wait(); v.type('h'); await wait();
check(asks.length === 2, 'asked each pause');
check(said.filter(s => s.includes('no completion model')).length === 1, 'said once');''')

def test_the_key_press_ask_keeps_its_messages_and_the_toggle_flips_the_user_setting():
    _run('''const v = make('x = os.');
ctx.reply = async () => { v.state.selection.main.head = 0; return {text: 'path', ready: true}; };
await ctx.aiComplete(); check(said.pop() === 'suggestion dropped: you typed while the model was thinking', 'manual drop message');
ctx.lee.completing = true; await ctx.aiComplete(); check(said.pop() === 'a suggestion is already on its way', 'busy message');
ctx.lee.completing = false; check(asks.every(a => a.body.auto === false), 'a key press ask is not auto');
await ctx.toggleInlineSuggest();
check(ctx.saved.join() === 'editor,inlineSuggest,true' && ctx.lee.editorPrefs.inlineSuggest === true, 'toggle on');
v.ghostText = 'g'; await ctx.toggleInlineSuggest();
check(ctx.lee.editorPrefs.inlineSuggest === false && v.ghostText === '', 'toggle off clears the ghost');''')
