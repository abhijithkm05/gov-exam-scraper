"""Offline unit & regression test suite for gov-exam-scraper.

Run anytime with:
    pytest -v
"""

from __future__ import annotations

import ast
import json
import py_compile
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


def test_all_python_files_bom_free_and_ast_valid() -> None:
    """Prevents UTF-8 BOM (U+FEFF) and syntax regressions across every .py file."""
    py_files = [
        p for p in sorted(REPO_ROOT.rglob("*.py"))
        if ".venv" not in p.parts and "__pycache__" not in p.parts
    ]
    assert len(py_files) >= 5
    for pf in py_files:
        raw = pf.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM detected in {pf}"
        ast.parse(raw.decode("utf-8"), filename=str(pf))
        py_compile.compile(str(pf), doraise=True)


def test_default_sources_are_typed_and_not_raw_dicts() -> None:
    """Prevents the 2026-09-18 regression where raw dicts were injected into DEFAULT_SOURCES."""
    from gov_exam_scraper.scraper import DEFAULT_SOURCES

    assert len(DEFAULT_SOURCES) >= 20
    for src in DEFAULT_SOURCES:
        assert not isinstance(src, dict), f"Raw dict found in DEFAULT_SOURCES: {src}"
        assert hasattr(src, "is_active"), f"Source missing is_active attr: {src}"
        assert hasattr(src, "url"), f"Source missing url attr: {src}"


def test_scraper_has_notion_cursor_pagination() -> None:
    """Guards against the 100-row Notion pagination cap in scraper.py."""
    scraper_src = (SRC_DIR / "gov_exam_scraper" / "scraper.py").read_text(encoding="utf-8")
    assert "has_more" in scraper_src and "next_cursor" in scraper_src


def test_multi_rrb_notion_row_matcher_disambiguates_cen_and_ntpc() -> None:
    """Verifies _find_matching_notion_row avoids 'rrb' prefix collisions across 6 RRB CENs."""
    from gov_exam_scraper.aggregators import _find_matching_notion_row

    rows = [
        {
            "id": "rrb-03",
            "properties": {
                "Exam Name": {"title": [{"text": {"content": "RRB Bengaluru Section Controller (CEN 03/2026)"}}]},
                "Notification No": {"rich_text": [{"text": {"content": "CEN 03/2026"}}]},
            },
        },
        {
            "id": "rrb-06",
            "properties": {
                "Exam Name": {"title": [{"text": {"content": "RRB NTPC (Graduate) - CEN 06/2026"}}]},
                "Notification No": {"rich_text": [{"text": {"content": "CEN No. 06/2026"}}]},
            },
        },
        {
            "id": "rrb-07",
            "properties": {
                "Exam Name": {"title": [{"text": {"content": "RRB NTPC (Under Graduate) - CEN 07/2026"}}]},
                "Notification No": {"rich_text": [{"text": {"content": "CEN No. 07/2026"}}]},
            },
        },
        {
            "id": "rrb-08",
            "properties": {
                "Exam Name": {"title": [{"text": {"content": "RRB Station Master - CEN No. 08/2026"}}]},
                "Notification No": {"rich_text": [{"text": {"content": "CEN No. 08/2026"}}]},
            },
        },
        {
            "id": "kea-gc",
            "properties": {
                "Exam Name": {"title": [{"text": {"content": "KEA Group C (FDA / SDA) - RPC 2026"}}]},
                "Notification No": {"rich_text": [{"text": {"content": "ED/KEA/14 & 16/RECRUITMENT/2026(RPC)"}}]},
            },
        },
    ]

    assert _find_matching_notion_row("RRB Station Master (CEN 08/2026)", rows)["id"] == "rrb-08"
    assert _find_matching_notion_row("RRB NTPC Graduate (CEN 06/2026)", rows)["id"] == "rrb-06"
    assert _find_matching_notion_row("RRB NTPC Under Graduate (CEN 07/2026)", rows)["id"] == "rrb-07"
    assert _find_matching_notion_row("RRB Section Controller (CEN 03/2026)", rows)["id"] == "rrb-03"
    assert _find_matching_notion_row("KEA Group C FDA SDA", rows)["id"] == "kea-gc"
    assert _find_matching_notion_row("Non Existent Exam XYZ", rows) is None


def test_aggregators_monitors_and_milestones_configured() -> None:
    """Ensures EXAM_MONITORS are intact and the split()[0] collision bug stays gone."""
    agg_path = SRC_DIR / "gov_exam_scraper" / "aggregators.py"
    agg_src = agg_path.read_text(encoding="utf-8")
    assert "exam_name.split()[0]" not in agg_src

    from gov_exam_scraper import aggregators

    monitors = getattr(aggregators, "EXAM_MONITORS", [])
    assert len(monitors) >= 15
    for m in monitors:
        assert "name" in m and "query" in m
        assert m["name"].strip() and m["query"].strip()


def test_date_parser_handles_indian_formats() -> None:
    """Checks flexible Indian date parsing exposed in models.py."""
    from gov_exam_scraper import models

    parser = getattr(models, "parse_flexible_date", None) or getattr(models, "parse_date_safely", None)
    if parser is None:
        return

    parsed_1 = parser("17-01-2027")
    parsed_2 = parser("10 Jan 2027")
    assert parsed_1 is not None and parsed_1.year == 2027 and parsed_1.month == 1 and parsed_1.day == 17
    assert parsed_2 is not None and parsed_2.year == 2027 and parsed_2.month == 1 and parsed_2.day == 10


def test_clean_target_url_strips_markdown_links() -> None:
    """Prevents regression of Markdown-wrapped CLI URL crashes."""
    from gov_exam_scraper import fetch

    cleaner = getattr(fetch, "clean_target_url", None)
    if cleaner is None:
        return
    assert cleaner("[https://upsc.gov.in](https://upsc.gov.in)") == "https://upsc.gov.in"
    assert cleaner("https://rrbbnc.gov.in/") == "https://rrbbnc.gov.in/"


def test_workflow_schedule_silent_scrape_concurrency_and_secret_hygiene() -> None:
    """Guards cron offset, silent general scrape, concurrency lock, and .env gitignore."""
    wf = (REPO_ROOT / ".github" / "workflows" / "daily-run.yml").read_text(encoding="utf-8")
    assert "17 2 * * *" in wf
    assert "track_applied.py" in wf
    assert "aggregators.py" in wf
    assert "--notify" not in wf
    assert "concurrency:" in wf

    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert ".env" in gitignore


def test_json_state_caches_valid_schema() -> None:
    """Verifies sent_alerts.json and doc_sync_state.json stay valid JSON objects."""
    alerts_file = REPO_ROOT / "data" / "sent_alerts.json"
    if alerts_file.exists():
        al = json.loads(alerts_file.read_text(encoding="utf-8"))
        assert isinstance(al, dict)
        assert isinstance(al.get("milestones", []), list)
        assert isinstance(al.get("urls", []), list)

    state_file = REPO_ROOT / "data" / "doc_sync_state.json"
    if state_file.exists():
        st = json.loads(state_file.read_text(encoding="utf-8"))
        assert isinstance(st, dict)
        assert "last_git_commit" in st

def test_no_undefined_runtime_names_in_src() -> None:
    """AST static check ensuring zero undefined runtime names (prevents truncated-header NameErrors)."""
    import builtins

    for pf in sorted((SRC_DIR / "gov_exam_scraper").glob("*.py")):
        tree = ast.parse(pf.read_text(encoding="utf-8"), filename=str(pf))
        defined = set(dir(builtins))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    defined.add(a.asname or a.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                for a in node.names:
                    defined.add(a.asname or a.name)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                defined.add(node.name)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for arg in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
                        defined.add(arg.arg)
                    if node.args.vararg:
                        defined.add(node.args.vararg.arg)
                    if node.args.kwarg:
                        defined.add(node.args.kwarg.arg)
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                defined.add(node.id)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                defined.add(node.name)
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
        undef = sorted(used - defined)
        assert not undef, f"Undefined runtime names in {pf.name}: {undef}"
