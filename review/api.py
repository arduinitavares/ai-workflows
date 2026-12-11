"""Small GitHub.com REST client. Never follow redirects with credentials."""

import json
import os
import urllib.error
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class NotFound(RuntimeError):
    pass


class GitHub:
    def __init__(self):
        self.repo = os.environ["GITHUB_REPOSITORY"]
        self._opener = urllib.request.build_opener(NoRedirect())

    def request(self, path, method="GET", payload=None):
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": "Bearer " + os.environ["GH_TOKEN"],
            "Content-Type": "application/json",
        }
        body = json.dumps(payload).encode() if payload else None
        req = urllib.request.Request(
            "https://api.github.com/repos/" + self.repo + "/" + path,
            data=body, headers=headers, method=method,
        )
        try:
            with self._opener.open(req, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise NotFound(f"Missing GitHub resource for {method} {path.split('/')[0]}") from None
            raise RuntimeError(f"GitHub API returned {exc.code} for {method} {path.split('/')[0]}") from None

    def pages(self, path, field=None):
        for page in range(1, 31):
            data = self.request(f"{path}?per_page=100&page={page}")
            items = data[field] if field else data
            yield from items
            if len(items) < 100:
                return
        raise ValueError("GitHub result set exceeds safe review limit")
