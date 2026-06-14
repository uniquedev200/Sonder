import asyncio
import time
from concurrent.futures import ThreadPoolExecutor

from groq import Groq

MAX_CHUNK_CHARS = 1200
RETRY_DELAY = 2.0
MAX_RETRIES = 2

_executor = ThreadPoolExecutor(max_workers=5)


def _truncate_chunk(text: str, limit: int = MAX_CHUNK_CHARS) -> str:
    if len(text) <= limit:
        return text
    cut = text.rfind(". ", 0, limit)
    if cut == -1:
        cut = text.rfind(" ", 0, limit)
    if cut == -1:
        cut = limit
    return text[: cut + 1]


def filter_chunk(chunk: str, query: str, client: Groq) -> str | None:
    """
    Send a single chunk to Groq and return relevant sentences or None.

    Truncates chunks to MAX_CHUNK_CHARS to stay within free-tier TPM limits.
    Retries once on 413/429 errors with truncated content.

    Args:
        chunk: Text chunk to filter.
        query: Original search query.
        client: Initialized Groq client.

    Returns:
        Filtered relevant text or None.
    """
    chunk = _truncate_chunk(chunk)
    print(f"[GROQ] Filtering chunk ({len(chunk)} chars)")

    for attempt in range(MAX_RETRIES + 1):
        try:
            response = client.chat.completions.create(
                model="llama-3.1-8b-instant",
                max_tokens=200,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are a relevance filter. Given a search query and a text excerpt, "
                            "extract ONLY the sentences that are directly relevant to the query. "
                            "Preserve the original wording exactly — do not paraphrase or add explanation. "
                            "If nothing in the excerpt is relevant, respond with exactly one word: IRRELEVANT"
                        ),
                    },
                    {
                        "role": "user",
                        "content": f"Query: {query}\n\nExcerpt:\n{chunk}",
                    },
                ],
            )
            result = response.choices[0].message.content.strip()

            if result == "IRRELEVANT" or len(result) < 15:
                print(f"[GROQ] Chunk filtered as irrelevant ({len(result)} chars)")
                return None

            print(f"[GROQ] Chunk passed filter ({len(result)} chars)")
            return result

        except Exception as e:
            err_str = str(e)
            is_413 = "413" in err_str or "Request too large" in err_str
            is_429 = "429" in err_str or "rate_limit" in err_str

            if (is_413 or is_429) and attempt < MAX_RETRIES:
                chunk = _truncate_chunk(chunk, MAX_CHUNK_CHARS // (2 ** (attempt + 1)))
                print(f"[GROQ] Retry {attempt + 1} with truncated chunk ({len(chunk)} chars)")
                time.sleep(RETRY_DELAY * (attempt + 1))
                continue

            print(f"[GROQ] Error filtering chunk: {e}")
            return None


async def filter_all_chunks(chunks: list[str], query: str, client: Groq) -> list[str]:
    """
    Filter all chunks in parallel using a thread pool executor with a concurrency cap.

    Groq SDK is synchronous, so each call is wrapped in run_in_executor.
    A semaphore limits concurrent calls to 3 for rate limit safety.

    Args:
        chunks: List of text chunks to filter.
        query: Original search query.
        client: Initialized Groq client.

    Returns:
        List of relevant text pieces (all non-None results).
    """
    print(f"[GROQ] Filtering {len(chunks)} chunks in parallel")
    semaphore = asyncio.Semaphore(3)
    loop = asyncio.get_event_loop()

    async def _filter_one(chunk: str) -> str | None:
        async with semaphore:
            result = await loop.run_in_executor(_executor, filter_chunk, chunk, query, client)
            await asyncio.sleep(0.5)
            return result

    tasks = [_filter_one(chunk) for chunk in chunks]
    results = await asyncio.gather(*tasks)
    filtered = [r for r in results if r is not None]
    print(f"[GROQ] {len(filtered)}/{len(chunks)} chunks passed filtering")
    return filtered


def synthesize(relevant_pieces: list[str], query: str, client: Groq) -> str:
    """
    Synthesize relevant text pieces into a single final answer using Groq.

    Joins pieces with separators, optionally truncates, and sends to
    the Groq API for synthesis. Falls back to raw excerpts on error.

    Args:
        relevant_pieces: List of relevant text strings.
        query: Original search query.
        client: Initialized Groq client.

    Returns:
        Synthesized answer string. Returns a message about no relevant
        information if pieces list is empty.
    """
    if not relevant_pieces:
        print("[GROQ] No relevant pieces to synthesize")
        return "No relevant information was found for this query."

    combined = "\n\n---\n\n".join(relevant_pieces)
    if len(combined) > 5000:
        combined = combined[:5000] + "\n\n...[truncated]"
        print(f"[GROQ] Truncated combined text to 5000 chars")

    print(f"[GROQ] Synthesizing {len(relevant_pieces)} piece(s) ({len(combined)} chars)")
    for attempt in range(MAX_RETRIES + 1):
        try:
            response = client.chat.completions.create(
                model="llama-3.3-70b-versatile",
                max_tokens=800,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are a research assistant. Synthesize the provided excerpts into a single "
                            "clear, factual, well-structured answer to the query. Be concise. "
                            "Do not add information not present in the excerpts."
                        ),
                    },
                    {
                        "role": "user",
                        "content": f"Query: {query}\n\nExcerpts:\n{combined}",
                    },
                ],
            )
            answer = response.choices[0].message.content.strip()
            print(f"[GROQ] Synthesis complete ({len(answer)} chars)")
            return answer

        except Exception as e:
            err_str = str(e)
            is_413 = "413" in err_str or "Request too large" in err_str
            is_429 = "429" in err_str or "rate_limit" in err_str

            if (is_413 or is_429) and attempt < MAX_RETRIES:
                combined = _truncate_chunk(combined, 3000 // (2 ** (attempt + 1)))
                print(f"[GROQ] Synthesis retry {attempt + 1} with truncated text ({len(combined)} chars)")
                time.sleep(RETRY_DELAY * (attempt + 1))
                continue

            print(f"[GROQ] Synthesis error: {e}")
            fallback = "Synthesis failed — returning raw excerpts.\n\n" + combined[:1000]
            return fallback


def factcheck(claim: str, page_texts: list[dict], client: Groq) -> dict:
    if not page_texts:
        print(f"[GROQ] Factcheck: no pages to verify against")
        return {
            "verdict": "INSUFFICIENT",
            "confidence": "LOW",
            "explanation": "No source pages could be fetched to verify the claim.",
            "sources": [],
        }

    combined_sources = "\n\n---\n\n".join(p['text'][:3000] for p in page_texts if p.get('text'))
    if len(combined_sources) > 8000:
        combined_sources = combined_sources[:8000] + "\n\n...[truncated]"

    print(f"[GROQ] Factchecking claim ({len(combined_sources)} chars of source text)")
    prompt = (
        f"Claim to verify: {claim}\n\n"
        f"Source texts:\n{combined_sources}\n\n"
        "Analyze the claim against the source texts. Respond with EXACTLY this format:\n"
        "VERDICT: SUPPORTED | CONTRADICTED | INSUFFICIENT | UNKNOWN\n"
        "CONFIDENCE: HIGH | MEDIUM | LOW\n"
        "EXPLANATION: <brief factual explanation referencing the sources>"
    )

    for attempt in range(MAX_RETRIES + 1):
        try:
            response = client.chat.completions.create(
                model="llama-3.3-70b-versatile",
                max_tokens=400,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are a fact-checking assistant. Compare the given claim against "
                            "the provided source texts and determine whether the claim is supported, "
                            "contradicted, or there is insufficient evidence. Be objective."
                        ),
                    },
                    {"role": "user", "content": prompt},
                ],
            )
            raw = response.choices[0].message.content.strip()

            verdict = "UNKNOWN"
            confidence = "LOW"
            explanation = raw

            for line in raw.split("\n"):
                line_stripped = line.strip()
                if line_stripped.startswith("VERDICT:"):
                    v = line_stripped.split(":", 1)[1].strip().upper()
                    if v in ("SUPPORTED", "CONTRADICTED", "INSUFFICIENT"):
                        verdict = v
                elif line_stripped.startswith("CONFIDENCE:"):
                    c = line_stripped.split(":", 1)[1].strip().upper()
                    if c in ("HIGH", "MEDIUM", "LOW"):
                        confidence = c
                elif line_stripped.startswith("EXPLANATION:"):
                    explanation = line_stripped.split(":", 1)[1].strip()

            print(f"[GROQ] Factcheck result: {verdict} ({confidence})")
            return {
                "verdict": verdict,
                "confidence": confidence,
                "explanation": explanation,
                "sources": [p["url"] for p in page_texts],
            }

        except Exception as e:
            err_str = str(e)
            if ("429" in err_str or "rate_limit" in err_str) and attempt < MAX_RETRIES:
                time.sleep(RETRY_DELAY * (attempt + 1))
                continue
            print(f"[GROQ] Factcheck error: {e}")
            return {
                "verdict": "UNKNOWN",
                "confidence": "LOW",
                "explanation": f"Error during fact-checking: {str(e)}",
                "sources": [p["url"] for p in page_texts],
            }
