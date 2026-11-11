"""SEC 요청 간격: 같은 캐시 폴더를 쓰는 클라이언트끼리(다른 프로세스 포함) 요청 시작 간격을 함께 지킨다."""

import subprocess
import sys
import time

import httpx

from diligent.sec_client import THROTTLE_FILE, SecClient


def _client(cache, starts, interval):
    def handler(request):
        starts.append(time.time())
        return httpx.Response(200, text="ok")

    c = SecClient(user_agent="test test@example.com", cache_dir=cache, offline=False, min_interval=interval)
    c._http = httpx.Client(transport=httpx.MockTransport(handler))
    return c


def test_two_clients_share_spacing(tmp_path):
    starts = []
    a, b = _client(tmp_path, starts, 0.05), _client(tmp_path, starts, 0.05)
    for i in range(3):
        a.get(f"https://www.sec.gov/a{i}")
        b.get(f"https://www.sec.gov/b{i}")
    gaps = [y - x for x, y in zip(starts, starts[1:])]
    assert len(starts) == 6 and min(gaps) >= 0.045, gaps
    assert float((tmp_path / THROTTLE_FILE).read_text()) >= starts[-1] - 1


def test_other_process_request_delays_this_one(tmp_path):
    """다른 프로세스가 방금 요청했으면(파일의 시각) 이 프로세스도 그만큼 기다린다."""
    code = ("import time; from pathlib import Path; "
            f"Path(r'{tmp_path}', '{THROTTLE_FILE}').write_text(f'{{time.time() + 0.0:.6f}}')")
    subprocess.run([sys.executable, "-c", code], check=True)
    starts = []
    t0 = time.time()
    _client(tmp_path, starts, 0.3).get("https://www.sec.gov/x")
    assert starts[0] - t0 >= 0.2  # 다른 프로세스의 마지막 요청 뒤 0.3초 간격(프로세스 기동 시간만큼 덜 기다릴 수 있다)


def test_cached_reads_do_not_wait(tmp_path):
    starts = []
    c = _client(tmp_path, starts, 0.5)
    c.get("https://www.sec.gov/same")
    t0 = time.time()
    for _ in range(5):
        assert c.get("https://www.sec.gov/same").from_cache
    assert time.time() - t0 < 0.2 and len(starts) == 1
