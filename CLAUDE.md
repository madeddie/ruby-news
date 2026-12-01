# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Is

A Lua-based news aggregator running on nginx with lua-nginx-module. It aggregates Google News, NPR, BBC, and Hacker News feeds and renders minimal, retro-compatible HTML (designed for vintage computers and slow connections). Originally "68k.news" by Action Retro, rebranded as ruby.news.

## Running Locally

```bash
# Build Docker image
docker build -t ruby-news .

# Run (nginx on port 80, Python readability service on port 5000)
docker run -p 80:80 -p 5000:5000 ruby-news
```

No test suite or linter is configured.

## Architecture

**Request flow:**

```
nginx (lua-nginx-module)
  /news               → handlers/index.lua        # feed display, section nav
  /news/article       → handlers/article.lua       # article detail + extraction
  /news/choose_edition → handlers/choose_edition.lua
```

**Key modules:**
- `rss_fetcher.lua` — fetches and parses RSS from all four sources; dispatches on `news_source` param
- `google_news_decoder.lua` — decodes obfuscated Google News URLs via batchexecute API
- `article_extract.lua` — calls the Python readability sidecar (port 5000) to extract article body
- `html.lua` — tag stripping with a whitelist (maintains retro HTML compatibility)
- `string_util.lua` — normalizes UTF-8 curly quotes and dashes to ASCII

**Caching:** `ngx.shared.news_cache` (nginx shared dict, 300-second TTL) keyed by source/location/language/section.

**Readability sidecar:** `readability_service.py` — a plain Python HTTP server using `readability-lxml`.

**Deployment:** `entrypoint.sh` injects the system DNS resolver IP into `nginx.conf.docker` at container startup, then starts nginx. GitHub Actions builds and pushes the Docker image to `ghcr.io` and deploys to a Porter.dev Kubernetes cluster on pushes to main.

## Lua Conventions

- Modules return a `_M` table; functions are `_M.function_name()`.
- Functions return a status table: `{ status = true/false, ... }` — no exceptions.
- HTML is built by appending to a Lua table and joining with `table.concat(out)` at the end.
- Uses `dkjson` (pure Lua) instead of `cjson` for LuaJIT compatibility.
- HTTP via `lua-resty-http`; handlers wrap logic in `pcall()` and render error pages on failure.
