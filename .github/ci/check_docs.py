#!/usr/bin/env python3
"""Repository Markdown checks, without network access or third-party packages.

Supports fenced code, inline links/images, reference links, ATX/setext headings,
HTML id anchors and GitHub Unicode/duplicate heading slugs. This deliberately is
not a complete CommonMark renderer; supported syntax and exclusions are documented.
"""
import argparse
import html
import json
from pathlib import Path
import re
import subprocess
import sys
import tomllib
import unicodedata
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]


def slug(text):
    text = html.unescape(re.sub(r"<[^>]*>", "", text))
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\\([!\"#$%&'()*+,\-./:;<=>?@\[\]^_`{|}~])", r"\1", text)
    text = text.replace("`", "").replace("*", "").replace("~", "").lower()
    return "".join(c for c in text if c in "-_ " or unicodedata.category(c)[0] not in "PS").replace(" ", "-")


def prose(text):
    """Keep line numbers stable while removing fenced code and multiline comments."""
    lines, errors, fence = [], [], None
    in_comment = False
    for number, line in enumerate(text.splitlines(), 1):
        match = re.match(r"^\s{0,3}(`{3,}|~{3,})(.*)$", line)
        if fence:
            if match and match[1][0] == fence[0] and len(match[1]) >= len(fence) and not match[2].strip():
                fence = None
            lines.append("")
            continue
        if match:
            fence = match[1]
            lines.append("")
            continue
        if re.match(r"^\s*(?:<{7}|>{7})(?:\s|$)", line):
            errors.append((number, "conflict", "merge conflict marker"))
        # HTML comments may span lines; do not parse example links inside them.
        line_out = ""
        remaining = line
        while remaining:
            if in_comment:
                _, found, remaining = remaining.partition("-->")
                if not found:
                    break
                in_comment = False
            else:
                before, found, remaining = remaining.partition("<!--")
                line_out += before
                if not found:
                    break
                in_comment = True
        lines.append(line_out)
    if fence:
        errors.append((len(lines), "fence", "unclosed fenced code block"))
    if in_comment:
        errors.append((len(lines), "comment", "unclosed HTML comment"))
    return lines, errors


def anchors(lines):
    result, counts = set(), {}
    for index, line in enumerate(lines):
        result.update(html.unescape(m) for m in re.findall(r'\b(?:id|name)=["\']([^"\']+)["\']', line))
        match = re.match(r"^\s{0,3}#{1,6}\s+(.+?)(?:\s+#+\s*)?$", line)
        title = match[1] if match else None
        if not title and index + 1 < len(lines) and line.strip() and re.fullmatch(r"\s{0,3}(?:=+|-+)\s*", lines[index + 1]):
            title = line.strip()
        if title:
            base = slug(title)
            number = counts.get(base, 0)
            anchor = base if not number else f"{base}-{number}"
            while anchor in result:
                number += 1
                anchor = f"{base}-{number}"
            counts[base] = number + 1
            result.add(anchor)
    return result


def normalize_label(label):
    return " ".join(label.split()).casefold()


def links(lines):
    definitions, result, errors = {}, [], []
    cleaned = []
    for number, original in enumerate(lines, 1):
        line = re.sub(r"(`+).*?\1", "", original)
        definition = re.match(r'^\s{0,3}\[([^\]]+)\]:\s*(<[^>]+>|\S+)(?:\s+.*)?$', line)
        if definition:
            definitions[normalize_label(definition[1])] = definition[2].strip("<>")
            cleaned.append((number, ""))
        else:
            cleaned.append((number, line))
    for number, line in cleaned:
        # Parse balanced destination parentheses and backslash escapes.
        position = 0
        while position < len(line):
            match = re.search(r"(?<!\\)\[([^\[\]]*)\]\(", line[position:])
            if not match:
                break
            start = position + match.end()
            depth, end, escaped = 1, start, False
            while end < len(line) and depth:
                char = line[end]
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == "(":
                    depth += 1
                elif char == ")":
                    depth -= 1
                end += 1
            if depth:
                errors.append((number, "structure", "unclosed inline link"))
                break
            destination = line[start:end - 1].strip()
            if destination.startswith("<"):
                closing = destination.find(">")
                if closing == -1:
                    errors.append((number, "structure", "unclosed angle destination"))
                destination = destination[1:closing]
            else:
                destination = re.split(r'\s+["\']', destination, maxsplit=1)[0]
            result.append((number, re.sub(r"\\(.)", r"\1", destination)))
            position = end
        for match in re.finditer(r"(?<!\\)\[([^\[\]]+)\]\[([^\[\]]*)\]", line):
            label = normalize_label(match[2] or match[1])
            if label not in definitions:
                errors.append((number, "reference", f"undefined reference: {label}"))
            else:
                result.append((number, definitions[label]))
        for label, destination in definitions.items():
            if re.search(r"\[" + re.escape(label) + r"\](?![\[(])", line, re.IGNORECASE):
                result.append((number, destination))
    return result, errors


def validate_target(root, source, target, known_anchors):
    target = html.unescape(target)
    colon_line = re.fullmatch(r"([^:#?]+\.[a-zA-Z0-9]+):([0-9]+)", target)
    parsed = urlsplit(colon_line[1] if colon_line else target)
    if parsed.scheme or parsed.netloc:
        return None  # External URLs are not fetched.
    path = unquote(parsed.path)
    line_suffix = re.search(r":([0-9]+)$", path)
    line_number = int(colon_line[2]) if colon_line else (int(line_suffix[1]) if line_suffix else None)
    if line_suffix:
        path = path[:line_suffix.start()]
    destination = (root / source).parent / path if path else root / source
    if path.startswith("/"):
        destination = root / path.lstrip("/")
    resolved = destination.resolve()
    if not resolved.is_relative_to(root.resolve()):
        return "path escapes repository"
    if destination.is_symlink() or any(p.is_symlink() for p in destination.parents if p != root.parent):
        return "symlink destination"
    if not resolved.exists():
        return "missing relative path"
    fragment = unquote(parsed.fragment)
    line_fragment = re.fullmatch(r"L([0-9]+)(?:-L?([0-9]+))?", fragment)
    if line_fragment:
        start = int(line_fragment[1])
        end = int(line_fragment[2] or start)
        if min(start, end) < 1:
            return "line numbers must be positive"
        if start > end:
            return "reversed line range"
        line_number = end
    if line_number is not None:
        if line_number < 1:
            return "line numbers must be positive"
        if not resolved.is_file():
            return "line reference targets a directory"
        try:
            if line_number > len(resolved.read_text(encoding="utf-8").splitlines()):
                return "line reference out of range"
        except UnicodeError:
            return "line reference targets non-text"
    elif fragment:
        relative = resolved.relative_to(root.resolve()).as_posix()
        if relative in known_anchors and fragment not in known_anchors[relative]:
            return "missing Markdown anchor"
    return None


def scan(root, paths):
    errors, documents, known_anchors = [], {}, {}
    for path in paths:
        full = root / path
        if full.is_symlink() or not full.is_file():
            errors.append(dict(file=path, line=0, target="", error="Markdown must be a regular file"))
            continue
        try:
            text = full.read_bytes().decode("utf-8", errors="strict")
        except UnicodeError:
            errors.append(dict(file=path, line=0, target="", error="invalid UTF-8"))
            continue
        lines, structure = prose(text)
        documents[path] = lines
        known_anchors[path] = anchors(lines)
        errors.extend(dict(file=path, line=n, target=target, error=error) for n, target, error in structure)
    for path, lines in documents.items():
        references, malformed = links(lines)
        errors.extend(dict(file=path, line=n, target=target, error=error) for n, target, error in malformed)
        for number, target in references:
            error = validate_target(root, path, target, known_anchors)
            if error:
                errors.append(dict(file=path, line=number, target=target, error=error))
    return errors


def state_checks(root, registry):
    errors = []
    for rule in registry:
        source = root / rule["file"]
        value = tomllib.loads(source.read_text(encoding="utf-8"))["project"]["version"]
        for reference in rule["references"]:
            text = (root / reference["file"]).read_text(encoding="utf-8")
            matches = re.findall(reference["pattern"], text)
            if matches != [value]:
                errors.append(dict(file=reference["file"], line=0, target=reference["pattern"],
                                   error=f"registered current version differs from {value}"))
    return errors


def exceptions(errors, entries):
    """Exact, reasoned exceptions only; stale entries themselves fail validation."""
    pending = list(errors)
    for entry in entries:
        if not entry.get("reason", "").strip():
            raise ValueError("documentation exception has no reason")
        match = {key: entry[key] for key in ("file", "line", "target", "error")}
        if match not in pending:
            raise ValueError(f"stale or overbroad documentation exception: {match}")
        pending.remove(match)
    return pending


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", action="store_true", help="report raw issues before exceptions")
    args = parser.parse_args()
    paths = subprocess.check_output(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT).decode("utf-8").split("\0")
    paths = sorted({p for p in paths if p.endswith(".md") and (ROOT / p).exists()})
    errors = scan(ROOT, paths)
    errors += state_checks(ROOT, json.loads((ROOT / ".github/ci/current_state.json").read_text(encoding="utf-8")))
    if not args.baseline:
        errors = exceptions(errors, json.loads((ROOT / ".github/ci/doc_exceptions.json").read_text(encoding="utf-8")))
    print(json.dumps(dict(files=len(paths), issues=errors), ensure_ascii=False, indent=2))
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError) as exc:
        sys.exit(f"documentation check blocked: {exc}")
