"""A tiny YAML subset reader/writer so stratbook runs with zero dependencies.

Used only when PyYAML is not installed. Supports what strategy.yaml and config.yaml use:
nested mappings by indentation, ``- item`` lists, inline ``[a, b]`` lists and ``{a: 1}``
maps, quoted/unquoted strings, numbers, booleans, null and ``#`` comments.
"""
import json
import re
from typing import Any, List, Tuple


class YAMLError(ValueError):
    pass


def safe_load(text: str) -> Any:
    lines: List[Tuple[int, str]] = []
    for raw in text.splitlines():
        line = _strip_comment(raw).rstrip()
        if line.strip():
            lines.append((len(line) - len(line.lstrip(" ")), line.strip()))
    if not lines:
        return None
    value, pos = _block(lines, 0, lines[0][0])
    if pos != len(lines):
        raise YAMLError(f"could not parse line: {lines[pos][1]!r}")
    return value


def _strip_comment(line: str) -> str:
    quote = None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i]
    return line


def _block(lines, pos, indent):
    if lines[pos][1].startswith("- ") or lines[pos][1] == "-":
        out = []
        while pos < len(lines) and lines[pos][0] == indent and lines[pos][1].startswith("-"):
            item = lines[pos][1][1:].strip()
            pos += 1
            if item:
                out.append(_scalar(item))
            elif pos < len(lines) and lines[pos][0] > indent:
                val, pos = _block(lines, pos, lines[pos][0])
                out.append(val)
            else:
                out.append(None)
        return out, pos
    out = {}
    while pos < len(lines) and lines[pos][0] == indent:
        text = lines[pos][1]
        m = re.match(r"^([^:]+?):(?:\s+(.*))?$", text)
        if not m:
            raise YAMLError(f"expected 'key: value', got {text!r}")
        key, rest = m.group(1).strip().strip("\"'"), (m.group(2) or "").strip()
        pos += 1
        if rest:
            out[key] = _scalar(rest)
        elif pos < len(lines) and lines[pos][0] > indent:
            out[key], pos = _block(lines, pos, lines[pos][0])
        else:
            out[key] = None
    return out, pos


def _scalar(s: str) -> Any:
    s = s.strip()
    if s.startswith("[") and s.endswith("]"):
        return [_scalar(x) for x in _split(s[1:-1])]
    if s.startswith("{") and s.endswith("}"):
        out = {}
        for part in _split(s[1:-1]):
            k, _, v = part.partition(":")
            out[k.strip().strip("\"'")] = _scalar(v)
        return out
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        return json.loads(s) if s[0] == '"' else s[1:-1]
    low = s.lower()
    if low in ("true", "yes"):
        return True
    if low in ("false", "no"):
        return False
    if low in ("null", "~", ""):
        return None
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        return s


def _split(s: str) -> List[str]:
    parts, depth, cur, quote = [], 0, "", None
    for ch in s:
        if quote:
            quote = None if ch == quote else quote
        elif ch in "\"'":
            quote = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
            continue
        cur += ch
    if cur.strip():
        parts.append(cur)
    return [p.strip() for p in parts]


def safe_dump(data: Any, sort_keys: bool = False, indent: int = 0) -> str:
    pad = " " * indent
    if isinstance(data, dict):
        lines = []
        for k in (sorted(data) if sort_keys else data):
            v = data[k]
            if isinstance(v, dict) and v:
                lines.append(f"{pad}{k}:\n" + safe_dump(v, sort_keys, indent + 2))
            else:
                lines.append(f"{pad}{k}: {_dump_scalar(v)}\n")
        return "".join(lines)
    return f"{pad}{_dump_scalar(data)}\n"


def _dump_scalar(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(_dump_scalar(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{k}: {_dump_scalar(x)}" for k, x in v.items()) + "}"
    s = str(v)
    if re.match(r"^[A-Za-z_][\w .\-/]*$", s) and s.lower() not in ("true", "false", "yes", "no", "null"):
        return s
    return json.dumps(s)
