import pytest
import responses

from speed_meter.meter import (
    DEFAULT_URL,
    Sample,
    bust_cache,
    measure,
    parse_args,
    summarize,
)


def test_bust_cache_appends_query_when_none():
    assert bust_cache("http://host/img", 3) == "http://host/img?_cb=3"


def test_bust_cache_uses_ampersand_when_query_exists():
    assert bust_cache("http://host/img?a=1", 3) == "http://host/img?a=1&_cb=3"


def test_sample_mb_per_s_is_decimal():
    assert Sample(seconds=1.0, nbytes=2_000_000).mb_per_s == pytest.approx(2.0)


def test_sample_mb_per_s_guards_zero_seconds():
    assert Sample(seconds=0.0, nbytes=1_000_000).mb_per_s == 0.0


def test_summarize_aggregates_and_reports_spread():
    samples = [
        Sample(seconds=1.0, nbytes=10_000_000),
        Sample(seconds=3.0, nbytes=10_000_000),
    ]
    stats = summarize(samples)

    assert stats.requests_ok == 2
    assert stats.total_bytes == 20_000_000
    assert stats.total_time == pytest.approx(4.0)
    assert stats.avg_time == pytest.approx(2.0)
    assert stats.mb_per_s == pytest.approx(5.0)
    assert stats.mbit_per_s == pytest.approx(40.0)
    assert stats.fastest == pytest.approx(10.0)
    assert stats.slowest == pytest.approx(10.0 / 3)
    assert stats.median_mb_per_s == pytest.approx((10.0 + 10.0 / 3) / 2)


def test_parse_args_defaults():
    args = parse_args([])

    assert args.url == DEFAULT_URL
    assert args.count == 10
    assert not args.cache_bust
    assert args.warmup
    assert not args.no_reuse


def test_parse_args_reads_flags():
    args = parse_args(
        ["http://host/img", "-n", "5", "--cache-bust", "--no-warmup", "--no-reuse"]
    )

    assert args.url == "http://host/img"
    assert args.count == 5
    assert args.cache_bust
    assert not args.warmup
    assert args.no_reuse


def test_parse_args_rejects_nonpositive_count():
    with pytest.raises(SystemExit):
        parse_args(["-n", "0"])


@responses.activate
def test_measure_counts_bytes_actually_read():
    url = "http://host/img"
    for _ in range(3):
        responses.add(responses.GET, url, body=b"x" * 1500, status=200)

    samples = measure(url, count=3, timeout=5)

    assert len(samples) == 3
    assert all(s.nbytes == 1500 for s in samples)


@responses.activate
def test_measure_skips_failed_requests():
    url = "http://host/img"
    responses.add(responses.GET, url, body=b"x" * 1000, status=200)
    responses.add(responses.GET, url, status=500)

    samples = measure(url, count=2, timeout=5)

    assert len(samples) == 1
    assert samples[0].nbytes == 1000
