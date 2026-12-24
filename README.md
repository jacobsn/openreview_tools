# openreview-tools

Small command-line tools for automating OpenReview chores. Currently includes:

- **`transfer_expertise.py`** — transfers your Expertise Selection (paper
  exclusion) choices from one OpenReview venue to another, or unions
  exclusions across every venue you've configured. See the script's
  docstring (`uv run transfer_expertise.py --help`) for usage.
- **`pull_my_paper_reviews.py`** — strictly read-only, author-scoped script
  that idempotently pulls reviews, meta-reviews, decisions, and rebuttals for
  submissions where your profile appears in `content.authorids` (never querying
  reviewer/AC assignments) into a local gitignored directory (`reviews_cache/`
  by default, `chmod 700`/`600`). Supports `--dry-run`, `--env-file`, `--out`,
  `--refresh`, and `--public-only`.

More tools may be added here over time as separate scripts.

## Setup

1. Copy the example env file:
   ```bash
   cp .env.example .env
   ```
2. Edit `.env` and fill in your OpenReview credentials:
   ```
   OPENREVIEW_USERNAME=you@example.com
   OPENREVIEW_PASSWORD=your-password
   ```
   `.env` is gitignored and only read locally — never commit it.
3. Run a tool, e.g.:
   ```bash
   uv run transfer_expertise.py --dry-run
   ```

## License

MIT — see [LICENSE](LICENSE).
