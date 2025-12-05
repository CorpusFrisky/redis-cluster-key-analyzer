"""Command-line interface for the Redis key analyzer."""

import argparse
import sys
from pathlib import Path

from .analyzer import CodebaseAnalyzer
from .output import get_formatter
from .recommender import MigrationGenerator


def main():
    parser = argparse.ArgumentParser(
        description="Analyze Redis key patterns for cluster compatibility",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s ./myapp
  %(prog)s ./myapp --output report.yaml --format yaml
  %(prog)s ./myapp --generate-migration --migration-output migrate.py
  %(prog)s ./myapp/services/*.py --verbose
        """,
    )

    parser.add_argument(
        "path",
        type=Path,
        help="Path to the codebase to analyze (file or directory)",
    )

    parser.add_argument(
        "--output", "-o",
        type=Path,
        help="Output file path (default: stdout)",
    )

    parser.add_argument(
        "--format", "-f",
        choices=["text", "yaml", "json"],
        default="text",
        help="Output format (default: text)",
    )

    parser.add_argument(
        "--generate-migration",
        action="store_true",
        help="Generate migration script",
    )

    parser.add_argument(
        "--migration-output",
        type=Path,
        help="Migration script output path (default: migration.py)",
    )

    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Verbose output",
    )

    args = parser.parse_args()

    # Validate path
    if not args.path.exists():
        print(f"Error: Path does not exist: {args.path}", file=sys.stderr)
        sys.exit(1)

    # Determine root path
    if args.path.is_file():
        root_path = args.path.parent
        file_patterns = [args.path.name]
    else:
        root_path = args.path
        file_patterns = ["**/*.py"]

    # Run analysis
    if args.verbose:
        print(f"Analyzing {root_path}...", file=sys.stderr)

    analyzer = CodebaseAnalyzer(root_path)
    analyzer.scan(file_patterns)

    if args.verbose:
        print(f"Found {len(analyzer.operations)} Redis operations", file=sys.stderr)

    result = analyzer.analyze()

    # Format output
    formatter = get_formatter(args.format)
    output = formatter.format(result)

    # Write output
    if args.output:
        args.output.write_text(output)
        if args.verbose:
            print(f"Report written to {args.output}", file=sys.stderr)
    else:
        print(output)

    # Generate migration script if requested
    if args.generate_migration and result.recommendations:
        generator = MigrationGenerator()
        script = generator.generate_script(result.recommendations)

        migration_path = args.migration_output or Path("migration.py")
        migration_path.write_text(script)
        print(f"Migration script written to {migration_path}", file=sys.stderr)

    # Return non-zero if issues found
    if result.issues:
        sys.exit(1)


if __name__ == "__main__":
    main()
