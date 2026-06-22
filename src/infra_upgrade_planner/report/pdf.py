"""Render an HTML string to PDF.

Strategy: prefer WeasyPrint when it is importable (best CSS paged-media
support); otherwise fall back to a headless Chrome/Chromium ``--print-to-pdf``.
At least one path is available on most systems.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from ..browser import find_chrome as _find_chrome


class PdfRenderError(RuntimeError):
    """No working HTML->PDF backend, or the backend failed."""


def render_pdf(html: str, output_path: str | Path) -> str:
    """Write ``html`` to ``output_path`` as a PDF. Returns the path used."""

    output_path = str(output_path)
    if _weasyprint_render(html, output_path):
        return output_path
    if _chrome_render(html, output_path):
        return output_path
    raise PdfRenderError(
        "No HTML->PDF backend available. Install WeasyPrint (`pip install weasyprint`) "
        "or a Chromium/Chrome browser."
    )


def available_backend() -> str | None:
    """Return the name of the backend that would be used, or None."""

    try:
        import weasyprint  # noqa: F401
        return "weasyprint"
    except ImportError:
        pass
    binary = _find_chrome()
    return f"chrome ({binary})" if binary else None


def _weasyprint_render(html: str, output_path: str) -> bool:
    try:
        from weasyprint import HTML  # noqa: PLC0415
    except ImportError:
        return False
    HTML(string=html).write_pdf(output_path)
    return True


def _chrome_render(html: str, output_path: str) -> bool:
    binary = _find_chrome()
    if not binary:
        return False

    with tempfile.TemporaryDirectory() as tmp:
        html_path = Path(tmp) / "report.html"
        html_path.write_text(html, encoding="utf-8")
        cmd = [
            binary,
            "--headless=new",
            "--no-sandbox",
            "--disable-gpu",
            "--no-pdf-header-footer",
            "--run-all-compositor-stages-before-draw",
            "--virtual-time-budget=5000",
            f"--print-to-pdf={output_path}",
            html_path.as_uri(),
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise PdfRenderError(f"Chrome PDF rendering failed: {exc}") from exc

        if not Path(output_path).is_file():
            # Older Chrome ignores --headless=new; retry with legacy flag once.
            cmd[1] = "--headless"
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if not Path(output_path).is_file():
                raise PdfRenderError(
                    "Chrome did not produce a PDF.\n"
                    f"stdout: {proc.stdout.strip()}\nstderr: {proc.stderr.strip()}"
                )
        return True
