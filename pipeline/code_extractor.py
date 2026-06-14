import asyncio
import random
import re

import httpx
from bs4 import BeautifulSoup

STOPWORDS = {
    "the", "a", "an", "is", "are", "was", "were", "in", "on", "at",
    "to", "for", "of", "and", "or", "but", "it", "this", "that",
    "with", "from", "by", "as", "be", "has", "have", "do", "does",
    "not", "no", "we", "will", "can", "use", "using", "used", "how",
    "what", "why", "get", "set", "all", "an", "the", "each", "its",
}

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:126.0) Gecko/20100101 Firefox/126.0",
]

LANGUAGE_KEYWORDS: dict[str, list[str]] = {
    "python": ["python", "import ", "def ", "class ", "async def", "print("],
    "javascript": ["javascript", "js", "function ", "const ", "let ", "var ", "=>", "console.log"],
    "typescript": ["typescript", "ts", ": string", ": number", "interface ", "type "],
    "go": ["golang", "go", "func ", "package main", "import ("],
    "rust": ["rust", "fn ", "let mut", "impl ", "pub fn"],
    "java": ["java", "public class", "private ", "System.out"],
    "c": ["c language", "stdio.h", "int main"],
    "cpp": ["c++", "cpp", "std::", "cout <<", "int main"],
    "ruby": ["ruby", "def ", "end", "puts ", "require "],
    "bash": ["bash", "sh", "shell", "#!/bin", "export ", "apt-get"],
    "sql": ["sql", "select ", "from ", "where ", "insert into", "create table"],
    "html": ["html", "<div", "<html", "<body", "<head"],
    "css": ["css", "style", "{", "margin:", "padding:"],
    "yaml": ["yaml", "yml", "---", "name:", "version:"],
    "json": ["json", '{"', '"name"'],
    "dockerfile": ["dockerfile", "from ", "run ", "cmd ", "copy "],
    "makefile": ["makefile", "make", "CC=", "CFLAGS="],
    "powershell": ["powershell", "pwsh", "write-host", "get-childitem"],
}

LANG_CLASS_PATTERNS = [
    re.compile(r"language[-_](?P<lang>\w+)", re.I),
    re.compile(r"lang[-_](?P<lang>\w+)", re.I),
    re.compile(r"code[-_](?P<lang>\w+)", re.I),
]


def _guess_language(code: str, context: str, classes: list[str]) -> str:
    for cls in classes:
        for pat in LANG_CLASS_PATTERNS:
            m = pat.search(cls)
            if m:
                lang = m.group("lang").lower()
                if lang in LANGUAGE_KEYWORDS:
                    return lang

    combined = (context + " " + code).lower()
    for lang, keywords in LANGUAGE_KEYWORDS.items():
        if any(kw.lower() in combined for kw in keywords):
            return lang
    return "unknown"


def _find_context(soup: BeautifulSoup, element) -> str:
    prev = element.find_previous(["h1", "h2", "h3", "h4", "p", "li"])
    if prev is not None:
        return prev.get_text(strip=True)[:200]
    parent = element.find_parent(["section", "article", "div"])
    if parent:
        heading = parent.find(["h1", "h2", "h3"])
        if heading:
            return heading.get_text(strip=True)[:200]
    return ""


def _extract_code_from_page(html: str, url: str) -> list[dict]:
    soup = BeautifulSoup(html, "lxml")
    blocks: list[dict] = []
    seen: set[str] = set()

    code_elements: list[tuple] = []

    for pre in soup.find_all("pre"):
        code = pre.find("code")
        if code:
            text = code.get_text()
            classes = code.get("class", []) + pre.get("class", [])
            code_elements.append((text, code, classes))
            continue

        text = pre.get_text()
        classes = pre.get("class", [])
        code_elements.append((text, pre, classes))

    for code_tag in soup.find_all("code"):
        text = code_tag.get_text()
        if not text.strip():
            continue
        is_in_pre = code_tag.find_parent("pre") is not None
        if not is_in_pre and len(text) >= 40:
            classes = code_tag.get("class", [])
            code_elements.append((text, code_tag, classes))

    for text, element, classes in code_elements:
        norm = text.strip()
        if len(norm) < 20 or norm in seen:
            continue
        seen.add(norm)
        context = _find_context(soup, element)
        language = _guess_language(norm, context, classes)
        blocks.append({
            "url": url,
            "context": context[:200],
            "code_block": norm,
            "language_guess": language,
        })

    print(f"[CODE] Extracted {len(blocks)} code block(s) from {url}")
    return blocks


async def fetch_code_from_url(
    url: str,
    semaphore: asyncio.Semaphore,
    client: httpx.AsyncClient,
) -> list[dict]:
    async with semaphore:
        headers = {
            "User-Agent": random.choice(USER_AGENTS),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }
        try:
            response = await client.get(url, headers=headers, follow_redirects=True, timeout=10.0)
            if response.status_code >= 400:
                print(f"[CODE] {url} -> HTTP {response.status_code}")
                return []
            blocks = _extract_code_from_page(response.text, url)
            return blocks
        except Exception as e:
            print(f"[CODE] {url} -> error: {e}")
            return []


def _score_block(block: dict, keywords: list[str]) -> float:
    code_lower = block["code_block"].lower()
    context_lower = block["context"].lower()
    url_lower = block["url"].lower()

    score = 0.0
    for kw in keywords:
        count_code = code_lower.count(kw)
        count_ctx = context_lower.count(kw)
        count_url = 2 if kw in url_lower else 0
        score += count_code * 2.0 + count_ctx * 0.3 + count_url

    url_words = set(re.split(r"[/._\-]", url_lower))
    url_keyword_overlap = len(url_words & set(keywords))
    score += url_keyword_overlap * 3.0

    if not keywords:
        score = 1.0

    return score


async def fetch_code_from_urls(urls: list[str], query: str = "") -> list[dict]:
    if not urls:
        return []
    print(f"[CODE] Fetching {len(urls)} URL(s) for code extraction")

    keywords = [w.lower() for w in query.split() if w.lower() not in STOPWORDS and len(w) > 1]
    print(f"[CODE] Relevance keywords: {keywords}")

    semaphore = asyncio.Semaphore(2)
    limits = httpx.Limits(max_keepalive_connections=5, max_connections=10)
    async with httpx.AsyncClient(limits=limits) as client:
        tasks = [fetch_code_from_url(url, semaphore, client) for url in urls]
        results = await asyncio.gather(*tasks)

    all_blocks: list[dict] = []
    for blocks in results:
        all_blocks.extend(blocks)

    for block in all_blocks:
        block["_score"] = _score_block(block, keywords)

    code_keywords = [kw for kw in keywords if len(kw) > 2]
    passing = []
    for b in all_blocks:
        code_lower = b["code_block"].lower()
        if not code_keywords:
            passing.append(b)
        elif any(kw in code_lower for kw in code_keywords):
            passing.append(b)

    passing.sort(key=lambda b: b["_score"], reverse=True)

    by_url: dict[str, list] = {}
    for b in passing:
        by_url.setdefault(b["url"], []).append(b)
    capped = []
    for url, blocks in by_url.items():
        capped.extend(blocks[:3])
    capped.sort(key=lambda b: b["_score"], reverse=True)
    capped = capped[:20]

    for b in capped:
        del b["_score"]

    print(f"[CODE] {len(capped)} relevant block(s) after filtering (from {len(all_blocks)} raw)")
    return capped
