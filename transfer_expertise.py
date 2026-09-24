"""Transfer an Expertise Selection (paper exclusion) configuration from one
OpenReview venue to another for a single reviewer/AC profile.

Based on:
https://docs.openreview.net/getting-started/frequently-asked-questions/can-i-automatically-transfer-my-expertise-selection-to-another-venue

Credentials are read from a `.env` file (see .env.example) or environment
variables: OPENREVIEW_USERNAME / OPENREVIEW_PASSWORD. OpenReview has no
self-service API key, so this is email + password (whatever isn't set in
the environment will be prompted for interactively).

By default the script auto-detects your profile and finds all venues where
you have an Expertise Selection task, then lets you pick the source and
destination interactively:

    uv run transfer_expertise.py

The source picker also offers "All previous venues", which unions the
excluded papers across every detected venue (deduplicated) before posting
to the destination. Pass --from-all to select that non-interactively.

Add --dry-run to preview the edges that would be created without posting
them. If auto-detection doesn't find the right venue/group (e.g. unusual
group naming), you can specify it directly, skipping the lookup:

    uv run transfer_expertise.py \
        --from-venue "ICML.cc/2025/Conference/Reviewers" \
        --to-venue "NeurIPS.cc/2025/Conference/Reviewers"
"""

import argparse
import getpass
import os
import re
import sys

import openreview
from dotenv import load_dotenv
from openreview.api import OpenReviewClient

ROLE_GROUP_SUFFIXES = ("/Reviewers", "/Area_Chairs", "/Senior_Area_Chairs", "/Program_Committee")
# Per-submission assignment groups (e.g. ".../Submission862/Reviewers") also end
# with a role suffix, but aren't venue-level expertise selection groups.
PER_SUBMISSION_SEGMENT = re.compile(r"/(Submission|Paper)\d+/")
INVITATION_BATCH_SIZE = 50


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile-id", help="Your OpenReview tilde ID, e.g. ~First_Last1 (auto-detected if omitted)")
    parser.add_argument("--from-venue", help="Source role-group id, e.g. ICML.cc/2025/Conference/Reviewers (skips interactive lookup)")
    parser.add_argument("--from-all", action="store_true", help="Union exclusions from every detected venue instead of one source (skips interactive source lookup)")
    parser.add_argument("--to-venue", help="Destination role-group id, e.g. NeurIPS.cc/2025/Conference/Reviewers (skips interactive lookup)")
    parser.add_argument("--dry-run", action="store_true", help="List edges that would be transferred, but don't post them")
    args = parser.parse_args()
    if args.from_venue and args.from_all:
        parser.error("--from-venue and --from-all are mutually exclusive")
    return args


def get_client():
    load_dotenv()

    username = os.environ.get("OPENREVIEW_USERNAME") or input("OpenReview username/email: ")
    password = os.environ.get("OPENREVIEW_PASSWORD") or getpass.getpass("OpenReview password: ")
    return OpenReviewClient(baseurl="https://api2.openreview.net", username=username, password=password)


def find_expertise_groups(client, profile_id):
    """Find venue role-groups (Reviewers/Area_Chairs/...) this profile belongs
    to that have an Expertise Selection task, past or present."""
    groups = client.get_all_groups(member=profile_id)
    candidates = [
        g.id
        for g in groups
        if g.id.endswith(ROLE_GROUP_SUFFIXES) and not PER_SUBMISSION_SEGMENT.search(g.id)
    ]
    if not candidates:
        return []

    invitation_ids = [f"{group_id}/-/Expertise_Selection" for group_id in candidates]
    found_ids = set()
    for i in range(0, len(invitation_ids), INVITATION_BATCH_SIZE):
        batch = invitation_ids[i : i + INVITATION_BATCH_SIZE]
        ids_param = ",".join(batch)
        # The invitation window may have closed even though its exclusion edges
        # are still readable/postable, so check both expired and non-expired.
        for expired in (False, True):
            found_ids.update(inv.id for inv in client.get_invitations(ids=ids_param, expired=expired))

    suffix_len = len("/-/Expertise_Selection")
    return sorted(inv_id[:-suffix_len] for inv_id in found_ids)


def fetch_title(head_id, v2_client, v1_client):
    """Look up a paper's title by note id. Older notes only exist in the v1
    API, so fall back to that client if the v2 lookup 404s."""
    for c in (v2_client, v1_client):
        try:
            note = c.get_note(head_id)
        except openreview.OpenReviewException:
            continue
        title_field = note.content.get("title")
        return title_field.get("value") if isinstance(title_field, dict) else title_field
    return None


def choose_group(groups, label):
    print(f"\n{label}:")
    for i, g in enumerate(groups, 1):
        print(f"  {i}. {g}")
    while True:
        choice = input(f"Select {label.lower()} [1-{len(groups)}]: ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(groups):
            return groups[int(choice) - 1]
        print("Invalid selection, try again.")


ALL_VENUES = object()  # sentinel: union exclusions across every detected venue


def choose_source_group(groups):
    print("\nSource venue (transfer FROM):")
    print("  0. [All previous venues] union of exclusions from every venue below")
    for i, g in enumerate(groups, 1):
        print(f"  {i}. {g}")
    while True:
        choice = input(f"Select source venue [0-{len(groups)}]: ").strip()
        if choice.isdigit() and 0 <= int(choice) <= len(groups):
            index = int(choice)
            return ALL_VENUES if index == 0 else groups[index - 1]
        print("Invalid selection, try again.")


def main():
    args = parse_args()
    client = get_client()

    profile_id = args.profile_id or client.profile.id
    print(f"Using profile: {profile_id}")

    from_group = args.from_venue
    to_group = args.to_venue
    from_all = args.from_all

    groups = None
    if from_all or not from_group or not to_group:
        print("Looking up venues with an Expertise Selection task for this profile...")
        groups = find_expertise_groups(client, profile_id)
        if len(groups) < 2:
            sys.exit(
                "Found fewer than 2 venues with an Expertise Selection task for this profile.\n"
                "Pass --from-venue and --to-venue explicitly, e.g. --from-venue Venue.cc/2025/Conference/Reviewers"
            )

    if from_all:
        source_groups = groups
    elif from_group:
        source_groups = [from_group]
    else:
        selection = choose_source_group(groups)
        if selection is ALL_VENUES:
            from_all = True
            source_groups = groups
        else:
            from_group = selection
            source_groups = [from_group]

    if not to_group:
        remaining = groups if from_all else [g for g in groups if g not in source_groups]
        to_group = choose_group(remaining, "Destination venue (transfer TO)")

    source_groups = [g for g in source_groups if g != to_group]
    to_invitation = f"{to_group}/-/Expertise_Selection"

    edges_by_head = {}
    for src in source_groups:
        from_invitation = f"{src}/-/Expertise_Selection"
        print(f"Fetching exclusion edges from: {from_invitation}")
        for edge in client.get_all_edges(invitation=from_invitation, tail=profile_id):
            edges_by_head[edge.head] = edge

    expertise_edges = list(edges_by_head.values())

    if not expertise_edges:
        print("No expertise selection edges found for this profile on the source venue(s). Nothing to transfer.")
        return

    print(f"Found {len(expertise_edges)} unique excluded paper(s) to transfer to: {to_invitation}")

    if args.dry_run:
        v1_client = openreview.Client(baseurl="https://api.openreview.net", token=client.token)
        for edge in expertise_edges:
            title = fetch_title(edge.head, client, v1_client)
            suffix = f" - {title}" if title else " (title unavailable)"
            print(f"  would exclude head={edge.head}{suffix}")
        print("Dry run only, nothing was posted.")
        return

    confirm = input(f"Post {len(expertise_edges)} exclusion edge(s) to {to_invitation}? [y/N] ")
    if confirm.strip().lower() != "y":
        print("Aborted.")
        sys.exit(1)

    for edge in expertise_edges:
        client.post_edge(
            openreview.api.Edge(
                invitation=to_invitation,
                head=edge.head,
                tail=edge.tail,
                signatures=[profile_id],
                label="Exclude",
            )
        )

    print(f"Transferred {len(expertise_edges)} exclusion edge(s) to {to_invitation}.")


if __name__ == "__main__":
    main()
