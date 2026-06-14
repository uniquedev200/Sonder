import asyncio
import random

import httpx
import trafilatura

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:126.0) Gecko/20100101 Firefox/126.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Edge/125.0.0.0",
    "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:126.0) Gecko/20100101 Firefox/126.0",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1",
]

ACCEPT_LANGUAGES = [
    "en-US,en;q=0.9",
    "en-GB,en;q=0.8",
    "en-CA,en;q=0.8,fr;q=0.5",
    "en-US,en;q=0.9,es;q=0.5",
]

REFERRERS = [
    "https://www.google.com/",
    "https://duckduckgo.com/",
    "https://www.bing.com/",
    "https://news.ycombinator.com/",
    "https://www.reddit.com/",
]

async def fetch_single_url(
    url: str,
    semaphore: asyncio.Semaphore,
    client: httpx.AsyncClient,
) -> dict:
    """
    Fetch a single URL using a shared httpx client and extract text with trafilatura.

    Args:
        url: The URL to fetch.
        semaphore: Asyncio semaphore to limit concurrent requests.
        client: Shared httpx AsyncClient for connection pooling.

    Returns:
        Dict with keys: url, status, text, char_count.
    """
    async with semaphore:
        result = {"url": url, "status": "error", "text": None, "char_count": 0}
        headers = {
            "User-Agent": random.choice(USER_AGENTS),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": random.choice(ACCEPT_LANGUAGES),
            "Accept-Encoding": "gzip, deflate",
            "Referer": random.choice(REFERRERS),
            "DNT": "1",
            "Connection": "keep-alive",
            "Upgrade-Insecure-Requests": "1",
        }
        try:
            response = await client.get(url, headers=headers)
            status_code = response.status_code
            print(f"[FETCH] {url} -> HTTP {status_code}")

            if status_code == 403:
                result["status"] = "http_403"
                return result
            if status_code == 429:
                result["status"] = "http_429"
                return result
            if status_code >= 400:
                result["status"] = "error"
                return result

            extracted = trafilatura.extract(
                response.text,
                include_comments=False,
                include_tables=False,
                no_fallback=False,
            )
            if extracted is None or len(extracted.strip()) < 150:
                print(f"[FETCH] {url} -> empty or too short ({len(extracted or '')} chars)")
                result["status"] = "empty"
                return result

            result["status"] = "ok"
            result["text"] = extracted
            result["char_count"] = len(extracted)
            print(f"[FETCH] {url} -> ok ({len(extracted)} chars)")

        except httpx.TimeoutException:
            print(f"[FETCH] {url} -> timeout")
            result["status"] = "timeout"
        except httpx.RequestError as e:
            print(f"[FETCH] {url} -> request error: {e}")
            result["status"] = "error"
        except Exception as e:
            print(f"[FETCH] {url} -> unexpected error: {e}")
            result["status"] = "error"

        return result


async def fetch_batch(urls: list[str]) -> list[dict]:
    """
    Fetch a batch of URLs concurrently with a shared connection pool.

    Concurrency limited to 2 to reduce blocking and memory pressure.

    Args:
        urls: List of URLs to fetch.

    Returns:
        List of result dicts (including failures).
    """
    semaphore = asyncio.Semaphore(2)
    limits = httpx.Limits(max_keepalive_connections=5, max_connections=10)
    async with httpx.AsyncClient(timeout=8.0, follow_redirects=True, limits=limits) as client:
        tasks = [fetch_single_url(url, semaphore, client) for url in urls]
        results = await asyncio.gather(*tasks)
    return results


async def fetch_all_urls_parallel(urls: list[str]) -> list[dict]:
    """
    Fetch all URLs using async concurrency with a shared connection pool.

    Uses a single event loop with shared connection pool and semaphore-limited concurrency.

    Args:
        urls: List of URLs to fetch.

    Returns:
        List of result dicts where status == "ok" and text is not None.
    """
    if not urls:
        print("[FETCH] No URLs to fetch")
        return []

    print(f"[FETCH] Fetching {len(urls)} URLs with async concurrency")
    all_results = await fetch_batch(urls)

    ok_results = [r for r in all_results if r.get("status") == "ok" and r.get("text") is not None]
    print(f"[FETCH] {len(ok_results)}/{len(urls)} URLs fetched successfully")
    return ok_results
