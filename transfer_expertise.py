"""Transfer an Expertise Selection (paper exclusion) configuration from one
OpenReview venue to another for a single reviewer/AC profile.

Based on:
https://docs.openreview.net/getting-started/frequently-asked-questions/can-i-automatically-transfer-my-expertise-selection-to-another-venue

Credentials are read from a `.env` file (see .env.example) or environment
variables. Supported variables:
    OPENREVIEW_USERNAME / OPENREVIEW_PASSWORD   (email + password login)
    OPENREVIEW_API_KEY                          (used instead of a password)
Any not set in the environment will be prompted for interactively.

By default the script auto-detects your profile and finds all venues where
you have an Expertise Selection task, then lets you pick the source and
destination interactively:

    uv run transfer_expertise.py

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
import sys

import openreview
from dotenv import load_dotenv
from openreview.api import OpenReviewClient

ROLE_GROUP_SUFFIXES = ("/Reviewers", "/Area_Chairs", "/Senior_Area_Chairs", "/Program_Committee")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile-id", help="Your OpenReview tilde ID, e.g. ~First_Last1 (auto-detected if omitted)")
    parser.add_argument("--from-venue", help="Source role-group id, e.g. ICML.cc/2025/Conference/Reviewers (skips interactive lookup)")
    parser.add_argument("--to-venue", help="Destination role-group id, e.g. NeurIPS.cc/2025/Conference/Reviewers (skips interactive lookup)")
    parser.add_argument("--dry-run", action="store_true", help="List edges that would be transferred, but don't post them")
    return parser.parse_args()


def get_client():
    load_dotenv()

    api_key = os.environ.get("OPENREVIEW_API_KEY")
    if api_key:
        return OpenReviewClient(baseurl="https://api2.openreview.net", token=api_key)

    username = os.environ.get("OPENREVIEW_USERNAME") or input("OpenReview username/email: ")
    password = os.environ.get("OPENREVIEW_PASSWORD") or getpass.getpass("OpenReview password: ")
    return OpenReviewClient(baseurl="https://api2.openreview.net", username=username, password=password)


def find_expertise_groups(client, profile_id):
    """Find venue role-groups (Reviewers/Area_Chairs/...) this profile belongs
    to that have an active Expertise Selection task."""
    groups = client.get_groups(member=profile_id)
    candidates = [g.id for g in groups if g.id.endswith(ROLE_GROUP_SUFFIXES)]
    if not candidates:
        return []
    invitation_ids = [f"{group_id}/-/Expertise_Selection" for group_id in candidates]
    invitations = client.get_invitations(ids=",".join(invitation_ids))
    suffix_len = len("/-/Expertise_Selection")
    return sorted(inv.id[:-suffix_len] for inv in invitations)


def choose_group(groups, label):
    print(f"\n{label}:")
    for i, g in enumerate(groups, 1):
        print(f"  {i}. {g}")
    while True:
        choice = input(f"Select {label.lower()} [1-{len(groups)}]: ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(groups):
            return groups[int(choice) - 1]
        print("Invalid selection, try again.")


def main():
    args = parse_args()
    client = get_client()

    profile_id = args.profile_id or client.get_profile().id
    print(f"Using profile: {profile_id}")

    from_group = args.from_venue
    to_group = args.to_venue

    if not from_group or not to_group:
        print("Looking up venues with an Expertise Selection task for this profile...")
        groups = find_expertise_groups(client, profile_id)
        if len(groups) < 2:
            sys.exit(
                "Found fewer than 2 venues with an Expertise Selection task for this profile.\n"
                "Pass --from-venue and --to-venue explicitly, e.g. --from-venue Venue.cc/2025/Conference/Reviewers"
            )
        if not from_group:
            from_group = choose_group(groups, "Source venue (transfer FROM)")
        if not to_group:
            remaining = [g for g in groups if g != from_group]
            to_group = choose_group(remaining, "Destination venue (transfer TO)")

    from_invitation = f"{from_group}/-/Expertise_Selection"
    to_invitation = f"{to_group}/-/Expertise_Selection"

    print(f"Fetching exclusion edges from: {from_invitation}")
    expertise_edges = client.get_all_edges(invitation=from_invitation, tail=profile_id)

    if not expertise_edges:
        print("No expertise selection edges found for this profile on the source venue. Nothing to transfer.")
        return

    print(f"Found {len(expertise_edges)} excluded paper(s) to transfer to: {to_invitation}")

    if args.dry_run:
        for edge in expertise_edges:
            print(f"  would exclude head={edge.head}")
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
