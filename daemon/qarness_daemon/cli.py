"""Command-line entry point for qarness-runner."""

import argparse
from importlib.metadata import version


def main() -> None:
    parser = argparse.ArgumentParser(prog="qarness-runner", description="qarness runner.")
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {version('qarness-runner')}",
    )
    parser.parse_args()
