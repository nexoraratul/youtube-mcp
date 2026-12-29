# Contributing

Thanks for helping improve YouTube MCP!

## Development setup

```bash
git clone https://github.com/nexoraratul/youtube-mcp.git
cd youtube-mcp
uv sync --extra dev
uv run pytest
uv run ruff check .
```

## Guidelines

- Keep changes focused; one feature or fix per pull request.
- Add or update tests for behavior changes — the suite must stay green.
- Never commit secrets, tokens, `client_secret*.json`, or `.env` files.
- Match the existing code style (Ruff, line length 100, Python 3.11+).
- Update the README tool table when adding or removing tools.

## Reporting bugs

Open an issue with: what you did, what you expected, what happened, and your deployment type (Vercel hosted or local stdio). Never paste API keys or tokens into an issue.
