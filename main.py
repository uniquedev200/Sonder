import os
import time
import asyncio
import multiprocessing
from datetime import datetime, timezone

from dotenv import load_dotenv
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, field_validator
from groq import Groq

from pipeline.search import curl_search
from pipeline.fetcher import fetch_all_urls_parallel
from pipeline.chunker import smart_chunk, chunk_text_fixed
from pipeline.code_extractor import fetch_code_from_urls
from pipeline.groq_filter import filter_all_chunks, synthesize, factcheck
from pipeline.cache import URLCache, SearchCache

load_dotenv()

try:
    multiprocessing.set_start_method("spawn", force=True)
except (RuntimeError, ValueError):
    pass

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
groq_client = None
if GROQ_API_KEY and GROQ_API_KEY != "your_groq_api_key_here":
    groq_client = Groq(api_key=GROQ_API_KEY)

url_cache = URLCache()
search_cache = SearchCache(ttl=300)
last_search_time: float = 0.0

app = FastAPI(title="Search Tool", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Request / Response models ──────────────────────────────────────

class SearchRequest(BaseModel):
    query: str
    num_results: int = 5

    @field_validator("query")
    @classmethod
    def validate_query(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 3:
            raise ValueError("Query must be at least 3 characters long")
        if len(v) > 200:
            raise ValueError("Query must not exceed 200 characters")
        return v

    @field_validator("num_results")
    @classmethod
    def validate_num_results(cls, v: int) -> int:
        if v < 1:
            raise ValueError("num_results must be at least 1")
        if v > 8:
            raise ValueError("num_results must not exceed 8")
        return v


class CodeRequest(BaseModel):
    query: str
    num_results: int = 5

    @field_validator("query")
    @classmethod
    def validate_query(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 3:
            raise ValueError("Query must be at least 3 characters long")
        if len(v) > 200:
            raise ValueError("Query must not exceed 200 characters")
        return v

    @field_validator("num_results")
    @classmethod
    def validate_num_results(cls, v: int) -> int:
        if v < 1:
            raise ValueError("num_results must be at least 1")
        if v > 8:
            raise ValueError("num_results must not exceed 8")
        return v


class FactcheckRequest(BaseModel):
    claim: str
    num_results: int = 2

    @field_validator("claim")
    @classmethod
    def validate_claim(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 5:
            raise ValueError("Claim must be at least 5 characters long")
        if len(v) > 500:
            raise ValueError("Claim must not exceed 500 characters")
        return v

    @field_validator("num_results")
    @classmethod
    def validate_num_results(cls, v: int) -> int:
        if v < 1:
            raise ValueError("num_results must be at least 1")
        if v > 4:
            raise ValueError("num_results must not exceed 4")
        return v


class SearchResponse(BaseModel):
    query: str
    answer: str
    sources: list[str]
    pages_fetched: int
    chunks_processed: int
    relevant_pieces_found: int
    cached_pages_used: int
    processing_time_seconds: float


class CodeBlockItem(BaseModel):
    url: str
    context: str
    code_block: str
    language_guess: str


class CodeResponse(BaseModel):
    query: str
    code_blocks: list[CodeBlockItem]
    sources: list[str]
    total_blocks: int
    processing_time_seconds: float


class FactcheckResponse(BaseModel):
    claim: str
    verdict: str
    confidence: str
    explanation: str
    sources: list[str]
    processing_time_seconds: float


# ── Shared helpers ─────────────────────────────────────────────────

async def _discover_urls(query: str, num_results: int) -> list[str]:
    global last_search_time
    urls = search_cache.get(query)
    if urls is not None:
        print(f"[API] Using cached search results ({len(urls)} URLs)")
        return urls
    cooldown = 3.0 - (time.time() - last_search_time)
    if cooldown > 0:
        print(f"[API] Search cooldown: waiting {cooldown:.1f}s...")
        await asyncio.sleep(cooldown)
    urls = curl_search(query, num_results)
    last_search_time = time.time()
    if urls:
        search_cache.set(query, urls)
    return urls


async def _fetch_and_cache_pages(urls: list[str]) -> tuple[dict[str, str], int]:
    cached_pages = 0
    cached_texts: dict[str, str] = {}
    uncached_urls: list[str] = []
    for url in urls:
        cached = url_cache.get(url)
        if cached is not None:
            cached_texts[url] = cached
            cached_pages += 1
        else:
            uncached_urls.append(url)
    fetched_pages = await fetch_all_urls_parallel(uncached_urls)
    for page in fetched_pages:
        url_cache.set(page["url"], page["text"])
    all_page_texts: dict[str, str] = dict(cached_texts)
    for page in fetched_pages:
        all_page_texts[page["url"]] = page["text"]
    return all_page_texts, cached_pages


# ── Health / Stats ─────────────────────────────────────────────────

@app.get("/health")
async def health():
    return {
        "status": "ok",
        "url_cache_size": url_cache.size(),
        "search_cache_size": search_cache.size(),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/cache/stats")
async def cache_stats():
    url_purged = url_cache.purge_expired()
    search_purged = search_cache.purge_expired()
    return {
        "url_cache_size": url_cache.size(),
        "url_cache_purged": url_purged,
        "search_cache_size": search_cache.size(),
        "search_cache_purged": search_purged,
    }


# ── Core research logic ────────────────────────────────────────────

async def _run_research(query: str, num_results: int, start_time: float) -> SearchResponse:
    if groq_client is None:
        return SearchResponse(query=query, answer="GROQ_API_KEY not configured.", sources=[], pages_fetched=0, chunks_processed=0, relevant_pieces_found=0, cached_pages_used=0, processing_time_seconds=round(time.time() - start_time, 2))

    urls = await _discover_urls(query, num_results)
    if not urls:
        return SearchResponse(query=query, answer="No URLs found for query.", sources=[], pages_fetched=0, chunks_processed=0, relevant_pieces_found=0, cached_pages_used=0, processing_time_seconds=round(time.time() - start_time, 2))

    all_page_texts, cached_pages = await _fetch_and_cache_pages(urls)
    sources = list(all_page_texts.keys())
    if not all_page_texts:
        return SearchResponse(query=query, answer="No pages could be fetched for the query.", sources=[], pages_fetched=0, chunks_processed=0, relevant_pieces_found=0, cached_pages_used=0, processing_time_seconds=round(time.time() - start_time, 2))

    all_chunks: list[str] = []
    for url, text in all_page_texts.items():
        chunks = smart_chunk(text, query, max_chunks=5)
        if not chunks:
            chunks = chunk_text_fixed(text)
        all_chunks.extend(chunks)

    if len(all_chunks) > 40:
        all_chunks = all_chunks[:40]

    if not all_chunks:
        return SearchResponse(query=query, answer="No content chunks could be generated from the fetched pages.", sources=sources, pages_fetched=len(all_page_texts), chunks_processed=0, relevant_pieces_found=0, cached_pages_used=cached_pages, processing_time_seconds=round(time.time() - start_time, 2))

    relevant_pieces = await filter_all_chunks(all_chunks, query, groq_client)
    answer = synthesize(relevant_pieces, query, groq_client)

    elapsed = round(time.time() - start_time, 2)
    return SearchResponse(query=query, answer=answer, sources=sources, pages_fetched=len(all_page_texts), chunks_processed=len(all_chunks), relevant_pieces_found=len(relevant_pieces), cached_pages_used=cached_pages, processing_time_seconds=elapsed)


# ── RESEARCH MODE ──────────────────────────────────────────────────

@app.post("/search", response_model=SearchResponse)
async def search_research_post(req: SearchRequest):
    start_time = time.time()
    query = req.query
    num_results = req.num_results
    print(f"\n{'='*60}\n[API] RESEARCH POST: '{query}'\n{'='*60}")
    try:
        return await _run_research(query, num_results, start_time)
    except Exception as e:
        elapsed = round(time.time() - start_time, 2)
        print(f"[API] RESEARCH error: {e}")
        import traceback; traceback.print_exc()
        return SearchResponse(query=query, answer=f"An error occurred: {str(e)}", sources=[], pages_fetched=0, chunks_processed=0, relevant_pieces_found=0, cached_pages_used=0, processing_time_seconds=elapsed)


@app.get("/search", response_model=SearchResponse)
async def search_research_get(q: str = Query(..., min_length=3, max_length=200), num_results: int = Query(5, ge=1, le=8)):
    start_time = time.time()
    print(f"\n{'='*60}\n[API] RESEARCH GET: '{q}'\n{'='*60}")
    try:
        return await _run_research(q, num_results, start_time)
    except Exception as e:
        elapsed = round(time.time() - start_time, 2)
        print(f"[API] RESEARCH error: {e}")
        import traceback; traceback.print_exc()
        return SearchResponse(query=q, answer=f"An error occurred: {str(e)}", sources=[], pages_fetched=0, chunks_processed=0, relevant_pieces_found=0, cached_pages_used=0, processing_time_seconds=elapsed)


# ── Core code logic ────────────────────────────────────────────────

async def _run_code(query: str, num_results: int, start_time: float) -> CodeResponse:
    urls = await _discover_urls(query, num_results)
    if not urls:
        return CodeResponse(query=query, code_blocks=[], sources=[], total_blocks=0, processing_time_seconds=round(time.time() - start_time, 2))

    code_blocks = await fetch_code_from_urls(urls, query=query)
    elapsed = round(time.time() - start_time, 2)
    sources = list(dict.fromkeys(b["url"] for b in code_blocks))
    items = [
        CodeBlockItem(url=b["url"], context=b["context"], code_block=b["code_block"], language_guess=b["language_guess"])
        for b in code_blocks
    ]
    return CodeResponse(query=query, code_blocks=items, sources=sources, total_blocks=len(items), processing_time_seconds=elapsed)


# ── CODE MODE ──────────────────────────────────────────────────────

@app.post("/search/code", response_model=CodeResponse)
async def search_code_post(req: CodeRequest):
    start_time = time.time()
    print(f"\n{'='*60}\n[API] CODE POST: '{req.query}'\n{'='*60}")
    try:
        return await _run_code(req.query, req.num_results, start_time)
    except Exception as e:
        elapsed = round(time.time() - start_time, 2)
        print(f"[API] CODE error: {e}")
        import traceback; traceback.print_exc()
        return CodeResponse(query=req.query, code_blocks=[], sources=[], total_blocks=0, processing_time_seconds=elapsed)


@app.get("/search/code", response_model=CodeResponse)
async def search_code_get(q: str = Query(..., min_length=3, max_length=200), num_results: int = Query(5, ge=1, le=8)):
    start_time = time.time()
    print(f"\n{'='*60}\n[API] CODE GET: '{q}'\n{'='*60}")
    try:
        return await _run_code(q, num_results, start_time)
    except Exception as e:
        elapsed = round(time.time() - start_time, 2)
        print(f"[API] CODE error: {e}")
        import traceback; traceback.print_exc()
        return CodeResponse(query=q, code_blocks=[], sources=[], total_blocks=0, processing_time_seconds=elapsed)


# ── Core factcheck logic ───────────────────────────────────────────

async def _run_factcheck(claim_text: str, num_results: int, start_time: float) -> FactcheckResponse:
    if groq_client is None:
        return FactcheckResponse(claim=claim_text, verdict="UNKNOWN", confidence="LOW", explanation="GROQ_API_KEY not configured.", sources=[], processing_time_seconds=round(time.time() - start_time, 2))

    urls = await _discover_urls(claim_text, num_results)
    if not urls:
        return FactcheckResponse(claim=claim_text, verdict="INSUFFICIENT", confidence="LOW", explanation="No sources found to verify the claim.", sources=[], processing_time_seconds=round(time.time() - start_time, 2))

    all_page_texts, _ = await _fetch_and_cache_pages(urls)
    page_list = [{"url": url, "text": text} for url, text in all_page_texts.items()]

    result = factcheck(claim_text, page_list, groq_client)
    elapsed = round(time.time() - start_time, 2)
    return FactcheckResponse(
        claim=claim_text, verdict=result["verdict"], confidence=result["confidence"],
        explanation=result["explanation"], sources=result["sources"], processing_time_seconds=elapsed,
    )


# ── FACTCHECK MODE ─────────────────────────────────────────────────

@app.post("/search/factcheck", response_model=FactcheckResponse)
async def search_factcheck_post(req: FactcheckRequest):
    start_time = time.time()
    print(f"\n{'='*60}\n[API] FACTCHECK POST: '{req.claim}'\n{'='*60}")
    try:
        return await _run_factcheck(req.claim, req.num_results, start_time)
    except Exception as e:
        elapsed = round(time.time() - start_time, 2)
        print(f"[API] FACTCHECK error: {e}")
        import traceback; traceback.print_exc()
        return FactcheckResponse(claim=req.claim, verdict="UNKNOWN", confidence="LOW", explanation=f"Error: {str(e)}", sources=[], processing_time_seconds=elapsed)


@app.get("/search/factcheck", response_model=FactcheckResponse)
async def search_factcheck_get(claim: str = Query(..., min_length=5, max_length=500), num_results: int = Query(2, ge=1, le=4)):
    start_time = time.time()
    print(f"\n{'='*60}\n[API] FACTCHECK GET: '{claim}'\n{'='*60}")
    try:
        return await _run_factcheck(claim, num_results, start_time)
    except Exception as e:
        elapsed = round(time.time() - start_time, 2)
        print(f"[API] FACTCHECK error: {e}")
        import traceback; traceback.print_exc()
        return FactcheckResponse(claim=claim, verdict="UNKNOWN", confidence="LOW", explanation=f"Error: {str(e)}", sources=[], processing_time_seconds=elapsed)


# ── Startup ────────────────────────────────────────────────────────

print("=" * 60)
print("  Search Tool API v2")
print("  Modes: research | code | factcheck")
print("=" * 60)
if groq_client is not None:
    key_preview = GROQ_API_KEY[:8] + "..." if len(GROQ_API_KEY) > 8 else "configured"
    print(f"  GROQ_API_KEY: {key_preview}")
else:
    print(f"  GROQ_API_KEY: NOT CONFIGURED")
print(f"  Cache entries: {url_cache.size()}")
print("=" * 60)
print("  POST/GET /search          — research mode")
print("  POST/GET /search/code     — code mode")
print("  POST/GET /search/factcheck — factcheck mode")
print("=" * 60)
