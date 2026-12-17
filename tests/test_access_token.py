"""공개 사이트의 접근 코드(DILIGENT_ACCESS_TOKEN).

서버: 공개용 포트로 온 요청은 비밀 헤더 다음에 접근 코드(머리글 x-dg-access 또는 쿠키 dg_access)도 맞아야 한다(diligent/server.py
OriginGate). 로컬 포트는 열어 둔다. 코드를 정하지 않으면 지금과 같다. 화면: 주소의 ?k= 를 저장하고 지우는 일, API 요청마다 머리글을 붙이는
일, 401 을 받으면 접근 안내를 띄우게 알리는 일(web/assets/js/access.js, api.js)을 브라우저 없이 node 로 부른다(test_ui_logic.py 와 같은
방식). 모델·SEC 를 부르지 않는다.
"""

import json
import logging
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from diligent import server
from diligent.public_limits import PublicLimits
from diligent.serve import HideAccessCode

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / "web" / "assets" / "js"
NODE = shutil.which("node")
SECRET = "s" * 40
TOKEN = "Tq3-x_9LmZ"                                    # secrets.token_urlsafe 와 같은 글자
REQUIRED = {"detail": "접근 코드가 필요합니다", "code_required": True}
RUN = {"manager": "Sample Value", "thesis": "옵션을 쓰지 않는 운용사다.", "source": "fixture"}


@pytest.fixture()
def gated(monkeypatch):
    """TestClient 의 요청은 80 번 포트로 들어온 것으로 보인다: 80 을 공개용 포트로 두고 접근 코드를 정한다."""
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", SECRET)
    monkeypatch.setenv("DILIGENT_ACCESS_TOKEN", TOKEN)
    return TestClient(server.app)


def _h(**extra):
    return {"x-origin-secret": SECRET, **extra}


def _demo_run_id() -> str:
    return sorted((ROOT / "demo_runs").glob("*.json"))[0].stem


# ---------------------------------------------------------------- 서버
def test_public_port_without_the_code_gets_a_korean_401(gated):
    for path in ("/api/runs", "/api/limits", "/api/portfolio", f"/api/runs/{_demo_run_id()}", "/docs", "/openapi.json"):
        r = gated.get(path, headers=_h())
        assert r.status_code == 401 and r.json() == REQUIRED, path
        assert r.headers["cache-control"] == "no-store", path      # 앞단 프록시·CDN 이 거절을 저장하지 않게
    assert gated.post("/api/runs/x/review", json={"decisions": {}}, headers=_h()).status_code == 401


def test_wrong_code_is_refused_in_header_and_cookie(gated):
    for extra in ({"x-dg-access": "nope"}, {"x-dg-access": TOKEN + "x"}, {"x-dg-access": TOKEN[:-1]}, {"x-dg-access": TOKEN.lower()},
                  {"x-dg-access": ""}, {"cookie": "dg_access=nope"}, {"cookie": f"other={TOKEN}"}, {"cookie": "dg_access="},
                  {"x-origin-secret-2": TOKEN}):
        r = gated.get("/api/runs", headers=_h(**extra))
        assert r.status_code == 401 and r.json() == REQUIRED, extra
        assert TOKEN not in r.text and all(TOKEN not in v for v in r.headers.values())   # 거절 응답에 코드를 되풀이하지 않는다


def test_right_code_in_the_header_or_the_cookie_opens_the_api(gated):
    assert gated.get("/api/runs", headers=_h(**{"x-dg-access": TOKEN})).status_code == 200
    assert gated.get("/api/runs", headers=_h(**{"x-dg-access": f"  {TOKEN} "})).status_code == 200
    assert gated.get("/api/runs", headers=_h(cookie=f"theme=dark; dg_access={TOKEN}; other=1")).status_code == 200
    # 둘 중 하나만 맞으면 된다(지난 코드가 남은 머리글 + 맞는 쿠키, 그 반대)
    assert gated.get("/api/runs", headers=_h(**{"x-dg-access": "stale"}, cookie=f"dg_access={TOKEN}")).status_code == 200
    assert gated.get("/api/runs", headers=_h(**{"x-dg-access": TOKEN}, cookie="dg_access=stale")).status_code == 200
    limits = gated.get("/api/limits", headers=_h(**{"x-dg-access": TOKEN})).json()
    assert limits["public"] is True                       # 공개 주소의 실행 수 제한은 그대로다


def test_cookie_value_is_percent_decoded_like_the_screen_writes_it(gated, monkeypatch):
    """화면은 쿠키 값을 encodeURIComponent 로 둔다(access.js cookieString). 영문·숫자 밖의 글자가 든 코드도 쿠키로는 들어온다."""
    monkeypatch.setenv("DILIGENT_ACCESS_TOKEN", "코드 2026;x")
    assert gated.get("/api/runs", headers=_h(cookie="dg_access=%EC%BD%94%EB%93%9C%202026%3Bx")).status_code == 200
    assert gated.get("/api/runs", headers=_h(cookie="dg_access=%EC%BD%94%EB%93%9C")).status_code == 401


def test_run_stream_opens_with_the_cookie_alone(gated):
    """실행 기록 스트림(EventSource)은 머리글을 달 수 없어 쿠키만 온다."""
    rid = _demo_run_id()
    r = gated.get(f"/api/runs/{rid}/events", headers=_h(cookie=f"dg_access={TOKEN}"))
    assert r.status_code == 200 and r.text.rstrip().endswith("event: end\ndata: {}")
    assert gated.get(f"/api/runs/{rid}/events", headers=_h()).status_code == 401


def test_origin_secret_is_still_checked_first(gated):
    """비밀 헤더가 없으면 접근 코드가 맞아도 403(프런트 프록시가 아닌 호출자에게는 접근 코드가 있는지조차 알리지 않는다)."""
    r = gated.get("/api/runs", headers={"x-dg-access": TOKEN})
    assert r.status_code == 403 and r.json() == {"detail": "forbidden"}
    assert gated.get("/api/runs", headers={"x-origin-secret": "wrong", "x-dg-access": TOKEN}).status_code == 403


def test_screen_files_load_without_the_code_so_the_gate_can_show(gated):
    """화면 파일(/, /assets/…)은 Vercel 이 누구에게나 내주는 같은 파일이다. 접근 안내를 그릴 수 있게 코드를 보지 않는다(비밀 헤더는 본다)."""
    assert gated.get("/", headers=_h()).status_code == 200
    assert gated.get("/assets/js/access.js", headers=_h()).status_code == 200
    assert gated.get("/", headers={}).status_code == 403
    assert gated.get("/assets/js/access.js", headers={}).status_code == 403


def test_run_start_needs_the_code_and_then_the_limits_still_apply(gated, monkeypatch):
    monkeypatch.setenv("DILIGENT_PUBLIC_DAILY_RUNS", "0")
    monkeypatch.setattr(server, "PUBLIC_LIMITS", PublicLimits.from_env())
    monkeypatch.setattr(server, "ACTIVE", {})
    r = gated.post("/api/runs", json=RUN, headers=_h())
    assert r.status_code == 401 and r.json() == REQUIRED
    r = gated.post("/api/runs", json=RUN, headers=_h(**{"x-dg-access": TOKEN}))
    assert r.status_code == 429 and "공개 시연" in r.json()["detail"]   # 코드를 지나면 하루 한도가 그대로 막는다
    assert server.ACTIVE == {}


def test_local_port_stays_open(monkeypatch):
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("DILIGENT_ACCESS_TOKEN", TOKEN)
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "8766")    # 공개용 포트가 따로 있다: TestClient 의 80 번은 로컬 포트다
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", SECRET)
    c = TestClient(server.app)
    assert c.get("/api/runs").status_code == 200
    assert c.get("/api/limits").json()["public"] is False
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT")
    assert c.get("/api/runs").status_code == 200


def test_all_ports_flag_gates_the_local_port_for_previews(monkeypatch):
    """DILIGENT_ACCESS_ALL_PORTS=1: 로컬 포트에서도 코드를 본다(접근 안내 화면을 미리 확인할 때). 그래도 로컬 주소로 취급한다."""
    monkeypatch.chdir(ROOT)
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    monkeypatch.setenv("DILIGENT_ACCESS_TOKEN", TOKEN)
    monkeypatch.setenv("DILIGENT_ACCESS_ALL_PORTS", "1")
    c = TestClient(server.app)
    r = c.get("/api/runs")
    assert r.status_code == 401 and r.json() == REQUIRED
    assert c.get("/").status_code == 200 and c.get("/assets/js/app.js").status_code == 200
    assert c.get("/api/runs", headers={"x-dg-access": TOKEN}).status_code == 200
    assert c.get("/api/limits", headers={"x-dg-access": TOKEN}).json()["public"] is False


@pytest.mark.parametrize("value", [None, "", "   "])
def test_unset_or_blank_code_changes_nothing(monkeypatch, value):
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", SECRET)
    if value is None:
        monkeypatch.delenv("DILIGENT_ACCESS_TOKEN", raising=False)
    else:
        monkeypatch.setenv("DILIGENT_ACCESS_TOKEN", value)
    monkeypatch.setenv("DILIGENT_ACCESS_ALL_PORTS", "1")  # 코드가 없으면 이 표시도 아무것도 바꾸지 않는다
    c = TestClient(server.app)
    assert c.get("/api/runs", headers={"x-origin-secret": SECRET}).status_code == 200
    assert c.get("/api/runs").status_code == 403           # 비밀 헤더 검사는 그대로
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT")
    assert c.get("/api/runs").status_code == 200


def test_access_log_hides_the_code_in_the_link():
    """기획서 링크(?k=…)로 이 서버의 화면을 직접 열어도 접속 기록(uvicorn.access)에 코드가 남지 않는다."""
    def line(path):
        rec = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                                ("127.0.0.1:50000", "GET", path, "1.1", 200), None)
        assert HideAccessCode().filter(rec) is True
        return rec.getMessage()

    assert line(f"/?k={TOKEN}") == '127.0.0.1:50000 - "GET /?k=*** HTTP/1.1" 200'
    shown = line(f"/?replay=20&k={TOKEN}&dev=1")
    assert TOKEN not in shown and "replay=20" in shown and "&k=***&dev=1" in shown
    assert line("/api/runs?bk=1") == '127.0.0.1:50000 - "GET /api/runs?bk=1 HTTP/1.1" 200'


# ---------------------------------------------------------------- 화면(node)
needs_node = pytest.mark.skipif(not NODE or not (JS / "access.js").exists(), reason="node 또는 web 화면이 없음")


def _node(script: str):
    out = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout)


# 브라우저 대신: 주소·주소 바꾸기·저장소·쿠키·fetch 를 흉내 낸다. reply 를 바꾸면 다음 응답이 바뀐다.
FAKE_BROWSER = """
const mem = () => { const m = new Map(); return { getItem: k => (m.has(k) ? m.get(k) : null), setItem: (k, v) => { m.set(k, String(v)); } }; };
globalThis.localStorage = mem();
globalThis.sessionStorage = mem();
globalThis.location = new URL(START_URL);
const replaced = [];
globalThis.history = { state: null, replaceState: (s, t, u) => { replaced.push(u); } };
let cookie = '', visitorCookie = '';   // 쿠키는 이름별로 따로 남는다: 접근 코드(dg_access)와 방문자 번호(dg_visitor, visitor.js)
globalThis.document = { get cookie() { return cookie; }, set cookie(v) { if (String(v).startsWith('dg_visitor=')) visitorCookie = v; else cookie = v; } };
const seen = [];
let reply = () => new Response('[]', { status: 200, headers: { 'content-type': 'application/json' } });
globalThis.fetch = async (url, init = {}) => { seen.push({ url, access: new Headers(init.headers).get('x-dg-access') }); return reply(); };
const denied401 = () => new Response(JSON.stringify({ detail: '접근 코드가 필요합니다', code_required: true }), { status: 401 });
"""


def _browser(start_url: str, body: str, *, readonly=False, stored=None):
    """흉내 낸 브라우저에서 화면 모듈을 불러 body 를 돌린다. stored: 처음부터 저장소에 있던 접근 코드(다시 찾아온 사람)."""
    pre = "globalThis.window = { DILIGENT_READONLY: true };" if readonly else ""
    seed = f"localStorage.setItem('diligent.access', {json.dumps(stored)});" if stored else ""
    return _node(pre + FAKE_BROWSER.replace("START_URL", json.dumps(start_url)) + seed + f"""
      const api = await import({json.dumps((JS / 'api.js').as_uri())});
      const A = await import({json.dumps((JS / 'access.js').as_uri())});
      {body}""")


@needs_node
def test_link_code_is_taken_from_the_url_keeping_the_screen_address():
    got = _node(f"""
      const A = await import({json.dumps((JS / 'access.js').as_uri())});
      const t = h => A.takeFromUrl(h);
      console.log(JSON.stringify({{
        plain: t('https://diligent-ai.vercel.app/?k=Tq3-x_9LmZ'),
        legacy: t('https://diligent-ai.vercel.app/?k=Tq3-x_9LmZ#run=20261111-101456-2d5ed2'),
        others: t('https://diligent-ai.vercel.app/?replay=20&k=Tq3-x_9LmZ&dev=1#/runs/r1/activity'),
        none: t('https://diligent-ai.vercel.app/?replay=20#/new'),
        empty: t('https://diligent-ai.vercel.app/?k=#/'),
        spaces: t('https://diligent-ai.vercel.app/?k=%20Tq3%20'),
        broken: t('not a url'),
      }}));""")
    assert got["plain"] == {"token": TOKEN, "clean": "/"}
    assert got["legacy"] == {"token": TOKEN, "clean": "/#run=20261111-101456-2d5ed2"}   # #run=… 화면 주소는 그대로
    assert got["others"] == {"token": TOKEN, "clean": "/?replay=20&dev=1#/runs/r1/activity"}
    assert got["none"] == {"token": None, "clean": None}                                 # 주소를 건드리지 않는다
    assert got["empty"] == {"token": None, "clean": "/#/"}                               # 빈 k 는 지우기만 한다
    assert got["spaces"]["token"] == "Tq3"
    assert got["broken"] == {"token": None, "clean": None}


@needs_node
def test_storage_falls_back_to_session_storage_and_never_throws():
    got = _node(f"""
      const A = await import({json.dumps((JS / 'access.js').as_uri())});
      const blocked = {{ getItem() {{ throw new Error('blocked'); }}, setItem() {{ throw new Error('blocked'); }} }};
      const mem = () => {{ const m = new Map(); return {{ getItem: k => (m.has(k) ? m.get(k) : null), setItem: (k, v) => {{ m.set(k, String(v)); }} }}; }};
      const local = mem(), session = mem();
      const out = {{}};
      out.local = [A.storeToken('a1', [local, session]), A.readToken([local, session]), session.getItem('diligent.access')];
      const session2 = mem();
      out.fallback = [A.storeToken('b2', [blocked, session2]), A.readToken([blocked, session2])];
      out.none = [A.storeToken('c3', [blocked, blocked]), A.readToken([blocked, blocked])];
      out.empty = A.readToken([]);
      console.log(JSON.stringify(out));""")
    assert got["local"] == [True, "a1", None]             # localStorage 가 되면 거기에만 둔다
    assert got["fallback"] == [True, "b2"]                # localStorage 가 막히면 sessionStorage
    assert got["none"] == [False, None]                   # 둘 다 막혀도 오류를 던지지 않는다
    assert got["empty"] is None


@needs_node
def test_header_cookie_and_401_helpers():
    got = _node(f"""
      const A = await import({json.dumps((JS / 'access.js').as_uri())});
      const h = A.withAccess({{ method: 'POST', headers: {{ 'Content-Type': 'application/json' }}, body: '{{}}' }}, 'Tq3-x_9LmZ');
      const bare = {{ method: 'GET' }};
      console.log(JSON.stringify({{
        header: h.headers.get('x-dg-access'), type: h.headers.get('content-type'), method: h.method, body: h.body,
        noToken: A.withAccess(bare, null) === bare,
        nonAscii: A.withAccess(bare, '코드') === bare,
        cookie: A.cookieString('a b;c', {{ secure: true }}),
        cookieHttp: A.cookieString('Tq3-x_9LmZ'),
        required: [A.isCodeRequired(401, {{ code_required: true }}), A.isCodeRequired(401, {{ detail: 'x' }}),
                   A.isCodeRequired(403, {{ code_required: true }}), A.isCodeRequired(401, null)],
        clean: [A.cleanToken('  x  '), A.cleanToken(''), A.cleanToken(null), A.cleanToken('y'.repeat(300))],
      }}));""")
    assert got["header"] == TOKEN and got["type"] == "application/json" and got["method"] == "POST" and got["body"] == "{}"
    assert got["noToken"] is True and got["nonAscii"] is True   # 머리글에 실을 수 없는 코드는 쿠키로만 간다
    assert got["cookie"] == "dg_access=a%20b%3Bc; Path=/; Max-Age=31536000; SameSite=Lax; Secure"
    assert got["cookieHttp"] == f"dg_access={TOKEN}; Path=/; Max-Age=31536000; SameSite=Lax"
    assert got["required"] == [True, False, False, False]
    assert got["clean"] == ["x", None, None, None]


@needs_node
def test_link_code_flows_into_every_api_call_and_a_401_asks_for_the_code():
    """주소의 k → 저장소·쿠키 → API 머리글. 서버가 401(code_required)을 돌려주면 접근 안내를 띄우라고 알린다(app.js 가 듣는다)."""
    got = _browser("https://diligent-ai.vercel.app/?k=Tq3-x_9LmZ#run=r1", """
      const denied = [];
      A.onAccessDenied(r => denied.push(r));
      await api.listRuns();
      await api.getLimits();
      await api.fetchExport('r1', 'docx');
      reply = denied401;
      let err = null;
      try { await api.listRuns(); } catch (e) { err = { status: e.status, message: e.message }; }
      console.log(JSON.stringify({ replaced, stored: localStorage.getItem('diligent.access'), cookie, seen, denied, err,
                                   token: A.accessToken() }));""")
    assert got["replaced"] == ["/#run=r1"]                # 주소창에서 k 만 지운다
    assert got["stored"] == TOKEN and got["token"] == TOKEN
    assert got["cookie"] == f"dg_access={TOKEN}; Path=/; Max-Age=31536000; SameSite=Lax; Secure"
    # 실행 목록은 판(rev)을 함께 묻는다(versions=1, 정적 사본과 견줄 때. web/assets/js/api.js)
    assert [s["url"] for s in got["seen"]] == ["/api/runs?versions=1", "/api/limits", "/api/runs/r1/export.docx", "/api/runs?versions=1"]
    assert all(s["access"] == TOKEN for s in got["seen"])
    assert got["denied"] == ["wrong"]                     # 코드를 보냈는데 거절됐다
    assert got["err"] == {"status": 401, "message": "접근 코드가 필요합니다"}


@needs_node
def test_without_a_code_the_first_401_asks_for_it_and_a_late_reply_is_ignored():
    got = _browser("https://diligent-ai.vercel.app/#/", """
      const denied = [];
      A.onAccessDenied(r => denied.push(r));
      reply = denied401;
      await api.listRuns().catch(() => null);
      // 접근 안내에서 코드를 넣은 뒤, 그 전에 코드 없이 보낸 요청의 늦은 401 은 안내를 다시 띄우지 않는다
      let release;
      const late = new Promise(r => { release = r; });
      reply = () => late.then(denied401);
      const pending = api.getLimits().catch(() => null);
      A.saveToken(' Tq3-x_9LmZ ');
      release();
      await pending;
      reply = () => new Response('[]', { status: 200 });
      await api.listRuns();
      console.log(JSON.stringify({ replaced, denied, seen, cookie, stored: localStorage.getItem('diligent.access') }));""")
    assert got["replaced"] == []                          # 주소에 k 가 없으면 주소를 건드리지 않는다
    assert got["denied"] == ["missing"]
    assert [s["access"] for s in got["seen"]] == [None, None, TOKEN]
    assert got["stored"] == TOKEN and got["cookie"].startswith(f"dg_access={TOKEN};")


@needs_node
def test_returning_visitor_uses_the_stored_code_and_resets_the_cookie():
    """앞서 링크로 들어온 사람이 주소에 k 없이 다시 온다: 저장해 둔 코드를 쓰고, 지워졌을 수 있는 쿠키를 다시 둔다."""
    got = _browser("http://127.0.0.1:8770/#/runs/r1", """
      await api.listRuns();
      console.log(JSON.stringify({ token: A.accessToken(), cookie, replaced, seen }));""", stored=TOKEN)
    assert got["token"] == TOKEN and got["replaced"] == []
    assert got["cookie"] == f"dg_access={TOKEN}; Path=/; Max-Age=31536000; SameSite=Lax"   # http 에서는 Secure 없이
    assert got["seen"][0]["access"] == TOKEN


@needs_node
def test_readonly_demo_sends_no_header_and_never_asks_for_the_code():
    """읽기 전용 데모(window.DILIGENT_READONLY): 주소의 k 는 지우고 저장만 한다. 머리글·쿠키를 보내지 않고 401 에도 안내를 띄우지 않는다."""
    got = _browser("https://diligent-ai.vercel.app/?k=Tq3-x_9LmZ#/runs/r1", """
      const denied = [];
      A.onAccessDenied(r => denied.push(r));
      await api.listRuns();
      await api.fetchExport('r1', 'xlsx');
      reply = denied401;
      await api.listRuns().catch(() => null);
      console.log(JSON.stringify({ replaced, stored: localStorage.getItem('diligent.access'), cookie, seen, denied }));""",
                   readonly=True)
    assert got["replaced"] == ["/#/runs/r1"]
    assert got["stored"] == TOKEN
    assert got["cookie"] == ""
    assert all(s["access"] is None for s in got["seen"]) and len(got["seen"]) == 3
    assert got["denied"] == []
