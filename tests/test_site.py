from __future__ import annotations

import json
from pathlib import Path

SITE = Path(__file__).resolve().parents[1] / "site"


def test_project_site_is_installable() -> None:
    page = (SITE / "index.html").read_text()
    assert 'rel="manifest"' in page

    manifest = json.loads((SITE / "manifest.webmanifest").read_text())
    assert manifest["display"] == "standalone"
    assert manifest["start_url"] == "./"
    assert {icon["sizes"] for icon in manifest["icons"]} >= {"192x192", "512x512"}

    assert (SITE / "sw.js").is_file()
    for icon in manifest["icons"]:
        if icon["type"] == "image/png":
            assert (SITE / icon["src"]).is_file()
