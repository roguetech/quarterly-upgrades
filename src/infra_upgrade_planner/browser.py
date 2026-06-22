"""Shared headless-browser helpers (locate Chrome/Chromium, render a page).

Used both to render the PDF report and to fetch JavaScript-rendered AWS
documentation pages (which expose their version tables only after JS runs).
"""

from __future__ import annotations

import shutil
import subprocess

# Candidate executables, in preference order.
_CHROME_BINARIES = (
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "chrome",
)


class BrowserError(RuntimeError):
    """No usable Chrome/Chromium, or a render invocation failed."""


def find_chrome() -> str | None:
    """Return the path to a Chrome/Chromium binary, or None if unavailable."""

    for name in _CHROME_BINARIES:
        path = shutil.which(name)
        if path:
            return path
    return None


def dump_dom(url: str, *, timeout: float = 60.0, virtual_time_ms: int = 8000) -> str:
    """Return the fully rendered DOM HTML for ``url`` via headless Chrome."""

    binary = find_chrome()
    if not binary:
        raise BrowserError(
            "Chrome/Chromium is required to render this page but was not found."
        )
    cmd = [
        binary,
        "--headless=new",
        "--no-sandbox",
        "--disable-gpu",
        "--dump-dom",
        f"--virtual-time-budget={virtual_time_ms}",
        url,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BrowserError(f"Failed to render {url}: {exc}") from exc

    if not proc.stdout.strip():
        # Older Chrome may not understand --headless=new; retry once.
        cmd[1] = "--headless"
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise BrowserError(f"Failed to render {url}: {exc}") from exc
    if not proc.stdout.strip():
        raise BrowserError(f"Chrome returned an empty DOM for {url}.")
    return proc.stdout
