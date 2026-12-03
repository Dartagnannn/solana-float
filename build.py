"""Embed the observed snapshot in a single offline HTML report."""
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"


def build():
    snapshot = json.loads((ROOT / "data" / "snapshot.json").read_text(encoding="utf-8"))
    if snapshot.get("schema_version") != 1 or not snapshot.get("assets"):
        raise ValueError("A version 1 snapshot with asset observations is required.")
    ids = [asset["id"] for asset in snapshot["assets"]]
    if len(ids) != len(set(ids)):
        raise ValueError("Each CoinGecko asset ID must appear only once.")
    # A JSON string can contain an HTML closing tag. Keep it inside its data element.
    embedded = json.dumps(snapshot, ensure_ascii=True, allow_nan=False).replace("<", "\\u003c")
    template = (SRC / "page.html").read_text(encoding="utf-8")
    for marker, value in (
        ("@@CSS@@", (SRC / "style.css").read_text(encoding="utf-8")),
        ("@@JS@@", (SRC / "report.js").read_text(encoding="utf-8")),
        ("@@SNAPSHOT@@", embedded),
    ):
        if template.count(marker) != 1:
            raise ValueError(f"Template must contain exactly one {marker}.")
        template = template.replace(marker, value)
    target = ROOT / "index.html"
    temporary = target.with_suffix(".html.tmp")
    temporary.write_text(template, encoding="utf-8")
    temporary.replace(target)
    print(f"Built {target.name} with {len(ids)} assets from {snapshot['generated_at']}.")


if __name__ == "__main__":
    build()
