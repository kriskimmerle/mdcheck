# mdcheck

Markdown link & structure checker. Find broken internal links, missing images, heading issues, and orphaned assets — all offline, no HTTP requests. Zero dependencies.

## Why?

Existing markdown link checkers (markdown-link-check, linkcheckmd) focus on validating external URLs via HTTP. That makes them slow, network-dependent, and flaky in CI.

**mdcheck** checks what matters most: your internal documentation structure. Does `[guide](./install.md)` actually point to a file? Does `![screenshot](./images/demo.png)` exist? Does `#api-reference` match a real heading? All without touching the network.

## Features

- **Broken internal links** — file references that don't exist
- **Broken anchors** — heading references that don't match (`#nonexistent-section`)
- **Cross-file anchors** — `[link](./other.md#heading)` checks heading exists in target
- **Missing images** — referenced but file not found
- **Missing alt text** — images without accessibility text
- **Multiple H1s** — more than one top-level heading
- **Skipped heading levels** — H1 → H3 (missing H2)
- **Duplicate heading anchors** — same anchor generated from different headings
- **Orphaned images** — image files that no markdown references
- **Zero dependencies** — Python 3.9+ stdlib only
- **Fully offline** — no HTTP requests, fast, CI-friendly

## Installation

```bash
curl -O https://raw.githubusercontent.com/kriskimmerle/mdcheck/main/mdcheck.py
chmod +x mdcheck.py
```

## Usage

```bash
python mdcheck.py .                  # Check all markdown files
python mdcheck.py docs/              # Check docs directory
python mdcheck.py README.md          # Check single file
python mdcheck.py . --check          # CI mode: exit 1 on errors
python mdcheck.py . --json           # JSON output
python mdcheck.py . --no-orphans     # Skip orphaned image check
python mdcheck.py . --exclude vendor
```

## Example Output

```
═══ Markdown Check ═══

  Files:    3
  Links:    10
  Images:   3
  Headings: 14

  README.md
    ✗ L9: Broken link: ./api.md
      File not found: ./api.md
    ✗ L16: Broken anchor: ./features.md#nonexistent-feature
      No heading "#nonexistent-feature" in features.md
    ✗ L21: Broken image: ./images/missing.png
      File not found: ./images/missing.png
    ⚠ L28: Skipped heading level: H2 → H4 ("Deep Heading")
      Expected H3
    ✗ L36: Broken anchor: #nonexistent-section
      No heading matching "#nonexistent-section" in this file

  images/orphaned-diagram.png
    ℹ Image not referenced by any markdown file

  Total: 5 error(s), 1 warning(s), 1 info(s)
```

## CI Integration

```yaml
# GitHub Actions
- name: Check documentation links
  run: python mdcheck.py docs/ --check
```

## What It Checks vs Doesn't

| Check | mdcheck | markdown-link-check |
|-------|---------|---------------------|
| Internal file links | ✅ | ❌ |
| Internal anchors | ✅ | ❌ |
| Cross-file anchors | ✅ | ❌ |
| Heading structure | ✅ | ❌ |
| Orphaned images | ✅ | ❌ |
| External URLs (HTTP) | ❌ | ✅ |
| Zero dependencies | ✅ | ❌ (Node) |
| Offline | ✅ | ❌ |

**Use mdcheck for structure, markdown-link-check for external URLs.**

## License

MIT
