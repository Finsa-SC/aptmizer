

# APTmizer

[![PyPI version](https://img.shields.io/pypi/v/aptmizer)](https://pypi.org/project/aptmizer/)
[![Python](https://img.shields.io/pypi/pyversions/aptmizer)](https://pypi.org/project/aptmizer/)
[![License](https://img.shields.io/github/license/Finsa-SC/aptmizer)](LICENSE)

**Find a better APT mirror. Understand why it's faster.**

APTmizer is a lightweight asynchronous APT mirror benchmarking and selection tool for Debian-based distributions.

It measures real HTTP download throughput from a configurable mirror catalog, compares successful benchmark results, and helps generate or manage APT repository configurations.

> **Project status: Alpha.** APTmizer is actively developed. Features and behavior may change as the project matures.

> **Transparency first:** APTmizer does not identify a universally fastest or most reliable mirror. It reports the throughput observed during a benchmark, from your current network and environment, using a configured test file.

## Why APTmizer?

Choosing an APT mirror based only on geographical distance can be misleading.

A nearby mirror might have limited bandwidth, an overloaded server, or poor network routing. A mirror in another country might perform better because of its infrastructure and connectivity.

APTmizer helps by:

- **Benchmarking real downloads:** Measures actual HTTP data transfer instead of relying on geographical distance or ping alone.
- **Comparing mirrors:** Ranks configured mirrors by their average successful download throughput.
- **Running asynchronously:** Tests multiple mirrors concurrently to reduce benchmarking time.
- **Controlling concurrency:** Lets users configure the maximum number of concurrent HTTP clients.
- **Caching results:** Avoids repeating benchmarks when valid cached results are available.
- **Generating APT configurations:** Exports a selected mirror into traditional `.list` or Deb822 `.sources` formats.
- **Managing existing APT sources:** Provides commands to apply a mirror and restore a previous configuration.

## How does APTmizer work?

APTmizer follows a straightforward benchmarking process.

### 1. Mirror selection

APTmizer reads a TOML catalog containing mirror URLs, countries, regions, and benchmark settings.

It benchmarks mirrors from this configured catalog. It does **not** crawl the entire internet or automatically discover every publicly available Debian mirror.

### 2. Test URL construction

Each mirror URL is combined with the configured benchmark file path.

For example:

```text
Mirror:
http://mirror.example.com/debian/

Test file:
dists/stable/main/Contents-amd64.gz

Result:
http://mirror.example.com/debian/dists/stable/main/Contents-amd64.gz
```

### 3. HTTP download

APTmizer uses `curl-cffi` and its asynchronous HTTP session to send an HTTP GET request and stream the configured test file.

### 4. Throughput measurement

It counts the bytes received and measures the elapsed download time.

```text
Throughput = Bytes received / Elapsed seconds
```

### 5. Repeated benchmarking

Each mirror is tested multiple times. The default is three iterations per mirror.

### 6. Result aggregation

Successful measurements belonging to the same mirror are grouped together. APTmizer calculates:

- Average throughput
- Fastest measured throughput
- Slowest measured throughput
- Number of successful tests

### 7. Ranking

Mirrors are ranked using the average throughput of their successful measurements.

### 8. Optional configuration generation

When `--save` is specified, APTmizer generates an APT source configuration using the highest-ranked successful mirror.

## Benchmark methodology

### What is measured?

APTmizer uses actual HTTP file downloads rather than ICMP ping measurements.

| Method | What it measures |
|---|---|
| ICMP ping | Network round-trip time |
| HTTP download | Actual data transfer performance |
| APTmizer | Throughput observed while downloading a configured repository file |

Ping can help identify network latency, but it does not tell you how quickly a repository can deliver data.

APTmizer focuses on download throughput.

### Throughput calculation

For each successful download:

```text
Throughput = Bytes received / Elapsed seconds
```

For example:

```text
Downloaded data : 10 MiB
Elapsed time    : 2 seconds

Throughput      : 5 MiB/s
```

The final mirror ranking uses the arithmetic mean of its successful measurements:

```text
Average throughput =
    Sum of successful speeds / Number of successful tests
```

Failed measurements are not included in the average.

### Asynchronous execution

APTmizer uses Python's `asyncio` and an asynchronous HTTP client.

It does not wait for every mirror to finish one by one. Instead:

- Mirrors within an iteration are tested concurrently.
- The next iteration starts after the current iteration finishes.
- Maximum concurrent HTTP clients are configurable through `--max-clients` (default: 10).
- Results can be displayed as individual tests complete when verbose mode is enabled.

Concurrency reduces the time needed to benchmark multiple mirrors, but it also means measurements share your available network resources.

### Maximum concurrent clients

The `--max-clients` option controls the maximum number of concurrent HTTP clients allowed by the asynchronous HTTP session.

For example:

```bash
# Allow up to 1 concurrent client
aptmizer -c indonesia --max-clients 1

# Allow up to 3 concurrent clients
aptmizer -c indonesia --max-clients 3

# Allow up to 10 concurrent clients
aptmizer -c indonesia --max-clients 10
```

Higher concurrency does not necessarily produce faster or more accurate benchmark results.

Concurrent downloads compete for available bandwidth and can influence the throughput observed for individual mirrors.

### Timeouts

Two timeout settings control benchmark duration:

| Option | Default | Purpose |
|---|---:|---|
| `--request-timeout` | 5 seconds | HTTP request timeout |
| `--max-download-time` | 15 seconds | Maximum duration allowed for one benchmark download |

These limits help prevent unresponsive or excessively slow mirrors from delaying the benchmark indefinitely.

A download that does not complete within the allowed time is treated as a failed measurement.

### Benchmark limitations

APTmizer's benchmark is a practical comparison, not a complete measurement of mirror quality.

Results can be affected by:

- Your current internet connection.
- Network congestion and routing.
- Mirror server load.
- Geographic distance.
- CDN behavior and caching.
- Temporary network instability.
- The size and characteristics of the configured test file.
- Concurrent downloads competing for available bandwidth.

A successful benchmark means the configured HTTP download completed successfully. It does **not** prove that:

- The mirror is fully synchronized with the upstream repository.
- Every package or repository component is available.
- The mirror will remain available over time.
- The mirror is trustworthy or that every hosted package is intact.
- Package installation will be faster.

APTmizer does not currently measure package installation time, repository synchronization freshness, long-term availability, or the integrity of every package hosted by a mirror.

A high throughput result does not automatically mean that a mirror is the most reliable or suitable choice.

For more representative results, run benchmarks at different times and compare fresh measurements.

## Cache system

APTmizer includes a local benchmark cache to avoid unnecessary repeated downloads.

By default, cached results expire after **24 hours**.

The cache is configuration-sensitive. It accounts for benchmark settings such as:

- Selected country or region.
- Number of iterations.
- Maximum concurrent clients.
- Download and request timeouts.
- Benchmark distribution and architecture.
- Test file path.
- Selected mirror URLs.

Presentation settings such as `--top` do not require a new benchmark.

Use `--fresh` to bypass cached results and perform a new benchmark:

```bash
aptmizer --fresh
```

The cache stores benchmark results, not downloaded repository packages.

## Installation

### Requirements

- Python 3.12 or newer.
- Internet access to the configured mirrors.
- A Debian-based system with APT for APT configuration management.

### From PyPI

Install using [uv](https://docs.astral.sh/uv/):

```bash
uv tool install aptmizer
```

Alternatively, using [pipx](https://pipx.pypa.io/):

```bash
pipx install aptmizer
```

Or using pip:

```bash
pip install aptmizer
```

### Development installation

Clone the repository:

```bash
git clone https://github.com/Finsa-SC/aptmizer.git
cd aptmizer
```

Install the project dependencies:

```bash
uv sync
```

Run APTmizer:

```bash
uv run aptmizer
```

## Usage

### Benchmark mirrors

Benchmark all mirrors in the default catalog:

```bash
aptmizer
```

Benchmark mirrors from a specific country:

```bash
aptmizer -c indonesia
```

Benchmark mirrors from a region:

```bash
aptmizer -r southeast_asia
```

Increase the number of iterations:

```bash
aptmizer -c indonesia -i 5
```

Run a fresh benchmark without using cached results:

```bash
aptmizer --fresh
```

### Customize benchmark settings

Set the maximum download duration:

```bash
aptmizer --max-download-time 30
```

Set the HTTP request timeout:

```bash
aptmizer --request-timeout 8
```

Set the maximum concurrent HTTP clients:

```bash
aptmizer -c indonesia --max-clients 3
```

Change cache expiration:

```bash
aptmizer --cache-ttl 12
```

Display detailed results as tests complete:

```bash
aptmizer -c indonesia --verbose
```

Display only the top three mirrors:

```bash
aptmizer -c indonesia --top 3
```

### Mirror catalog

List all available mirrors:

```bash
aptmizer -l
```

List mirrors from a specific country:

```bash
aptmizer -l indonesia
```

Use a custom TOML catalog:

```bash
aptmizer --config ~/my-mirrors.toml
```

The catalog defines which mirrors are available and which repository file is used for benchmarking. APTmizer only tests mirrors included in the selected catalog.

### Save generated APT sources

Generate a Deb822 source configuration:

```bash
aptmizer -c indonesia \
    --save ./debian.sources
```

Generate a traditional one-line source configuration:

```bash
aptmizer -c indonesia \
    --save ./debian.list
```

APTmizer uses the best successful mirror from the benchmark summary.

Existing files are not overwritten by default. Use `--force` when you explicitly want to replace an existing file:

```bash
aptmizer -c indonesia \
    --save ./debian.sources \
    --force
```

**Important:** Generating a source file does not modify `/etc/apt`. Review the generated configuration before installing it.

### APT configuration management

APTmizer can also modify existing APT repository configurations.

Show currently recognized APT repositories:

```bash
aptmizer config
```

Apply a mirror:

```bash
sudo aptmizer apply https://mirror.example.com/debian
```

Restore the latest APTmizer backup:

```bash
sudo aptmizer restore
```

The `apply` command replaces recognized official Debian archive URLs pointing to `deb.debian.org/debian`.

It does not intentionally replace third-party repository URLs or the separate Debian security repository.

Before modifying files, APTmizer creates a backup that can be restored using `aptmizer restore`.

For testing, an alternative APT root can be supplied:

```bash
aptmizer apply https://mirror.example.com/debian \
    --apt-root ./test-apt
```

This is useful for testing configuration changes without modifying the system's actual `/etc/apt` directory.

### APT package manager commands

APTmizer also provides a small command interface for common `apt-get` operations:

```bash
sudo aptmizer update
sudo aptmizer install nginx
sudo aptmizer upgrade
sudo aptmizer full-upgrade
sudo aptmizer remove nginx
sudo aptmizer purge nginx
sudo aptmizer autoremove
```

These commands delegate to the system's `apt-get` executable.

They do not automatically select or benchmark a new mirror. To change the configured mirror first, use `aptmizer apply`.

## Configuration

APTmizer uses a TOML mirror catalog.

The benchmark section defines the file used for HTTP download measurements:

```toml
[benchmark]
distribution = "debian"
architecture = "amd64"
test_file = "dists/stable/main/Contents-amd64.gz"
```

The source section defines how generated APT configurations should look:

```toml
[sources]
types = ["deb"]

suites = [
    "bookworm",
    "bookworm-updates",
]

components = [
    "main",
    "contrib",
    "non-free",
    "non-free-firmware",
]

security_uri = "https://security.debian.org/debian-security"
security_suite = "bookworm-security"

signed_by = "/usr/share/keyrings/debian-archive-keyring.gpg"
```

These are separate settings with separate responsibilities:

- `[benchmark]` controls the benchmark target.
- `[sources]` controls the generated APT repository configuration.
- Mirror catalog entries define which servers APTmizer can test.

The example above targets Debian Bookworm. It should not be used unchanged for Ubuntu or another Debian release.

## Command reference

| Option | Description |
|---|---|
| `-c`, `--country` | Select a country |
| `-r`, `--region` | Select a region |
| `-l`, `--mirror-list` | List available mirrors |
| `-i`, `--iteration` | Number of benchmark iterations |
| `--max-clients` | Maximum concurrent HTTP clients |
| `--max-download-time` | Maximum benchmark download duration |
| `--request-timeout` | HTTP request timeout |
| `--fresh` | Bypass benchmark cache |
| `--cache-ttl` | Cache expiration in hours |
| `--sort` | Select the result sorting method |
| `-n`, `--top` | Display the top N mirrors |
| `-v`, `--verbose` | Display results as tests complete |
| `-s`, `--save` | Generate an APT source file |
| `--force` | Overwrite an existing generated file |
| `--config` | Use a custom TOML catalog |
| `--version` | Display the installed version |

Run `aptmizer --help` for the complete command-line reference.

## Design principles

APTmizer follows a few straightforward principles:

- **Lightweight:** Keep the tool focused on mirror discovery and benchmarking.
- **Transparent:** Explain how benchmark results are obtained instead of presenting unexplained scores.
- **Safe by default:** Do not overwrite generated files or modify system APT sources without an explicit command.
- **Configurable:** Keep mirror definitions and repository settings in a TOML catalog.
- **Practical:** Generate configurations that can be reviewed and used by the system's existing APT package manager.

## Current limitations

APTmizer is an actively developed project.

The current implementation focuses on HTTP download throughput and average-speed ranking.

The following capabilities are not currently implemented:

- Mirror synchronization freshness checks.
- Long-term availability monitoring.
- Package installation performance benchmarking.
- Automatic detection and configuration of every Debian-based distribution.
- Automatic selection of a mirror during ordinary `apt-get` operations.

These limitations are intentionally documented so users can distinguish existing functionality from future possibilities.

## Contributing

Contributions, bug reports, and suggestions are welcome.

If you encounter an issue, please include:

- Your operating system and distribution.
- Python version.
- APTmizer version.
- The command you executed.
- Relevant output or error messages.

When reporting benchmark problems, including your country or region and whether the results came from a fresh benchmark can also help.

Repository: [Finsa-SC/aptmizer](https://github.com/Finsa-SC/aptmizer)

Issues: [Report a bug or request a feature](https://github.com/Finsa-SC/aptmizer/issues)

## License

MIT. See the [LICENSE](LICENSE) file for details.

## Author

[Finsa-SC](https://github.com/Finsa-SC)

---

**APT repositories are infrastructure. Choosing one should be based on measurements, not assumptions.**