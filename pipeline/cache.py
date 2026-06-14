import time
import re


class URLCache:
    """
    In-memory URL cache with TTL rules based on URL patterns.

    TTL rules (checked in order):
    - wikipedia.org -> 72 hours
    - docs. or documentation -> 168 hours (7 days)
    - news or date pattern -> 2 hours
    - default -> 24 hours
    """

    def __init__(self):
        self._store: dict[str, dict] = {}

    def _ttl_for_url(self, url: str) -> float:
        """Determine TTL in seconds for a given URL based on its pattern."""
        url_lower = url.lower()
        if "wikipedia.org" in url_lower:
            return 72 * 3600
        if "docs." in url_lower or "documentation" in url_lower:
            return 168 * 3600
        if "news" in url_lower or re.search(r"/\d{4}/\d{2}/\d{2}/", url_lower):
            return 2 * 3600
        return 24 * 3600

    def get(self, url: str) -> str | None:
        """
        Return cached text for a URL if it exists and has not expired.

        Args:
            url: The URL to look up.

        Returns:
            Cached text string if found and fresh, None otherwise.
        """
        entry = self._store.get(url)
        if entry is None:
            return None
        ttl = self._ttl_for_url(url)
        age = time.time() - entry["fetched_at"]
        if age > ttl:
            print(f"[CACHE] Expired entry for {url} (age: {age:.1f}s, ttl: {ttl:.1f}s)")
            del self._store[url]
            return None
        print(f"[CACHE] Hit for {url} (age: {age:.1f}s, ttl: {ttl:.1f}s)")
        return entry["text"]

    def set(self, url: str, text: str) -> None:
        """
        Store text content for a URL with the current timestamp.

        Args:
            url: The URL to cache.
            text: The text content to store.
        """
        self._store[url] = {"text": text, "fetched_at": time.time()}
        print(f"[CACHE] Stored {url} ({len(text)} chars)")

    def size(self) -> int:
        """Return the number of cached entries."""
        return len(self._store)

    def purge_expired(self) -> int:
        """
        Remove all expired entries from the cache.

        Returns:
            The number of entries removed.
        """
        now = time.time()
        expired_keys = []
        for url, entry in self._store.items():
            ttl = self._ttl_for_url(url)
            if now - entry["fetched_at"] > ttl:
                expired_keys.append(url)
        for key in expired_keys:
            del self._store[key]
        count = len(expired_keys)
        if count > 0:
            print(f"[CACHE] Purged {count} expired entr(ies)")
        return count


class SearchCache:
    """
    In-memory cache for search results (query -> list of URLs).

    Prevents hitting DuckDuckGo/Bing repeatedly for the same query.
    Entries expire after TTL seconds (default 300 = 5 minutes).
    """

    def __init__(self, ttl: int = 300):
        self._store: dict[str, dict] = {}
        self._ttl = ttl

    def get(self, query: str) -> list[str] | None:
        """Return cached URLs for a query if fresh."""
        key = query.strip().lower()
        entry = self._store.get(key)
        if entry is None:
            return None
        age = time.time() - entry["fetched_at"]
        if age > self._ttl:
            print(f"[CACHE] Search cache expired for '{query}' (age: {age:.1f}s)")
            del self._store[key]
            return None
        print(f"[CACHE] Search cache HIT for '{query}' ({len(entry['urls'])} URLs, age: {age:.1f}s)")
        return entry["urls"]

    def set(self, query: str, urls: list[str]) -> None:
        """Cache URLs for a query."""
        key = query.strip().lower()
        self._store[key] = {"urls": urls, "fetched_at": time.time()}
        print(f"[CACHE] Search cache stored for '{query}' ({len(urls)} URLs)")

    def size(self) -> int:
        return len(self._store)

    def purge_expired(self) -> int:
        now = time.time()
        expired = [k for k, v in self._store.items() if now - v["fetched_at"] > self._ttl]
        for k in expired:
            del self._store[k]
        return len(expired)
