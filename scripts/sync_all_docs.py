import json
import os
import subprocess
import sys
import tkinter as tk
from datetime import datetime, timezone
from pathlib import Path
import requests
from dotenv import load_dotenv

REPO_DIR = Path(r"D:\Github\Govt_Exam_Scrapper")
MASTER_DOCS_DIR = Path(r"D:\Github\My_AI_Projects\Govt Exam Scraper Docs")
BUILD_LOG_FILE = MASTER_DOCS_DIR / "02_CHRONOLOGICAL_BUILD_LOG_DAY1_TO_TODAY.md"
STATE_FILE = REPO_DIR / "data" / "doc_sync_state.json"

load_dotenv(REPO_DIR / ".env")

NOTION_API_KEY = os.getenv("NOTION_API_KEY")
NOTION_APPLIED_DB_ID = os.getenv("NOTION_APPLIED_DB_ID", "535459a2751646f4906c7c5e03f337ef")
PS_HISTORY_PATH = Path(
    os.path.expandvars(r"%APPDATA%\Microsoft\Windows\PowerShell\PSReadLine\ConsoleHost_history.txt")
)


def run_git(*args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(REPO_DIR), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    return res.stdout.strip()


def get_ps_history_lines() -> list[str]:
    if not PS_HISTORY_PATH.exists():
        return []
    try:
        return PS_HISTORY_PATH.read_text(encoding="utf-8", errors="ignore").splitlines()
    except Exception:
        return []


def get_relevant_clipboard() -> str:
    try:
        root = tk.Tk()
        root.withdraw()
        text = root.clipboard_get().strip()
        root.destroy()
    except Exception:
        return ""
    if not text or len(text) < 20:
        return ""
    keywords = (
        "gov-exam-scraper", "notion", "admit card", "rrb", "ibps", "kea", "kpsc",
        "sbi", "upsc", "cen ", "aggregators.py", "scraper.py", "track_applied.py",
        "exam name:", "application no", "milestone", "changelog", "github actions"
    )
    return text[:4000] if any(k in text.lower() for k in keywords) else ""


def fetch_notion_applied_snapshot() -> dict[str, dict]:
    if not NOTION_API_KEY or not NOTION_APPLIED_DB_ID:
        return {}
    headers = {
        "Authorization": f"Bearer {NOTION_API_KEY}",
        "Notion-Version": "2022-06-28",
        "Content-Type": "application/json",
    }
    url = f"https://api.notion.com/v1/databases/{NOTION_APPLIED_DB_ID}/query"
    snapshot: dict[str, dict] = {}
    has_more = True
    start_cursor = None
    while has_more:
        body: dict = {"page_size": 100}
        if start_cursor:
            body["start_cursor"] = start_cursor
        try:
            res = requests.post(url, headers=headers, json=body, timeout=15)
            if res.status_code != 200:
                break
            data = res.json()
            for row in data.get("results", []):
                pid = row["id"]
                props = row.get("properties", {})

                def read_text(prop_name: str) -> str:
                    p = props.get(prop_name, {})
                    ptype = p.get("type")
                    if ptype == "title":
                        return "".join(t.get("plain_text", "") for t in p.get("title", []))
                    if ptype == "rich_text":
                        return "".join(t.get("plain_text", "") for t in p.get("rich_text", []))
                    if ptype == "select" and p.get("select"):
                        return p["select"].get("name", "")
                    if ptype == "url":
                        return p.get("url") or ""
                    if ptype == "date" and p.get("date"):
                        return p["date"].get("start", "")
                    return ""

                snapshot[pid] = {
                    "exam_name": read_text("Exam Name"),
                    "authority": read_text("Authority"),
                    "notif_no": read_text("Notification No"),
                    "reg_no": read_text("Registration No"),
                    "status": read_text("Status"),
                    "timeline": read_text("Exam Timeline"),
                    "notice_url": read_text("Notice Board URL"),
                    "admit_url": read_text("Admit Card URL"),
                    "latest_news": read_text("Latest News"),
                }
            has_more = data.get("has_more", False)
            start_cursor = data.get("next_cursor")
        except Exception:
            break
    return snapshot


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_bytes(json.dumps(state, indent=2, ensure_ascii=False).encode("utf-8"))


def collect_delta(state: dict) -> dict:
    last_commit = state.get("last_git_commit", "")
    prev_notion = state.get("notion_applied_snapshot", {})
    last_ts = state.get("last_run_timestamp", "initial baseline")

    commits: list[str] = []
    if last_commit:
        raw_log = run_git("log", f"{last_commit}..HEAD", "--pretty=format:%h | %ad | %s", "--date=short")
        for line in raw_log.splitlines():
            if "[skip changelog]" not in line and "chore(ci): update sent alerts" not in line:
                commits.append(line)

    uncommitted_status = run_git("status", "--porcelain", "--", ".", ":!docs", ":!data")
    curr_notion = fetch_notion_applied_snapshot()
    notion_added: list[dict] = []
    notion_updated: list[dict] = []
    if curr_notion:
        for pid, info in curr_notion.items():
            if pid not in prev_notion:
                notion_added.append(info)
            else:
                old = prev_notion[pid]
                changed = [
                    f"{f}: '{old.get(f)}' -> '{info.get(f)}'"
                    for f in ("status", "timeline", "latest_news", "admit_url", "reg_no", "exam_name")
                    if info.get(f) != old.get(f) and info.get(f)
                ]
                if changed:
                    notion_updated.append({"exam_name": info["exam_name"], "changes": changed})

    return {
        "since": last_ts,
        "commits": commits,
        "uncommitted_status": uncommitted_status,
        "notion_added": notion_added,
        "notion_updated": notion_updated,
        "curr_notion": curr_notion,
        "total_ps_lines": len(get_ps_history_lines()),
        "clipboard_context": get_relevant_clipboard(),
    }


def has_meaningful_changes(delta: dict) -> bool:
    return bool(
        delta["commits"]
        or delta["uncommitted_status"]
        or delta["notion_added"]
        or delta["notion_updated"]
        or delta["clipboard_context"]
    )


def generate_entry(delta: dict) -> str:
    now_local = datetime.now().strftime("%Y-%m-%d %H:%M IST")
    parts_title = []
    if delta["notion_added"]:
        parts_title.append(f"Added {len(delta['notion_added'])} Exam(s) to Notion")
    if delta["notion_updated"]:
        parts_title.append(f"Updated {len(delta['notion_updated'])} Notion Exam(s)")
    if delta["commits"]:
        parts_title.append(f"{len(delta['commits'])} Git Commit(s)")
    if not parts_title:
        parts_title.append("Session Recap Sync")
    title = " & ".join(parts_title)

    details = []
    for e in delta["notion_added"]:
        details.append(f"Added `{e['exam_name']}` ({e['notif_no']}, {e['reg_no']}, Status: {e['status']})")
    for u in delta["notion_updated"]:
        details.append(f"Updated `{u['exam_name']}` ({', '.join(u['changes'])})")
    for c in delta["commits"]:
        details.append(f"Commit `{c}`")
    if delta["clipboard_context"]:
        details.append("Captured copied chat recap.")

    return (
        f"### {now_local} -- {title}\n"
        f"- **Affected Component:** `Notion Applied DB`, `GitHub main`, `src/gov_exam_scraper/`\n"
        f"- **Symptom:** Incremental delta recorded since `{delta['since']}`.\n"
        f"- **What Changed:** {'; '.join(details) if details else 'Workspace update captured.'}\n"
        f"- **Patch Applied:** Auto-logged to `D:\\Github\\My_AI_Projects\\Govt Exam Scraper Docs` and synced watermark.\n"
        f"- **Interview Takeaway:** Stateful watermark sync keeps interview docs permanently aligned with live code and Notion without duplicates."
    )


def main() -> None:
    state = load_state()
    if "--init-baseline" in sys.argv:
        head_sha = run_git("rev-parse", "HEAD")
        notion_snap = fetch_notion_applied_snapshot()
        save_state(
            {
                "last_run_timestamp": datetime.now(timezone.utc).isoformat(),
                "last_git_commit": head_sha,
                "last_ps_history_line": len(get_ps_history_lines()),
                "notion_applied_snapshot": notion_snap,
            }
        )
        print(f"Baseline watermark saved! HEAD={head_sha[:8]}, Notion exams={len(notion_snap)}")
        return

    print("Scanning incremental delta since last .bat run (Git, Notion, Clipboard)...")
    delta = collect_delta(state)
    if not has_meaningful_changes(delta):
        print("Everything in D:\\Github\\My_AI_Projects\\Govt Exam Scraper Docs is already up to date!")
        return

    entry = generate_entry(delta)
    print("\n--- New Chronological Log Entry ---")
    print(entry)
    print("-----------------------------------\n")

    MASTER_DOCS_DIR.mkdir(parents=True, exist_ok=True)
    if BUILD_LOG_FILE.exists():
        existing = BUILD_LOG_FILE.read_text(encoding="utf-8")
        updated = existing.rstrip() + "\n\n---\n\n" + entry.strip() + "\n"
        BUILD_LOG_FILE.write_bytes(updated.encode("utf-8"))
        print(f"Updated master build log: {BUILD_LOG_FILE}")

    head_sha = run_git("rev-parse", "HEAD")
    save_state(
        {
            "last_run_timestamp": datetime.now(timezone.utc).isoformat(),
            "last_git_commit": head_sha,
            "last_ps_history_line": delta["total_ps_lines"],
            "notion_applied_snapshot": delta["curr_notion"] or state.get("notion_applied_snapshot", {}),
        }
    )
    subprocess.run(["git", "-C", str(REPO_DIR), "add", "data/doc_sync_state.json"], check=False)
    subprocess.run(
        ["git", "-C", str(REPO_DIR), "commit", "-m", "chore: update doc sync watermark [skip ci] [skip changelog]"],
        check=False,
    )
    subprocess.run(["git", "-C", str(REPO_DIR), "pull", "--rebase", "origin", "main"], check=False)
    subprocess.run(["git", "-C", str(REPO_DIR), "push", "origin", "main"], check=False)
    print("Master docs updated & watermark synced to GitHub!")


if __name__ == "__main__":
    main()