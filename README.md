# meanwhile

Explore historical events by place and period, and answer one question: what else was happening in the world at that time?

Work in progress. Setup, schema notes and dataset attribution will follow with v0.1.

## Development

Requires Docker, or Python 3.12 with [uv](https://docs.astral.sh/uv/).

```sh
docker compose up --build        # API on http://localhost:8000, PostGIS on 5432
curl localhost:8000/health

uv sync                          # local tooling
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy
```

## License

Code: MIT, see [LICENSE](LICENSE). The data license will be stated separately once the dataset is chosen.
