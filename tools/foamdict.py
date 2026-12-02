"""Minimal reader for OpenFOAM dictionary files.

Handles what case dictionaries such as constant/dynamicMeshDict use:
comments, nested dictionaries, lists in parentheses and scalar or word
values. Not handled: #include and other directives, $macros, #calc.

parse(text) returns a dict (insertion-ordered, like OpenFOAM's toc());
lists become Python lists, numbers int/float, everything else str.
"""
import re

_TOKEN = re.compile(r'''
    (?P<comment>//[^\n]*|/\*.*?\*/)
  | (?P<string>"[^"]*")
  | (?P<punct>[{}();])
  | (?P<word>[^\s{}();"]+)
  | (?P<space>\s+)
''', re.S | re.X)


def _tokens(text):
    for m in _TOKEN.finditer(text):
        kind = m.lastgroup
        if kind in ("comment", "space"):
            continue
        yield m.group()


def _atom(tok):
    if re.fullmatch(r"[-+]?\d+", tok):
        return int(tok)
    try:
        return float(tok)
    except ValueError:
        return tok.strip('"')


def _list(toks):
    items = []
    while True:
        t = next(toks)
        if t == ")":
            return items
        if t == "(":
            items.append(_list(toks))
        elif t == "{":
            items.append(_dict(toks))
        else:
            items.append(_atom(t))


def _dict(toks, top=False):
    out = {}
    while True:
        try:
            key = next(toks)
        except StopIteration:
            if top:
                return out
            raise ValueError("unexpected end of file inside a dictionary")
        if key == "}":
            return out
        if key.startswith("#"):
            raise ValueError("directive %s is not supported" % key)
        values = []
        while True:
            t = next(toks)
            if t == ";":
                break
            if t == "{":
                values = _dict(toks)
                break
            if t == "(":
                values.append(_list(toks))
            else:
                values.append(_atom(t))
        if isinstance(values, list):
            # "n (a b c)" sized lists: drop the size
            if len(values) == 2 and isinstance(values[0], int) and isinstance(values[1], list):
                values = values[1]
            elif len(values) == 1:
                values = values[0]
        out[key] = values


def parse(text):
    return _dict(_tokens(text), top=True)


def parse_file(path):
    with open(path) as fh:
        return parse(fh.read())
