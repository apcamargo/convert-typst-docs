#!/usr/bin/env python3
"""
Post-process pandoc-generated Markdown to fix common artifacts
from the Typst-to-Markdown conversion.
"""

import json
import re
import os
import sys
from pathlib import Path


SYMBOL_DATA_PATH = None  # set by main()


def debug(msg, filepath=""):
    tag = Path(filepath).name if filepath else ""
    print(f"  [{tag}] {msg}", file=sys.stderr)


def fix_escaped_blockquotes(text):
    """Fix `\>` — both blockquote markers at line start and mid-line arrows."""
    text = re.sub(r'^\\>', '>', text, flags=re.MULTILINE)
    text = re.sub(r'(?<=\s)\\>(?=\s)', '>', text)
    return text


def fix_escaped_brackets(text):
    """Fix escaped brackets `\[` and `\]` that are not inside code spans."""
    result = []
    in_code_span = False
    in_code_block = False
    i = 0
    while i < len(text):
        ch = text[i]
        # Track code blocks
        if ch == '`' and i + 2 < len(text) and text[i:i+3] == '```':
            # Toggle code block
            in_code_block = not in_code_block
            result.append(ch)
            i += 1
            continue
        # Track inline code spans
        if ch == '`' and not in_code_block:
            in_code_span = not in_code_span
            result.append(ch)
            i += 1
            continue
        if not in_code_span and not in_code_block:
            if ch == '\\' and i + 1 < len(text) and text[i+1] in '[]':
                result.append(text[i+1])
                i += 2
                continue
        result.append(ch)
        i += 1
    return ''.join(result)


def fix_escaped_asterisks(text):
    """Fix `\*` that are not emphasis markers (inside code)."""
    result = []
    in_code_span = False
    in_code_block = False
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == '`' and i + 2 < len(text) and text[i:i+3] == '```':
            in_code_block = not in_code_block
            result.append(ch)
            i += 1
            continue
        if ch == '`' and not in_code_block:
            in_code_span = not in_code_span
            result.append(ch)
            i += 1
            continue
        if not in_code_span and not in_code_block:
            if ch == '\\' and i + 1 < len(text) and text[i+1] == '*':
                result.append('*')
                i += 2
                continue
        result.append(ch)
        i += 1
    return ''.join(result)


def fix_code_block_language(text):
    """Fix ` ``` ` lang → ` ```lang ` (remove space before language).
    Handles indented code blocks (inside lists) with leading whitespace."""
    return re.sub(r'^(\s*`{3,})\s+(\w+)$', r'\1\2', text, flags=re.MULTILINE)


def fix_anchor_syntax(text):
    """Replace pandoc anchor syntax `[]{#label}` with `{#label}`."""
    return re.sub(r'\[\]\{(#[^}]+)\}', r'{\1}', text)


def fix_url_punctuation(text):
    """Strip trailing punctuation from inside angle-bracket auto-linked URLs.
    
    Handles both bare URLs and angle-bracket auto-linked URLs from pandoc.
    Example: <https://example.com,> → <https://example.com>
    """
    # Match <URL>punctuation> — consume the full angle-bracket pair
    return re.sub(r'<(https?://[^>]*?)[,.;:!?]>', r'<\1>', text)


def fix_heading_anchors(text):
    """Remove {#label} artifacts from headings and paragraph starts."""
    # Remove {#label} from heading lines: ## Title {#label} → ## Title
    text = re.sub(r'^(#{1,6}\s+.+?)\s+\{#[^}]+\}\s*$', r'\1', text, flags=re.MULTILINE)
    # Remove standalone {#label} line after a heading: heading\n\n{#label}\n → heading\n\n
    text = re.sub(r'^(#{1,6} .*)\n\n\{#[^}]+\}\n', r'\1\n\n', text, flags=re.MULTILINE)
    # Remove orphaned {#label} at start of any line (may have inline content after)
    text = re.sub(r'^\{#[^}]+\}\s*', '', text, flags=re.MULTILINE)
    return text


def fix_empty_table_headers(text):
    """Remove empty table headers (common pandoc artifact from Typst)."""
    return re.sub(r'\| +\|\n\|[-| ]+\|\n\| +\|\n', '', text)


def fix_double_blank_lines(text):
    """Collapse 2+ consecutive blank lines to 1."""
    return re.sub(r'\n{3,}', '\n\n', text)


def fix_trailing_whitespace(text):
    """Remove trailing whitespace on each line."""
    return re.sub(r'[ \t]+$', '', text, flags=re.MULTILINE)


def fix_heading_parenthetical_subtitles(text):
    """Strip parenthetical subtitles from Markdown headings.

    Converts '# When Typst (When to use Typst)' → '# When Typst'
    and '## Page Setup (Set up the page)' → '## Page Setup'.
    Only strips when the parenthesized text is at the END of the heading line.
    """
    return re.sub(r'^(#{1,6}\s+.+?)\s*\([^)]+\)\s*$', r'\1', text, flags=re.MULTILINE)


def fix_curly_brace_artifacts(text):
    """Convert Typst cross-reference curly braces to backtick code spans.

    Converts {word} → `word` for common Typst cross-references that
    leaked through as curly-brace artifacts.
    Handles both single-word and multi-word references like {set text(...)}.
    """
    # First: protect content inside backtick code spans by replacing them with placeholders
    # Use [^\n`]+ to avoid matching across lines (which causes false matches)
    code_spans = []
    def _save_code_span(m):
        code_spans.append(m.group(0))
        return f'__CODESPAN_{len(code_spans)-1}__'
    # Match double backticks first (longest match), then single backticks
    protected = re.sub(r'``[^\n`]+``|`[^\n`]+`', _save_code_span, text)

    # Convert curly-brace patterns to backtick code spans
    # Match {content} where content is Typst-like code (letters, numbers, spaces, parens, colons, etc.)
    # Use [^\n{}]+ to avoid matching across lines (which causes false matches)
    def _replace(m):
        inner = m.group(1)
        # Must contain at least one letter to be a Typst reference
        if re.search(r'[a-zA-Z]', inner) and not inner.startswith(' '):
            return '`' + inner + '`'
        return m.group(0)
    protected = re.sub(r'\{([^\n{}]+)\}', _replace, protected)

    # Restore code spans
    for i, span in enumerate(code_spans):
        protected = protected.replace(f'__CODESPAN_{i}__', span)

    return protected


def fix_blank_line_split_sentences(text):
    """Fix blank lines that split a sentence across two paragraphs.

    When a #context if target() block resolves, it can leave a blank line
    between the end of the block content and the continuation text.
    This function joins lines that form a single sentence split by a blank line.
    """
    lines = text.split('\n')
    result = []
    i = 0
    while i < len(lines):
        line = lines[i]
        result.append(line)
        # Check if current line ends mid-sentence (no period, heading, list, code, or blank)
        if (i + 2 < len(lines)
            and line.strip()
            and not line.strip().endswith(('.', '!', '?', ':'))
            and not line.strip().startswith(('#', '-', '*', '+', '>', '`', '|', '[', '/'))
            and not lines[i + 1].strip()  # blank line
            and lines[i + 2].strip()  # next non-blank line exists
            and not lines[i + 2].strip().startswith(('#', '-', '*', '+', '>', '`', '|', '[', '/'))
            and not lines[i + 2].strip().endswith((':'))  # likely a heading
        ):
            # Skip the blank line and join with the next line
            i += 2
            continue
        i += 1
    return '\n'.join(result)


def _build_symbol_markdown_list(data, mod_prefix, include_math_class):
    """Build a compact Markdown list from symbol/emoji data.
    
    Args:
        data: list of {"name": str, "value": str, "display": str, "math_class": str|None}
        mod_prefix: "sym" or "emoji" (prefix for shorthand names)
        include_math_class: if True, appends math class in parentheses
    Returns:
        Markdown string like "- `and`: ∧ (Binary)\\n- `arrow`: → (Relation)\\n"
    """
    lines = []
    for entry in data:
        display = entry.get("display", entry["value"])
        name = entry["name"]
        ref = f"`{mod_prefix}.{name}`" if mod_prefix else f"`{name}`"
        parts = [ref, display]
        if include_math_class and entry.get("math_class"):
            parts.append(f"({entry['math_class']})")
        lines.append("- " + " ".join(parts))
    return "\n".join(lines) + "\n"


def _compute_symbol_lists(symbol_data):
    """Build symbol and emoji markdown lists from loaded data."""
    symbols_list = _build_symbol_markdown_list(
        symbol_data.get("symbols", []), mod_prefix="sym", include_math_class=True,
    )
    emojis_list = _build_symbol_markdown_list(
        symbol_data.get("emojis", []), mod_prefix="emoji", include_math_class=False,
    )
    return symbols_list, emojis_list


def inject_symbol_lists(text, basename="", symbol_data=None):
    """Replace SYMBOLS_SECTION_SYMBOLS / SYMBOLS_SECTION_EMOJI placeholders.
    
    Returns a dict: {"symbols": ..., "emojis": ...} when both placeholders present,
    or {"default": ...} otherwise (including when no data is available).
    """
    if symbol_data is None:
        if not SYMBOL_DATA_PATH or not os.path.exists(SYMBOL_DATA_PATH):
            debug("No symbol data available — skipping injection", basename)
            return {"default": text}
        with open(SYMBOL_DATA_PATH, "r") as f:
            symbol_data = json.load(f)

    symbols_list, emojis_list = _compute_symbol_lists(symbol_data)

    has_symbols_ph = "SYMBOLS_SECTION_SYMBOLS" in text
    has_emojis_ph = "SYMBOLS_SECTION_EMOJI" in text

    if has_symbols_ph and has_emojis_ph:
        parts = text.split("SYMBOLS_SECTION_SYMBOLS")
        before_sym = parts[0]
        after_sym = parts[1]
        emoji_parts = after_sym.split("SYMBOLS_SECTION_EMOJI")
        emoji_body = emoji_parts[0]
        after_emoji = emoji_parts[1] if len(emoji_parts) > 1 else ""

        # Add emoji section title if not already present
        if '# Emoji' not in emoji_body and '= Emoji' not in emoji_body:
            emoji_body = '# Emoji\n\n' + emoji_body

        symbols_text = before_sym + symbols_list
        emojis_text = emoji_body + emojis_list + after_emoji

        debug("Injected split symbols + emojis lists", basename)
        return {"symbols": symbols_text, "emojis": emojis_text}

    if has_symbols_ph:
        text = text.replace("SYMBOLS_SECTION_SYMBOLS", symbols_list)
        debug("Injected symbols list", basename)
    if has_emojis_ph:
        text = text.replace("SYMBOLS_SECTION_EMOJI", emojis_list)
        debug("Injected emojis list", basename)

    return {"default": text}


def _write_file(path, content):
    """Write content to path, creating parent directories if needed."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w') as f:
        f.write(content)


def _split_output_path(output_path, suffix):
    """Derive an output path for a split file, replacing the stem with suffix.
    
    E.g. .../reference/library/symbols.md + "sym" → .../reference/library/sym.md
    """
    if not output_path:
        return None
    dir_name = os.path.dirname(output_path)
    base = os.path.basename(output_path)
    stem, ext = os.path.splitext(base)
    return os.path.join(dir_name, suffix + ext)


def postprocess_file(input_path, output_path=None):
    """Post-process a single markdown file."""
    with open(input_path, 'r') as f:
        text = f.read()

    original_len = len(text)
    basename = os.path.basename(input_path)

    text = fix_escaped_blockquotes(text)
    text = fix_escaped_brackets(text)
    text = fix_escaped_asterisks(text)
    text = fix_code_block_language(text)
    text = fix_anchor_syntax(text)
    text = fix_url_punctuation(text)
    text = fix_heading_anchors(text)
    text = fix_empty_table_headers(text)
    text = fix_heading_parenthetical_subtitles(text)
    text = fix_curly_brace_artifacts(text)
    text = fix_blank_line_split_sentences(text)
    text = fix_double_blank_lines(text)
    text = fix_trailing_whitespace(text)

    # Inject symbol/emoji lists
    result = inject_symbol_lists(text, basename)

    suffix_map = {"symbols": "sym", "emojis": "emoji"}

    if "symbols" in result and "emojis" in result:
        # Split case: write two separate files
        for key, content in result.items():
            out = _split_output_path(output_path, suffix_map[key])
            if out:
                _write_file(out, content)
                debug(f"Wrote {len(content)} chars to {out}", basename)
        # Return the symbols text as primary (for the single-file return value)
        text = result["symbols"]
        if output_path:
            debug(f"Split {basename} into {len(result)} files", basename)
    elif output_path:
        text = list(result.values())[0]
        _write_file(output_path, text)
        debug(f"Wrote {len(text)} chars to {output_path}", basename)

    debug(f"{original_len} → {len(text)} chars", basename)

    return text


def fix_split_symbol_links(output_dir):
    """After symbols.md is split into sym.md + emoji.md, update cross-file links.

    Scans all .md files in output_dir and:
    1. Replaces [symbols.md](symbols.md) with [sym.md](sym.md)
    2. Adds [emoji.md](emoji.md) link after sym.md link if not already present
    """
    for fp in find_md_files(output_dir):
        with open(fp, 'r') as f:
            text = f.read()
        updated = text.replace('[symbols.md](symbols.md)', '[sym.md](sym.md)')
        # Add emoji.md link after sym.md link if not already present
        if '[emoji.md](emoji.md)' not in updated and '[sym.md](sym.md)' in updated:
            updated = updated.replace(
                '[sym.md](sym.md)',
                '[sym.md](sym.md)\n\n- [emoji.md](emoji.md)',
                1  # only first occurrence
            )
        if updated != text:
            with open(fp, 'w') as f:
                f.write(updated)
            debug(f"Updated symbols.md links in {os.path.basename(fp)}")


def fix_index_headings(output_dir):
    """Add missing # heading to index files where the first line is bare text.

    Some index files (e.g. reference/export/index.md) lose their heading
    marker during preprocessing because #nav-separation[...] is stripped.
    """
    for fp in find_md_files(output_dir):
        basename = os.path.basename(fp)
        if basename != 'index.md':
            continue
        with open(fp, 'r') as f:
            text = f.read()
        if not text.strip():
            continue
        first_line = text.split('\n')[0]
        # If first line doesn't start with # and looks like a title (short, no punctuation)
        if not first_line.startswith('#') and len(first_line.strip()) < 40 and ' ' not in first_line.strip():
            updated = '# ' + first_line.strip() + '\n' + text[len(first_line):]
            with open(fp, 'w') as f:
                f.write(updated)
            debug(f"Added heading to {os.path.relpath(fp, output_dir)}")


def find_md_files(root_dir):
    md_files = []
    for dirpath, dirnames, filenames in os.walk(root_dir):
        for fn in filenames:
            if fn.endswith('.md'):
                md_files.append(os.path.join(dirpath, fn))
    return sorted(md_files)


def main():
    import argparse
    parser = argparse.ArgumentParser(description='Post-process pandoc Markdown output')
    parser.add_argument('input', help='Input .md file or directory')
    parser.add_argument('-o', '--output', help='Output file or directory')
    parser.add_argument('--data', help='Path to symbol-data.json (for symbol/emoji list injection)')
    args = parser.parse_args()

    global SYMBOL_DATA_PATH
    SYMBOL_DATA_PATH = args.data

    input_path = args.input

    if os.path.isfile(input_path):
        output_path = args.output or input_path
        postprocess_file(input_path, output_path)
        print(output_path)
    elif os.path.isdir(input_path):
        output_dir = args.output or input_path
        files = find_md_files(input_path)
        debug(f"Found {len(files)} .md files in {input_path}")
        for fp in files:
            rel = os.path.relpath(fp, input_path)
            out = os.path.join(output_dir, rel)
            postprocess_file(fp, out)
        print(output_dir)
        debug(f"Post-processed {len(files)} files in {output_dir}")
        # Fix cross-file links after symbol/emoji split
        fix_split_symbol_links(output_dir)
        # Fix index files missing heading markers
        fix_index_headings(output_dir)
    else:
        print(f"Error: {input_path} not found", file=sys.stderr)
        sys.exit(1)

    # Clean up intermediate JSON file
    if SYMBOL_DATA_PATH and os.path.exists(SYMBOL_DATA_PATH):
        os.remove(SYMBOL_DATA_PATH)
        debug(f"Deleted intermediate {SYMBOL_DATA_PATH}")


if __name__ == '__main__':
    main()
