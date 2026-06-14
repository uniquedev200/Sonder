# Sonder

A lightweight, self-hosted web search and fact-extraction API for AI agents. Sonder curls search engines and target pages concurrently, then uses Groq LLMs to filter and synthesize results into clean, structured JSON. It supports three modes — research, code, and factcheck — and is built to run entirely on free infrastructure (Render free tier + Groq free tier).

This is a vibecoded project — built iteratively through AI-assisted development rather than a from-scratch architecture spec. The pipeline has been tested and stabilized, but expect rough edges and room for improvement as it evolves.

## How It Works

The core idea is simple: instead of paying for a commercial search API, Sonder curls a search engine directly to gather candidate URLs, fetches those pages concurrently, and hands the cleaned content to Groq for filtering and synthesis. Everything downstream of the initial search is designed around staying inside Groq's free-tier limits, particularly the 6,000 tokens-per-minute cap.

### 1. URL Discovery

A search query is curled against Bing's results page using a randomized User-Agent. If Bing returns too few usable links (or fails outright), the same query is curled against DuckDuckGo's HTML endpoint as a fallback. Links pointing back to the search engine itself are filtered out, leaving a clean list of candidate URLs.

### 2. Concurrent Fetching

The candidate URLs (based on the requested `num_results`) are fetched concurrently rather than one at a time. Each page is parsed with `trafilatura` to strip navigation, ads, footers, and scripts, leaving just the readable content. Pages that time out, return errors, or come back empty are dropped silently — the pipeline keeps moving rather than waiting on slow or dead sites.

### 3. Mode-Specific Processing

This is where the three modes diverge:

**Research mode** — The cleaned text from each page is split into smaller chunks before being sent to Groq. This isn't an arbitrary step: sending 5+ full pages to an LLM in one request would blow past Groq's free-tier rate limit almost immediately. Instead, each chunk is sent individually with a short delay between calls, Groq filters out irrelevant content chunk-by-chunk, and the surviving relevant pieces are combined in a final synthesis pass into one coherent answer. This keeps every request comfortably under the 6,000 TPM limit while still covering multiple sources.

**Code mode** — Pages are fetched the same way, but extraction is tuned to preserve formatting so code blocks survive intact. Rather than chunking and summarizing (which would paraphrase and break code syntax), the gathered content is passed to Groq in sequence so it can sort out sources that only matched on a substring of the query and weren't actually relevant. No synthesis happens here — verbatim code blocks are returned alongside the surrounding context, so the snippet stays usable as-is.

**Factcheck mode** — A smaller number of sources are gathered (2 by default) and their relevant excerpts are sent to Groq together. Instead of summarizing, Groq evaluates the gathered excerpts against the claim and returns a verdict (supported / contradicted / insufficient) along with a confidence rating and a short explanation of which source informed the result.

### 4. Structured Response

Every mode returns a JSON object — the answer or verdict (where applicable), the sources used, and stats like pages fetched, processing time, and chunks/pieces processed. This keeps the output predictable enough for an agent to parse and act on directly.

## Endpoints

| Mode | Method | Endpoint | Request |
|------|--------|----------|---------|
| Health | GET | `/health` | — |
| Cache Stats | GET | `/cache/stats` | — |
| Research | POST | `/search` | `{"query": "asyncio vs threading", "num_results": 5}` |
| Research | GET | `/search?q=asyncio+vs+threading&num_results=5` | — |
| Code | POST | `/search/code` | `{"query": "fastapi async def endpoint", "num_results": 3}` |
| Code | GET | `/search/code?q=fastapi+async+def+endpoint&num_results=3` | — |
| Factcheck | POST | `/search/factcheck` | `{"claim": "Python 3.13 removed the GIL", "num_results": 2}` |
| Factcheck | GET | `/search/factcheck?claim=Python+3.13+removed+the+GIL&num_results=2` | — |

`num_results` is optional on every endpoint (defaults: research = 5, code = 5, factcheck = 2).

## Caching

Fetched page content is cached locally so the same URL isn't fetched twice within its TTL window. `/cache/stats` reports the current cache size and purges expired entries.

## Why This Exists

This project exists to give AI agents a search and research capability without relying on paid search APIs. Every part of the stack — curling, fetching, parsing, and LLM filtering — is built to run within free-tier limits on both Render and Groq, making it possible to host and operate a fully functional research tool at no cost.

## Local Setup

```bash
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8000
```

Set your Groq API key as an environment variable before starting:

```bash
export GROQ_API_KEY=your_key_here
```

## Deployment (Render)

1. Push this repo to GitHub.
2. Create a new Web Service on Render and connect the repo.
3. Render will pick up `render.yaml` automatically.
4. Add `GROQ_API_KEY` as an environment variable in the Render dashboard.
5. Deploy.

### Expected Response Times

| Mode | Warm | Cold Start |
|------|------|------------|
| Research | 15–35s | +30–50s |
| Code | 5–12s | +30–50s |
| Factcheck | 6–15s | +30–50s |

Cold starts happen on Render's free tier after ~15 minutes of inactivity. A periodic ping to `/health` (e.g. via UptimeRobot) keeps the service warm.

## Tool Usage for AI Agents

If you're wiring Sonder into an agent, see `TOOL_USAGE.md` for guidance on which mode to use for which kind of query — research for general/current-event questions, code for exact snippets and syntax, and factcheck for verifying a specific claim.

## Status

This project is in active, iterative development. The pipeline works end-to-end across all three modes, but error handling, rate-limit tuning, and extraction quality are ongoing work.