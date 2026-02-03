#!/usr/bin/env python3
"""mdcheck - Markdown Link & Structure Checker.

Check markdown files for broken internal links, missing images,
heading structure issues, and orphaned assets. All offline — no HTTP requests.
Zero dependencies - Python 3.9+ stdlib only.

Usage:
    python mdcheck.py .                    # Check all markdown files
    python mdcheck.py docs/                # Check specific directory
    python mdcheck.py README.md            # Check single file
    python mdcheck.py . --check            # CI mode: exit 1 on issues
"""

from __future__ import annotations

import argparse
import json as json_mod
import os
import re
import sys
import urllib.parse
from collections import defaultdict
from pathlib import Path

__version__ = "1.0.0"

# ─── Markdown Parsing ───────────────────────────────────────────────────────

# Match markdown links: [text](url) and ![alt](url)
LINK_PATTERN = re.compile(
    r'(!?)\[([^\]]*)\]\(([^)]+)\)'
)
# Match reference-style links: [text][ref] and [ref]
REF_LINK_PATTERN = re.compile(
    r'\[([^\]]+)\]\[([^\]]*)\]'
)
# Match reference definitions: [ref]: url
REF_DEF_PATTERN = re.compile(
    r'^\[([^\]]+)\]:\s+(\S+)', re.MULTILINE
)
# Match headings
HEADING_PATTERN = re.compile(r'^(#{1,6})\s+(.+?)(?:\s+#*\s*)?$', re.MULTILINE)
# Match HTML anchors
ANCHOR_PATTERN = re.compile(r'(?:id|name)\s*=\s*["\']([^"\']+)["\']')

IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp', '.ico', '.bmp', '.tiff'}
MARKDOWN_EXTENSIONS = {'.md', '.markdown', '.mdown', '.mkd'}


def slugify_heading(text: str) -> str:
    """Convert heading text to GitHub-style anchor slug."""
    # Remove markdown formatting
    text = re.sub(r'\*\*([^*]+)\*\*', r'\1', text)  # bold
    text = re.sub(r'\*([^*]+)\*', r'\1', text)       # italic
    text = re.sub(r'`([^`]+)`', r'\1', text)         # code
    text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text)  # links
    text = re.sub(r'!\[([^\]]*)\]\([^)]+\)', r'\1', text)  # images

    # GitHub anchor rules
    slug = text.lower().strip()
    slug = re.sub(r'[^\w\s-]', '', slug)
    slug = re.sub(r'[\s]+', '-', slug)
    slug = slug.strip('-')
    return slug


# ─── File Analysis ───────────────────────────────────────────────────────────

class Finding:
    """A single issue found in a markdown file."""

    def __init__(
        self,
        file: str,
        line: int,
        severity: str,  # error, warning, info
        rule: str,
        message: str,
        context: str = "",
    ):
        self.file = file
        self.line = line
        self.severity = severity
        self.rule = rule
        self.message = message
        self.context = context

    def to_dict(self) -> dict:
        d = {
            'file': self.file,
            'line': self.line,
            'severity': self.severity,
            'rule': self.rule,
            'message': self.message,
        }
        if self.context:
            d['context'] = self.context
        return d


class FileInfo:
    """Analysis results for a markdown file."""

    def __init__(self, path: Path, root: Path):
        self.path = path
        self.rel_path = str(path.relative_to(root))
        self.headings: list[tuple[int, str, str, int]] = []  # (level, text, slug, line)
        self.links: list[dict] = []
        self.images: list[dict] = []
        self.anchors: set[str] = set()
        self.ref_definitions: dict[str, str] = {}
        self.findings: list[Finding] = []


def find_markdown_files(root: str, exclude: list[str] | None = None) -> list[Path]:
    """Find all markdown files."""
    exclude_dirs = {
        '.git', '.hg', '.svn', 'node_modules', '__pycache__',
        '.tox', '.venv', 'venv', 'env', 'build', 'dist',
    }
    exclude_dirs.update(exclude or [])

    files = []
    root_path = Path(root).resolve()

    if root_path.is_file():
        return [root_path]

    for dirpath, dirnames, filenames in os.walk(root_path):
        dirnames[:] = [d for d in dirnames if d not in exclude_dirs]
        for fname in filenames:
            if Path(fname).suffix.lower() in MARKDOWN_EXTENSIONS:
                files.append(Path(dirpath) / fname)

    return sorted(files)


def find_asset_files(root: Path, exclude: list[str] | None = None) -> set[str]:
    """Find all potential asset files (images, etc.)."""
    exclude_dirs = {
        '.git', '.hg', '.svn', 'node_modules', '__pycache__',
        '.tox', '.venv', 'venv', 'env', 'build', 'dist',
    }
    exclude_dirs.update(exclude or [])

    assets = set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in exclude_dirs]
        for fname in filenames:
            fp = Path(dirpath) / fname
            ext = fp.suffix.lower()
            if ext in IMAGE_EXTENSIONS:
                try:
                    rel = str(fp.relative_to(root))
                    assets.add(rel)
                except ValueError:
                    pass

    return assets


def analyze_file(path: Path, root: Path) -> FileInfo:
    """Analyze a single markdown file."""
    info = FileInfo(path, root)

    try:
        text = path.read_text(encoding='utf-8', errors='ignore')
    except OSError:
        info.findings.append(Finding(
            info.rel_path, 0, 'error', 'read-error', 'Could not read file'
        ))
        return info

    lines = text.splitlines()
    in_code_block = False

    for i, line in enumerate(lines, 1):
        # Track code blocks
        if line.strip().startswith('```'):
            in_code_block = not in_code_block
            continue

        if in_code_block:
            continue

        # Headings
        h_match = HEADING_PATTERN.match(line)
        if h_match:
            level = len(h_match.group(1))
            heading_text = h_match.group(2).strip()
            slug = slugify_heading(heading_text)
            info.headings.append((level, heading_text, slug, i))
            info.anchors.add(slug)

        # HTML anchors
        for anchor_match in ANCHOR_PATTERN.finditer(line):
            info.anchors.add(anchor_match.group(1))

        # Links and images
        for link_match in LINK_PATTERN.finditer(line):
            is_image = link_match.group(1) == '!'
            alt_text = link_match.group(2)
            url = link_match.group(3).strip()

            # Strip title attribute
            title_match = re.match(r'^(\S+)\s+"[^"]*"$', url)
            if title_match:
                url = title_match.group(1)

            entry = {
                'url': url,
                'alt': alt_text,
                'line': i,
                'is_image': is_image,
            }

            if is_image:
                info.images.append(entry)
            else:
                info.links.append(entry)

    # Reference definitions
    for ref_match in REF_DEF_PATTERN.finditer(text):
        info.ref_definitions[ref_match.group(1).lower()] = ref_match.group(2)

    return info


# ─── Checks ─────────────────────────────────────────────────────────────────

def check_internal_links(
    file_info: FileInfo,
    all_files: dict[str, FileInfo],
    root: Path,
):
    """Check that internal links point to existing files/headings."""
    file_dir = file_info.path.parent

    for link in file_info.links + file_info.images:
        url = link['url']

        # Skip external links, mailto, etc.
        if url.startswith(('http://', 'https://', 'mailto:', 'tel:', '#')):
            # Internal anchor reference
            if url.startswith('#'):
                anchor = url[1:]
                if anchor and anchor not in file_info.anchors:
                    file_info.findings.append(Finding(
                        file_info.rel_path, link['line'], 'error',
                        'broken-anchor',
                        f'Broken anchor: {url}',
                        context=f'No heading matching "#{anchor}" in this file',
                    ))
            continue

        # Skip data URIs, javascript, etc.
        if url.startswith(('data:', 'javascript:')):
            continue

        # Parse URL and fragment
        parsed = urllib.parse.urlparse(url)
        file_path = urllib.parse.unquote(parsed.path)
        fragment = parsed.fragment

        if not file_path:
            continue

        # Resolve relative path
        target = (file_dir / file_path).resolve()

        # Check if file exists
        if not target.exists():
            severity = 'error' if link['is_image'] else 'error'
            rule = 'broken-image' if link['is_image'] else 'broken-link'
            file_info.findings.append(Finding(
                file_info.rel_path, link['line'], severity,
                rule,
                f'{"Broken image" if link["is_image"] else "Broken link"}: {url}',
                context=f'File not found: {file_path}',
            ))
            continue

        # Check fragment (heading anchor) in target markdown file
        if fragment and target.suffix.lower() in MARKDOWN_EXTENSIONS:
            try:
                target_rel = str(target.relative_to(root))
            except ValueError:
                continue

            if target_rel in all_files:
                target_info = all_files[target_rel]
                if fragment not in target_info.anchors:
                    file_info.findings.append(Finding(
                        file_info.rel_path, link['line'], 'error',
                        'broken-anchor',
                        f'Broken anchor: {url}',
                        context=f'No heading "#{fragment}" in {target_rel}',
                    ))


def check_heading_structure(file_info: FileInfo):
    """Check heading structure for issues."""
    if not file_info.headings:
        return

    # Multiple H1s
    h1s = [h for h in file_info.headings if h[0] == 1]
    if len(h1s) > 1:
        for _, text, _, line in h1s[1:]:
            file_info.findings.append(Finding(
                file_info.rel_path, line, 'warning',
                'multiple-h1',
                f'Multiple H1 headings (duplicate: "{text}")',
            ))

    # Skipped heading levels (H1 → H3, H2 → H4, etc.)
    prev_level = 0
    for level, text, _, line in file_info.headings:
        if prev_level > 0 and level > prev_level + 1:
            file_info.findings.append(Finding(
                file_info.rel_path, line, 'warning',
                'skipped-heading',
                f'Skipped heading level: H{prev_level} → H{level} ("{text}")',
                context=f'Expected H{prev_level + 1}',
            ))
        prev_level = level

    # Duplicate heading slugs (same anchor)
    slug_counts: dict[str, list[int]] = defaultdict(list)
    for _, text, slug, line in file_info.headings:
        slug_counts[slug].append(line)

    for slug, line_list in slug_counts.items():
        if len(line_list) > 1:
            file_info.findings.append(Finding(
                file_info.rel_path, line_list[1], 'info',
                'duplicate-heading',
                f'Duplicate heading anchor: #{slug}',
                context=f'First at line {line_list[0]}, also at line(s) {", ".join(str(l) for l in line_list[1:])}',
            ))


def check_images(file_info: FileInfo):
    """Check image references."""
    for img in file_info.images:
        # Missing alt text
        if not img['alt'] and not img['url'].startswith(('http://', 'https://')):
            file_info.findings.append(Finding(
                file_info.rel_path, img['line'], 'warning',
                'missing-alt',
                f'Image missing alt text: {img["url"]}',
            ))


def find_orphaned_images(
    all_files: dict[str, FileInfo],
    all_assets: set[str],
    root: Path,
) -> list[Finding]:
    """Find images that exist but aren't referenced."""
    referenced_images: set[str] = set()

    for file_info in all_files.values():
        file_dir = file_info.path.parent
        for img in file_info.images:
            url = img['url']
            if url.startswith(('http://', 'https://', 'data:')):
                continue
            parsed = urllib.parse.urlparse(url)
            file_path = urllib.parse.unquote(parsed.path)
            target = (file_dir / file_path).resolve()
            try:
                rel = str(target.relative_to(root))
                referenced_images.add(rel)
            except ValueError:
                pass

    orphaned = all_assets - referenced_images
    findings = []
    for asset in sorted(orphaned):
        findings.append(Finding(
            asset, 0, 'info',
            'orphaned-image',
            f'Image not referenced by any markdown file: {asset}',
        ))

    return findings


# ─── Output ──────────────────────────────────────────────────────────────────

class Colors:
    RED = '\033[91m'
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    BLUE = '\033[94m'
    CYAN = '\033[96m'
    BOLD = '\033[1m'
    DIM = '\033[2m'
    RESET = '\033[0m'


def _c(text: str, color: str, use_color: bool) -> str:
    if not use_color:
        return text
    return f"{color}{text}{Colors.RESET}"


SEVERITY_COLORS = {'error': Colors.RED, 'warning': Colors.YELLOW, 'info': Colors.BLUE}
SEVERITY_ICONS = {'error': '✗', 'warning': '⚠', 'info': 'ℹ'}


def print_report(
    all_files: dict[str, FileInfo],
    orphaned: list[Finding],
    use_color: bool = True,
):
    """Print the full report."""
    all_findings: list[Finding] = []
    for fi in all_files.values():
        all_findings.extend(fi.findings)
    all_findings.extend(orphaned)

    # Stats
    total_files = len(all_files)
    total_links = sum(len(fi.links) for fi in all_files.values())
    total_images = sum(len(fi.images) for fi in all_files.values())
    total_headings = sum(len(fi.headings) for fi in all_files.values())

    print(_c("═══ Markdown Check ═══", Colors.BOLD, use_color))
    print()
    print(f"  Files:    {total_files}")
    print(f"  Links:    {total_links}")
    print(f"  Images:   {total_images}")
    print(f"  Headings: {total_headings}")
    print()

    if not all_findings:
        print(_c("  ✓ No issues found", Colors.GREEN, use_color))
        return

    # Group by file
    by_file: dict[str, list[Finding]] = defaultdict(list)
    for f in all_findings:
        by_file[f.file].append(f)

    for file_path in sorted(by_file.keys()):
        findings = by_file[file_path]
        print(f"  {_c(file_path, Colors.CYAN, use_color)}")

        for finding in sorted(findings, key=lambda f: f.line):
            icon = SEVERITY_ICONS.get(finding.severity, '·')
            color = SEVERITY_COLORS.get(finding.severity, Colors.DIM)
            line_info = f"L{finding.line}: " if finding.line > 0 else ""
            print(f"    {_c(icon, color, use_color)} {line_info}{finding.message}")
            if finding.context:
                print(f"      {_c(finding.context, Colors.DIM, use_color)}")

        print()

    # Summary
    errors = sum(1 for f in all_findings if f.severity == 'error')
    warnings = sum(1 for f in all_findings if f.severity == 'warning')
    infos = sum(1 for f in all_findings if f.severity == 'info')

    parts = []
    if errors:
        parts.append(_c(f"{errors} error(s)", Colors.RED, use_color))
    if warnings:
        parts.append(_c(f"{warnings} warning(s)", Colors.YELLOW, use_color))
    if infos:
        parts.append(_c(f"{infos} info(s)", Colors.BLUE, use_color))
    print(f"  Total: {', '.join(parts)}")


def output_json(all_files: dict[str, FileInfo], orphaned: list[Finding]):
    """Output JSON."""
    result = {
        'files': {},
        'orphaned_images': [f.to_dict() for f in orphaned],
        'summary': {
            'total_files': len(all_files),
            'total_links': sum(len(fi.links) for fi in all_files.values()),
            'total_images': sum(len(fi.images) for fi in all_files.values()),
            'total_findings': sum(len(fi.findings) for fi in all_files.values()) + len(orphaned),
        },
    }

    for rel_path, fi in sorted(all_files.items()):
        if fi.findings:
            result['files'][rel_path] = {
                'findings': [f.to_dict() for f in fi.findings],
            }

    print(json_mod.dumps(result, indent=2))


# ─── CLI ─────────────────────────────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser(
        prog="mdcheck",
        description="Markdown Link & Structure Checker (offline)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Checks performed (all offline, no HTTP requests):
  • Broken internal links (file references that don't exist)
  • Broken anchors (heading references that don't match)
  • Missing images (referenced but file not found)
  • Missing alt text on images
  • Multiple H1 headings in one file
  • Skipped heading levels (H1 → H3)
  • Duplicate heading anchors
  • Orphaned images (exist but not referenced)

Examples:
  mdcheck .                        Check all markdown files
  mdcheck docs/                    Check docs directory
  mdcheck README.md                Check single file
  mdcheck . --check                CI mode: exit 1 on errors
  mdcheck . --json                 JSON output
  mdcheck . --no-orphans           Skip orphaned image check""",
    )

    parser.add_argument("path", nargs="?", default=".",
                        help="File or directory to check (default: .)")
    parser.add_argument("--check", action="store_true",
                        help="CI mode: exit 1 on errors or warnings")
    parser.add_argument("--json", action="store_true",
                        help="JSON output")
    parser.add_argument("--no-orphans", action="store_true",
                        help="Skip orphaned image check")
    parser.add_argument("--exclude", action="append", default=[],
                        help="Exclude directories")
    parser.add_argument("--no-color", action="store_true",
                        help="Disable color")
    parser.add_argument("--version", action="version",
                        version=f"mdcheck {__version__}")

    args = parser.parse_args()
    use_color = not args.no_color and sys.stdout.isatty()

    target = Path(args.path)
    if not target.exists():
        print(f"Error: '{args.path}' not found", file=sys.stderr)
        return 1

    root = target.resolve() if target.is_dir() else target.parent.resolve()

    # Find and analyze files
    md_files = find_markdown_files(args.path, args.exclude)
    if not md_files:
        print("No markdown files found.", file=sys.stderr)
        return 0

    all_files: dict[str, FileInfo] = {}
    for fp in md_files:
        fi = analyze_file(fp, root)
        all_files[fi.rel_path] = fi

    # Run checks
    for fi in all_files.values():
        check_internal_links(fi, all_files, root)
        check_heading_structure(fi)
        check_images(fi)

    # Orphaned images
    orphaned: list[Finding] = []
    if not args.no_orphans and target.is_dir():
        all_assets = find_asset_files(root, args.exclude)
        orphaned = find_orphaned_images(all_files, all_assets, root)

    # Output
    if args.json:
        output_json(all_files, orphaned)
    else:
        print_report(all_files, orphaned, use_color)

    # CI check
    if args.check:
        has_issues = any(
            f.severity in ('error', 'warning')
            for fi in all_files.values()
            for f in fi.findings
        )
        return 1 if has_issues else 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
