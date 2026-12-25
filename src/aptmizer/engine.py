import curl_cffi, time, tldextract
from aptmizer.mirror import get_mirror_list

def humanize_bytes(value: int | float) -> str:
    """Format a byte count using 1024-based units (KiB, MiB, GiB…)."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise TypeError("value must be an int or float")

    units = ("B", "KiB", "MiB", "GiB", "TiB", "PiB", "EiB", "ZiB", "YiB")
    n = value
    i = 0

    while abs(n) >= 1024 and i < len(units) - 1:
        n /= 1024
        i += 1

    if i == 0:
        return f"{n:g} B"

    formatted = f"{n:.1f}".rstrip("0").rstrip(".")
    return f"{formatted} {units[i]}"


def test_speed(url: str):
    start_time = time.perf_counter()

    response = curl_cffi.get(url, stream=True)

    download_bytes = 0
    for chunk in response.iter_content(chunk_size=65536):
        download_bytes += len(chunk)

    end_time = time.perf_counter()
    elapsed = end_time - start_time

    return download_bytes / elapsed


def main():
    for mirror in get_mirror_list():
        domain_url = tldextract.extract(mirror['url'])
        domain = f"{domain_url.domain}.{domain_url.suffix}"
        print(f"{domain:<20}: {humanize_bytes(test_speed(mirror['url']))}/s")
