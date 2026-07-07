#!/usr/bin/env python3
"""
Generate symbol-data.json for the Typst docs pipeline.

Steps:
  1. Calls `typst eval` to dump all entries from `sym` and `emoji` modules
     (including sub-modules like `gender`, `control`) as name + repr(value).
  2. Parses the Typst repr() format to extract (variant_name, unicode_value) pairs.
  3. Fetches (or reads a cached) MathClass-15.txt from unicode.org to determine
     the math class of each character.
  4. Outputs symbol-data.json with keys: "symbols" and "emojis".
"""

import json
import os
import re
import subprocess
import sys
import unicodedata
import urllib.request

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# ── Symbol overrides (invisible chars rendered as visible placeholders) ──
SYMBOL_OVERRIDES = {
    "\u0020": "\u2423",  # space → ␣
    "\u00a0": "nbsp",
    "\u202F": "nnbsp",
    "\u00ad": "shy",
    "\u2002": "ensp",
    "\u2003": "emsp",
    "\u2004": "\u2153emsp",
    "\u2005": "\u00BCemsp",
    "\u2006": "\u2159emsp",
    "\u205f": "mmsp",
    "\u2007": "numsp",
    "\u2008": "puncsp",
    "\u2009": "thinsp",
    "\u200a": "hairsp",
    "\u2060": "wjoin",
    "\u200D": "zwj",
    "\u200C": "zwnj",
    "\u200B": "zwsp",
    "\u200E": "lrm",
    "\u200F": "rlm",
}

MATH_CLASS_DATA_URL = (
    "https://www.unicode.org/Public/math/revision-15/MathClass-15.txt"
)
MATH_CLASS_CACHE_PATH = os.path.join(SCRIPT_DIR, "MathClass-15.txt")


# ── Typst eval ─────────────────────────────────────────────────────


def typst_eval(code):
    """Run `typst eval` with the given Typst code and return its output."""
    result = subprocess.run(
        ["typst", "eval", code],
        capture_output=True, text=True, timeout=60,
    )
    if result.returncode != 0:
        print(f"typst eval error: {result.stderr}", file=sys.stderr)
        sys.exit(1)
    raw = result.stdout.strip()
    # typst eval returns the value as a Typst string literal wrapped in "..." 
    # with Typst escape sequences. Strip the outer quotes and unescape.
    if raw.startswith('"') and raw.endswith('"'):
        raw = raw[1:-1]
    raw = _unescape_typst_string(raw)
    return raw


def dump_typst_module(mod_name):
    """Dump all entries in a Typst module as name \\t repr(value) lines."""
    code = f"""
let entries = ()
for (name, s) in dictionary({mod_name}) {{
  entries.push(name + "\\t" + repr(s))
}}
entries.join("\\n")
"""
    return typst_eval(code)


def dump_typst_module_recursive(mod_name):
    """Recursively dump module entries including sub-modules.
    
    Uses \\x00 as record separator because repr(s) can contain \\n.
    """
    code = f"""
let process(mod, prefix) = {{
  let entries = ()
  for (name, s) in dictionary(mod) {{
    if type(s) == module {{
      let nested = process(s, prefix + name + ".")
      for entry in nested {{ entries.push(entry) }}
    }} else {{
      entries.push(prefix + name + "\\t" + repr(s))
    }}
  }}
  entries
}}
process({mod_name}, "").join("\\u{{0000}}")
"""
    return typst_eval(code)


# ── repr() parser ─────────────────────────────────────────────────


def _unescape_typst_string(s):
    """Convert a Typst string literal (with \\u{XXXX} or \\uXXXX escapes) to a Python string."""
    result = []
    i = 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            if s[i + 1] == "u":
                if i + 2 < len(s) and s[i + 2] == "{":
                    # \u{XXXX} escape (with braces)
                    close = s.find("}", i + 3)
                    if close != -1:
                        codepoint = int(s[i + 3:close], 16)
                        result.append(chr(codepoint))
                        i = close + 1
                        continue
                elif i + 6 <= len(s):
                    # \uXXXX escape (exactly 4 hex digits, no braces)
                    hex_str = s[i + 2:i + 6]
                    if all(c in "0123456789abcdefABCDEF" for c in hex_str):
                        result.append(chr(int(hex_str, 16)))
                        i += 6
                        continue
            elif s[i + 1] == "n":
                result.append("\n")
                i += 2
                continue
            elif s[i + 1] == "t":
                result.append("\t")
                i += 2
                continue
            elif s[i + 1] == "\\":
                result.append("\\")
                i += 2
                continue
            elif s[i + 1] == '"':
                result.append('"')
                i += 2
                continue
            elif s[i + 1] == "{":
                result.append("{")
                i += 2
                continue
            elif s[i + 1] == "}":
                result.append("}")
                i += 2
                continue
            elif s[i + 1] == "[":
                result.append("[")
                i += 2
                continue
            elif s[i + 1] == "]":
                result.append("]")
                i += 2
                continue
        result.append(s[i])
        i += 1
    return "".join(result)


def _tokenize_repr(text):
    """Tokenize a line-normalized repr() string into strings, tuples, parens, commas."""
    tokens = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch in "(),":
            tokens.append(ch)
            i += 1
        elif ch == '"':
            # String literal — find closing quote respecting Typst escapes
            j = i + 1
            while j < len(text):
                if text[j] == '"':
                    # Count preceding backslashes to determine if the quote is escaped
                    bs = 0
                    k = j - 1
                    while k >= i and text[k] == '\\':
                        bs += 1
                        k -= 1
                    if bs % 2 == 0:
                        # Even backslashes → quote is not escaped
                        break
                j += 1
            j += 1  # include closing quote
            tokens.append(text[i:j])
            i = j
        elif ch.isspace():
            i += 1
        else:
            # bare word (like "symbol" keyword)
            j = i
            while j < len(text) and text[j] not in "(), \t\n\r":
                j += 1
            tokens.append(text[i:j])
            i = j
    return tokens


def _parse_repr_tokens(tokens, pos=0):
    """Parse tokens into a Python structure (tuple, str, or list)."""
    if pos >= len(tokens):
        return None, pos

    t = tokens[pos]

    if t == "(":
        # Parse tuple: ("a", "b")
        items = []
        pos += 1
        while pos < len(tokens) and tokens[pos] != ")":
            if tokens[pos] == ",":
                pos += 1
                continue
            item, pos = _parse_repr_tokens(tokens, pos)
            if item is not None:
                items.append(item)
        return tuple(items), pos + 1  # skip )

    if t.startswith('"'):
        # String literal — strip quotes and unescape
        inner = t[1:-1]
        return _unescape_typst_string(inner), pos + 1

    # bare word (skip, like "symbol" keyword)
    return None, pos + 1


def parse_symbol_repr(name, repr_str):
    """
    Parse a Typst symbol repr() into a list of (full_variant_name, unicode_value).

    Examples:
      symbol("∧", ("big", "⋀"))     → [("and", "∧"), ("and.big", "⋀")]
      symbol(("t", "⌃"), ("b", "⌄"))  → [("arrowhead.t", "⌃"), ("arrowhead.b", "⌄")]
      symbol("𝔸")                     → [("AA", "𝔸")]
    """
    # Normalize newlines to spaces
    normalized = repr_str.replace("\n", " ").replace("\\\n", " ")

    # Expect: symbol(...)
    m = re.match(r"symbol\((.*)\)$", normalized.strip())
    if not m:
        # Could be a sub-module like <module gender> — skip
        if "<module" in normalized:
            return []
        # fallback: try to extract a single string value
        m2 = re.match(r'"(.+)"', normalized.strip())
        if m2:
            return [(name, _unescape_typst_string(m2.group(1)))]
        return []

    inner = m.group(1).strip()

    # Tokenize and parse
    tokens = _tokenize_repr(inner)
    parsed = []
    i = 0
    while i < len(tokens):
        item, i = _parse_repr_tokens(tokens, i)
        if item is not None:
            parsed.append(item)

    variants = []
    if not parsed:
        return variants

    # First item determines structure
    first = parsed[0]
    if isinstance(first, str):
        # Base variant: symbol("base_value", ...)
        base_value = first
        variants.append((name, base_value))
        for item in parsed[1:]:
            if isinstance(item, tuple) and len(item) == 2:
                var_name, var_value = item
                variants.append((f"{name}.{var_name}", var_value))
            elif isinstance(item, tuple) and len(item) == 1:
                # Single-element tuple: value without a variant name
                variants.append((name, item[0]))
    elif isinstance(first, tuple):
        # Only named variants
        for item in parsed:
            if isinstance(item, tuple) and len(item) == 2:
                var_name, var_value = item
                variants.append((f"{name}.{var_name}", var_value))
            elif isinstance(item, tuple) and len(item) == 1:
                # Single-element tuple: value without a variant name
                variants.append((name, item[0]))

    return variants


# ── Math class lookup ─────────────────────────────────────────────


def ensure_math_class_data():
    """Download MathClass-15.txt if not cached."""
    if os.path.exists(MATH_CLASS_CACHE_PATH):
        return
    print(f"  Downloading {MATH_CLASS_DATA_URL} ...", file=sys.stderr)
    try:
        urllib.request.urlretrieve(MATH_CLASS_DATA_URL, MATH_CLASS_CACHE_PATH)
    except Exception as e:
        print(f"  WARNING: Could not download MathClass data: {e}", file=sys.stderr)
        print(f"  Math classes will be set to None for all symbols.", file=sys.stderr)
        # Create empty file to avoid re-downloading
        with open(MATH_CLASS_CACHE_PATH, "w") as f:
            f.write("")


def load_math_class_map():
    """
    Load the Unicode MathClass-15.txt file and build a dict:
      codepoint (int) → math_class (str)
    """
    ensure_math_class_data()

    # Class mapping from UTR #25 codes to human names
    CLASS_NAMES = {
        "N": "Normal",
        "A": "Alphabetic",
        "B": "Binary",
        "C": "Closing",
        "D": "Diacritic",
        "F": "Fence",
        "G": "Glyph Part",
        "L": "Large",
        "O": "Opening",
        "P": "Punctuation",
        "R": "Relation",
        "S": "Space",
        "U": "Unary",
        "V": "Vary",
        "X": "Special",
    }

    mapping = {}
    with open(MATH_CLASS_CACHE_PATH, "r") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(";")
            if len(parts) < 2:
                continue
            codepoint_str = parts[0].strip()
            class_code = parts[1].strip()
            if class_code not in CLASS_NAMES:
                continue
            # Handle ranges
            if ".." in codepoint_str:
                start, end = codepoint_str.split("..")
                for cp in range(int(start, 16), int(end, 16) + 1):
                    mapping[cp] = CLASS_NAMES[class_code]
            else:
                cp = int(codepoint_str, 16)
                mapping[cp] = CLASS_NAMES[class_code]

    return mapping


def get_math_class(value, class_map):
    """
    Determine the math class for a symbol's value.
    Strips variation selectors (U+FE0E, U+FE0F, U+FE00) before lookup.
    """
    # Strip variation selectors
    clean = value.rstrip("\ufe0e\ufe0f\ufe00")
    if not clean:
        return None

    # Use the last (primary) character
    cp = ord(clean[-1]) if clean else None
    if cp is None:
        return None

    result = class_map.get(cp)
    if result is not None:
        return result
    # Fallback: infer math class from Unicode general category
    cat = unicodedata.category(chr(cp))
    if cat.startswith('L'):        # Letters → Alphabetic
        return 'Alphabetic'
    if cat.startswith('P'):        # Punctuation → Punctuation
        return 'Punctuation'
    if cat.startswith('N'):        # Numbers → Normal
        return 'Normal'
    if cat == 'Zs':                # Space separators
        return 'Space'
    if cat == 'Sc':                # Currency symbols
        return 'Normal'
    if cat == 'Sk':                # Modifier symbols
        return 'Diacritic'
    return None


# ── Main ──────────────────────────────────────────────────────────


def main():
    print("Dumping symbol data from Typst...", file=sys.stderr)

    # Dump sym and emoji modules recursively
    print("  Dumping sym module...", file=sys.stderr)
    sym_lines = dump_typst_module_recursive("sym")
    print("  Dumping emoji module...", file=sys.stderr)
    emoji_lines = dump_typst_module_recursive("emoji")

    # Build math class lookup
    print("  Loading math class data...", file=sys.stderr)
    class_map = load_math_class_map()

    def process_lines(data):
        entries = []
        for record in data.split("\u0000"):
            record = record.strip()
            if not record:
                continue
            if "\t" not in record:
                continue
            name, repr_str = record.split("\t", 1)
            variants = parse_symbol_repr(name, repr_str)
            for var_name, var_value in variants:
                if var_name.startswith("control.") or var_name.startswith("gender."):
                    continue
                if not isinstance(var_value, str):
                    continue
                override = SYMBOL_OVERRIDES.get(var_value)
                display = override if override else var_value
                entries.append({
                    "name": var_name,
                    "value": var_value,
                    "display": display,
                })
        # Sort by name
        entries.sort(key=lambda e: e["name"])
        return entries

    symbols = process_lines(sym_lines)
    emojis = process_lines(emoji_lines)

    # Add math class to symbols (emojis don't have math classes)
    for entry in symbols:
        entry["math_class"] = get_math_class(entry["value"], class_map)

    # Build output JSON
    data = {"symbols": symbols, "emojis": emojis}

    output_path = os.path.join(SCRIPT_DIR, "symbol-data.json")
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print(f"  Wrote {output_path}", file=sys.stderr)
    print(f"  Symbols: {len(symbols)}, Emojis: {len(emojis)}", file=sys.stderr)
    print(output_path)


if __name__ == "__main__":
    main()
