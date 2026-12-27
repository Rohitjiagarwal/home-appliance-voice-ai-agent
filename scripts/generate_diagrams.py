"""Generate LangGraph Mermaid export and render HTML/SVG diagrams to PNG and PDF via headless Edge."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voice_agent.config import get_settings
from voice_agent.db.memory_store import SqliteRelationalStore
from voice_agent.graph import build_voice_agent_graph

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
]


def find_browser() -> str | None:
    for path in EDGE_CANDIDATES:
        if Path(path).exists():
            return path
    return None


def export_mermaid() -> str:
    settings = get_settings()
    store = SqliteRelationalStore()
    store.init_schema()
    try:
        graph = build_voice_agent_graph(settings, store)
        mermaid = graph.get_graph().draw_mermaid()
    finally:
        store.close()
    out = ROOT / "docs" / "langgraph_compiled.mmd"
    out.write_text(mermaid, encoding="utf-8")
    return mermaid


def render_html(browser: str, html_path: Path, png_path: Path, width: int, height: int, pdf_path: Path | None = None) -> None:
    url = html_path.resolve().as_uri()
    subprocess.run(
        [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--hide-scrollbars",
            f"--window-size={width},{height}",
            f"--screenshot={png_path}",
            url,
        ],
        check=True,
    )
    if pdf_path is not None:
        subprocess.run(
            [
                browser,
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--print-to-pdf-no-header",
                f"--print-to-pdf={pdf_path}",
                url,
            ],
            check=True,
        )


def main() -> None:
    mermaid = export_mermaid()
    print("Exported compiled LangGraph Mermaid diagram -> docs/langgraph_compiled.mmd")
    print(mermaid)

    browser = find_browser()
    if not browser:
        print("No Edge/Chrome binary found for PNG/PDF rendering.")
        return

    render_html(
        browser,
        ROOT / "docs" / "flow_diagram.html",
        ROOT / "docs" / "flow_diagram.png",
        width=1440,
        height=920,
    )
    render_html(
        browser,
        ROOT / "docs" / "integration_design.html",
        ROOT / "docs" / "integration_design.png",
        width=1440,
        height=980,
        pdf_path=ROOT / "docs" / "integration_design.pdf",
    )
    print("Rendered: docs/flow_diagram.png, docs/integration_design.png, docs/integration_design.pdf")


if __name__ == "__main__":
    main()
