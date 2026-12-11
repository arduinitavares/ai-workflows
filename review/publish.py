"""Validate model proposals against the immutable diff before posting anything."""

import html
import json
import re
import unicodedata

from context import BOT, Skip, added_lines, prior_comment, validate
from policy import SENSITIVE


def plain(value, limit=500):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or SENSITIVE.search(value):
        raise ValueError("Unsafe or invalid review text")
    value = " ".join(value.split())
    value = "".join(c for c in value if unicodedata.category(c) != "Cf")
    value = html.escape(value, quote=False).replace("@", "&#64;")
    return re.sub(r"([\x60*~_!\[\]#|\\])", r"\\\1", value).replace("://", "&#58;//")


def render(result, evidence, run_id):
    if SENSITIVE.search(json.dumps(result, ensure_ascii=False)):
        raise ValueError("Potential credential in report")
    mode = evidence["mode"]
    head, base = evidence["head"], evidence["base"]
    kind = "diagnose" if mode == "diagnose" else "review"
    title = "CI diagnosis" if kind == "diagnose" else "Code review"
    patches = evidence["patches"]
    scope = evidence["scope"]
    skipped = evidence["skipped"]
    lines = [
        f"<!-- ai-workflows:{kind}:{head}:{base} -->",
        f"### {title} · `{head[:12]}`",
        f"{scope} · {len(patches)} patches supplied · {skipped} omitted in scope",
    ]
    if scope == "follow-up":
        lines.append(f"Only files changed since `{evidence['previous_head'][:12]}` were reconsidered. "
                     "Earlier findings elsewhere remain unverified.")
    if kind == "diagnose":
        lines.extend(["", f"Run {run_id} · Failed job and step names only.",
                      plain(result["diagnosis"], 1600)])
    findings = result["findings"]
    if not isinstance(findings, list):
        raise ValueError("Invalid findings")
    suggestions = []
    seen = set()
    for item in findings[:5]:
        level, path, number = item["severity"], item["path"], item["line"]
        if (level not in ("Critical", "Important") or type(number) is not int
                or path not in patches or (path, number) in seen):
            continue
        added = added_lines(patches[path])
        if number not in added:
            continue
        try:
            trigger, impact, fix, test = (plain(item[k]) for k in ("trigger", "impact", "fix", "test"))
        except ValueError:
            continue
        seen.add((path, number))
        lines.extend([
            "", f"**{level}** · <code>{html.escape(path).replace('@', '&#64;')}:{number}</code>",
            "", trigger + " " + impact,
            "", "**Fix** — " + fix,
            "", "**Regression test** — " + test,
        ])
        replacement = item["replacement"]
        if (mode == "suggest" and isinstance(replacement, str) and replacement.strip()
                and len(replacement) <= 400 and replacement != added[number]
                and replacement.isprintable() and "```" not in replacement
                and not SENSITIVE.search(replacement)):
            suggestions.append((path, number, replacement))
    withheld = len(findings) - len(seen)
    if withheld:
        lines.extend(["", f"Review incomplete. {withheld} finding(s) withheld during validation."])
    if not findings and kind == "review":
        lines.extend(["", "No critical or important findings in the supplied patches."])
    lines.extend(["", "_Advisory only. Tests were not run by this reviewer. Human approval is required._"])
    body = "\n".join(lines)
    if len(body.encode()) > 52000:
        raise ValueError("Oversized review")
    return body, suggestions


def publish(api, number, default, event, result, evidence, run_id=0):
    body, suggestions = render(result, evidence, run_id)
    head, base = evidence["head"], evidence["base"]
    comments = list(api.pages(f"issues/{number}/comments"))
    prior, _, _ = prior_comment(comments, evidence["mode"])
    existing = set()
    if suggestions:
        existing = {(c["path"], c["line"]) for c in api.pages(f"pulls/{number}/comments")
                    if c["user"]["login"] == BOT and c["original_commit_id"] == head
                    and c["body"].startswith("<!-- ai-workflows:suggestion -->")}

    def fresh():
        pr = api.request(f"pulls/{number}")
        validate(pr, api.repo, default, event, head)
        if pr["base"]["sha"] != base:
            raise Skip("Base changed since review.")

    fresh()
    # A narrower follow-up cannot resolve earlier findings outside its scope.
    preserve = prior and evidence["scope"] == "follow-up" and any(
        marker in prior["body"] for marker in ("**Critical**", "**Important**", "Review incomplete.")
    )
    if prior and not preserve:
        api.request(f"issues/comments/{int(prior['id'])}", "PATCH", {"body": body})
    else:
        api.request(f"issues/{number}/comments", "POST", {"body": body})
    for path, line, replacement in suggestions:
        if (path, line) in existing:
            continue
        fresh()
        api.request(f"pulls/{number}/comments", "POST", {
            "body": "<!-- ai-workflows:suggestion -->\nProposed edit for human review.\n"
                    + "```suggestion\n" + replacement + "\n```",
            "path": path, "line": line, "side": "RIGHT", "commit_id": head,
        })
