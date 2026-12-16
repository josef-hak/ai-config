#!/usr/bin/env python3
"""Print how many tokens the context of a Claude Code session holds.

Reads the usage of the last assistant message in the session transcript. Without an
argument it takes the transcript that changed last, so the session that is active now.
"""
import glob
import json
import os
import sys

WINDOW = int(os.environ.get("CTX_WINDOW", "1000000"))


def main():
    paths = sys.argv[1:] or glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl"))
    if not paths:
        sys.exit("ctx: no transcript found")
    path = max(paths, key=os.path.getmtime)
    usage = model = cwd = None
    with open(path) as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            msg = d.get("message") or {}
            # subagents have their own context
            if msg.get("usage") and not d.get("isSidechain"):
                usage, model, cwd = msg["usage"], msg.get("model"), d.get("cwd") or cwd
    if not usage:
        sys.exit("ctx: no usage in " + path)
    tokens = sum(usage.get(k, 0) for k in
                 ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    def num(n):
        return "{:,}".format(n).replace(",", " ")

    print("ctx: %s tokens, %.0f %% of %s (%s, %s)" % (
        num(tokens), 100 * tokens / WINDOW, num(WINDOW), model, os.path.basename(cwd or "?")))

if __name__ == "__main__":
    main()
