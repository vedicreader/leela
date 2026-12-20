// Whichever editor has the cursor: a cell, a whole file, or the exec box.
function curEditor() {
  if (lee.scope === 'exec') return lee.editors.get('exec');
  if (lee.activeEditor === 'secondary') return lee.editors.get('secondary');
  if (lee.kind === 'notebook') { const c = lee.cells[lee.sel]; return c && lee.editors.get(c.id); }
  return lee.editors.get('file');
}
function curLang() {
  if (lee.scope === 'exec') return 'python';
  if (lee.kind === 'notebook') return lee.cells[lee.sel]?.cell_type === 'markdown' ? 'markdown' : nbLang();
  return $('#editor')?.dataset.lang || 'python';
}

/* Indent from the palette, or from a chord the caret did not reach a document with. `curEditor`
   answers for a notebook cell and for a whole file alike, which is what these have to cover. */
function leeIndent(cmd) {
  const v = curEditor();
  if (!v) return status('put the cursor in some code first', 'err');
  LeeCM.focus(v);
  LeeCM[cmd](v);
}

function kernelComplete() {
  const v = curEditor();
  if (!v) return status('put the cursor in some code first', 'err');
  LeeCM.startCompletion(v);
}

/* Two completions, two different questions. alt+/ asks the kernel what names exist, which is
 * instant and right by construction. This asks the model what should come next, which costs a
 * forward pass, so typing fires it only with `editor.inlineSuggest` on, and it stays ghost text until tab accepts it. */
function closeSelectionHelp() { $('.lee-selection-tools')?.remove(); }
function selectionEditor() {
  if (!['editor', 'exec'].includes(lee.scope)) return null;
  return curEditor();
}
/* Place a floating panel beside `rect`, wholly inside the viewport.

   `offsetHeight`, not `getBoundingClientRect`: these panels animate in from a transform, and the
   rect is of the transformed box, which is short by a few pixels on the first frame. Callers place
   twice, once while the panel is a skeleton and again once it has its content, so appending is
   conditional and the second call only moves it. */
function positionFloating(el, rect) {
  if (!el.isConnected) document.body.appendChild(el);
  const w = el.offsetWidth, h = el.offsetHeight, below = innerHeight - rect.bottom - 15;
  const top = h <= below || below >= rect.top - 15 ? rect.bottom + 7 : rect.top - h - 7;
  el.style.left = Math.max(8, Math.min(rect.left, innerWidth - w - 8)) + 'px';
  el.style.top = Math.max(8, Math.min(top, innerHeight - h - 8)) + 'px';
}
/* Returns the panel it raised, or null. The chords below ask for one of its controls, and the four
   guards here are the only place that knows whether there is a selection to act on. */
function showSelectionHelp() {
  if ($('.lee-selection-reply') || document.activeElement?.closest?.('.lee-selection-tools')) return null;
  const view = selectionEditor(); if (!view) return closeSelectionHelp(), null;
  const selected = LeeCM.selection(view); if (!selected?.text.trim()) return closeSelectionHelp(), null;
  const rect = LeeCM.selectionCoords(view); if (!rect) return closeSelectionHelp(), null;
  closeSelectionHelp();
  const tools = document.createElement('aside'); tools.className = 'lee-selection-tools';
  tools.innerHTML = `<button type="button" data-summary>summarise</button>` +
    `<button type="button" data-ask>ask AI</button>`;
  positionFloating(tools, rect);
  $('[data-summary]', tools).onclick = () => runSelectionHelp(view, selected, rect, 'summary');
  $('[data-ask]', tools).onclick = () => {
    tools.classList.add('asking');
    tools.innerHTML = `<input class="lee-input" placeholder="e.g. make this clearer, fix it, explain briefly…">` +
      `<button type="button" data-send>send</button>`;
    const input = $('input', tools); input.focus();
    const send = () => { const instruction = input.value.trim(); if (instruction) runSelectionHelp(view, selected, rect, 'instruction', instruction); };
    $('[data-send]', tools).onclick = send;
    input.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); send(); } else if (e.key === 'Escape') closeSelectionHelp(); };
  };
  return tools;
}
/* The chords reach the panel's own controls rather than the route behind them, so the selection, the
   coordinates and the four guards stay in one place. Each way of being unavailable says which one it
   is: a reply already on screen is not a missing selection, and an ask already open is not a second
   ask. Silence would be worse than either, because a chord that does nothing reads as broken. */
function askSelection(control) {
  if ($('.lee-selection-reply')) return status('finish or discard the open suggestion first', 'err');
  if ($('.lee-selection-tools')?.classList.contains('asking')) return status('the ask box is already open', 'err');
  const tools = showSelectionHelp();
  if (!tools) return status('select some text in an editor first', 'err');
  $(control, tools).click();
}
/* What the model looked at before answering, named rather than counted: a rewrite that read the
   file around the selection is worth more trust than one that read nothing, and the reader is the
   one deciding whether to take it. */
function trailHtml(activity) {
  if (!Array.isArray(activity)) return '';   // an older server: say nothing rather than guess
  const used = activity.filter(a => a.tool).map(a => a.tool);
  // An empty trail is a fact about the answer, not a missing feature. Rendering nothing for it
  // leaves the reader unable to tell "it looked at nothing" from "the trail is broken".
  if (!used.length) return `<div class="lee-selection-trail lee-trail-none">` +
    `<span>answered without looking anything up</span></div>`;
  const counts = used.reduce((n, t) => ({...n, [t]: (n[t] || 0) + 1}), {});
  const named = Object.entries(counts).map(([t, n]) => esc(n > 1 ? `${t} x${n}` : t)).join(', ');
  return `<div class="lee-selection-trail"><span>looked at</span> ${named}</div>`;
}
/* One panel's judgement, reported as it happens.

   The outcome is a click, so only the browser ever learns it, and the `ask_id` the server minted is
   what ties the answer to what became of it. Every send is swallowed: `post` rejects on a non-2xx,
   and a recording failure must never be what stops a replace. */
function completionLog() {
  let queue = [], timer = null, done = false;
  const flush = () => {
    clearTimeout(timer); timer = null;
    const events = queue; queue = [];
    if (events.length) post('/ai/events', {events}).catch(() => {});
  };
  const add = (kind, row = {}) => {
    if (done) return;
    /* One panel, one verdict -- and `stale` is not one. The selection moved out from under a
       replace, which leaves the panel open and the suggestion still there to accept once the
       caret is back. Ending the log on it threw away the accept that followed. */
    if (['replace', 'discard', 'abandon'].includes(kind)) done = true;
    queue.push({kind, at: Date.now() / 1000, ...row});
    clearTimeout(timer); timer = setTimeout(flush, done ? 0 : 2500);
  };
  return {add, flush, settled: () => done};
}
async function runSelectionHelp(view, selected, rect, mode, instruction = '') {
  closeSelectionHelp();
  const log = completionLog();
  status(mode === 'summary' ? 'summarising selection with the local model…' : 'asking the inline model to rewrite the selection…');
  const panel = document.createElement('aside'); panel.className = 'lee-selection-reply loading';
  panel.innerHTML = `<header><strong>${mode === 'summary' ? 'Summarising selection' : 'Inline AI help'}</strong>` +
    `<span>working locally when available</span></header><div class="lee-selection-skeleton"><i></i><i></i><i></i></div>`;
  // The reader can scroll or resize while the model answers, so the anchor is asked for again
  // rather than reused. `selectionCoords` gives nothing once the selection is gone.
  const anchor = () => { try { return LeeCM.selectionCoords(view) || rect; } catch (_) { return rect; } };
  positionFloating(panel, anchor());
  /* Minted here, not by the route. The ask is logged before the request and the verdict long after
     it, so a server-minted id reached the reply and the outcome and never the ask: the instruction
     and the selected code sat on disk with nothing to join them to. Declared outside the `try`,
     because the `error` a failed ask records is the half of the judgement that matters most. */
  const ask_id = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
  try {
    // The path and the lines are what the read-only tools need to open anything around the
    // selection. Without them a model asked about `check` can only see the range it was given.
    const doc = LeeCM.getDoc(view), lineAt = i => doc.slice(0, i).split('\n').length;
    log.add('ask', {ask_id, mode, instruction, lang: curLang(), path: lee.path || '',
                    chars: selected.text.length, text: selected.text});
    const result = await post('/complete/selection', {
      ask_id, text: selected.text, mode, instruction, lang: curLang(), path: lee.path || '',
      line_from: lineAt(selected.from), line_to: lineAt(selected.to)});
    log.add('reply', {ask_id, model: result.model, ms: result.ms, tools: result.tools,
                      reply: result.text});
    panel.classList.remove('loading'); panel.innerHTML = `<header><strong>${mode === 'summary' ? 'Summary' : 'Suggested replacement'}</strong>` +
      `<span title="the inline model, set beside 'prompt cells · inline AI' in the agent settings">` +
      `${esc(result.model || '')}${mode === 'summary' ? '' : ' · inline model'}</span></header>` +
      `<pre></pre>${trailHtml(result.activity)}<footer>` +
      `<button class="lee-btn" data-completions title="what you have asked, and what you kept">log</button>` +
      `<button class="lee-btn" data-discard>discard</button><button class="lee-btn go" data-replace>replace selection</button></footer>`;
    $('pre', panel).textContent = result.text;
    panel._leeLog = log; panel._leeAsk = ask_id;
    $('[data-discard]', panel).onclick = () => { log.add('discard', {ask_id}); panel.remove(); };
    /* `completionLog` holds events for 2500ms, so the ask on screen is not in the store yet and the
       log would open without it. Flushed first, and the panel is left alone: reading the record is
       not a verdict on this suggestion. */
    $('[data-completions]', panel)?.addEventListener('click', () => { log.flush(); showCompletions(); });
    $('[data-replace]', panel).onclick = () => {
      // Not an accept: nothing was applied. Counting it as one would flatter the model.
      if (LeeCM.slice(view, selected.from, selected.to) !== selected.text) {
        log.add('stale', {ask_id});
        return status('selection changed while the model was answering; suggestion left open', 'err');
      }
      log.add('replace', {ask_id});
      LeeCM.replaceRange(view, selected.from, selected.to, result.text); panel.remove(); status('selection replaced', 'ok');
    };
    panel.onkeydown = e => {
      if (e.key === 'Escape') { log.add('abandon', {ask_id}); panel.remove(); }
      else if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) $('[data-replace]', panel).click();
    };
    $('[data-replace]', panel).focus();
    positionFloating(panel, anchor());
    status(`${mode === 'summary' ? 'summary' : 'replacement'} ready from ${result.model || 'the inline model'} · review before replacing`, 'ok');
  } catch (e) {
    // Asked and got nothing is the signal a rejection rate would otherwise hide.
    log.add('error', {ask_id, mode, model: '', instruction});
    panel.classList.remove('loading'); panel.innerHTML = `<div class="lee-selection-error">${esc(e.message || e)}</div>` +
      `<footer><button class="lee-btn" data-completions title="what you have asked, and what you kept">log</button>` +
      `<button class="lee-btn" data-discard>close</button></footer>`;
    // An ask that failed is when somebody most wants to know whether it has been failing all day
    $('[data-completions]', panel).onclick = () => { log.flush(); showCompletions(); };
    $('[data-discard]', panel).onclick = () => panel.remove();
    positionFloating(panel, anchor());
  }
}
/* The panel's own `onkeydown` only fires while the focus is inside it, which the first click
   elsewhere ends. Escape closes it from anywhere, and defers to a modal above it. */
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape' || $$('.lee-modal').length || lee.present) return;
  const panel = $('.lee-selection-reply'); if (!panel) return;
  abandonReply(panel); panel.remove(); e.stopPropagation();
}, true);

/* A panel closed without a verdict is still an answer nobody took, and leaving it unrecorded makes
   the accept rate a ratio over a denominator that quietly drops them. */
function abandonReply(panel) {
  const log = panel?._leeLog;
  if (log && !log.settled()) log.add('abandon', {ask_id: panel._leeAsk || ''});
}
addEventListener('pagehide', () => {
  const panel = $('.lee-selection-reply'); if (!panel?._leeLog || panel._leeLog.settled()) return;
  // `post` will not survive the unload; a beacon will.
  const body = JSON.stringify({events: [{kind: 'abandon', ask_id: panel._leeAsk || '',
                                         at: Date.now() / 1000}]});
  try { navigator.sendBeacon('/ai/events', new Blob([body], {type: 'application/json'})); } catch (_) {}
});
let selectionHelpTimer = null;
document.addEventListener('selectionchange', () => {
  clearTimeout(selectionHelpTimer); selectionHelpTimer = setTimeout(showSelectionHelp, 180);
});
document.addEventListener('pointerdown', e => {
  if ($('.lee-selection-tools') && !e.target.closest('.lee-selection-tools, .cm-editor')) closeSelectionHelp();
}, true);

//: The notebook cell id behind editor `v`, or '' for a file, the scratch editor or the split pane.
const cellIdOf = v => lee.kind === 'notebook' ? (lee.cells.find(c => lee.editors.get(c.id) === v)?.id || '') : '';

/* One suggestion at a time. The answer becomes a ghost only in the editor it was asked from, still on screen and
   still holding the text it was asked about: a cheap model answers slowly, and a stale ghost inserts the wrong code. */
const ghostLang = v => v._leeLang || curLang();
const ghostPath = v => v === lee.editors.get('secondary') ? (lee.secondaryPath || lee.tabKey) : lee.tabKey;
async function askGhost(v, auto = false, signal = null) {
  const pos = LeeCM.cursor(v), code = LeeCM.getDoc(v), key = lee.tabKey;
  const d = await post('/complete/ai', {code, pos: pyOffset(code, pos), lang: ghostLang(v), path: ghostPath(v), id: cellIdOf(v), auto}, signal);
  if (!d.text) return d;
  if (lee.tabKey !== key || curEditor() !== v || !v.dom?.isConnected) return {...d, dropped: 'suggestion dropped: the editor changed'};
  if (LeeCM.cursor(v) !== pos || LeeCM.getDoc(v) !== code) return {...d, dropped: 'suggestion dropped: you typed while the model was thinking'};
  // The kernel's list can open while the model thinks, and Tab is the list's then.
  if (auto && (!v.hasFocus || LeeCM.holdsEscape(v))) return {...d, dropped: 'suggestion dropped: the editor is busy'};
  if (!auto) LeeCM.focus(v);
  LeeCM.setGhost(v, d.text);
  return d;
}
async function aiComplete() {
  const v = curEditor();
  if (!v) return status('put the cursor in some code first', 'err');
  if (LeeCM.ghost(v)) { LeeCM.acceptGhost(v); return status('accepted', 'ok'); }
  if (lee.completing) return status('a suggestion is already on its way', 'err');
  ghostCancel();
  lee.completing = true;
  status('checking Kosha graph, then asking the completion model…');
  let d;
  try { d = await askGhost(v); }
  catch (e) { return status(e.message || String(e), 'err'); }
  finally { lee.completing = false; }
  if (d.dropped) return status(d.dropped, 'err');
  if (!d.text) return status(d.note || 'no suggestion', 'err');
  const graph = d.graph_methods ? ` · ${d.graph_methods} Kosha graph method(s)` : '';
  status(`suggestion ready from ${d.model || 'the completion model'}${graph} · tab accepts · esc dismisses`, 'ok');
}

/* `editor.inlineSuggest`: the same ask after a pause in typing. A key press marks the editor typed, and only
   a change that follows one starts the wait, so a load, a sync or an undo asks nothing. */
const ghostAuto = {ctl: null, timer: 0, said: '', quiet: 0};
const NO_GHOST_LANGS = new Set(['', 'markdown', 'text', 'plaintext']);
function ghostCancel() { clearTimeout(ghostAuto.timer); ghostAuto.ctl?.abort(); ghostAuto.ctl = null; }
function ghostWatch(v, lang) {
  v._leeLang = lang || '';
  v.contentDOM.addEventListener('keydown', e => {
    if (!e.isComposing && ((e.key.length === 1 && !e.ctrlKey && !e.metaKey) || e.key === 'Enter')) v._leeTyped = Date.now();
    else if (e.key === 'Escape') clearTimeout(ghostAuto.timer);   // a list closed with Escape was dismissed, not answered
  });
  v.contentDOM.addEventListener('compositionend', () => { v._leeTyped = Date.now(); });
  v.contentDOM.addEventListener('blur', ghostCancel);
}
//: The caret alone, with nothing after it on its line but closers, and code on its line or the line above.
function ghostSpot(v) {
  const s = v.state, sel = s.selection, h = sel.main.head, ln = s.doc.lineAt(h);
  if (sel.ranges.length > 1 || !sel.main.empty || s.readOnly) return false;
  if (!/^[\s)\]}'"`:,;]*$/.test(ln.text.slice(h - ln.from))) return false;
  return !!ln.text.slice(0, h - ln.from).trim() || (ln.number > 1 && !!s.doc.line(ln.number - 1).text.trim());
}
function ghostWanted(v) {
  return !!lee.editorPrefs.inlineSuggest && !lee.observer && !lee.present && !lee.completing && Date.now() > ghostAuto.quiet &&
    v === curEditor() && v.hasFocus && !!v.dom?.isConnected && !NO_GHOST_LANGS.has(ghostLang(v)) &&
    !LeeCM.ghost(v) && !LeeCM.columnMode(v) && ghostSpot(v);
}
function ghostTyped(v) {
  if (!v || Date.now() - (v._leeTyped || 0) > 400) return;
  ghostCancel();
  const at = {code: LeeCM.getDoc(v), until: Date.now() + 10000};
  if (lee.editorPrefs.inlineSuggest) ghostAuto.timer = setTimeout(() => ghostAsk(v, at), Math.max(150, +lee.editorPrefs.inlineSuggestDelay || 600));
}
function ghostSay(note) { if (note && note !== ghostAuto.said) status(`AI suggestions: ${ghostAuto.said = note}`, 'err'); }
//: The kernel's list owns Tab, so the ask waits for it to close or come back empty, on the text that was typed.
async function ghostAsk(v, at) {
  if (!ghostWanted(v) || LeeCM.getDoc(v) !== at.code) return;
  if (LeeCM.holdsEscape(v)) { if (Date.now() < at.until) ghostAuto.timer = setTimeout(() => ghostAsk(v, at), 250); return; }
  const ctl = ghostAuto.ctl = new AbortController();
  let d;
  try { d = await askGhost(v, true, ctl.signal); }
  catch (e) { if (e.name !== 'AbortError') ghostSay(e.message || String(e)); return; }
  finally { if (ghostAuto.ctl === ctl) ghostAuto.ctl = null; }
  // The agent's turn holds the model: wait it out rather than ask after every pause.
  if (d.busy) ghostAuto.quiet = Date.now() + 5000;
  else if (d.ready === false) ghostSay(d.note);
  else if (d.dropped?.endsWith('busy')) status(`AI suggestions: ${d.dropped}`);
}
async function toggleInlineSuggest() {
  if (lee.observer) return status('settings cannot change in this window', 'err');
  const on = !lee.editorPrefs.inlineSuggest;
  ghostCancel();
  if (!on) for (const v of lee.editors.values()) LeeCM.clearGhost(v);
  await prefSet('editor', 'inlineSuggest', on);
  await loadSettings(lee.settingsLanguage || '');
  ghostAuto.said = '';
  if (!!lee.editorPrefs.inlineSuggest !== on) return status(`AI suggestions as you type stay ${on ? 'off' : 'on'}: a language block in your settings decides`, 'err');
  status(`AI suggestions as you type ${on ? 'on · tab accepts · esc dismisses' : 'off'}`, 'ok');
}

async function showDocs() {
  const v = curEditor();
  if (!v) return status('put the cursor on a name first', 'err');
  status('asking the kernel…');
  const code = LeeCM.getDoc(v), d = await post('/inspect', {code, pos: pyOffset(code, LeeCM.cursor(v))});
  if (!d.text) return status(d.note, 'err');
  status('');
  modal(`<div class="lee-mhead">docs<span class="sub">from the object the kernel actually has</span></div>
         <pre class="lee-docs">${esc(d.text)}</pre>`);
}

