from collections import defaultdict
from statistics import mean


def summarize_results(results: list[dict]) -> list[dict]:
    grouped = defaultdict(list)

    for result in results:
        if result["status"] == "success":
            grouped[result["url"]].append(result["speed"])

    summary = []

    for url, speeds in grouped.items():
        summary.append({
            "url": url,
            "average": mean(speeds),
            "fastest": max(speeds),
            "slowest": min(speeds),
            "successful_tests": len(speeds),
        })

    return sorted(
        summary,
        key=lambda item: item["average"],
        reverse=True,
    )