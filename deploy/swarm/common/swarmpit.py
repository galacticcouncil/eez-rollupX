"""Shared HTTPS transport. Each network owns its allowed write operations."""
import json
import os
import re
import stat
import urllib.error
import urllib.parse
import urllib.request


class PreflightError(Exception):
    pass


class NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Do not forward the administration token to a redirect target.
        raise PreflightError("Swarmpit redirected the request; use its direct HTTPS URL")


class SwarmpitClient:
    stack_pattern = r"(?!)"

    def __init__(self, url, token_file):
        parts = urllib.parse.urlsplit(url)
        if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                or parts.password is not None or parts.query
                or parts.path.rstrip("/") not in ("", "/api")):
            raise PreflightError("use the direct Swarmpit HTTPS origin or /api URL")
        self.base = urllib.parse.urlunsplit(("https", parts.netloc, "/api", "", ""))
        # Read the opened file's permissions, rather than checking a different path.
        with token_file.open() as source:
            metadata = os.fstat(source.fileno())
            if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid()
                    or stat.S_IMODE(metadata.st_mode) & 0o077):
                raise PreflightError("token file must be owned by this user and private (chmod 600)")
            token = source.read(16385).strip()
        if token == "Bearer":
            token = ""
        elif token.startswith("Bearer "):
            token = token[7:]
        if not token or len(token) > 16384 or any(c.isspace() for c in token):
            raise PreflightError("token file is empty or malformed")
        self.authorization = "Bearer " + token
        self.opener = urllib.request.build_opener(NoRedirects())

    def get(self, resource):
        if (resource not in ("version", "nodes", "services", "stacks", "networks", "volumes", "secrets", "configs")
                and not re.fullmatch(r"services/[a-z0-9]{25}/(?:tasks|logs\?since=\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)", resource)
                and not re.fullmatch(rf"stacks/{self.stack_pattern}/(?:file|services)", resource)):
            raise PreflightError("unsupported preflight resource")
        return self.request("GET", resource)

    def request(self, method, resource, body=None):
        request = urllib.request.Request(self.base + "/" + resource,
            method=method, data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": self.authorization, "Accept": "application/json",
                     "Content-Type": "application/json"})
        try:
            with self.opener.open(request, timeout=30) as response:
                raw = response.read(16 * 1024 * 1024 + 1)
            if len(raw) > 16 * 1024 * 1024:
                raise PreflightError("Swarmpit response exceeds 16 MiB")
            return json.loads(raw) if raw.strip() else None
        except urllib.error.HTTPError as error:
            # Error bodies may contain server configuration or credentials.
            raise PreflightError(f"Swarmpit {resource}: HTTP {error.code}") from None
        except (urllib.error.URLError, TimeoutError, UnicodeError, json.JSONDecodeError):
            raise PreflightError(f"Swarmpit {resource}: request or JSON response failed") from None
