# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Is

A Lua-based news aggregator running on nginx with lua-nginx-module. It aggregates Google News, NPR, BBC, and Hacker News feeds and renders minimal, retro-compatible HTML (designed for vintage computers and slow connections). Originally "68k.news" by Action Retro, rebranded as ruby.news.

## Running Locally

```bash
# Pull the published image, start nginx + the readability sidecar, then open http://localhost:8080/news
docker compose pull
docker compose up

# Use another host port
WEB_PORT=3000 docker compose up

# Stop
docker compose down
```

`compose.yaml` runs `ghcr.io/madeddie/ruby-news:latest` (published from main) twice, like production: `web` (nginx, the image's default command) and `readability` (`python3 /app/readability_service.py`). `web` reaches the sidecar through `READABILITY_URL=http://readability:5000`. No secrets are needed. `NYT_S_COOKIE` is optional: see the readability sidecar note below.

To try local changes with compose, build over that tag first: `docker build -t ghcr.io/madeddie/ruby-news:latest .`, then `docker compose up`. Run `docker compose pull` afterwards to go back to the published image.

A plain `docker run -p 8080:80 ghcr.io/madeddie/ruby-news:latest` starts only nginx, so feeds work but article extraction fails.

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

**Readability sidecar:** `readability_service.py` — a plain Python HTTP server using `readability-lxml`. For `nytimes.com` URLs it sends the same desktop Chrome headers as kiosque (github.com/madeddie/kiosque), plus `Cookie: NYT-S=<value>` when the `NYT_S_COOKIE` env var is set (copy the NYT-S cookie from a logged-in browser). The cookie is dropped if a redirect leaves nytimes.com and is never logged; startup logs only whether it is set. Other sites get the old short user-agent.

**Deployment:** `entrypoint.sh` injects the system DNS resolver IP into `nginx.conf.docker` at container startup, then starts nginx. GitHub Actions builds and pushes the Docker image to `ghcr.io` and deploys to a Porter.dev Kubernetes cluster on pushes to main.

## Lua Conventions

- Modules return a `_M` table; functions are `_M.function_name()`.
- Functions return a status table: `{ status = true/false, ... }` — no exceptions.
- HTML is built by appending to a Lua table and joining with `table.concat(out)` at the end.
- Uses `dkjson` (pure Lua) instead of `cjson` for LuaJIT compatibility.
- HTTP via `lua-resty-http`; handlers wrap logic in `pcall()` and render error pages on failure.
