"""Allow ``python -m codebase_explainer <repo>``."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
