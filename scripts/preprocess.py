#!/usr/bin/env python3
"""
Pre-process Typst documentation files to strip all custom components
and produce clean Typst markup that pandoc can convert to Markdown.
"""

import re
import os
import sys
import json
from pathlib import Path


# ── Helpers ────────────────────────────────────────────────────────


def debug(msg, filepath=""):
    """Print debug info (stderr so it doesn't pollute stdout)."""
    tag = Path(filepath).name if filepath else ""
    print(f"  [{tag}] {msg}", file=sys.stderr)


def find_matching_close(text, start, open_ch, close_ch, depth=0):
    """Find the matching closing character, handling nesting."""
    i = start
    while i < len(text):
        ch = text[i]
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def extract_bracket_content(text, start):
    """Extract content between balanced square brackets starting at `start`."""
    if start >= len(text) or text[start] != '[':
        return None, start
    end = find_matching_close(text, start, '[', ']')
    if end == -1:
        return None, start
    return text[start + 1:end], end + 1


def extract_paren_content(text, start):
    """Extract content between balanced parens starting at `start`."""
    if start >= len(text) or text[start] != '(':
        return None, start
    end = find_matching_close(text, start, '(', ')')
    if end == -1:
        return None, start
    return text[start + 1:end], end + 1


# ── Changelogs URL map ─────────────────────────────────────────────


_CHANGELOG_URLS: dict[str, str] = {}


def _extract_changelogs(text):
    """Extract `#let changelogs = (...)` dictionary and populate _CHANGELOG_URLS."""
    m = re.search(
        r'#let changelogs\s*=\s*\(\s*\n'
        r'((?:\s*(?:\w+)\s*:\s*"[^"]*"\s*,?\s*\n)*)'
        r'\s*\)',
        text,
    )
    if m:
        kv_text = m.group(1)
        for kv in re.finditer(r'(\w+)\s*:\s*"([^"]*)"', kv_text):
            _CHANGELOG_URLS[kv.group(1)] = kv.group(2)
    return text


# ── Step 1: Remove imports ────────────────────────────────────────


def _strip_import_line(text, marker):
    """Remove a complete #import statement using balanced paren matching.
    
    Only matches #import at the start of a line (optionally indented),
    to avoid stripping #import that appears inside inline code or text.
    """
    result = []
    i = 0
    pattern = re.compile(r'^[ \t]*' + re.escape(marker), re.MULTILINE)
    while i < len(text):
        m = pattern.search(text, i)
        if not m:
            result.append(text[i:])
            break
        pos = m.start()
        result.append(text[i:pos])
        # Skip the matched marker
        marker_end = m.end()
        # Find the opening paren (if any)
        paren_pos = text.find('(', marker_end)
        if paren_pos == -1 or paren_pos > text.find('\n', marker_end):
            # No paren on same line — it's a bare import or import *
            # Remove until end of line
            eol = text.find('\n', pos)
            if eol == -1:
                i = len(text)
            else:
                i = eol + 1
            continue
        close = find_matching_close(text, paren_pos, '(', ')')
        if close == -1:
            # Unmatched — skip
            result.append(text[pos:pos + len(marker)])
            i = pos + len(marker)
            continue
        # Skip past the closing paren + optional newline
        i = close + 1
        if i < len(text) and text[i] == '\n':
            i += 1
    return ''.join(result)


def strip_imports(text):
    """Remove all #import lines (single and multi-line)."""
    text = _strip_import_line(text, '#import ')
    text = _strip_import_line(text, '#import\t')
    return text


# ── Step 2: Remove show rules ─────────────────────────────────────


def _strip_show_with(text):
    """Remove `#show: function.with(...)` using balanced paren matching.

    For docs-chapter and docs-category, extracts the title before stripping.
    When a title is extracted, demotes body headings by one level.
    """
    result = []
    i = 0
    marker = '#show:'
    title_extracted = False
    while i < len(text):
        pos = text.find(marker, i)
        if pos == -1:
            result.append(text[i:])
            break
        result.append(text[i:pos])
        # Find the `.with(`
        rest = text[pos + len(marker):]
        dot_with = rest.find('.with(')
        if dot_with == -1:
            result.append(text[pos:pos + len(marker)])
            i = pos + len(marker)
            continue
        paren_start = pos + len(marker) + dot_with + len('.with(') - 1  # point to (
        close = find_matching_close(text, paren_start, '(', ')')
        if close == -1:
            result.append(text[pos:pos + len(marker)])
            i = pos + len(marker)
            continue
        # Extract title from docs-chapter/docs-category before stripping
        args_text = text[paren_start+1:close]
        if 'docs-chapter' in rest[:dot_with] or 'docs-category' in rest[:dot_with]:
            tm = re.search(r'\btitle\s*:\s*"([^"]*)"', args_text)
            if tm:
                result.append(f'= {tm.group(1)}\n\n')
                title_extracted = True
        # Skip past closing paren + optional newline/whitespace
        i = close + 1
        while i < len(text) and text[i] in ' \t\n\r':
            i += 1
    text = ''.join(result)

    # If a title was extracted, demote all body headings by one level
    if title_extracted:
        def _demote_heading(m):
            indent = m.group(1)
            equals = m.group(2)
            return f'{indent}{"=" * (len(equals) + 1)} '
        # Demote all headings except the first one (the title)
        lines = text.split('\n')
        first_heading_found = False
        for idx, line in enumerate(lines):
            if not first_heading_found and line.startswith('= '):
                first_heading_found = True
                continue  # Skip the title heading
            m = re.match(r'^( *)(=+) ', line)
            if m:
                indent = m.group(1)
                equals = m.group(2)
                lines[idx] = f'{indent}{"=" * (len(equals) + 1)} ' + line[m.end():]
        text = '\n'.join(lines)

    return text


def strip_show_rules(text):
    """Remove #show: function.with(...) and other show rules."""
    text = _strip_show_with(text)
    # Show: heading.where(...): set ...  (show-set rules)
    text = re.sub(
        r'^#show\s+\w+\.where\([^)]*\):\s*set\s+\w+\([^)]*\)\s*$\n?',
        '',
        text,
        flags=re.MULTILINE,
    )
    # Simple show: function (no arguments)
    text = re.sub(
        r'^#show:\s*\w+\s*$\n?',
        '',
        text,
        flags=re.MULTILINE,
    )
    # Show: doc => function(args, doc)
    text = re.sub(
        r'#show:\s*doc\s*=>\s*\w+\([\s\S]*?\)\s*\n?',
        '',
        text,
    )
    return text


# ── Step 3: Remove docs-category groups data ──────────────────────


def extract_category_docs(text):
    """
    For files using #show: docs-category.with(...), extract the `docs`
    field content from the `groups` array and append to the body.
    Returns (cleaned_text, extracted_docs_list).
    """
    extracted = []

    # Find `groups: (...)` inside a docs-category.with(...) call
    # First find the start of groups:
    groups_match = re.search(
        r'#show:\s*docs-category\.with\(\s*[\s\S]*?\bgroups\s*:\s*\(',
        text,
    )
    if not groups_match:
        return text, extracted

    groups_start = groups_match.end() - 1  # point to the opening (
    # Find matching close paren for the groups array
    groups_end = find_matching_close(text, groups_start, '(', ')')
    if groups_end == -1:
        return text, extracted

    groups_body = text[groups_start + 1:groups_end]

    # Find all docs: [...] and epilogue: [...] fields within the groups body
    doc_pattern = re.compile(r'\b(?:docs|epilogue)\s*:\s*(\[)')
    title_pattern = re.compile(r'\btitle\s*:\s*"([^"]*)"')
    pos = 0
    while True:
        m = doc_pattern.search(groups_body, pos)
        if not m:
            break
        field_name = m.group(0).split(':')[0].strip()
        bracket_start = m.start(1)
        content, end = extract_bracket_content(groups_body, bracket_start)
        if content is not None:
            # Dedent the content to remove structural indentation
            content = _dedent_text(content).strip()
            # Find the nearest title before this docs/epilogue field
            prefix = groups_body[:m.start()]
            tm = title_pattern.findall(prefix)
            title = tm[-1] if tm else None
            if title and field_name == "docs":
                extracted.append(f'== {title}\n\n{content}')
            elif field_name == "epilogue":
                # Downgrade epilogue headings: = → == (to be subsection of preceding docs)
                lines = content.split('\n')
                epilogue_lines = []
                for el in lines:
                    if not epilogue_lines and el.startswith('= '):
                        epilogue_lines.append('==' + el[1:])
                    else:
                        epilogue_lines.append(el)
                extracted.append('\n'.join(epilogue_lines))
            else:
                extracted.append(content)
        pos = m.end() if end == bracket_start + 1 else end + 1

    # Remove the entire #show: docs-category.with(...) block
    # (it might contain groups, so remove it fully)
    # First extract the page title before stripping
    show_match = re.search(
        r'#show:\s*docs-category\.with\(',
        text,
    )
    page_title = None
    if show_match:
        paren_start = show_match.end() - 1  # point to (
        paren_end = find_matching_close(text, paren_start, '(', ')')
        if paren_end != -1:
            # Extract title from the args
            args_text = text[paren_start+1:paren_end]
            tm = re.search(r'\btitle\s*:\s*"([^"]*)"', args_text)
            if tm:
                page_title = tm.group(1)
            # Remove from #show to closing ) plus trailing newlines
            end = paren_end + 1
            while end < len(text) and text[end] in '\n\r ':
                end += 1
            text = text[:show_match.start()] + text[end:]

    # Prepend page title to text if extracted
    if page_title:
        # Demote all body headings by one level so the title H1 is unique
        # = Foo → == Foo, == Foo → === Foo, etc.
        def _demote_heading(m):
            indent = m.group(1)
            equals = m.group(2)
            return f'{indent}{"=" * (len(equals) + 1)} '
        text = re.sub(r'^( *)(=+) ', _demote_heading, text, flags=re.MULTILINE)
        text = f'= {page_title}\n\n{text}'

    return text, extracted


# ── Step 4: Handle custom inline function calls ───────────────────


def _match_bracket_block(text, marker, replacement=None):
    """
    Find all occurrences of `marker[` in text and replace them with the
    content inside, using balanced bracket matching.
    If replacement is provided, it's called with (marker, content) to produce the output.
    Returns new text.
    """
    result = []
    i = 0
    while i < len(text):
        # Look for the marker followed by [
        pos = text.find(marker + '[', i)
        if pos == -1:
            result.append(text[i:])
            break

        # Append everything before the match
        result.append(text[i:pos])

        # Find the matching close bracket
        content, end = extract_bracket_content(text, pos + len(marker))
        if content is None:
            # Not a valid bracket block, treat as literal
            result.append(text[pos:pos + len(marker) + 1])
            i = pos + len(marker) + 1
            continue

        if replacement:
            result.append(replacement(marker, content))
        else:
            result.append(content)
        i = end

    return ''.join(result)


def _match_double_bracket_block(text, marker):
    """
    Find all occurrences of `marker[short][long]` and replace with
    just the short content (or transform differently based on marker).
    Returns (new_text, replacements_list).
    """
    result = []
    i = 0
    while i < len(text):
        pos = text.find(marker + '[', i)
        if pos == -1:
            result.append(text[i:])
            break

        result.append(text[i:pos])

        # Extract first bracket content
        c1, end1 = extract_bracket_content(text, pos + len(marker))
        if c1 is None:
            result.append(text[pos:pos + len(marker) + 1])
            i = pos + len(marker) + 1
            continue

        # Extract second bracket content
        c2, end2 = extract_bracket_content(text, end1)
        if c2 is None:
            result.append(text[pos:pos + len(marker) + 1 + len(c1) + 1])
            i = end1
            continue

        # Both brackets extracted successfully
        # For short-or-long: keep both short and long versions
        result.append(f'{c1} ({c2})' if c1 != c2 else c1)
        i = end2

    return ''.join(result)


def _balanced_sub(text, marker, transform_fn):
    """
    Find all `marker`... balanced close paren, call transform_fn(full_text),
    replace the match with the result.
    transform_fn receives the full text of the match (including marker).
    """
    result = []
    i = 0
    marker_len = len(marker)
    while i < len(text):
        pos = text.find(marker, i)
        if pos == -1:
            result.append(text[i:])
            break
        result.append(text[i:pos])
        close = find_matching_close(text, pos + marker_len, '(', ')', depth=1)
        if close == -1:
            result.append(text[pos:pos + marker_len])
            i = pos + marker_len
            continue
        full = text[pos:close + 1]
        result.append(transform_fn(full))
        i = close + 1
    return ''.join(result)


def strip_inline_calls(text):
    """Process various #function[...] calls with bracket matching."""

    # ── info[...] → unwrap content ──
    text = _match_bracket_block(text, '#info')

    # ── small[...] → unwrap content ──
    text = _match_bracket_block(text, '#small')

    # ── checked-list[...] → unwrap content ──
    text = _match_bracket_block(text, '#checked-list')

    # ── nav-separation[...] → remove ──
    text = _match_bracket_block(text, '#nav-separation')

    # ── modifier-list[...] → remove ──
    # We use same bracket matching but discard content
    text = _match_bracket_block(text, '#modifier-list')

    # ── short-or-long[short][long] → short ──
    text = _match_double_bracket_block(text, '#short-or-long')

    # ── details[summary][body] → **summary** \n body ──
    # (handled separately because it needs transformation)
    result = []
    i = 0
    while i < len(text):
        pos = text.find('#details[', i)
        if pos == -1:
            result.append(text[i:])
            break
        result.append(text[i:pos])
        c1, end1 = extract_bracket_content(text, pos + 8)  # len('#details')
        if c1 is None:
            result.append(text[pos:pos + 9])
            i = pos + 9
            continue
        c2, end2 = extract_bracket_content(text, end1)
        if c2 is None:
            result.append('#details[' + c1 + ']')
            i = end1
            continue
        result.append(f'*{c1.strip()}*\n\n{c2.strip()}')
        i = end2
    text = ''.join(result)

    return text


def _replace_docs_figure(full_text):
    """Replace docs-figure(...) with filename + alt text (plain paragraphs)."""
    fname_match = re.search(r'"([^"]*\.(png|jpg|jpeg|gif|svg|pdf|webp))"', full_text)
    alt_match = re.search(r'alt:\s*"([^"]*)"', full_text)
    if fname_match:
        caption = f'*Figure:* `{fname_match.group(1)}`'
        if alt_match:
            caption += f'\n\n*{alt_match.group(1)}*'
        return f'\n{caption}\n'
    return '\n*Figure:* (unnamed)\n'


def strip_inline_paren_calls(text):
    """Process #function(...) calls with parenthesized arguments."""

    # ── pr(n) → bare GitHub PR URL (pandoc auto-links bare URLs) ──
    def replace_pr(m):
        num = m.group(1)
        return f'https://github.com/typst/typst/pull/{num}'
    text = re.sub(r'#pr\((\d+)\)', replace_pr, text)

    # ── pr(n, repo: "user/repo") ──
    def replace_pr_repo(m):
        num = m.group(1)
        repo = m.group(2)
        return f'https://github.com/{repo}/pull/{num}'
    text = re.sub(r'#pr\((\d+),\s*repo:\s*"([^"]*)"\)', replace_pr_repo, text)

    # ── issue(n) → bare GitHub issue URL ──
    def replace_issue(m):
        num = m.group(1)
        return f'https://github.com/typst/typst/issues/{num}'
    text = re.sub(r'#issue\((\d+)\)', replace_issue, text)

    # ── gh("name") → bare GitHub profile URL ──
    def replace_gh(m):
        name = m.group(1)
        return f'https://github.com/{name}'
    text = re.sub(r'#gh\("([^"]*)"\)', replace_gh, text)

    # ── repo("name") → bare GitHub repo URL ──
    def replace_repo(m):
        name = m.group(1)
        return f'https://github.com/{name}'
    text = re.sub(r'#repo\("([^"]*)"\)', replace_repo, text)

    # ── kbd("text") → `text` ──
    text = re.sub(r'#kbd\("([^"]*)"\)', r'`\1`', text)

    # ── icon(...) → remove ──
    text = re.sub(r'#icon\([\s\S]*?\)', '', text)

    # ── use-icon(...) → remove ──
    text = re.sub(r'#use-icon\([\s\S]*?\)', '', text)

    # ── section-outline(...) → extract title as heading ──
    def replace_section_outline(m):
        full = m.group(0)
        tm = re.search(r'title:\s*\[([\s\S]*?)\]', full)
        if tm:
            title = tm.group(1).strip()
            return f'\n== {title}\n'
        return ''
    text = re.sub(r'#section-outline\([\s\S]*?\)', replace_section_outline, text)

    # ── ty-pill(...) → extract first argument ──
    text = re.sub(r'#ty-pill\(([\s\S]*?)\)', lambda m: m.group(1).split(',')[0].strip(), text)

    # ── deprecation(...) → remove ──
    text = re.sub(r'#deprecation\([\s\S]*?\)', '', text)

    # ── insertion(...) → try to extract fallback content ──
    def replace_insertion(full_text):
        fallback_match = re.search(r'fallback:\s*\[([\s\S]*?)\]', full_text)
        if fallback_match:
            return fallback_match.group(1)
        return ''
    text = _balanced_sub(text, '#insertion(', replace_insertion)

    # ── docs-figure(...) → note as blockquote, keep filename and alt text for context ──
    text = _balanced_sub(text, '#docs-figure(', _replace_docs_figure)

    # ── #docs-table(...) → convert to native #table(...) call ──
    def replace_docs_table(full_text):
        inner = full_text[len('#docs-table('):-1]
        columns = 0
        header_idx = inner.find('table.header')
        if header_idx >= 0:
            pos = header_idx + len('table.header')
            while pos < len(inner) and inner[pos] in ' \t\n\r':
                pos += 1
            while pos < len(inner) and inner[pos] == '[':
                content, end = extract_bracket_content(inner, pos)
                if content is not None:
                    columns += 1
                    pos = end
                    while pos < len(inner) and inner[pos] in ' \t\n\r':
                        pos += 1
                else:
                    break
        if columns == 0:
            columns = 1
        flat = re.sub(r'\s+', ' ', inner).strip().rstrip(',').rstrip()
        return f'#table(columns: {columns}, {flat})\n'
    text = _balanced_sub(text, '#docs-table(', replace_docs_table)

    # ── #image(...) → keep as valid Typst (pandoc converts to Markdown image) ──
    # (already valid Typst, no change needed except for external-asset images)

    # ── labelled(...) → unwrap ──
    # labelled(content, label) → just keep content
    text = re.sub(r'#labelled\(([^,]*),\s*<[^>]*>\)', r'\1', text)

    # ── link("url")[text] → keep as Typst link (pandoc handles it) ──
    # (already valid Typst, no change needed)

    # ── #link("url") → keep as Typst link (pandoc converts to <url>)

    # ── big-nav-button(...) → remove ──
    text = re.sub(r'#big-nav-button\([\s\S]*?\)', '', text)

    # ── #breaking → *(Breaking change)* ──
    text = re.sub(r'#breaking', '*(Breaking change)*', text)

    # ── #minor-breaking → *(Minor breaking change)* ──
    text = re.sub(r'#minor-breaking', '*(Minor breaking change)*', text)

    # ── #example(...) → extract code block inside ──
    def replace_example_block(full_text):
        code_match = re.search(r'```[\s\S]*?```', full_text)
        if code_match:
            block = code_match.group(0)
            result = re.sub(r'^```\w*', '```typ', block, count=1)
            return result
        return ''
    text = _balanced_sub(text, '#example(', replace_example_block)

    return text


# ── Step 4.75: Strip content wrappers, #let, #context, etc. ────────


def _strip_call_with_bracket(text, marker, extract_title=False):
    """
    Remove `marker(...)[body]` and replace with just the body content.
    Uses balanced paren matching for the args and balanced bracket
    matching for the body.
    If extract_title is True, extracts `title: "..."` from the args and
    prepends it as a Typst heading before the body. Also demotes body
    headings by one level so the title H1 is unique.
    """
    result = []
    i = 0
    title_extracted = False
    while i < len(text):
        pos = text.find(marker + '(', i)
        if pos == -1:
            result.append(text[i:])
            break
        result.append(text[i:pos])
        paren_end = find_matching_close(text, pos + len(marker), '(', ')')
        if paren_end == -1:
            result.append(text[pos:pos + len(marker)])
            i = pos + len(marker)
            continue
        # Extract title from parenthesized args if requested
        if extract_title:
            args_text = text[pos + len(marker) + 1:paren_end]
            tm = re.search(r'\btitle\s*:\s*"([^"]*)"', args_text)
            if tm:
                result.append(f'= {tm.group(1)}\n\n')
                title_extracted = True
            # Also extract context { ... } blocks from args (they contain include directives)
            for cm in re.finditer(r'context\s*\{', args_text):
                brace_start = cm.start() + len(cm.group(0)) - 1  # position of {
                brace_end = find_matching_close(args_text, brace_start, '{', '}')
                if brace_end != -1:
                    inner = args_text[brace_start+1:brace_end].strip()
                    # Filter out set heading(...) and other show/set rules
                    filtered_lines = [ln for ln in inner.split('\n')
                                      if not ln.strip().startswith('set ')
                                      and not ln.strip().startswith('#set ')]
                    inner = '\n'.join(filtered_lines).strip()
                    if inner:
                        result.append(inner + '\n')
        # Check for content block after parens
        body_start = paren_end + 1
        if body_start < len(text) and text[body_start] == '[':
            body, body_end = extract_bracket_content(text, body_start)
            if body is not None:
                result.append(body)
                i = body_end
                continue
        # No bracket body — remove just the paren call
        i = paren_end + 1
    text = ''.join(result)

    # If a title was extracted, demote all body headings by one level
    if title_extracted:
        def _demote_heading(m):
            indent = m.group(1)
            equals = m.group(2)
            return f'{indent}{"=" * (len(equals) + 1)} '
        # Demote all headings except the first one (the title)
        lines = text.split('\n')
        first_heading_found = False
        for idx, line in enumerate(lines):
            if not first_heading_found and line.startswith('= '):
                first_heading_found = True
                continue  # Skip the title heading
            m = re.match(r'^( *)(=+) ', line)
            if m:
                indent = m.group(1)
                equals = m.group(2)
                lines[idx] = f'{indent}{"=" * (len(equals) + 1)} ' + line[m.end():]
        text = '\n'.join(lines)

    return text


def _unwrap_side_by_side(text):
    """
    Unwrap #side-by-side(...) or #side-by-side(...)[...][...] keeping inner content.
    - paren-arg form: #side-by-side(fig1, fig2) → fig1, fig2 (keep inner)
    - bracket form: #side-by-side(0.5)[left][right] → leftright (keep ALL brackets)
    """
    result = []
    i = 0
    marker = '#side-by-side'
    while i < len(text):
        pos = text.find(marker + '(', i)
        if pos == -1:
            result.append(text[i:])
            break
        result.append(text[i:pos])
        close = find_matching_close(text, pos + len(marker), '(', ')')
        if close == -1:
            result.append(text[pos:pos + len(marker)])
            i = pos + len(marker)
            continue
        # Keep inner paren content if no brackets follow (call-with-args form)
        body_start = close + 1
        has_brackets = body_start < len(text) and text[body_start] == '['
        if not has_brackets:
            result.append(text[pos + len(marker) + 1:close])
        # Keep all [...] bracket bodies
        body_end = body_start
        while body_end < len(text) and text[body_end] == '[':
            content, end = extract_bracket_content(text, body_end)
            if content is None:
                break
            result.append(content)
            body_end = end
        i = body_end if body_end > body_start else close + 1
    return ''.join(result)


def _handle_symbols_section(text):
    """
    Replace #symbols-section(...)[body] with body + placeholder.
    
    Detects whether the section is for symbols (mod: sym) or emojis (mod: emoji)
    and inserts the appropriate placeholder: SYMBOLS_SECTION_SYMBOLS or SYMBOLS_SECTION_EMOJI.
    Also extracts the title parameter and stores it for later insertion.
    Returns (modified_text, list_of_titles).
    """
    result = []
    titles = []
    i = 0
    marker = '#symbols-section'
    while i < len(text):
        pos = text.find(marker + '(', i)
        if pos == -1:
            result.append(text[i:])
            break
        result.append(text[i:pos])
        paren_end = find_matching_close(text, pos + len(marker), '(', ')')
        if paren_end == -1:
            result.append(text[pos:pos + len(marker)])
            i = pos + len(marker)
            continue
        args = text[pos + len(marker) + 1:paren_end]
        is_emoji = 'mod: emoji' in args or 'mod : emoji' in args
        # Extract title from args
        tm = re.search(r'\btitle\s*:\s*"([^"]*)"', args)
        title = tm.group(1) if tm else None
        body_start = paren_end + 1
        if body_start < len(text) and text[body_start] == '[':
            body, body_end = extract_bracket_content(text, body_start)
            if body is not None:
                # Store title for later insertion (after heading demotion)
                if title:
                    titles.append(title)
                result.append(body.strip())
                if is_emoji:
                    result.append('\n\nSYMBOLS_SECTION_EMOJI\n')
                else:
                    result.append('\n\nSYMBOLS_SECTION_SYMBOLS\n')
                i = body_end
                continue
        i = paren_end + 1
    return ''.join(result), titles


def strip_content_wrappers(text):
    """Remove #docs-chapter, #docs-category, #side-by-side, #symbols-section wrappers."""
    text, section_titles = _handle_symbols_section(text)
    text = _unwrap_side_by_side(text)
    text = _strip_call_with_bracket(text, '#docs-chapter', extract_title=True)
    text = _strip_call_with_bracket(text, '#docs-category', extract_title=True)
    return text


def strip_let_blocks(text):
    """Remove all top-level #let statements.
    
    Only strips #let at the start of a line (after optional whitespace),
    preserving #let inside code blocks (already protected by placeholders).
    Removes multi-line let blocks too (balanced braces/brackets/parens).
    """
    lines = text.split('\n')
    result = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if re.match(r'^(\s*)#let\s', line):
            # Collect all lines until braces/brackets/parens are balanced
            i += 1
            combined = line
            brace_depth = combined.count('{') - combined.count('}')
            paren_depth = combined.count('(') - combined.count(')')
            bracket_depth = combined.count('[') - combined.count(']')
            while i < len(lines) and (brace_depth > 0 or paren_depth > 0 or bracket_depth > 0):
                combined = lines[i]
                brace_depth += combined.count('{') - combined.count('}')
                paren_depth += combined.count('(') - combined.count(')')
                bracket_depth += combined.count('[') - combined.count(']')
                i += 1
            continue
        result.append(line)
        i += 1
    return '\n'.join(result)


def _extract_context_if_block(rest):
    """Extract content from #context if ... [...] else [...] blocks.
    Returns (first_content, second_content, end_pos_in_rest) or None.
    """
    # Check for #context if ... with either [...] or {...} branches
    # Find first [ or { after the condition
    rest_stripped = rest.lstrip()
    cond_end = len(rest) - len(rest_stripped)
    
    # Find opening bracket: either [ or {
    first_open = rest.find('[')
    first_brace = rest.find('{')
    if first_open == -1 and first_brace == -1:
        return None
    
    # Use whichever comes first
    if first_brace == -1 or (first_open != -1 and first_open < first_brace):
        first_char = '['
        first_pos = first_open
        is_bracket = True
    else:
        first_char = '{'
        first_pos = first_brace
        is_bracket = False
    
    # Extract first block content
    if is_bracket:
        c1, end1 = extract_bracket_content(rest, first_pos)
    else:
        close1 = find_matching_close(rest, first_pos, '{', '}')
        if close1 == -1:
            return None
        c1 = rest[first_pos + 1:close1]
        end1 = close1 + 1
    if c1 is None:
        return None
    
    # Check for 'else' after first block
    after_first = rest[end1:].lstrip()
    if after_first.startswith('else '):
        after_else = after_first[5:].lstrip()
        # Extract second block (same type or different)
        sec_open = after_else.find('[')
        sec_brace = after_else.find('{')
        use_bracket = True
        sec_pos = -1
        if sec_open == -1 and sec_brace == -1:
            sec_pos = -1
        elif sec_brace == -1 or (sec_open != -1 and sec_open < sec_brace):
            sec_pos = sec_open
            use_bracket = True
        else:
            sec_pos = sec_brace
            use_bracket = False
        
        if sec_pos != -1:
            if use_bracket:
                c2, end2 = extract_bracket_content(after_else, sec_pos)
            else:
                close2 = find_matching_close(after_else, sec_pos, '{', '}')
                if close2 == -1:
                    c2 = None
                else:
                    c2 = after_else[sec_pos + 1:close2]
                    end2 = close2 + 1
            if c2 is not None:
                return (c1, c2, end1, len(rest) - len(after_else) + end2)
    
    # No else — return just first content
    return (c1, None, end1, end1)


def strip_context_blocks(text):
    """
    Handle #context blocks:
    - #context if ... [...] else [...] or #context if ... {...} else {...} → keep both branches' content
    - #context [...]  → unwrap (keep content)
    - #context { ... }  → try to extract text content from the code block
    """
    result = []
    i = 0
    while i < len(text):
        pos = text.find('#context', i)
        if pos == -1:
            result.append(text[i:])
            break
        result.append(text[i:pos])
        
        raw = text[pos + 8:]
        rest = raw.lstrip()
        offset = pos + 8 + (len(raw) - len(rest))
        
        # #context if ... [...]/{\...} else [...]/{\...}
        if rest.startswith('if '):
            extracted = _extract_context_if_block(rest)
            if extracted is not None:
                c1, c2, end1, end_pos = extracted
                if 'target()' in rest:
                    # target() is runtime only — keep only the first branch
                    result.append(c1)
                elif c2 is not None:
                    result.append(c1 + '\n' + c2)
                else:
                    result.append(c1)
                i = offset + end_pos
                continue
            result.append(text[pos:pos + 8])
            i = pos + 8
            continue
        
        # #context [...]  → unwrap
        if rest.startswith('['):
            content, end = extract_bracket_content(rest, 0)
            if content is not None:
                result.append(content)
                i = offset + end
                continue
        
        # #context { ... }  → try to extract text, else remove
        if rest.startswith('{'):
            close = find_matching_close(rest, 0, '{', '}')
            if close != -1:
                inner = rest[1:close]
                # Keep lines that are not #-prefixed function calls
                # (but keep #include lines as they become links)
                inner_lines = [ln for ln in inner.split('\n')
                               if not ln.strip().startswith('#')
                               or ln.strip().startswith('#include')]
                extracted = '\n'.join(inner_lines).strip()
                if extracted:
                    result.append(extracted)
                i = offset + close + 1
                continue
        
        # Not a recognised pattern — leave as-is
        result.append(text[pos:pos + 8])
        i = pos + 8
    
    return ''.join(result)


def strip_remaining_custom_calls(text):
    """Strip remaining custom function calls that pandoc can't resolve."""
    # #symbol-shorthand-list(...) → remove
    text = re.sub(r'#symbol-shorthand-list\([\s\S]*?\)', '', text)
    # Remove empty shorthand sub-section headings (their list content was stripped)
    text = re.sub(r'^[ \t]*==\s+Within\s+(Markup|Math)\s+Mode(?:\s+<[^>]+>)?\s*$\n?', '', text, flags=re.MULTILINE)
    # (ty-pill handled in strip_inline_paren_calls)
    # #flyout-template() or flyout-template() → remove (latter after context block stripping)
    text = re.sub(r'#?flyout-template\(\)', '', text)
    # #copy-button() → remove
    text = re.sub(r'#copy-button\(\)', '', text)
    # stdx.* references → remove (not available outside cargo docit)
    text = re.sub(r'\bstdx\.\w+(?:\.\w+)*', '', text)
    # #link(changelogs.xxx) → resolve to proper Markdown link using stored URLs
    def _replace_changelog_link(m):
        name = m.group(1)
        display = m.group(2)
        url = _CHANGELOG_URLS.get(name, '')
        return f'[{display}]({url})'
    text = re.sub(r'#link\(changelogs\.(\w+)\)\[([^\]]*)\]', _replace_changelog_link, text)
    def _replace_changelog_link_fragment(m):
        name = m.group(1)
        fragment = m.group(2)
        display = m.group(3)
        url = _CHANGELOG_URLS.get(name, '')
        return f'[{display}]({url}{fragment})'
    text = re.sub(r'#link\(changelogs\.(\w+)\s*\+\s*"([^"]*)"\)\[([^\]]*)\]', _replace_changelog_link_fragment, text)
    # #link(changelogs.xxx) without display text → generate bare link
    def _replace_changelog_bare(m):
        name = m.group(1)
        url = _CHANGELOG_URLS.get(name, '')
        return f'[{name} changelog]({url})'
    text = re.sub(r'#link\(changelogs\.(\w+)(?:\s*\+\s*"[^"]*")?\)', _replace_changelog_bare, text)
    # #html.xxx(...) calls → remove (moved here so code blocks are protected by placeholders)
    # Protect inline code so #[#html.xxx(...)] examples inside backticks survive
    text, _html_inline_spans = _save_inline_code(text)
    text = re.sub(r'#html\.\w+\([\s\S]*?\)\s*', '', text)
    text = _restore_inline_code(text, _html_inline_spans)
    # info[...] without # (extracted from #context blocks) → unwrap content
    text = _match_bracket_block(text, 'info')
    # docs-figure(...) without # (unwrapped from #side-by-side or context blocks) → blockquote
    text = _balanced_sub(text, 'docs-figure(', _replace_docs_figure)
    # Clean trailing commas from function argument boundaries
    text = re.sub(r',\s*\n', '\n', text)
    # #include "file.typ" → reference link (can't resolve cross-file includes in single-pass pipeline)
    text = re.sub(r'^[ \t]*(?:#)?include\s+"([^"]+)"\s*$',
                  lambda m: f'- [{m.group(1).replace(".typ", ".md")}]({m.group(1).replace(".typ", ".md")})',
                  text, flags=re.MULTILINE)
    return text


def strip_for_loops(text):
    """Remove #for loops (which are scripting constructs, not document content)."""
    result = []
    i = 0
    while i < len(text):
        pos = text.find('#for ', i)
        if pos == -1:
            result.append(text[i:])
            break
        result.append(text[i:pos])
        # Find the opening { for the for loop body
        brace = text.find('{', pos)
        if brace == -1 or brace > text.find('\n', pos):
            result.append(text[pos:pos + 4])
            i = pos + 4
            continue
        close = find_matching_close(text, brace, '{', '}')
        if close == -1:
            result.append(text[pos:pos + 4])
            i = pos + 4
            continue
        i = close + 1
    return ''.join(result)


# ── Step 5: Handle cross-references ───────────────────────────────


def _replace_ref_bracket(text, prefix_regex):
    """
    Replace cross-refs like `@prefix[content]` with just `content`,
    using balanced bracket matching. prefix_regex must be a compiled
    regex that matches the `@...` part (without the `[`).
    Runs iteratively until no more matches.
    """
    result = []
    i = 0
    pattern = re.compile(prefix_regex)
    while i < len(text):
        m = pattern.search(text, i)
        if not m:
            result.append(text[i:])
            break
        result.append(text[i:m.start()])
        if m.end() < len(text) and text[m.end()] == '[':
            close = find_matching_close(text, m.end() + 1, '[', ']', depth=1)
            if close > 0:
                result.append(text[m.end() + 1:close])
                i = close + 1
                continue
        # No bracket — keep as-is (bare ref, handle below)
        result.append(text[m.start():m.end()])
        i = m.end()
    return ''.join(result)


def _save_inline_code(text):
    """Protect inline code spans from @-ref conversion by replacing with placeholders."""
    spans = {}
    counter = [0]

    def _replace(m):
        ph = f'\x00IC{counter[0]}\x00'
        counter[0] += 1
        spans[ph] = m.group(0)
        return ph

    # Match backtick-delimited inline code spans (single, double, triple backticks)
    # avoiding fenced code blocks (``` at line start with optional lang)
    # Fenced code blocks already protected by extract_code_blocks, but handle
    # any that slipped through
    protected = re.sub(r'(?<!\\)(`+).*?\1(?!`)', _replace, text)
    return protected, spans


def _restore_inline_code(text, spans):
    """Restore inline code spans from placeholders."""
    for ph, orig in spans.items():
        text = text.replace(ph, orig)
    return text


def convert_references(text):
    """
    Convert all @-prefixed cross-references to plain Typst text.
    
    Pre-processor output must be valid Typst for pandoc.
    Cross-refs with display text → plain text (text only)
    Bare cross-refs → code span (`refname`)
    """
    # Protect inline code spans from @-conversion
    text, inline_spans = _save_inline_code(text)

    # Bracketed cross-refs: @prefix[content] → content
    # (order matches most specific patterns first)
    text = _replace_ref_bracket(text, r'@(reference|tutorial|guides|changelog):[\w.-]+:[\w.-]+')
    text = _replace_ref_bracket(text, r'@(reference|tutorial|guides|changelog):[\w.-]+')
    text = _replace_ref_bracket(text, r'@function:[\w][\w-]*')
    text = _replace_ref_bracket(text, r'@[\w][\w-]*\.[\w][\w-]*\.[\w][\w-]*')
    text = _replace_ref_bracket(text, r'@[\w][\w-]*\.[\w][\w-]*')
    text = _replace_ref_bracket(text, r'@[\w][\w-]*:[\w][\w-]*:[\w.-]+')
    text = _replace_ref_bracket(text, r'@[\w][\w-]*:[\w.-]+')
    # Catch-all: @ref[display text] → display text
    # Catches simple @funcname[text] not matched by more specific patterns above
    text = _replace_ref_bracket(text, r'@[\w][\w-]*')

    # Bare cross-refs (no brackets): @ref → `ref`
    text = re.sub(
        r'@(reference|tutorial|guides|changelog):([\w.-]+):([\w.-]+)',
        r'\3',
        text,
    )
    text = re.sub(
        r'@(\w[\w-]+):(\w[\w-]+):([\w.-]+)',
        r'\3',
        text,
    )
    text = re.sub(
        r'@(reference|tutorial|guides|changelog):([\w.-]+)',
        r'\2',
        text,
    )
    text = re.sub(
        r'@function:(\w[\w-]+)',
        r'`\1`',
        text,
    )
    text = re.sub(
        r'@(\w[\w-]+)\.(\w[\w-]+)\.(\w[\w-]+)',
        r'`\1.\2.\3`',
        text,
    )
    text = re.sub(
        r'@(\w[\w-]+)\.(\w[\w-]+)',
        r'`\1.\2`',
        text,
    )
    text = re.sub(
        r'@(\w[\w-]+):([\w-]+)',
        r'\2',
        text,
    )
    text = re.sub(
        r'@(\w[\w-]*)',
        r'`\1`',
        text,
    )

    # Restore inline code spans
    text = _restore_inline_code(text, inline_spans)

    return text


# ── Step 6: Clean code blocks ────────────────────────────────────


def clean_code_blocks(text):
    """Handle example code blocks and hidden line markers.

    Robustly handles fenced code blocks with 3+ backticks,
    matching open/close fence counts, and inner fences with
    fewer backticks. Also converts `example` language to `typ`.
    """
    lines = text.split('\n')
    result = []
    i = 0
    while i < len(lines):
        line = lines[i]
        # Detect a fenced code block opening: optional indent + ```+ optionally followed by lang
        m = re.match(r'^(\s*)(```+)(\w*)$', line)
        if m:
            indent = m.group(1)
            fence = m.group(2)
            lang = m.group(3)
            open_count = len(fence)
            indent_len = len(indent)
            i += 1

            # Collect content lines until we find a matching close fence
            content_lines = []
            closed = False
            while i < len(lines):
                cl = lines[i]
                # Check if this line is a closing fence (>= open_count backticks)
                cm = re.match(r'^(\s*)(```+)$', cl)
                if cm and len(cm.group(2)) >= open_count:
                    closed = True
                    i += 1
                    break
                content_lines.append(cl)
                i += 1

            # Process content: convert example language to typ
            cleaned = []
            for cl in content_lines:
                cleaned.append(cl)

            # Determine output language
            out_lang = 'typ' if lang == 'example' else lang

            if closed:
                result.append(f'{indent}{fence}{out_lang}')
                result.extend(cleaned)
                result.append(f'{indent}{fence}')
            else:
                # Unclosed block — emit as-is
                result.append(f'{indent}{fence}{lang}')
                result.extend(cleaned)

            continue

        result.append(line)
        i += 1

    return '\n'.join(result)


def convert_inline_triple_backticks(text):
    """Convert inline ``` to single or double `` for correct Markdown inline code.

    In Typst, triple backticks delimit inline code. After fenced code blocks are
    extracted (as placeholders), any remaining ``` sequences are inline code.
    Pandoc treats ``` at line boundaries as fenced code block delimiters.

    Conversion strategy:
    - Content WITHOUT backticks → single backticks (`content`)
    - Content WITH backticks → double backticks (``content with ` backtick``)

    This avoids Pandoc misinterpreting ``` or ``lang as fenced code blocks.
    """
    def _convert(m):
        content = m.group(1)
        if '`' in content:
            return '``' + content + '``'
        else:
            return '`' + content + '`'
    return re.sub(r'```(.*?)```', _convert, text)


# ── Code-block isolation ─────────────────────────────────────────


def extract_code_blocks(text):
    """Extract fenced code blocks (indented or not) and replace with placeholders.

    Returns (modified_text, {placeholder: original_block}).
    This prevents regex steps from touching content inside code blocks.
    """
    lines = text.split('\n')
    result = []
    blocks = {}
    counter = [0]
    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.match(r'^(\s*)(```+)(\w*)$', line)
        if m:
            indent = m.group(1)
            fence = m.group(2)
            lang = m.group(3)
            oc = len(fence)
            start = i
            i += 1
            content_lines = []
            closed = False
            while i < len(lines):
                cl = lines[i]
                cm = re.match(r'^(\s*)(```+)$', cl)
                if cm and cm.group(2) and len(cm.group(2)) >= oc:
                    closed = True
                    i += 1
                    break
                content_lines.append(cl)
                i += 1
            orig = '\n'.join(lines[start:i])
            # Strip >>>/<<< annotation markers from code block content
            orig_lines = orig.split('\n')

            # Detect marker_base: the indentation of the >>> markers themselves
            marker_base = None
            for cl in orig_lines:
                s = cl.lstrip()
                if s.startswith('>>>'):
                    marker_base = len(cl) - len(s)
                    break

            cleaned_lines = []
            was_marker = []  # track in sync with cleaned_lines
            for idx, cl in enumerate(orig_lines):
                s = cl.lstrip()
                if s.startswith('>>> ') or s.startswith('>>>'):
                    # Strip the >>> prefix, preserving the remaining indentation
                    if s.startswith('>>> '):
                        cleaned_lines.append(cl[:len(cl)-len(s)] + s[4:])
                    else:
                        cleaned_lines.append(cl[:len(cl)-len(s)] + s[3:])
                    was_marker.append(True)
                    continue
                if s.startswith('<<< '):
                    # Skip <<< lines entirely (don't add to cleaned_lines or was_marker)
                    continue
                else:
                    cleaned_lines.append(cl)
                    was_marker.append(False)

            # Normalize indentation: find the baseline from non-marker content lines
            # and shift marker content so it aligns with that baseline.
            # This ensures code inside #example(...) blocks is properly nested.
            non_marker_indents = []
            for i_ln, ln in enumerate(cleaned_lines):
                if not was_marker[i_ln] and ln.strip():
                    non_marker_indents.append(len(ln) - len(ln.lstrip()))
            if non_marker_indents:
                baseline = min(non_marker_indents)
            elif marker_base:
                baseline = marker_base
            else:
                baseline = 0

            shift = baseline - (marker_base or 0)
            if shift != 0:
                normalized = []
                for i_ln, ln in enumerate(cleaned_lines):
                    is_fence = bool(re.match(r'^\s*`{3,}', ln))
                    if was_marker[i_ln] and ln.strip() and not is_fence:
                        current_indent = len(ln) - len(ln.lstrip())
                        new_indent = max(0, current_indent + shift)
                        normalized.append(' ' * new_indent + ln.lstrip())
                    else:
                        normalized.append(ln)
                cleaned_lines = normalized

            orig = '\n'.join(cleaned_lines)
            ph = f'__CODEBLOCK_{counter[0]}__'
            counter[0] += 1
            blocks[ph] = orig
            result.append(ph)
        else:
            result.append(line)
            i += 1
    return '\n'.join(result), blocks


def restore_code_blocks(text, blocks):
    """Put code blocks back in place of placeholders."""
    for ph, orig in blocks.items():
        text = text.replace(ph, orig)
    return text


# ── Step 7: Final cleanup ─────────────────────────────────────────


def _dedent_text(text):
    """Remove common leading whitespace from all non-empty lines."""
    lines = text.split('\n')
    non_empty = [ln for ln in lines if ln.strip()]
    if non_empty:
        min_indent = min(len(ln) - len(ln.lstrip()) for ln in non_empty)
        if min_indent > 0:
            lines = [ln[min_indent:] if ln.strip() else ln for ln in lines]
    return '\n'.join(lines)


def strip_heading_labels(text):
    """Strip <label> from Typst heading lines: = Title <label> → = Title
    Only operates on lines outside fenced code blocks."""
    lines = text.split('\n')
    result = []
    in_code_block = False
    for line in lines:
        if line.strip().startswith('```'):
            in_code_block = not in_code_block
            result.append(line)
            continue
        if in_code_block:
            result.append(line)
            continue
        result.append(re.sub(r'^(\s*=+)\s+(.*?)\s+<[^>]+>\s*$', r'\1 \2', line))
    return '\n'.join(result)


def final_cleanup(text):
    """Remove leftover empty lines, trailing whitespace, etc."""
    # Remove empty lines at the start
    text = re.sub(r'^\s*\n', '', text)
    # Collapse 2+ consecutive blank lines into 1
    text = re.sub(r'\n{3,}', '\n\n', text)
    # Remove trailing whitespace on each line
    text = re.sub(r'[ \t]+$', '', text, flags=re.MULTILINE)
    # Remove empty show: lines
    text = re.sub(r'^#show:\s*\n', '', text, flags=re.MULTILINE)
    # Strip >>>/<<< annotation markers (any remaining after code-block extraction)
    text = re.sub(r'^(\s*)>>>\s?', r'\1', text, flags=re.MULTILINE)
    text = re.sub(r'^[ \t]*<<<[^\n]*\n?', '', text, flags=re.MULTILINE)
    # (import fragments cleanup handled by strip_imports)
    return text.strip() + '\n'


# ── Main ──────────────────────────────────────────────────────────


def preprocess_file(input_path, output_path=None):
    """Preprocess a single .typ file."""
    with open(input_path, 'r') as f:
        text = f.read()

    original_len = len(text)
    basename = os.path.basename(input_path)

    # Step 0: Extract code blocks to prevent regex steps from touching them
    text, code_blocks = extract_code_blocks(text)
    initial_code_blocks = code_blocks.copy()
    debug(f"Extracted {len(code_blocks)} code blocks", basename)

    # Step 0.1: Convert inline triple backticks to double backticks
    # (prevents Pandoc from interpreting them as fenced code blocks)
    text = convert_inline_triple_backticks(text)

    # Step 1: Remove imports
    text = strip_imports(text)
    debug(f"After strip_imports: {len(text)} chars", basename)

    # Step 1.5: Extract category docs BEFORE removing show rules
    text, group_docs = extract_category_docs(text)
    if group_docs:
        debug(f"Extracted {len(group_docs)} group docs sections", basename)

    # Step 2: Remove show rules
    text = strip_show_rules(text)
    debug(f"After strip_show_rules: {len(text)} chars", basename)

    # Step 2.5: Restore code blocks so #example(...) processing can see them
    text = restore_code_blocks(text, code_blocks)
    debug(f"After restore_code_blocks: {len(text)} chars", basename)

    # Step 3: Handle inline function calls with brackets
    text = strip_inline_calls(text)
    debug(f"After strip_inline_calls: {len(text)} chars", basename)

    # Step 4: Handle inline function calls with parens (includes #example)
    text = strip_inline_paren_calls(text)
    debug(f"After strip_inline_paren_calls: {len(text)} chars", basename)

    # Step 4.25: Re-extract code blocks to protect content from remaining steps
    text, code_blocks = extract_code_blocks(text)
    debug(f"Re-extracted {len(code_blocks)} code blocks for protection", basename)

    # Step 4.5: Strip content wrappers (#docs-chapter, #side-by-side, etc.)
    text = strip_content_wrappers(text)
    debug(f"After strip_content_wrappers: {len(text)} chars", basename)

    # Step 4.55: Extract changelogs URL map before #let blocks strip it
    global _CHANGELOG_URLS
    _CHANGELOG_URLS.clear()
    _extract_changelogs(text)

    # Step 4.6: Strip #let blocks (infrastructure code)
    text = strip_let_blocks(text)
    debug(f"After strip_let_blocks: {len(text)} chars", basename)

    # Step 4.7: Strip #context blocks
    text = strip_context_blocks(text)
    debug(f"After strip_context_blocks: {len(text)} chars", basename)

    # Step 4.8: Strip remaining custom calls
    text = strip_remaining_custom_calls(text)
    debug(f"After strip_remaining_custom_calls: {len(text)} chars", basename)

    # Step 4.85: Strip #for loops
    text = strip_for_loops(text)
    debug(f"After strip_for_loops: {len(text)} chars", basename)

    # Step 4.9: Restore code blocks before cross-ref conversion
    text = restore_code_blocks(text, code_blocks)
    debug(f"After restore_code_blocks: {len(text)} chars", basename)

    # Step 4.95: Re-extract code blocks before convert_references
    text, code_blocks = extract_code_blocks(text)
    debug(f"Re-extracted {len(code_blocks)} code blocks", basename)

    # Step 5: Convert cross-references
    text = convert_references(text)
    debug(f"After convert_references: {len(text)} chars", basename)

    # Restore code blocks and clean them
    text = restore_code_blocks(text, code_blocks)
    text = clean_code_blocks(text)
    debug(f"After clean_code_blocks: {len(text)} chars", basename)

    # Process and append extracted group docs
    if group_docs:
        for doc in group_docs:
            # Dedent structural indentation from inside Typst data structures
            doc = _dedent_text(doc)
            # Strip heading labels from group doc content
            doc = strip_heading_labels(doc)
            # Demote content headings by two Typst levels so they sit below
            # the == Title wrapper (e.g. = Example → === Example under == Roots)
            idx = doc.find('\n')
            if idx != -1:
                wrapper = doc[:idx]
                rest = doc[idx:]
                rest = re.sub(r'^(\s*)(=+) ', r'\1==\2 ', rest, flags=re.MULTILINE)
                doc = wrapper + rest
            # Restore code blocks from Step 0 extraction
            doc = restore_code_blocks(doc, initial_code_blocks)
            # Extract, convert references, restore
            doc, doc_blocks = extract_code_blocks(doc)
            doc = convert_references(doc)
            doc = restore_code_blocks(doc, doc_blocks)
            doc = clean_code_blocks(doc)
            text += '\n' + doc + '\n'

    # Step 6.9: Strip heading labels before final cleanup
    text = strip_heading_labels(text)
    debug(f"After strip_heading_labels: {len(text)} chars", basename)

    # Step 7: Final cleanup
    text = final_cleanup(text)
    debug(f"Final: {len(text)} chars (was {original_len})", basename)

    if output_path:
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        with open(output_path, 'w') as f:
            f.write(text)
        debug(f"Wrote {output_path}", basename)

    return text


def find_typ_files(root_dir):
    """Find all .typ files under root_dir recursively."""
    typ_files = []
    for dirpath, dirnames, filenames in os.walk(root_dir):
        for fn in filenames:
            if fn.endswith('.typ'):
                typ_files.append(os.path.join(dirpath, fn))
    return sorted(typ_files)


def main():
    import argparse
    parser = argparse.ArgumentParser(description='Preprocess Typst docs for pandoc conversion')
    parser.add_argument('input', help='Input .typ file or directory')
    parser.add_argument('-o', '--output', help='Output file or directory (default: input_clean.typ in same dir)')
    args = parser.parse_args()

    input_path = args.input

    if os.path.isfile(input_path):
        output_path = args.output or input_path.replace('.typ', '_clean.typ')
        preprocess_file(input_path, output_path)
        print(output_path)
    elif os.path.isdir(input_path):
        output_dir = args.output or (input_path.rstrip('/') + '_clean')
        files = find_typ_files(input_path)
        debug(f"Found {len(files)} .typ files in {input_path}")
        processed = []
        for fp in files:
            rel = os.path.relpath(fp, input_path)
            out = os.path.join(output_dir, rel)
            preprocess_file(fp, out)
            processed.append(out)
        print(output_dir)
        debug(f"Processed {len(processed)} files to {output_dir}")
    else:
        print(f"Error: {input_path} not found", file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
