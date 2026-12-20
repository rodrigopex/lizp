"""General Lizp syntax and reader."""

import re


class Diagnostic(ValueError):
    pass


INTEGER = re.compile(r"[+-]?[0-9]+\Z")
SYMBOL = re.compile(r":?[A-Za-z_&$+*/<>=!?-][A-Za-z0-9_.$+*/<>=!?&-]*\Z")
TOKENS = re.compile(r";[^\n]*|[ \t\r\n]+|,@|[()'`,]|[^();'`, \t\r\n]+")
PREFIXES = {"'": "quote"}


def read(text, prefixes):
    tokens = iter(match.group() for match in TOKENS.finditer(text)
                  if match.group()[0] not in "; \t\r\n")

    def form(token):
        if token == "(":
            items = []
            for item in tokens:
                if item == ")":
                    return items
                items.append(form(item))
            raise Diagnostic("reader: unclosed list")
        if token in prefixes:
            operand = next(tokens, None)
            if operand is None:
                raise Diagnostic("reader: missing prefix operand")
            return [prefixes[token], form(operand)]
        if INTEGER.fullmatch(token):
            return int(token)
        if SYMBOL.fullmatch(token):
            word = token.lower()
            return {"t": True, "nil": False}.get(word, word)
        raise Diagnostic(f"reader: invalid token {token!r}")

    return [form(token) for token in tokens]
