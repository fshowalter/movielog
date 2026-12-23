# Running Tests

```bash
uv run pytest
```

# Linting and Type Checking

```bash
uv run ruff check
uv run ty check
```

## Pre-Pull Request Checklist

**IMPORTANT**: Before creating any pull request, always:

1. **Rebase on main**:

   ```bash
   git pull --rebase origin main
   ```

2. **Run all checks**:

   ```bash
   uv run ruff check
   uv run ruff format --exit-non-zero-on-format
   uv run ty check
   uv run pytest
   ```

3. **Fix any issues** found by the checks before proceeding with the PR
