"""Sequential internet download-speed meter."""

import argparse
import contextlib
import statistics
import sys
import time
from dataclasses import dataclass

import requests

DEFAULT_URL = "https://speed.cloudflare.com/__down?bytes=10000000"
CHUNK_SIZE = 64 * 1024
MB = 1_000_000
BITS_PER_BYTE = 8


@dataclass(frozen=True)
class Sample:
    seconds: float
    nbytes: int

    @property
    def mb_per_s(self) -> float:
        return (self.nbytes / MB) / self.seconds if self.seconds else 0.0


@dataclass(frozen=True)
class Summary:
    requests_ok: int
    total_bytes: int
    total_time: float
    speeds: tuple[float, ...]

    @property
    def avg_time(self) -> float:
        return self.total_time / self.requests_ok

    @property
    def avg_bytes(self) -> float:
        return self.total_bytes / self.requests_ok

    @property
    def mb_per_s(self) -> float:
        return (self.total_bytes / MB) / self.total_time if self.total_time else 0.0

    @property
    def mbit_per_s(self) -> float:
        return self.mb_per_s * BITS_PER_BYTE

    @property
    def median_mb_per_s(self) -> float:
        return statistics.median(self.speeds)

    @property
    def fastest(self) -> float:
        return max(self.speeds)

    @property
    def slowest(self) -> float:
        return min(self.speeds)


def download_once(session: requests.Session, url: str, timeout: float) -> Sample:
    start = time.perf_counter()
    nbytes = 0
    headers = {"Accept-Encoding": "identity"}
    with session.get(url, stream=True, timeout=timeout, headers=headers) as response:
        response.raise_for_status()
        for chunk in response.iter_content(chunk_size=CHUNK_SIZE):
            nbytes += len(chunk)
    return Sample(seconds=time.perf_counter() - start, nbytes=nbytes)


def bust_cache(url: str, token: int) -> str:
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}_cb={token}"


def measure(
    url: str,
    count: int,
    timeout: float,
    *,
    reuse_connection: bool = True,
    cache_bust: bool = False,
    warmup: bool = False,
) -> list[Sample]:
    samples: list[Sample] = []
    session_cm = requests.Session() if reuse_connection else contextlib.nullcontext()

    with session_cm as shared:

        def run(target_url: str) -> Sample:
            if shared is not None:
                return download_once(shared, target_url, timeout)
            with requests.Session() as session:
                return download_once(session, target_url, timeout)

        if warmup:
            try:
                run(bust_cache(url, 0) if cache_bust else url)
            except requests.exceptions.RequestException as exc:
                print(f"  warmup failed: {exc}", file=sys.stderr)

        for i in range(1, count + 1):
            target = bust_cache(url, i) if cache_bust else url
            try:
                sample = run(target)
            except requests.exceptions.RequestException as exc:
                print(f"  [{i:>2}/{count}] failed: {exc}", file=sys.stderr)
                continue
            samples.append(sample)
            print(
                f"  [{i:>2}/{count}] {sample.seconds:6.3f} s  "
                f"{sample.nbytes / MB:7.2f} MB  {sample.mb_per_s:7.2f} MB/s"
            )

    return samples


def summarize(samples: list[Sample]) -> Summary:
    return Summary(
        requests_ok=len(samples),
        total_bytes=sum(s.nbytes for s in samples),
        total_time=sum(s.seconds for s in samples),
        speeds=tuple(s.mb_per_s for s in samples),
    )


def report(samples: list[Sample], attempted: int) -> None:
    stats = summarize(samples)
    print()
    print(f"Requests:          {stats.requests_ok} ok / {attempted} sent")
    print(f"Avg request time:  {stats.avg_time:.3f} s")
    print(f"Avg per request:   {stats.avg_bytes / MB:.2f} MB")
    print(
        f"Total downloaded:  {stats.total_bytes / MB:.2f} MB "
        f"in {stats.total_time:.3f} s"
    )
    print(
        f"Throughput:        {stats.mb_per_s:.2f} MB/s  |  "
        f"{stats.mbit_per_s:.2f} Mbit/s"
    )
    print(
        f"Spread:            {stats.slowest:.2f} / {stats.median_mb_per_s:.2f} / "
        f"{stats.fastest:.2f} MB/s (min/median/max)"
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="speed-meter",
        description=(
            "Measure download speed by issuing N sequential GET requests to a "
            "URL (ideally a heavy image or file) and averaging the results."
        ),
    )
    parser.add_argument(
        "url",
        nargs="?",
        default=DEFAULT_URL,
        help="target URL (default: a 10 MB test file)",
    )
    parser.add_argument(
        "-n",
        "--requests",
        type=int,
        default=10,
        dest="count",
        metavar="N",
        help="number of requests to send (default: 10)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        metavar="SEC",
        help="per-request timeout in seconds (default: 30)",
    )
    parser.add_argument(
        "--cache-bust",
        action="store_true",
        help="add a unique query param per request to bypass caches/CDNs",
    )
    parser.add_argument(
        "--no-warmup",
        dest="warmup",
        action="store_false",
        help="skip the warmup request and measure the cold first request too",
    )
    parser.add_argument(
        "--no-reuse",
        action="store_true",
        help="open a fresh connection per request (disable keep-alive)",
    )

    args = parser.parse_args(argv)
    if args.count < 1:
        parser.error("--requests must be >= 1")
    return args


def main() -> None:
    args = parse_args()

    print(f"Target:   {args.url}")
    print(f"Requests: {args.count} sequential\n")

    try:
        samples = measure(
            args.url,
            args.count,
            args.timeout,
            reuse_connection=not args.no_reuse,
            cache_bust=args.cache_bust,
            warmup=args.warmup,
        )
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        raise SystemExit(130) from None

    if not samples:
        print("\nNo successful requests - nothing to report.", file=sys.stderr)
        raise SystemExit(1)

    report(samples, args.count)
