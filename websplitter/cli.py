import argparse
import sys
from pathlib import Path

from .capture import MAX_ASSET_BYTES, CaptureError
from .content_skills import generate_content_skill
from .crawl import crawl_site
from .model import OpenCodeModel
from .proposals import approve_site_proposals, generate_site_proposals, read_site_proposals
from .skill_tests import (
    approve_content_skill,
    propose_skill_tests,
    read_content_skill_tests,
    run_skill_tests,
)
from .summaries import PROCESSING_NOTICE, generate_page_summaries


def build_parser():
    parser = argparse.ArgumentParser(prog="websplitter")
    commands = parser.add_subparsers(dest="command", required=True)
    capture = commands.add_parser("capture", help="create a bounded Crawl Snapshot")
    capture.add_argument("seed_urls", nargs="+")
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
    propose.add_argument(
        "--max-subsites",
        type=int,
        default=6,
        help="maximum number of coordinated Proposed Subsites to generate (default: 6)",
    )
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
    skill_tests = commands.add_parser(
        "skill-tests", help="propose editable, source-grounded tests for a Content Skill"
    )
    skill_tests.add_argument("snapshot", help="directory containing a Crawl Snapshot")
    skill_tests.add_argument("proposal_id", help="ID of the approved Site Proposal")
    skill_test = commands.add_parser(
        "skill-test", help="run reviewed Skill Test cases and save a result report"
    )
    skill_test.add_argument("snapshot", help="directory containing a Crawl Snapshot")
    skill_test.add_argument("proposal_id", help="ID of the approved Site Proposal")
    skill_approve = commands.add_parser(
        "skill-approve", help="approve a tested Content Skill"
    )
    skill_approve.add_argument("snapshot", help="directory containing a Crawl Snapshot")
    skill_approve.add_argument("proposal_id", help="ID of the Content Skill to approve")
    skill_approve.add_argument(
        "--accept-failures",
        action="store_true",
        help="explicitly accept Skill Test failures",
    )
    skill_approve.add_argument(
        "--limitations",
        help="known limitations recorded when accepting failed Skill Tests",
    )
    skill_review = commands.add_parser(
        "skill-review", help="inspect Skill Test results and Content Skill approval state"
    )
    skill_review.add_argument("snapshot", help="directory containing a Crawl Snapshot")
    skill_review.add_argument("proposal_id", help="ID of the Content Skill to review")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.command == "capture":
        try:
            path = crawl_site(
                args.seed_urls,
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
                max_subsites=args.max_subsites,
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
        if data.get("artifact_status") == "stale":
            print("Site Proposals: stale (upstream artifacts changed; regenerate before approval)")
        else:
            print("Site Proposals: current")
        print("Edit this human-readable JSON artifact directly; approve selected IDs when ready.")
        for proposal in data["proposals"]:
            approval = proposal.get("approval")
            status = (
                approval.get("status", "unapproved")
                if isinstance(approval, dict)
                else "unapproved"
            )
            if data.get("artifact_status") == "stale":
                status = "stale"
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
    if args.command == "skill-tests":
        print(PROCESSING_NOTICE)
        try:
            path = propose_skill_tests(
                args.snapshot,
                args.proposal_id,
                OpenCodeModel(title="Propose source-grounded Content Skill Tests"),
            )
        except (OSError, TypeError, ValueError, RuntimeError) as error:
            print(f"Skill Test proposal failed: {error}", file=sys.stderr)
            return 1
        print(f"Review and edit Skill Test cases before running them: {path}")
        return 0
    if args.command == "skill-test":
        print(PROCESSING_NOTICE)
        try:
            execution = run_skill_tests(
                args.snapshot,
                args.proposal_id,
                OpenCodeModel(title="Run Content Skill Test case"),
            )
        except (OSError, TypeError, ValueError, RuntimeError) as error:
            print(f"Skill Test execution failed: {error}", file=sys.stderr)
            return 1
        for case in execution["cases"]:
            print(f"{case['status'].title()} Skill Test: {case['id']} [{case['category']}]")
            for finding in case["findings"]:
                print(f"  - {finding}")
        print(
            f"Skill Test results: {execution['passed']} passed, {execution['failed']} failed."
        )
        return 0
    if args.command == "skill-approve":
        try:
            artifact, approval = approve_content_skill(
                args.snapshot,
                args.proposal_id,
                accept_failures=args.accept_failures,
                limitations=args.limitations,
            )
        except (OSError, TypeError, ValueError) as error:
            print(f"Content Skill approval failed: {error}", file=sys.stderr)
            return 1
        if approval["status"] == "approved_with_accepted_failures":
            print(f"Content Skill approved with accepted failures: {args.proposal_id}")
        else:
            print(f"Content Skill approved: {args.proposal_id}")
        print(f"Skill Test approval saved to {artifact}")
        return 0
    if args.command == "skill-review":
        try:
            data = read_content_skill_tests(args.snapshot, args.proposal_id)
        except (OSError, TypeError, ValueError) as error:
            print(f"Content Skill review failed: {error}", file=sys.stderr)
            return 1
        approval = data.get("approval")
        status = (
            approval.get("status", "unapproved")
            if isinstance(approval, dict)
            else "unapproved"
        )
        approval_label = f"Content Skill approval: {status}"
        if data.get("skill_status") == "stale":
            approval_label += " (Content Skill is stale; regenerate and rerun Skill Tests)"
        if not data.get("execution_current", False):
            approval_label += " (Skill Tests are stale; rerun before approval)"
        print(approval_label)
        skill_execution = data.get("execution")
        if not isinstance(skill_execution, dict):
            print("Skill Tests have not been run.")
            return 0
        print(
            f"Skill Test results: {skill_execution.get('passed', 0)} passed, "
            f"{skill_execution.get('failed', 0)} failed."
        )
        cases = skill_execution.get("cases")
        if isinstance(cases, list):
            for case in cases:
                if not isinstance(case, dict):
                    continue
                print(
                    f"{case.get('id', '(missing id)')} "
                    f"[{case.get('status', 'unknown')}] "
                    f"(category: {case.get('category', '(unknown category)')})"
                )
                for finding in case.get("findings", []):
                    print(f"  - {finding}")
        if isinstance(approval, dict):
            acceptance = approval.get("failure_acceptance")
            if isinstance(acceptance, dict):
                print(f"Accepted limitations: {acceptance.get('limitations', '')}")
        return 0
    return 2
