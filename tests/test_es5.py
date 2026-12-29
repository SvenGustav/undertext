"""The old LG TV's browser (Chromium 38) reads the web app's scripts as they are: one arrow function, `let` or
template string in them and the TV shows nothing at all. Nothing else tells before the TV does."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FILES = ["static/web/app.js", "static/web/link.js", "static/lg/compat.js", "static/lg/remote.js", "static/lg/probe.js"]
BEFORE_A_REGEX = set("([{,;=:!&|?+-*%<>~^")
WORDS_BEFORE_A_REGEX = {"return", "typeof", "case", "in", "of", "delete", "void", "throw", "new", "else", "do"}
NEWER = [(r"=>", "an arrow function"), (r"`", "a template string"), (r"\b(?:let|const)\s+[\w$\[{]", "let or const"),
         (r"\bclass\s+[\w$]+\s*(?:\{|extends\b)", "a class"), (r"\basync\s+function\b|\basync\s*\(|\bawait\s", "async or await"),
         (r"\.\.\.", "a spread"), (r"\bfor\s*\([^;()]*\sof\s", "for … of"), (r"\?\?|\?\.[A-Za-z_$(\[]", "?? or ?."),
         (r"\bfunction\b[^(]*\([^)]*=", "a default parameter"), (r"\b(?:var|let|const)\s*[\[{]", "destructuring"),
         (r"\*\*", "the ** operator"), (r",\s*\)", "a comma before a closing bracket of a call")]


def code_only(src: str) -> str:
    """The script with its comments, strings and regular expressions blanked (line breaks kept)."""
    out, i, n = [], 0, len(src)
    while i < n:
        c, two = src[i], src[i:i + 2]
        if two == "//":
            j = src.find("\n", i)
            i = n if j < 0 else j
        elif two == "/*":
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append("\n" * src.count("\n", i, j))
            i = j
        elif c in "'\"":
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            out.append(c + c)
            i = j + 1
        elif c == "/":
            before = "".join(out).rstrip()
            word = re.search(r"[A-Za-z_$]+$", before)
            if not before or before[-1] in BEFORE_A_REGEX or (word and word.group() in WORDS_BEFORE_A_REGEX):
                j, inside = i + 1, False
                while j < n and (src[j] != "/" or inside):
                    inside = (src[j] == "[") or (inside and src[j] != "]")
                    j += 2 if src[j] == "\\" else 1
                out.append("/x/")
                i = j + 1
            else:
                out.append(c)
                i += 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def test_the_check_itself():
    assert code_only("var a = 'x => y'; // let b\nvar r = /`=>/.test(s) ? 1 / 2 : 0; /* const */") == "var a = ''; \nvar r = /x/.test(s) ? 1 / 2 : 0; "
    newer = lambda s: [what for rx, what in NEWER if re.search(rx, code_only(s))]
    assert newer("h('div', { class: 'x' }); var of = window.fetch; for (k in o) {} a ? .5 : b") == []
    assert newer("xs.map(x => x)") == ["an arrow function"] and newer("let a = 1") == ["let or const"] and newer("f(...a)") == ["a spread"]
    assert newer("for (var x of xs) {}") == ["for … of"] and newer("a?.b ?? c") == ["?? or ?."]
    assert newer("function f(a, b = 1) {}") == ["a default parameter"] and newer("var { a } = o") == ["destructuring"]
    assert newer("x = 2 ** 3") == ["the ** operator"] and newer("f(a,\n  b,\n)") == ["a comma before a closing bracket of a call"]
    assert newer("function f(a) { var b = a; }  x = [1, 2,]; y = a * b") == []


@pytest.mark.parametrize("name", FILES)
def test_the_tv_can_read_it(name):
    f = ROOT / name
    assert f.exists(), f"{name} is gone: the TV loads it"
    code = code_only(f.read_text(encoding="utf-8"))
    found = [f"{what} at line {code.count(chr(10), 0, m.start()) + 1}" for rx, what in NEWER for m in list(re.finditer(rx, code))[:3]]
    assert not found, f"{name}: {found}"
