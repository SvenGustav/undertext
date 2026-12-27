"""Answers from outside, made safe to read. A site can leave a field out, send null, a number for a text or an error
page for an answer, any day. The code that uses an answer reads it as `d.get("x") or ...`; this makes that enough.

read(bytes or text, shape) -> the JSON in it, fitted; ValueError when there is none of that kind.
fit(value, shape)          -> value with whatever isn't of its shape taken out.

A shape says what kinds the fields are that the code relies on: {"name": str, "year": int, "items": [{"id": ID}]}.
A field of another kind is taken out (.get() then gives None), an entry of a list that isn't what it should be is
left out, and a field the shape doesn't name is kept as it came."""
import json
import math
import re

ID = object()   # a text or a whole number, as it came
ANY = object()  # whatever it is
_LONE = re.compile("[\ud800-\udfff\x00]")  # half a character, and nothing at all: neither can be written to a file or sent on
_MOST = 2 ** 53


def _finite(s: str) -> float | None:
    x = float(s)
    return x if math.isfinite(x) else None


def number(v, default=None):
    """A finite number from a number or a text ("7.5"), or the default."""
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return default
    try:
        x = float(v)
    except (ValueError, OverflowError):
        return default
    if not math.isfinite(x) or abs(x) > _MOST:
        return default
    return v if isinstance(v, int) else x


def whole(v, default=None):
    x = number(v)
    return default if x is None else int(x)


def text(v, default=None):
    if isinstance(v, str):
        return _LONE.sub("", v)
    return str(v) if number(v) is not None else default


def fit(v, shape):
    if shape is ANY:
        return v
    if isinstance(shape, dict):
        if not isinstance(v, dict):
            return None
        out = dict(v)
        for k, s in shape.items():
            if k in out:
                x = fit(out[k], s)
                if x is None:
                    del out[k]
                else:
                    out[k] = x
        return out
    if isinstance(shape, list):
        return [x for x in (fit(e, shape[0]) for e in v) if x is not None] if isinstance(v, list) else None
    if shape is str:
        return text(v)
    if shape is int:
        return whole(v)
    if shape is float:
        x = number(v)
        return None if x is None else float(x)
    if shape is bool:
        return v if isinstance(v, bool) else None
    if shape is ID:
        return text(v) if isinstance(v, str) else v if whole(v) == v and whole(v) is not None else None
    raise TypeError(shape)


def entries(got, shape, *need) -> dict:
    """What is kept in a file by key: the entries of the right shape with everything in them that `need` names. One
    that isn't is left out, and asked for again as any other: it used to take a whole page down with it."""
    out = {}
    for k, v in got.items() if isinstance(got, dict) else ():
        x = fit(v, shape)
        if x is not None and all(n in x for n in need):
            out[k] = x
    return out


def rows(got, *kinds) -> dict:
    """The same for entries that are lists: [when, "text"] is rows(got, float, str). (More may follow in one.)"""
    return {k: v for k, v in (got.items() if isinstance(got, dict) else ())
            if isinstance(v, list) and len(v) >= len(kinds) and all((number(x) is not None and not isinstance(x, str)) if s is float else isinstance(x, s)
                                                                    for x, s in zip(v, kinds))}


def read(data: bytes | str, shape=ANY):
    try:
        got = json.loads(data, parse_constant=lambda c: None, parse_float=_finite)
    except RecursionError:
        raise ValueError("an answer nested too deep") from None
    out = fit(got, shape)
    if out is None:
        raise ValueError("an answer of another kind")
    return out
