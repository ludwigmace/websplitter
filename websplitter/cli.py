import argparse
import sys
from pathlib import Path

from .capture import MAX_ASSET_BYTES, CaptureError
from .content_skills import generate_content_skill
from .crawl import crawl_site
from .model import OpenCodeModel
from .proposals import approve_site_proposals, generate_site_proposals, read_site_proposals
from .summaries import PROCESSING_NOTICE, generate_page_summaries


def build_parser():
    parser = argparse.ArgumentParser(prog="websplitter")
    commands = parser.add_subparsers(dest="command", required=True)
    capture = commands.add_parser("capture", help="create a bounded Crawl Snapshot")
    capture.add_argument("seed_url")
    capture.add_argument("--output", required=True, help="directory for the Crawl Snapshot")
    capture.add_argument(
        "--boundary",
        help="site boundary (defaults to the seed origin)",
    )
    capture.add_argument(
        "--allow-private",
        action="store_true",
        help="explicitly allow private/loopback hosts (for trusted local testing only)",
    )
    capture.add_argument(
        "--max-pages", type=int, default=20, help="maximum number of pages to capture"
    )
    capture.add_argument(
        "--max-depth", type=int, default=2, help="maximum link depth from the seed"
    )
    capture.add_argument("--max-seconds", type=float, default=60, help="maximum crawl duration")
    capture.add_argument(
        "--max-asset-bytes",
        type=int,
        default=MAX_ASSET_BYTES,
        help="maximum bytes per Asset",
    )
    summarize = commands.add_parser(
        "summarize", help="generate evidence-based Page Summaries for a Crawl Snapshot"
    )
    summarize.add_argument("snapshot", help="directory containing a Crawl Snapshot")
    propose = commands.add_parser(
        "propose", help="generate evidence-based Site Proposals from Page Summaries"
    )
    propose.add_argument("snapshot", help="directory containing a Crawl Snapshot")
    review = commands.add_parser(
        "review", help="inspect and edit the human-readable Site Proposal artifact"
    )
    review.add_argument("snapshot", help="directory containing a Crawl Snapshot")
    approve = commands.add_parser(
        "approve", help="approve selected Site Proposals and leave others unapproved"
    )
    approve.add_argument("snapshot", help="directory containing a Crawl Snapshot")
    approve.add_argument("proposal_ids", nargs="+", help="IDs of Site Proposals to approve")
    skill = commands.add_parser(
        "skill", help="generate a Content Skill for an approved Site Proposal"
    )
    skill.add_argument("snapshot", help="directory containing a Crawl Snapshot")
    skill.add_argument("proposal_id", help="ID of the approved Site Proposal")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.command == "capture":
        try:
            path = crawl_site(
                args.seed_url,
                args.output,
                boundary=args.boundary,
                allow_private=args.allow_private,
                max_pages=args.max_pages,
                max_depth=args.max_depth,
                max_seconds=args.max_seconds,
                max_asset_bytes=args.max_asset_bytes,
            )
        except CaptureError as error:
            print(f"Capture failed: {error}", file=sys.stderr)
            return 1
        print(f"Crawl Snapshot saved to {path}")
        return 0
    if args.command == "summarize":
        print(PROCESSING_NOTICE)
        try:
            path = generate_page_summaries(
                args.snapshot,
                OpenCodeModel(),
                provider="OpenCode configured model provider",
            )
        except (OSError, ValueError, RuntimeError) as error:
            print(f"Page Summary generation failed: {error}", file=sys.stderr)
            return 1
        print(f"Page Summaries saved to {path}")
        return 0
    if args.command == "propose":
        print(PROCESSING_NOTICE)
        try:
            path = generate_site_proposals(
                args.snapshot,
                OpenCodeModel(title="Generate evidence-based Site Proposals"),
                provider="OpenCode configured model provider",
            )
        except (OSError, TypeError, ValueError, RuntimeError) as error:
            print(f"Site Proposal generation failed: {error}", file=sys.stderr)
            return 1
        print(f"Site Proposals saved to {path}")
        return 0
    if args.command == "review":
        try:
            data = read_site_proposals(args.snapshot)
        except (OSError, TypeError, ValueError) as error:
            print(f"Site Proposal review failed: {error}", file=sys.stderr)
            return 1
        artifact = Path(args.snapshot) / "site-proposals.json"
        print(f"Site Proposal review: {artifact}")
        print("Edit this human-readable JSON artifact directly; approve selected IDs when ready.")
        for proposal in data["proposals"]:
            approval = proposal.get("approval")
            status = (
                approval.get("status", "unapproved")
                if isinstance(approval, dict)
                else "unapproved"
            )
            print(
                f"{proposal.get('id', '(missing id)')} — "
                f"{proposal.get('name', '(unnamed)')} [{status}]"
            )
            lens = proposal.get("organizing_lens")
            if isinstance(lens, dict):
                print(
                    f"  Organizing lens: {lens.get('kind', '(unspecified)')} — "
                    f"{lens.get('description', '(no description)')}"
                )
            for field in ("purpose", "audience", "rationale", "tradeoffs"):
                claim = proposal.get(field)
                if isinstance(claim, dict) and isinstance(claim.get("text"), str):
                    print(f"  {field.title()}: {claim['text']}")
            pages = proposal.get("pages")
            if isinstance(pages, list):
                members = [
                    page.get("clean_page") for page in pages if isinstance(page, dict)
                ]
                member_paths = ", ".join(
                    path for path in members if isinstance(path, str)
                )
                print(f"  Pages: {member_paths}")
            navigation = proposal.get("navigation")
            if isinstance(navigation, list):
                for section in navigation:
                    if not isinstance(section, dict):
                        continue
                    destinations = section.get("pages")
                    paths = (
                        ", ".join(path for path in destinations if isinstance(path, str))
                        if isinstance(destinations, list)
                        else ""
                    )
                    print(f"  Navigation: {section.get('label', '(unnamed)')} → {paths}")
        issues = data.get("issues")
        if isinstance(issues, list) and issues:
            print("Inspection notes:")
            for issue in issues:
                print(f"  - {issue}")
        unplaced = data.get("unplaced_pages")
        if isinstance(unplaced, list) and unplaced:
            print(f"Unplaced pages: {len(unplaced)} (see {artifact})")
        return 0
    if args.command == "approve":
        try:
            artifact = approve_site_proposals(args.snapshot, args.proposal_ids)
        except (OSError, TypeError, ValueError) as error:
            print(f"Site Proposal approval failed: {error}", file=sys.stderr)
            return 1
        data = read_site_proposals(args.snapshot)
        for proposal in data["proposals"]:
            status = proposal["approval"]["status"]
            label = "Approved" if status == "approved" else "Unapproved"
            print(f"{label} Site Proposal: {proposal['id']}")
        print(f"Approval decisions saved to {artifact}")
        return 0
    if args.command == "skill":
        print(PROCESSING_NOTICE)
        try:
            path = generate_content_skill(
                args.snapshot,
                args.proposal_id,
                OpenCodeModel(title="Generate evidence-based Content Skill"),
            )
        except (OSError, TypeError, ValueError, RuntimeError) as error:
            print(f"Content Skill generation failed: {error}", file=sys.stderr)
            return 1
        print(f"Content Skill saved to {path}")
        return 0
    return 2
