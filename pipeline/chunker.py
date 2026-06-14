STOPWORDS = {
    "the", "a", "an", "is", "are", "was", "were", "in", "on", "at",
    "to", "for", "of", "and", "or", "but", "it", "this", "that",
    "with", "from", "by",
}

MAX_CHUNK_CHARS = 1500


def _truncate(text: str, limit: int = MAX_CHUNK_CHARS) -> str:
    if len(text) <= limit:
        return text
    cut = text.rfind(". ", 0, limit)
    if cut == -1:
        cut = text.rfind(" ", 0, limit)
    if cut == -1:
        cut = limit
    return text[: cut + 1]


def smart_chunk(text: str, query: str, max_chunks: int = 5) -> list[str]:
    """
    Split text into paragraphs, score by query keyword relevance, return top chunks.

    Uses keyword extraction from the query to score and filter paragraphs.
    Falls back to first 3 paragraphs if fewer than 2 pass keyword filtering.
    Each chunk is capped at MAX_CHUNK_CHARS to stay within Groq free-tier limits.

    Args:
        text: The full text to chunk.
        query: The search query to derive keywords from.
        max_chunks: Maximum number of chunks to return.

    Returns:
        List of relevant text paragraph strings.
    """
    print(f"[CHUNK] Smart chunking text ({len(text)} chars) for query: '{query}'")

    keywords = [w.lower() for w in query.lower().split() if w.lower() not in STOPWORDS and len(w) > 1]
    if not keywords:
        keywords = [w.lower() for w in query.lower().split() if len(w) > 1]
    if not keywords:
        print("[CHUNK] No keywords extracted from query, using fallback")
        paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
        return [_truncate(p) for p in paragraphs[:3]]

    print(f"[CHUNK] Extracted keywords: {keywords}")

    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    scored = []

    for para in paragraphs:
        para_lower = para.lower()
        score = sum(1 for kw in keywords if kw in para_lower)
        if score >= 1 and len(para) >= 80:
            scored.append((score, para))

    scored.sort(key=lambda x: x[0], reverse=True)
    top_chunks = [_truncate(para) for _, para in scored[:max_chunks]]

    if len(top_chunks) < 2:
        print(f"[CHUNK] Only {len(top_chunks)} chunk(s) passed keyword filter, using fallback")
        return [_truncate(p) for p in paragraphs[:3]]

    print(f"[CHUNK] Returning {len(top_chunks)} chunk(s)")
    return top_chunks


def chunk_text_fixed(text: str, chunk_size: int = 1500, overlap: int = 100) -> list[str]:
    """
    Simple sliding window text chunker as a fallback.

    Splits text into fixed-size chunks with optional character overlap.

    Args:
        text: The full text to chunk.
        chunk_size: Maximum characters per chunk.
        overlap: Number of overlapping characters between chunks.

    Returns:
        List of text chunk strings.
    """
    if not text:
        return []

    chunks = []
    start = 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        chunks.append(text[start:end])
        start += chunk_size - overlap

    print(f"[CHUNK] Fixed chunking: {len(chunks)} chunk(s) of size {chunk_size} (overlap {overlap})")
    return chunks
