import argparse
import sys

from .capture import MAX_ASSET_BYTES, CaptureError
from .crawl import crawl_site
from .model import OpenCodeModel
from .proposals import generate_site_proposals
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
    return 2
