# openreview-tools

Small command-line tools for automating OpenReview chores. Currently includes:

- **`transfer_expertise.py`** — transfers your Expertise Selection (paper
  exclusion) choices from one OpenReview venue to another, or unions
  exclusions across every venue you've configured. See the script's
  docstring (`uv run transfer_expertise.py --help`) for usage.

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
   OpenReview has no self-service API key, so this is your normal login
   email + password. `.env` is gitignored and only read locally — never
   commit it.
3. Run a tool, e.g.:
   ```bash
   uv run transfer_expertise.py --dry-run
   ```

## License

MIT — see [LICENSE](LICENSE).
