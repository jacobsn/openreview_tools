# openreview-tools

Small command-line tools for automating OpenReview chores. Currently includes:

- **`transfer_expertise.py`** — transfers your Expertise Selection (paper
  exclusion) choices from one OpenReview venue to another, or unions
  exclusions across every venue you've configured. See the script's
  docstring (`uv run transfer_expertise.py --help`) for usage.

More tools may be added here over time as separate scripts.

## Setup

```bash
cp .env.example .env   # fill in your OpenReview email + password
uv run transfer_expertise.py --dry-run
```

## License

MIT — see [LICENSE](LICENSE).
