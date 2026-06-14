import subprocess
import random
import urllib.parse
import time
from bs4 import BeautifulSoup

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:126.0) Gecko/20100101 Firefox/126.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Edge/125.0.0.0",
    "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:126.0) Gecko/20100101 Firefox/126.0",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (iPad; CPU OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1",
]

ACCEPT_LANGUAGES = [
    "en-US,en;q=0.9",
    "en-GB,en;q=0.8",
    "en-CA,en;q=0.8,fr;q=0.5",
    "en-US,en;q=0.9,es;q=0.5",
    "en-AU,en;q=0.8",
]

BING_EXCLUDED_DOMAINS = ["bing.com", "microsoft.com", "msn.com"]


def _is_valid_url(url: str) -> bool:
    """Check if a URL is valid by ensuring it starts with http and does not contain excluded domains."""
    if not url.startswith("http"):
        return False
    for domain in BING_EXCLUDED_DOMAINS:
        if domain in url:
            return False
    return True


def _extract_urls_from_bing(html: str) -> list[str]:
    """Parse Bing search results HTML and extract result URLs."""
    urls = []
    try:
        soup = BeautifulSoup(html, "lxml")
        for li in soup.select("li.b_algo"):
            h2 = li.find("h2")
            if h2:
                a = h2.find("a", href=True)
                if a:
                    href = a["href"]
                    if _is_valid_url(href):
                        urls.append(href)
    except Exception as e:
        print(f"[SEARCH] Error parsing Bing HTML: {e}")
    return urls


def _extract_ddg_real_url(href: str) -> str | None:
    """Extract the actual result URL from DuckDuckGo's redirect wrapper."""
    try:
        if "/l/?uddg=" in href:
            from urllib.parse import urlparse, parse_qs
            parsed = urlparse(href)
            params = parse_qs(parsed.query)
            if "uddg" in params:
                decoded = params["uddg"][0]
                if decoded.startswith("http"):
                    return decoded
    except Exception:
        pass
    return None


def _get_url_from_href(href: str) -> str | None:
    """Extract a usable URL from a DDG href, handling redirect wrappers and direct URLs."""
    real = _extract_ddg_real_url(href)
    if real:
        return real
    if _is_valid_url(href):
        return href
    return None


def _extract_urls_from_duckduckgo(html: str) -> list[str]:
    """Parse DuckDuckGo search results HTML and extract result URLs.

    Tries multiple selectors in order of specificity to handle
    varying DuckDuckGo HTML layouts across different queries.
    Handles both redirect (uddg) and direct URL formats.
    """
    urls = []
    seen = set()
    try:
        soup = BeautifulSoup(html, "lxml")

        selectors = [
            "a.result__a",
            "h2 a[href*='uddg']",
            "h2 a[href*='//duckduckgo.com/l/']",
            "a[href*='uddg']",
            ".result a[href*='//duckduckgo.com/l/']",
        ]

        for sel in selectors:
            for a in soup.select(sel):
                if not a.has_attr("href"):
                    continue
                href = a["href"]
                real = _get_url_from_href(href)
                if real and real not in seen:
                    urls.append(real)
                    seen.add(real)
            if urls:
                break
    except Exception as e:
        print(f"[SEARCH] Error parsing DuckDuckGo HTML: {e}")
    return urls


def _run_curl(url: str, user_agent: str, accept_lang: str) -> str | None:
    """Execute curl command with anti-blocking headers and return stdout text."""
    try:
        headers = [
            "-H", f"Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "-H", f"Accept-Language: {accept_lang}",
            "-H", "Accept-Encoding: gzip, deflate",
            "-H", "DNT: 1",
            "-H", "Connection: keep-alive",
            "-H", "Upgrade-Insecure-Requests: 1",
        ]
        cmd = [
            "curl", "-s", "-L", "--max-time", "8", "--compressed",
            "-A", user_agent,
            *headers,
            url,
        ]
        print(f"[SEARCH] Running: {' '.join(cmd)}")
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=15, encoding="utf-8", errors="replace")
        print(f"[SEARCH] curl exit code: {result.returncode}, stdout len: {len(result.stdout)}, stderr: {result.stderr[:200]}")
        if result.returncode == 0:
            return result.stdout
        print(f"[SEARCH] curl returned exit code {result.returncode} for {url}")
        return None
    except subprocess.TimeoutExpired:
        print(f"[SEARCH] curl timed out for {url}")
        return None
    except FileNotFoundError:
        print("[SEARCH] curl not found on system")
        return None
    except Exception as e:
        print(f"[SEARCH] curl error: {e}")
        return None


def _search_bing(query: str) -> list[str]:
    """Search Bing and return list of result URLs."""
    encoded = urllib.parse.quote(query)
    url = f"https://www.bing.com/search?q={encoded}&count=10"
    user_agent = random.choice(USER_AGENTS)
    accept_lang = random.choice(ACCEPT_LANGUAGES)
    print(f"[SEARCH] Bing query: {query}")
    html = _run_curl(url, user_agent, accept_lang)
    if html is None:
        print("[SEARCH] Bing returned no HTML")
        return []
    urls = _extract_urls_from_bing(html)
    print(f"[SEARCH] Bing returned {len(urls)} URLs")
    return urls


def _search_duckduckgo(query: str) -> list[str]:
    """Search DuckDuckGo (HTML version) and return list of result URLs."""
    encoded = urllib.parse.quote(query)
    url = f"https://html.duckduckgo.com/html/?q={encoded}"
    user_agent = random.choice(USER_AGENTS)
    accept_lang = random.choice(ACCEPT_LANGUAGES)
    print(f"[SEARCH] DuckDuckGo fallback query: {query}")
    html = _run_curl(url, user_agent, accept_lang)
    if html is None:
        print("[SEARCH] DuckDuckGo returned no HTML")
        return []
    if len(html) < 20000:
        print(f"[SEARCH] DuckDuckGo response too small ({len(html)} chars), likely rate-limited")
        return []
    urls = _extract_urls_from_duckduckgo(html)
    print(f"[SEARCH] DuckDuckGo returned {len(urls)} URLs")
    return urls


def curl_search(query: str, num_results: int = 5) -> list[str]:
    """
    Discover URLs by searching Bing via curl, with DuckDuckGo as fallback.

    Retries DuckDuckGo up to 2 times with increasing delays if results
    are empty (handles intermittent rate-limiting).

    Args:
        query: Search query string.
        num_results: Maximum number of result URLs to return.

    Returns:
        A list of up to num_results valid result URLs. Empty list on failure.
    """
    print(f"[SEARCH] Starting search for: '{query}' (target: {num_results} results)")
    urls = _search_bing(query)

    if len(urls) < 2:
        print(f"[SEARCH] Bing returned only {len(urls)} result(s), trying DuckDuckGo fallback")
        urls = _search_duckduckgo(query)

        if not urls:
            delays = [3, 8]
            for attempt, delay in enumerate(delays):
                print(f"[SEARCH] DuckDuckGo retry {attempt + 1} in {delay}s...")
                time.sleep(delay)
                urls = _search_duckduckgo(query)
                if urls:
                    break

    deduplicated = list(dict.fromkeys(urls))
    result = deduplicated[:num_results]
    print(f"[SEARCH] Returning {len(result)} URL(s)")
    return result
