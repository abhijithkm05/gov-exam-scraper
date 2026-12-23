"""Main orchestrator and multi-portal scraping engine with Notion synchronization."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import requests

from gov_exam_scraper.exceptions import ConfigurationError, NotionSyncError
from gov_exam_scraper.fetch import ContentFetcher
from gov_exam_scraper.models import ExamRecord, ScraperSettings, ScraperSource, Sector
from gov_exam_scraper.parse import GroqParser

DEFAULT_SOURCES: list[ScraperSource] = [
    ScraperSource(
        name="KPSC Karnataka Recruitment",
        url="https://kpsc.kar.nic.in/",
        sector_hint=Sector.STATE_PSC,
        use_playwright=False,
    ),
    ScraperSource(
        name="KEA Karnataka Portal",
        url="https://cetonline.karnataka.gov.in/kea/",
        sector_hint=Sector.STATE_PSC,
        use_playwright=False,
    ),
    ScraperSource(
        name="Karnataka State Police",
        url="https://ksp-recruitment.in/",
        sector_hint=Sector.POLICE,
        use_playwright=False,
    ),
    ScraperSource(
        name="Karnataka Forest Department",
        url="https://aranya.gov.in/",
        sector_hint=Sector.STATE_PSC,
        use_playwright=False,
    ),
    ScraperSource(
        name="Karnataka High Court",
        url="https://karnatakajudiciary.kar.nic.in/recruitment.php",
        sector_hint=Sector.STATE_PSC,
        use_playwright=False,
    ),
    ScraperSource(
        name="KPTCL Recruitment",
        url="https://kptcl.karnataka.gov.in/",
        sector_hint=Sector.PSU,
        use_playwright=False,
    ),
    ScraperSource(
        name="BMRCL Careers",
        url="https://english.bmrc.co.in/Career",
        sector_hint=Sector.PSU,
        use_playwright=False,
    ),
    ScraperSource(
        name="Karnataka School Education (DSEL)",
        url="https://schooleducation.karnataka.gov.in/",
        sector_hint=Sector.TEACHING,
        use_playwright=False,
    ),
    ScraperSource(
        name="IBPS Official Portal",
        url="https://www.ibps.in/",
        sector_hint=Sector.BANKING,
        use_playwright=False,
    ),
    ScraperSource(
        name="SBI Careers Current Openings",
        url="https://sbi.co.in/web/careers/current-openings",
        sector_hint=Sector.BANKING,
        use_playwright=True,
    ),
    ScraperSource(
        name="RBI Vacancies",
        url="https://opportunities.rbi.org.in/scripts/vacancies.aspx",
        sector_hint=Sector.BANKING,
        use_playwright=False,
    ),
    ScraperSource(
        name="NABARD Careers Notices",
        url="https://www.nabard.org/careers-notices.aspx",
        sector_hint=Sector.BANKING,
        use_playwright=False,
    ),
    ScraperSource(
        name="NICL Recruitment",
        url="https://nationalinsurance.nic.co.in/en/recruitment",
        sector_hint=Sector.BANKING,
        use_playwright=False,
    ),
    ScraperSource(
        name="LIC India Careers",
        url="https://licindia.in/careers",
        sector_hint=Sector.BANKING,
        use_playwright=False,
    ),
    ScraperSource(
        name="UPSC Active Examinations",
        url="https://upsc.gov.in/examinations/active-examinations",
        sector_hint=Sector.UPSC,
        use_playwright=False,
    ),
    ScraperSource(
        name="SSC Latest Notices",
        url="https://ssc.gov.in/",
        sector_hint=Sector.SSC,
        use_playwright=True,
    ),
    ScraperSource(
        name="RRB Bangalore",
        url="https://www.rrbbnc.gov.in/",
        sector_hint=Sector.RAILWAY,
        use_playwright=False,
    ),
    ScraperSource(
        name="NTA Examinations",
        url="https://www.nta.ac.in/",
        sector_hint=Sector.OTHER,
        use_playwright=False,
    ),
    ScraperSource(
        name="EPFO Recruitment",
        url="https://www.epfindia.gov.in/site_en/Miscellaneous_Recruitment.php",
        sector_hint=Sector.UPSC,
        use_playwright=False,
    ),
    ScraperSource(
        name="ISRO Careers",
        url="https://www.isro.gov.in/Careers.html",
        sector_hint=Sector.ENGINEERING,
        use_playwright=False,
    ),
    ScraperSource(
        name="HAL Career Listing",
        url="https://hal-india.co.in/Career_Listing.aspx",
        sector_hint=Sector.DEFENCE,
        use_playwright=False,
    ),
    ScraperSource(
        name="BEL Careers",
        url="https://bel-india.in/careers/",
        sector_hint=Sector.DEFENCE,
        use_playwright=False,
    ),
    ScraperSource(
        name="DRDO RAC Recruitment",
        url="https://rac.gov.in/",
        sector_hint=Sector.DEFENCE,
        use_playwright=False,
    ),
    ScraperSource(
        name="AAI Recruitment",
        url="https://www.aai.aero/en/careers/recruitment",
        sector_hint=Sector.PSU,
        use_playwright=True,
    ),
    ScraperSource(
        name="Karnataka FreeJobAlert",
        url="https://www.freejobalert.com/karnataka-government-jobs/",
        sector_hint=Sector.STATE_PSC,
        use_playwright=False,
    ),
]


class GovExamScraper:
    """Orchestrates multi-source scraping, parsing, deduplication, and Notion syncing."""

    def __init__(
        self,
        settings: ScraperSettings | None = None,
        sources: list[ScraperSource] | None = None,
    ) -> None:
        self.settings = settings or ScraperSettings()
        self.sources = sources or DEFAULT_SOURCES
        self.fetcher = ContentFetcher(settings=self.settings)
        self.parser: GroqParser | None = None

    def _get_parser(self) -> GroqParser:
        if self.parser is None:
            self.parser = GroqParser(settings=self.settings)
        return self.parser

    def scrape_source(self, source: ScraperSource) -> list[ExamRecord]:
        """Fetches and parses a single government exam source."""
        raw_html = self.fetcher.fetch(url=source.url, force_browser=source.use_playwright)
        cleaned_text = self.fetcher.clean_html(raw_html, base_url=source.url, target_selector=source.css_selector)
        parser = self._get_parser()
        return parser.parse_exams(cleaned_text, source_url=source.url, sector_hint=source.sector_hint)

    def scrape_all(self, max_workers: int | None = None) -> list[ExamRecord]:
        """Scrapes all active sources concurrently with cross-source deduplication."""
        workers = max_workers or self.settings.max_workers
        all_records: list[ExamRecord] = []
        seen_hashes: set[str] = set()

        active_sources = [s for s in self.sources if getattr(s, "is_active", False)]

        with ThreadPoolExecutor(max_workers=workers) as executor:
            future_to_source = {executor.submit(self.scrape_source, src): src for src in active_sources}

            for future in as_completed(future_to_source):
                src = future_to_source[future]
                try:
                    records = future.result()
                    for rec in records:
                        if rec.content_hash not in seen_hashes:
                            seen_hashes.add(rec.content_hash)
                            all_records.append(rec)
                except Exception:
                    pass

        return all_records

    def sync_to_notion(self, records: list[ExamRecord]) -> dict[str, int]:
        """Syncs exam records with a Notion database using SHA-256 change detection."""
        api_key = self.settings.notion_api_key.get_secret_value()
        db_id = self.settings.notion_database_id

        if not api_key or not db_id:
            raise ConfigurationError("NOTION_API_KEY and NOTION_DATABASE_ID must be set in .env")

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Notion-Version": "2022-06-28",
            "Content-Type": "application/json",
        }

        # 1. Fetch existing page hashes
        query_url = f"https://api.notion.com/v1/databases/{db_id}/query"
        class _PaginatedNotionResponse:
            def __init__(self, status_code: int, rows: list[dict], text: str = ''):
                self.status_code = status_code
                self._rows = rows
                self.text = text
            def json(self) -> dict:
                return {'results': self._rows}
        _all_notion_rows: list[dict] = []
        _has_more = True
        _start_cursor = None
        _last_status = 200
        _last_text = ''
        while _has_more:
            _q_body: dict = {'page_size': 100}
            if _start_cursor:
                _q_body['start_cursor'] = _start_cursor
            _raw_resp = requests.post(query_url, headers=headers, json=_q_body, timeout=30)
            _last_status = _raw_resp.status_code
            _last_text = getattr(_raw_resp, 'text', '')
            if _last_status != 200:
                break
            _q_json = _raw_resp.json()
            _all_notion_rows.extend(_q_json.get('results', []))
            _has_more = _q_json.get('has_more', False)
            _start_cursor = _q_json.get('next_cursor')
        resp = _PaginatedNotionResponse(_last_status, _all_notion_rows, _last_text)
        if resp.status_code != 200:
            raise NotionSyncError(f"Notion query failed [status {resp.status_code}]: {resp.text}")

        existing_pages: dict[str, str] = {}
        for result in resp.json().get("results", []):
            page_id = result["id"]
            hash_props = result.get("properties", {}).get("Content Hash", {}).get("rich_text", [])
            if hash_props:
                existing_pages[hash_props[0]["text"]["content"]] = page_id

        created_count = 0
        updated_count = 0
        skipped_count = 0

        # 2. Process records
        for rec in records:
            if rec.content_hash in existing_pages:
                skipped_count += 1
                continue

            properties: dict = {
                "Name": {"title": [{"text": {"content": rec.exam_name[:100]}}]},
                "Sector": {"select": {"name": rec.sector.value}},
                "Status": {"select": {"name": rec.status.value}},
                "Apply Link": {"url": rec.apply_link},
                "Content Hash": {"rich_text": [{"text": {"content": rec.content_hash}}]},
                "Eligibility": {"rich_text": [{"text": {"content": rec.eligibility[:200]}}]},
            }
            if rec.last_date:
                properties["Last Date"] = {"date": {"start": rec.last_date.isoformat()}}

            create_url = "https://api.notion.com/v1/pages"
            create_payload = {"parent": {"database_id": db_id}, "properties": properties}
            c_resp = requests.post(create_url, headers=headers, json=create_payload, timeout=30)
            if c_resp.status_code == 200:
                created_count += 1
            else:
                raise NotionSyncError(f"Failed to create page: {c_resp.text}")

        return {"created": created_count, "updated": updated_count, "skipped": skipped_count}

