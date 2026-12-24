"""Pull OpenReview reviews, meta-reviews, decisions, and rebuttals for papers
authored by a single OpenReview profile, saving them idempotently into a local
gitignored directory.

Security & scope guarantees:
- Strictly read-only (zero write/post/edit API calls).
- Strictly author-scoped: queries ONLY submissions where the target author's
  profile ID appears in ``content.authorids`` (verified again before fetching
  replies). It NEVER queries reviewer, area-chair, or program-committee
  assignments, so confidential manuscripts you reviewed or handled for other
  authors are never accessed.
- Output directories are created ``chmod 700`` and files ``chmod 600``.

Credentials are read from ``.env`` (or ``--env-file``) or environment variables
``OPENREVIEW_USERNAME`` / ``OPENREVIEW_PASSWORD`` (or prompted interactively).
Pass ``--public-only --author-id ~First_Last1`` to pull public venues only
without signing in.

Examples:
    # Preview authored submissions without writing anything
    uv run pull_my_paper_reviews.py --dry-run

    # Pull all authored forums (API v2 + v1) idempotently into ./reviews_cache
    uv run pull_my_paper_reviews.py

    # Reuse an existing .env file and write into a custom gitignored directory
    uv run pull_my_paper_reviews.py \\
        --env-file /path/to/.env \\
        --out /path/to/local/openreview_reviews

    # Public venues only (unauthenticated)
    uv run pull_my_paper_reviews.py --public-only --author-id ~Nathan_Jacobs1
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import openreview
from dotenv import load_dotenv
from openreview.api import OpenReviewClient

API_V2_URL = "https://api2.openreview.net"
API_V1_URL = "https://api.openreview.net"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--author-id",
        help="Target OpenReview tilde ID, e.g. ~Nathan_Jacobs1 (auto-detected from authenticated profile if omitted)",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Optional path to .env containing OPENREVIEW_USERNAME / OPENREVIEW_PASSWORD (defaults to ./.env)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("reviews_cache"),
        help="Output directory for per-forum JSON files and index.json (default: ./reviews_cache)",
    )
    parser.add_argument(
        "--public-only",
        action="store_true",
        help="Query public venues unauthenticated (requires --author-id; skips non-public venues like CVPR/ICCV/ECCV)",
    )
    parser.add_argument(
        "--no-v1",
        action="store_true",
        help="Skip legacy OpenReview API v1 (api.openreview.net)",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Re-fetch forums already present in --out (default skips existing files for idempotency)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List matched authored submissions without fetching replies or writing files",
    )
    args = parser.parse_args()
    if args.public_only and not args.author_id:
        parser.error("--public-only requires --author-id (e.g. --author-id ~Nathan_Jacobs1)")
    return args


def _unwrap_value(val: Any) -> Any:
    """Normalize OpenReview API v2 ``{'value': x}`` dicts and API v1 raw values."""
    if isinstance(val, dict) and set(val.keys()) == {"value"}:
        return val["value"]
    return val


def _unwrap_content(content: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(content, dict):
        return {}
    return {k: _unwrap_value(v) for k, v in content.items()}


def _note_invitations(note: Any) -> list[str]:
    invs = getattr(note, "invitations", None)
    if invs:
        return list(invs)
    inv = getattr(note, "invitation", None)
    return [inv] if inv else []


def _classify_reply(invitations: list[str], content: dict[str, Any]) -> str:
    joined = " ".join(invitations).lower()
    if "meta_review" in joined or "metareview" in joined or "meta-review" in joined:
        return "meta_review"
    if "decision" in joined or "acceptance" in joined:
        return "decision"
    if "official_review" in joined or re.search(r"/-/review\b", joined):
        return "review"
    if "rebuttal" in joined or "author_response" in joined:
        return "rebuttal"
    if "ethics_review" in joined:
        return "ethics_review"
    if "official_comment" in joined or "comment" in joined:
        return "comment"
    # Fallback based on common review keys
    if any(k in content for k in ("rating", "soundness", "weaknesses", "strengths", "review")):
        return "review"
    if "metareview" in content or "meta_review" in content:
        return "meta_review"
    if "decision" in content:
        return "decision"
    return "other"


def _extract_year(note: Any, content: dict[str, Any], venue_str: str) -> int | None:
    m = re.search(r"\b(20\d{2})\b", venue_str or "")
    if m:
        return int(m.group(1))
    ts = getattr(note, "cdate", None) or getattr(note, "tcdate", None)
    if isinstance(ts, (int, float)) and ts > 0:
        return datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc).year
    return None


def _serialize_note(note: Any) -> dict[str, Any]:
    content = _unwrap_content(getattr(note, "content", None))
    invitations = _note_invitations(note)
    return {
        "id": getattr(note, "id", None),
        "forum": getattr(note, "forum", None),
        "replyto": getattr(note, "replyto", None),
        "invitations": invitations,
        "signatures": list(getattr(note, "signatures", None) or []),
        "cdate": getattr(note, "cdate", None),
        "mdate": getattr(note, "mdate", None),
        "tcdate": getattr(note, "tcdate", None),
        "tmdate": getattr(note, "tmdate", None),
        "content": content,
    }


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, sort_keys=True, ensure_ascii=False)
        f.write("\n")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def _get_clients(args: argparse.Namespace) -> tuple[OpenReviewClient, openreview.Client | None, str]:
    if args.public_only:
        v2 = OpenReviewClient(baseurl=API_V2_URL)
        v1 = None if args.no_v1 else openreview.Client(baseurl=API_V1_URL)
        return v2, v1, args.author_id

    if args.env_file is not None:
        if not args.env_file.exists():
            raise SystemExit(f"Error: --env-file not found: {args.env_file}")
        load_dotenv(dotenv_path=args.env_file)
    else:
        load_dotenv()

    username = os.environ.get("OPENREVIEW_USERNAME") or input("OpenReview username/email: ")
    password = os.environ.get("OPENREVIEW_PASSWORD") or getpass.getpass("OpenReview password: ")

    v2 = OpenReviewClient(baseurl=API_V2_URL, username=username, password=password)
    v1 = None
    if not args.no_v1:
        try:
            v1 = openreview.Client(baseurl=API_V1_URL, token=v2.token)
        except openreview.OpenReviewException as exc:
            print(f"[warn] API v1 client skipped ({exc}); continuing with API v2 only.")

    author_id = args.author_id or v2.profile.id
    return v2, v1, author_id


def _collect_author_aliases(v2: OpenReviewClient, author_id: str) -> set[str]:
    """Return canonical tilde ID + known profile aliases for strict author verification."""
    aliases = {author_id}
    profile = None
    if getattr(v2, "profile", None) is not None and getattr(v2.profile, "id", None) == author_id:
        profile = v2.profile
    else:
        try:
            profile = v2.get_profile(email_or_id=author_id)
        except openreview.OpenReviewException:
            profile = None
    if profile is not None:
        if getattr(profile, "id", None):
            aliases.add(profile.id)
        for name_entry in (profile.content or {}).get("names", []):
            uname = name_entry.get("username")
            if uname:
                aliases.add(uname)
        for email in (profile.content or {}).get("emails", []):
            if email:
                aliases.add(email.lower())
    return aliases


def _is_authored_by(content: dict[str, Any], aliases: set[str]) -> bool:
    authorids = content.get("authorids") or []
    if not isinstance(authorids, list):
        return False
    lower_aliases = {a.lower() for a in aliases}
    return any(isinstance(a, str) and (a in aliases or a.lower() in lower_aliases) for a in authorids)


def _fetch_authored_submissions(
    client: Any,
    api_version: str,
    author_id: str,
    aliases: set[str],
) -> list[tuple[str, Any]]:
    """Fetch top-level submissions strictly matching content.authorids."""
    try:
        notes = client.get_all_notes(content={"authorids": author_id})
    except openreview.OpenReviewException as exc:
        print(f"[warn] API {api_version} author submission query failed: {exc}")
        return []

    out: list[tuple[str, Any]] = []
    for n in notes:
        # Top-level submissions only (skip replies/comments)
        if getattr(n, "id", None) != getattr(n, "forum", None):
            continue
        content = _unwrap_content(getattr(n, "content", None))
        if not _is_authored_by(content, aliases):
            continue
        out.append((api_version, n))
    return out


def _build_forum_bundle(
    client: Any,
    api_version: str,
    submission: Any,
) -> dict[str, Any]:
    forum_id = submission.id
    sub_dict = _serialize_note(submission)
    sub_content = sub_dict["content"]
    venue = str(
        sub_content.get("venue")
        or sub_content.get("venueid")
        or getattr(submission, "domain", "")
        or (sub_dict["invitations"][0] if sub_dict["invitations"] else "")
    )
    year = _extract_year(submission, sub_content, venue)

    replies = client.get_all_notes(forum=forum_id)
    buckets: dict[str, list[dict[str, Any]]] = {
        "reviews": [],
        "meta_reviews": [],
        "decisions": [],
        "rebuttals": [],
        "comments": [],
        "ethics_reviews": [],
        "other": [],
    }
    key_map = {
        "review": "reviews",
        "meta_review": "meta_reviews",
        "decision": "decisions",
        "rebuttal": "rebuttals",
        "comment": "comments",
        "ethics_review": "ethics_reviews",
        "other": "other",
    }

    for r in replies:
        if getattr(r, "id", None) == forum_id:
            continue
        r_dict = _serialize_note(r)
        kind = _classify_reply(r_dict["invitations"], r_dict["content"])
        r_dict["kind"] = kind
        buckets[key_map[kind]].append(r_dict)

    for items in buckets.values():
        items.sort(key=lambda x: (x.get("cdate") or 0, x.get("id") or ""))

    return {
        "schema_version": "openreview_authored_reviews_v1",
        "fetched_utc": datetime.now(timezone.utc).isoformat(),
        "api_version": api_version,
        "forum_id": forum_id,
        "title": sub_content.get("title"),
        "venue": venue,
        "year": year,
        "submission": sub_dict,
        **buckets,
    }


def main() -> None:
    args = parse_args()
    v2, v1, author_id = _get_clients(args)
    aliases = _collect_author_aliases(v2, author_id)

    print(f"Author scope: {author_id} (strictly content.authorids, read-only)")
    submissions_by_forum: dict[str, tuple[str, Any, Any]] = {}

    for api_ver, note in _fetch_authored_submissions(v2, "v2", author_id, aliases):
        submissions_by_forum[note.id] = (api_ver, v2, note)

    if v1 is not None:
        for api_ver, note in _fetch_authored_submissions(v1, "v1", author_id, aliases):
            if note.id not in submissions_by_forum:
                submissions_by_forum[note.id] = (api_ver, v1, note)

    ordered = sorted(
        submissions_by_forum.values(),
        key=lambda item: (getattr(item[2], "cdate", None) or 0, item[2].id),
        reverse=True,
    )
    print(f"Found {len(ordered)} authored submission(s) across OpenReview.")

    if args.dry_run:
        for api_ver, _, note in ordered:
            content = _unwrap_content(getattr(note, "content", None))
            venue = content.get("venue") or content.get("venueid") or getattr(note, "domain", "")
            print(f"  [{api_ver}] {note.id} | {venue} | {content.get('title')}")
        return

    out_dir: Path = args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o700)

    fetched = 0
    skipped = 0
    index_rows: list[dict[str, Any]] = []

    for api_ver, client, note in ordered:
        forum_path = out_dir / f"{note.id}.json"
        if forum_path.exists() and not args.refresh:
            with open(forum_path, "r", encoding="utf-8") as f:
                bundle = json.load(f)
            skipped += 1
        else:
            bundle = _build_forum_bundle(client, api_ver, note)
            _atomic_write_json(forum_path, bundle)
            fetched += 1

        index_rows.append(
            {
                "forum_id": bundle["forum_id"],
                "api_version": bundle["api_version"],
                "year": bundle.get("year"),
                "venue": bundle.get("venue"),
                "title": bundle.get("title"),
                "n_reviews": len(bundle.get("reviews", [])),
                "n_meta_reviews": len(bundle.get("meta_reviews", [])),
                "n_decisions": len(bundle.get("decisions", [])),
                "n_rebuttals": len(bundle.get("rebuttals", [])),
                "n_comments": len(bundle.get("comments", [])),
                "fetched_utc": bundle.get("fetched_utc"),
                "file": forum_path.name,
            }
        )

    index_payload = {
        "schema_version": "openreview_authored_reviews_index_v1",
        "updated_utc": datetime.now(timezone.utc).isoformat(),
        "author_id": author_id,
        "public_only": args.public_only,
        "total_forums": len(index_rows),
        "forums": index_rows,
    }
    _atomic_write_json(out_dir / "index.json", index_payload)
    print(
        f"Done: {fetched} fetched, {skipped} skipped (cached), "
        f"{len(index_rows)} total -> {out_dir.resolve()} (chmod 700/600)"
    )


if __name__ == "__main__":
    main()
