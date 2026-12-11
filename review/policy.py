"""Trusted base policy and limits on what may enter the model context."""

import base64
import fnmatch
import json
import re
from pathlib import PurePosixPath
from urllib.parse import quote

SHA = re.compile(r"[a-f0-9]{40}")
BLOCKED = re.compile(
    r"(^|/)(?:\.env(?:\..*)?|\.npmrc|\.netrc|\.git(?:/.*)?|id_(?:rsa|ed25519)|"
    r"instruction\.md|[^/]*(?:credential|secret|verdict|rationale)[^/]*|"
    r"[^/]+\.(?:pem|p12|pfx|key|keystore))$", re.I,
)
SENSITIVE = re.compile(
    r"-----BEGIN [^-]*PRIVATE KEY-----|(?<![\w-])(?:sk-|gh[pousr]_|github_pat_)[\w-]{16,}|"
    r"AKIA[A-Z0-9]{16}|\bBearer\s+[A-Za-z0-9._-]{20,}", re.I,
)


def safe_path(path):
    return (isinstance(path, str) and 0 < len(path) < 400
            and not path.startswith("/") and not BLOCKED.search(path)
            and not SENSITIVE.search(path) and "\\" not in path
            and all(part not in ("", ".", "..") for part in path.split("/"))
            and all(c.isprintable() for c in path))


def permitted(path, cfg):
    return (safe_path(path)
            and any(fnmatch.fnmatchcase(path, pattern) for pattern in cfg["include"])
            and not any(fnmatch.fnmatchcase(path.lower(), p.lower()) for p in cfg["exclude"]))


def config(text):
    cfg = json.loads(text)
    if set(cfg) != {"version", "include", "exclude", "context", "comments", "rules", "ci"}:
        raise ValueError("Unexpected review policy fields")
    if cfg["version"] != 1 or cfg["comments"] not in ("trusted", "off"):
        raise ValueError("Unsupported policy version or comments mode")
    for key in ("include", "exclude", "context"):
        if not isinstance(cfg[key], list) or not all(isinstance(p, str) and p for p in cfg[key]):
            raise ValueError("Policy paths must be arrays of strings")
    if not cfg["include"] or not isinstance(cfg["rules"], str) or len(cfg["rules"]) > 4000:
        raise ValueError("Invalid scope or rules")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+\.ya?ml", cfg["ci"]):
        raise ValueError("Specify the CI workflow filename")
    return cfg


def read_file(api, sha, path):
    if not safe_path(path):
        raise ValueError("Disallowed context path")
    data = api.request(f"contents/{quote(path)}?ref={sha}")
    if data.get("type") != "file" or data.get("encoding") != "base64" or data["size"] > 48000:
        raise ValueError("Expected a small base file")
    text = base64.b64decode(data["content"]).decode()
    if SENSITIVE.search(text):
        raise ValueError("Sensitive-looking content in trusted configuration")
    return text


def documents(api, sha, cfg):
    files = {}
    for path in cfg["context"]:
        paths = [path]
        if path.endswith("/"):
            if not safe_path(path[:-1]):
                raise ValueError("Disallowed context directory")
            listing = api.request(f"contents/{quote(path[:-1])}?ref={sha}")
            paths = sorted(item["path"] for item in listing
                           if item["type"] == "file" and item["name"].endswith(".md"))
        for name in paths:
            if PurePosixPath(name).suffix != ".md" or len(files) >= 25:
                raise ValueError("Context must contain at most 25 Markdown files")
            files[name] = read_file(api, sha, name)
            if sum(map(len, files.values())) > 80000:
                raise ValueError("Context exceeds 80000 characters")
    return files


def select(files, cfg, changed=None):
    selected = {}
    remaining = 100000
    skipped = 0
    for item in files:
        path = item["filename"]
        if changed is not None and path not in changed:
            continue
        patch = item.get("patch", "")
        if (not patch or len(patch) > remaining or SENSITIVE.search(patch)
                or not permitted(path, cfg) or not permitted(item.get("previous_filename", path), cfg)
                or len(selected) >= 60):
            skipped += 1
            continue
        selected[path] = patch
        remaining -= len(patch)
    return selected, skipped
