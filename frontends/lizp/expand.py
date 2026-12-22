"""Command-line production macro expander."""
import argparse
from pathlib import Path
import sys
from .reader import read, Diagnostic, Limits, ListNode, Symbol, Literal, Fresh
from .macros import Expander
import json


def wire(node,fresh_ids=None):
    fresh_ids={} if fresh_ids is None else fresh_ids
    def encode(item):
        if isinstance(item,ListNode): return [encode(x) for x in item.items]
        if isinstance(item,Symbol): return item.name
        if isinstance(item,Fresh): return {"fresh":fresh_ids.setdefault(item.identity,len(fresh_ids))}
        return item.value
    return encode(node)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--tier",choices=("builtins","templates","programmable"),required=True)
    p.add_argument("file")
    a=p.parse_args()
    try:
        limits=Limits()
        with Path(a.file).open("rb") as file:
            source=file.read(limits.source_bytes+1)
        if len(source)>limits.source_bytes: raise Diagnostic("reader source size limit exceeded")
        text=source.decode("utf-8",errors="strict")
        forms=read(text,a.file,limits,allow_strings=False)
        out=Expander(a.tier).expand(forms)
        fresh_ids={}
        print(json.dumps([wire(x,fresh_ids) for x in out],separators=(",",":")))
        return 0
    except (OSError, UnicodeError, Diagnostic) as e:
        print(e,file=sys.stderr)
        return 1

if __name__=="__main__": raise SystemExit(main())
