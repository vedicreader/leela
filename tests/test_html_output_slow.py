"HTML outputs: a local web app in its own frame, handlers in a sandbox, frames sized to their content, and a pop-out window."

import json, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import pytest

pytestmark = pytest.mark.slow

pytest.importorskip('playwright.async_api')

from test_web_slow import _run, _free_port   # noqa: E402

HTML = lambda h: {'output_type': 'display_data', 'metadata': {}, 'data': {'text/html': h, 'text/plain': 'x'}}
#: What `IPython.display.IFrame` and `fasthtml.jupyter.HTMX()` send.
IFRAME = lambda u: HTML(f'<iframe width="100%" height="300" src="{u}?a=1" frameborder="0" allowfullscreen referrerpolicy="unsafe-url"></iframe>')
HTMX = lambda u: HTML(f'<iframe src="{u}" style="width: 100%; height: auto; border: none;" onload="{{ let frame = this; }}" '
                      'allow="accelerometer; camera; microphone; clipboard-read"></iframe>')
PAINT = r"""async ([outputs, fresh]) => {
  const c = lee.cells[0]; c.outputs = outputs; c.fresh = fresh; renderOutputs(c);
  await new Promise(r => setTimeout(r, 400));
  return [...document.getElementById('out-' + c.id).querySelectorAll('.lee-out')].map(d => {
    const f = d.querySelector('iframe');
    return {app: d.classList.contains('lee-out-app'), pop: !!d.querySelector('.lee-out-pop'), text: d.textContent,
            frame: f && {src: f.getAttribute('src'), srcdoc: f.srcdoc, sandbox: f.getAttribute('sandbox'), allow: f.getAttribute('allow'),
                         referrer: f.referrerPolicy, height: f.style.height},
            rich: !!d.querySelector('.lee-out-rich')};
  });
}"""


class _App(BaseHTTPRequestHandler):
    hits, leela = [], None
    def do_GET(self):
        _App.hits.append(self.path)
        if self.path.startswith('/redir'):
            self.send_response(302); self.send_header('Location', f'http://127.0.0.1:{_App.leela}/'); self.end_headers(); return
        b = b'<!doctype html><p id="app">APP</p>'
        self.send_response(200); self.send_header('Content-Type', 'text/html'); self.send_header('Content-Length', str(len(b))); self.end_headers()
        self.wfile.write(b)
    def log_message(self, *a): pass


@pytest.fixture
def app():
    _App.hits.clear()
    srv = ThreadingHTTPServer(('127.0.0.1', _free_port()), _App)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{srv.server_port}/'
    srv.shutdown()


def _nb(tmp_path):
    p = tmp_path/'out.ipynb'
    p.write_text(json.dumps({'cells': [{'cell_type': 'code', 'id': 'c0', 'source': ['x'], 'metadata': {}, 'outputs': [], 'execution_count': None}],
                             'metadata': {}, 'nbformat': 4, 'nbformat_minor': 5}))
    return p


async def _open(pg, p):
    await pg.evaluate(f'leeOpenFile({str(p)!r})')
    await pg.wait_for_function("() => lee.cells && lee.cells.length && document.querySelector('.lee-cell')")


def test_a_local_app_draws_in_its_own_frame(tmp_path, app):
    """`IFrame` and FastHTML's `HTMX()` drew nothing: the iframe was stripped, or framed in an opaque sandbox that broke the app's own requests."""
    p = _nb(tmp_path)
    async def go(pg):
        await _open(pg, p)
        here = await pg.evaluate('location.origin')
        cred = app.replace('http://', 'http://u:pw@')
        return here, {k: await pg.evaluate(PAINT, [[o], True]) for k, o in
                      {'iframe': IFRAME(app), 'htmx': HTMX(app), 'cred': IFRAME(cred), 'leela': IFRAME(here + '/'),
                       'leela-alias': IFRAME(here.replace('127.0.0.1', 'localhost') + '/'),
                       'srcdoc': HTML(f'<iframe src="{app}" srcdoc="<b>x</b>"></iframe>'),
                       'remote': IFRAME('https://example.com/')}.items()}
    here, r = _run(go, roots=[tmp_path])
    f = r['iframe'][0]['frame']
    assert r['iframe'][0]['app'] and f['src'] == app + '?a=1' and f['height'] == '300px', r['iframe']
    assert f['sandbox'] == 'allow-scripts allow-same-origin allow-forms allow-popups' and f['allow'] == '' and f['referrer'] == 'no-referrer', f
    h = r['htmx'][0]
    assert h['app'] and h['frame']['src'] == app and h['frame']['height'] == '450px' and h['frame']['allow'] == '', h
    assert r['cred'][0]['frame']['src'] == app + '?a=1', r['cred']
    for k in ('leela', 'leela-alias', 'srcdoc', 'remote'):
        assert not r[k][0]['app'] and not (r[k][0]['frame'] or {}).get('sandbox', '').count('same-origin'), (k, r[k])
    assert any(x.startswith('/?a=1') for x in _App.hits), _App.hits


def test_a_saved_app_output_waits_for_a_click(tmp_path, app):
    """A saved output is untrusted: opening a notebook must send no request to a server on this computer."""
    p = _nb(tmp_path)
    async def go(pg):
        await _open(pg, p)
        saved = await pg.evaluate(PAINT, [[IFRAME(app)], False])
        await pg.wait_for_timeout(500)
        before = list(_App.hits)
        await pg.click('.lee-out-app button:text("load app")')
        await pg.wait_for_timeout(800)
        return saved, before
    saved, before = _run(go, roots=[tmp_path])
    assert saved[0]['app'] and saved[0]['frame'] is None and app in saved[0]['text'], saved
    assert before == [] and _App.hits, (before, _App.hits)


def test_an_app_frame_that_leads_back_to_leela_is_closed(tmp_path, app):
    """A redirect from a local app to Leela would put Leela's own page in a frame with scripts and its origin."""
    p = _nb(tmp_path)
    async def go(pg):
        await _open(pg, p)
        _App.leela = await pg.evaluate('location.port')
        await pg.evaluate(PAINT, [[IFRAME(app + 'redir')], True])
        await pg.wait_for_timeout(1500)
        return await pg.evaluate("() => document.querySelectorAll('.lee-out-app iframe').length")
    assert _run(go, roots=[tmp_path]) == 0
    assert any(x.startswith('/redir') for x in _App.hits), _App.hits


def test_handlers_run_in_a_sandbox_and_the_frame_fits_its_content(tmp_path):
    """Inline handlers and htmx attributes were stripped without a sign, and a script frame was always 450px tall."""
    p = _nb(tmp_path)
    click = HTML('<div style="height:120px;margin:0"><button id="b" onclick="this.textContent=\'clicked\'; try { window.top.__pwn = 1 } catch (e) {}">go</button></div>')
    async def go(pg):
        await _open(pg, p)
        r = await pg.evaluate(PAINT, [[click, HTML('<b>plain</b> <table><tr><td onset="5">1</td></tr></table>')], True])
        await pg.wait_for_timeout(500)
        fr = pg.frame_locator('.lee-out iframe').first
        await fr.locator('#b').click()
        return r, await fr.locator('#b').text_content(), await pg.evaluate('window.__pwn'), \
            await pg.evaluate("() => document.querySelector('.lee-out iframe').getBoundingClientRect().height")
    r, text, pwn, h = _run(go, roots=[tmp_path])
    assert r[0]['frame']['sandbox'] == 'allow-scripts' and 'onclick' in r[0]['frame']['srcdoc'] and r[0]['pop'], r[0]
    assert r[1]['rich'] and not r[1]['frame'], 'an attribute named `onset` is not a handler'
    assert text == 'clicked' and pwn is None, (text, pwn)
    assert 120 <= h <= 150, h


def test_rich_markup_still_loses_its_handlers():
    """Handler HTML now draws in a frame, so the sanitiser's own removal of `on…` is checked directly."""
    async def go(pg):
        return await pg.evaluate("""() => ['<img src=x onerror="x()">', '<svg onload="x()"><rect/></svg>', '<details open ontoggle="x()"><summary>s</summary></details>',
          '<input autofocus onfocus="x()">', '<a href="javascript:x()">j</a>'].map(h => richString(h))""")
    out = _run(go)
    assert not [s for s in out if any(k in s for k in ('onerror', 'onload', 'ontoggle', 'onfocus', 'javascript:'))], out


def test_an_output_pops_out_and_follows_a_rerun(tmp_path):
    """Solveit-style pop-out: an output too big for its cell opens in a window that updates when the cell runs again."""
    p = _nb(tmp_path)
    async def go(pg):
        await _open(pg, p)
        await pg.evaluate(PAINT, [[HTML('<button onclick="1">ONE</button>')], True])
        async with pg.context.expect_page() as w:
            await pg.evaluate("() => document.querySelector('.lee-out-pop').click()")
        pop = await w.value
        first = await pop.evaluate("() => { const f = document.querySelector('iframe'); return [f.getAttribute('sandbox'), f.srcdoc, document.body.children.length]; }")
        await pg.evaluate(PAINT, [[HTML('<button onclick="1">TWO</button>')], True])
        second = await pop.evaluate("() => document.querySelector('iframe').srcdoc")
        await pg.evaluate(PAINT, [[HTML('<table><tr><td>plain</td></tr></table>')], True])
        third = await pop.evaluate("() => [document.querySelector('iframe').getAttribute('sandbox'), document.querySelector('iframe').srcdoc]")
        return first, second, third
    first, second, third = _run(go, roots=[tmp_path])
    assert first[0] == 'allow-scripts' and 'ONE' in first[1] and first[2] == 1, first
    assert 'TWO' in second, second
    assert third[0] == '' and 'plain' in third[1] and 'onclick' not in third[1], third
