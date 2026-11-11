"""공개 시연 실행 수 제한(diligent/public_limits.py): IP 를 읽는 헤더 순서, 하루 전체·IP별 한도, 날짜 바뀜, 접근 코드,
IP 원문을 남기지 않음."""

from datetime import date

import pytest

from diligent.public_limits import LimitError, PublicLimits, client_ip


class Day:
    def __init__(self, d):
        self.d = d

    def __call__(self):
        return self.d


@pytest.mark.parametrize("headers, expected", [
    ({"x-vercel-forwarded-for": "203.0.113.7", "x-real-ip": "198.51.100.1", "x-forwarded-for": "192.0.2.1"},
     ("203.0.113.7", "x-vercel-forwarded-for")),
    ({"x-real-ip": "198.51.100.1", "x-forwarded-for": "192.0.2.1, 10.0.0.1"}, ("198.51.100.1", "x-real-ip")),
    ({"x-forwarded-for": "192.0.2.1, 10.0.0.1"}, ("192.0.2.1", "x-forwarded-for")),
    ({"x-vercel-forwarded-for": "not-an-ip", "x-forwarded-for": "192.0.2.9"}, ("192.0.2.9", "x-forwarded-for")),
    ({"x-forwarded-for": "[2001:db8:0:0::1]:443"}, ("2001:db8::1", "x-forwarded-for")),
    ({"x-real-ip": "198.51.100.1:5000"}, ("198.51.100.1", "x-real-ip")),
    ({}, (None, None)),
])
def test_client_ip_prefers_vercel_header_then_real_ip_then_first_forwarded(headers, expected):
    assert client_ip(headers) == expected


def test_per_ip_and_global_daily_caps():
    lim = PublicLimits(daily=3, per_ip=2, today=Day(date(2026, 11, 11)))
    a, b = {"x-vercel-forwarded-for": "203.0.113.7"}, {"x-vercel-forwarded-for": "203.0.113.8"}
    assert lim.status(a) == {"public": True, "global_left": 3, "global_limit": 3, "per_ip_left": 2, "per_ip_limit": 2,
                             "ip_source": "x-vercel-forwarded-for", "code_required": False}
    lim.take(a)
    lim.take(a)
    with pytest.raises(LimitError) as e:
        lim.check(a)
    assert e.value.status == 429 and "이 접속 위치" in e.value.message and "2회" in e.value.message
    assert lim.status(a)["per_ip_left"] == 0 and lim.status(b)["per_ip_left"] == 2
    lim.take(b)  # 전체 3회째
    with pytest.raises(LimitError) as e:
        lim.take(b)
    assert e.value.status == 429 and "공개 시연에서 시작할 수 있는 실행 수를 모두" in e.value.message
    assert lim.status(b)["global_left"] == 0


def test_counts_reset_when_the_day_changes():
    day = Day(date(2026, 11, 11))
    lim = PublicLimits(daily=5, per_ip=1, today=day)
    h = {"x-real-ip": "198.51.100.1"}
    lim.take(h)
    with pytest.raises(LimitError):
        lim.take(h)
    day.d = date(2026, 11, 12)
    lim.take(h)  # 다음 날에는 다시 된다
    assert lim.status(h)["per_ip_left"] == 0 and lim.status(h)["global_left"] == 4


def test_zero_per_ip_means_no_per_ip_cap():
    lim = PublicLimits(daily=10, per_ip=0, today=Day(date(2026, 11, 11)))
    h = {"x-real-ip": "198.51.100.1"}
    for _ in range(4):
        lim.take(h)
    assert lim.status(h)["per_ip_left"] is None and lim.status(h)["global_left"] == 6


def test_requests_without_ip_headers_share_one_bucket():
    lim = PublicLimits(daily=10, per_ip=1, today=Day(date(2026, 11, 11)))
    lim.take({})
    with pytest.raises(LimitError):
        lim.take({"x-forwarded-for": "garbage"})
    assert lim.status({})["ip_source"] is None


def test_access_code_when_set():
    lim = PublicLimits(daily=10, per_ip=5, code="kic-2026", today=Day(date(2026, 11, 11)))
    h = {"x-vercel-forwarded-for": "203.0.113.7"}
    assert lim.status(h)["code_required"] is True
    with pytest.raises(LimitError) as e:
        lim.take(h)
    assert e.value.status == 403 and "접근 코드가 필요" in e.value.message
    with pytest.raises(LimitError) as e:
        lim.take(h, "wrong")
    assert e.value.status == 403 and "맞지 않습니다" in e.value.message
    lim.take(h, " kic-2026 ")
    lim.take({**h, "x-diligent-run-code": "kic-2026"})
    assert lim.status(h)["per_ip_left"] == 3  # 코드가 틀린 요청은 세지 않았다


def test_raw_ips_are_not_kept_in_memory():
    lim = PublicLimits(daily=10, per_ip=5, today=Day(date(2026, 11, 11)))
    lim.take({"x-vercel-forwarded-for": "203.0.113.77"})
    stored = repr(vars(lim))
    assert "203.0.113.77" not in stored
    (key,) = lim._by_ip
    assert len(key) == 24 and all(c in "0123456789abcdef" for c in key)
    other = PublicLimits(daily=10, per_ip=5, today=Day(date(2026, 11, 11)))
    other.take({"x-vercel-forwarded-for": "203.0.113.77"})
    assert set(other._by_ip) != set(lim._by_ip)  # 프로세스마다 소금이 달라 같은 IP 도 다른 키


def test_from_env(monkeypatch):
    monkeypatch.setenv("DILIGENT_PUBLIC_DAILY_RUNS", "7")
    monkeypatch.setenv("DILIGENT_PUBLIC_RUNS_PER_IP", "3")
    monkeypatch.setenv("DILIGENT_PUBLIC_RUN_CODE", "  ")
    lim = PublicLimits.from_env()
    assert (lim.daily, lim.per_ip, lim.code) == (7, 3, None)
    monkeypatch.delenv("DILIGENT_PUBLIC_RUNS_PER_IP")
    monkeypatch.setenv("DILIGENT_PUBLIC_RUN_CODE", "abc")
    lim.refresh_from_env()
    assert (lim.daily, lim.per_ip, lim.code) == (7, 2, "abc")
