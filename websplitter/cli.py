import argparse
import sys

from .capture import CaptureError, capture_page


def build_parser():
    parser = argparse.ArgumentParser(prog="websplitter")
    commands = parser.add_subparsers(dest="command", required=True)
    capture = commands.add_parser("capture", help="capture one public source page")
    capture.add_argument("seed_url")
    capture.add_argument("--output", required=True, help="directory for the Crawl Snapshot")
    capture.add_argument(
        "--boundary",
        help="origin from which linked Assets may be saved (defaults to the seed origin)",
    )
    capture.add_argument(
        "--allow-private",
        action="store_true",
        help="explicitly allow private/loopback hosts (for trusted local testing only)",
    )
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.command == "capture":
        try:
            path = capture_page(
                args.seed_url,
                args.output,
                boundary=args.boundary,
                allow_private=args.allow_private,
            )
        except CaptureError as error:
            print(f"Capture failed: {error}", file=sys.stderr)
            return 1
        print(f"Crawl Snapshot saved to {path}")
        return 0
    return 2
