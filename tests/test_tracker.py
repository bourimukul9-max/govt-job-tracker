from __future__ import annotations

import json
import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_and_summarize as tracker  # noqa: E402


class ConfigAndAssetsTests(unittest.TestCase):
    def test_config_contains_four_required_sites_and_disabled_template(self) -> None:
        cfg = tracker.load_config(ROOT / "config.json")
        self.assertEqual(cfg["summary_language"], "Bengali")
        self.assertEqual(cfg["max_items_per_site"], 8)
        self.assertFalse(cfg["notification"]["enabled"])
        self.assertEqual(cfg["notification"]["provider"], "ntfy")
        self.assertFalse(cfg["notification"]["telegram_enabled"])

        by_id = {s["id"]: s for s in cfg["sites"]}
        expected = {
            "anilsiriti": (
                "Anil Sir ITI",
                "ITI / Sarkari",
                "https://anilsiriti.in/category/sarkari-result-com/",
                "wordpress_list",
            ),
            "fja_10th": (
                "FreeJobAlert - 10th Pass",
                "10th Pass",
                "https://www.freejobalert.com/search-jobs/10th-pass-government-jobs/",
                "job_table",
            ),
            "fja_iti": (
                "FreeJobAlert - ITI",
                "ITI",
                "https://www.freejobalert.com/search-jobs/iti-government-jobs/",
                "job_table",
            ),
            "fja_diploma": (
                "FreeJobAlert - Diploma",
                "Diploma",
                "https://www.freejobalert.com/search-jobs/diploma-government-jobs/",
                "job_table",
            ),
        }
        for sid, (name, tag, url, stype) in expected.items():
            self.assertIn(sid, by_id)
            s = by_id[sid]
            self.assertEqual((s["name"], s["tag"], s["url"], s["type"]), (name, tag, url, stype))
            self.assertFalse(s["use_playwright"])
            self.assertTrue(s["enabled"])

        templates = [s for s in cfg["sites"] if not s.get("enabled", True)]
        self.assertGreaterEqual(len(templates), 1)
        self.assertEqual(templates[0]["type"], "auto")

    def test_initial_data_and_manifest_are_valid_json(self) -> None:
        manifest = json.loads((ROOT / "docs" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["display"], "standalone")
        self.assertTrue(len(manifest["icons"]) >= 3)

        status = json.loads((ROOT / "docs" / "data" / "status.json").read_text(encoding="utf-8"))
        cfg = tracker.load_config(ROOT / "config.json")
        self.assertEqual(status["tags"], tracker.collect_active_tags(cfg["sites"]))

        summaries = json.loads((ROOT / "docs" / "data" / "summaries.json").read_text(encoding="utf-8"))
        self.assertIsInstance(summaries["days"], dict)

        seen = json.loads((ROOT / "docs" / "data" / "seen_urls.json").read_text(encoding="utf-8"))
        self.assertIsInstance(seen["urls"], dict)
        self.assertIsInstance(seen["title_org_keys"], dict)


class DedupAndSafetyTests(unittest.TestCase):
    def test_canonicalize_url_strips_tracking_and_normalizes(self) -> None:
        a = tracker.canonicalize_url(
            "HTTPS://www.FreeJobAlert.com/articles/test-job/?utm_source=tg&b=2&a=1#apply"
        )
        b = tracker.canonicalize_url(
            "https://freejobalert.com/articles/test-job?a=1&b=2&fbclid=xyz"
        )
        self.assertEqual(a, b)

    def test_is_safe_http_url_blocks_dangerous_schemes(self) -> None:
        self.assertTrue(tracker.is_safe_http_url("https://example.com/job"))
        self.assertTrue(tracker.is_safe_http_url("http://example.com/job"))
        self.assertFalse(tracker.is_safe_http_url("javascript:alert(1)"))
        self.assertFalse(tracker.is_safe_http_url("data:text/html,hi"))
        self.assertFalse(tracker.is_safe_http_url("/relative/only"))

    def test_title_org_key_matches_cross_source_word_order(self) -> None:
        k1 = tracker.build_title_org_key(
            "Skilled Worker - Fitter Vacancy 2026", "KPESRB"
        )
        k2 = tracker.build_title_org_key(
            "KPESRB Fitter Skilled Worker Recruitment 2027 Out", ""
        )
        self.assertTrue(k1)
        self.assertEqual(k1, k2)

    def test_title_org_key_handles_short_vague_titles_safely(self) -> None:
        self.assertEqual(tracker.build_title_org_key("Technician Recruitment 2026", ""), "")

    def test_session_detection_uses_ist_split(self) -> None:
        tz = tracker.get_tz("Asia/Kolkata")
        self.assertEqual(tracker.detect_session(datetime(2026, 12, 28, 8, 30, tzinfo=tz)), "Morning")
        self.assertEqual(tracker.detect_session(datetime(2026, 12, 28, 17, 30, tzinfo=tz)), "Afternoon")
        self.assertEqual(
            tracker.detect_session(datetime(2026, 12, 28, 8, 30, tzinfo=tz), "Afternoon"),
            "Afternoon",
        )


class RetentionAndFeedTests(unittest.TestCase):
    def test_prune_summaries_keeps_last_30_days(self) -> None:
        today = date(2026, 12, 28)
        old_day = (today - timedelta(days=31)).isoformat()
        edge_day = (today - timedelta(days=29)).isoformat()
        payload = {
            "schema_version": 1,
            "days": {
                old_day: {"Morning": {"jobs": []}},
                edge_day: {"Morning": {"jobs": []}},
                today.isoformat(): {"Morning": {"jobs": []}},
            },
        }
        pruned = tracker.prune_summaries(payload, today, retention_days=30)
        self.assertNotIn(old_day, pruned["days"])
        self.assertIn(edge_day, pruned["days"])
        self.assertIn(today.isoformat(), pruned["days"])

    def test_parse_rss_xml(self) -> None:
        rss = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel><title>Jobs</title>
          <item>
            <title>RRB Technician Recruitment 2026</title>
            <link>https://example.org/rrb-tech/</link>
            <pubDate>Mon, 28 Dec 2026 03:00:00 +0000</pubDate>
            <description><![CDATA[<p>ITI pass candidates eligible. Last date 20 Jan 2027.</p>]]></description>
          </item>
        </channel></rss>"""
        site = {"id": "auto_site", "name": "Auto", "tag": "Railway"}
        items = tracker.parse_feed_xml(rss, site, "https://example.org/feed/", 5)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "RRB Technician Recruitment 2026")
        self.assertEqual(items[0].url, "https://example.org/rrb-tech/")
        self.assertIn("ITI pass", items[0].excerpt)

    def test_parse_atom_xml(self) -> None:
        atom = """<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <title>DRDO Apprentice 2026</title>
            <link rel="alternate" href="https://example.org/drdo-2026" />
            <updated>2026-12-28T02:00:00Z</updated>
            <summary>Diploma and ITI vacancies open.</summary>
          </entry>
        </feed>"""
        site = {"id": "atom_site", "name": "Atom", "tag": "Diploma"}
        items = tracker.parse_feed_xml(atom, site, "https://example.org/atom.xml", 5)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].url, "https://example.org/drdo-2026")


@unittest.skipIf(tracker.BeautifulSoup is None, "beautifulsoup4 not installed locally")
class HtmlParserTests(unittest.TestCase):
    def test_parse_wordpress_list_fixture(self) -> None:
        html = """
        <html><body>
          <article id="post-1">
            <h2 class="cm-entry-title">
              <a href="https://anilsiriti.in/india-optel-2026/" title="India Optel Technician 2026">
                India Optel Technician 2026
              </a>
            </h2>
            <time datetime="2026-12-28T08:00:00+05:30">28 Dec 2026</time>
            <div class="cm-entry-summary"><p>10 posts, ITI pass, last date 16 Jan 2027.</p></div>
          </article>
        </body></html>
        """
        site = {"id": "anilsiriti", "name": "Anil Sir ITI", "tag": "ITI / Sarkari"}
        items = tracker.parse_wordpress_list(html, site, "https://anilsiriti.in/category/sarkari-result-com/", 8)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "India Optel Technician 2026")
        self.assertEqual(items[0].url, "https://anilsiriti.in/india-optel-2026/")

    def test_parse_job_table_freejobalert_fixture(self) -> None:
        html = """
        <table>
          <tr>
            <th class="c-pdate">Post Date</th>
            <th class="c-comp">Company Name</th>
            <th class="c-post">Post Name</th>
            <th class="c-tags">Location</th>
            <th class="c-qual">Qualification</th>
            <th class="c-age">Age Limit</th>
            <th class="c-sal">Salary</th>
            <th class="c-vac">No. of Vacancy</th>
            <th class="c-last">Last Date</th>
            <th class="c-more">More Information</th>
          </tr>
          <tr>
            <td class="c-pdate">26/12/2026</td>
            <td class="c-comp">KPESRB</td>
            <td class="c-post">KPESRB Skilled Worker - Fitter</td>
            <td class="c-tags"><a class="chip" href="https://www.freejobalert.com/kerala-government-jobs/">Kerala</a></td>
            <td class="c-qual">10TH, ITI</td>
            <td class="c-age">Up to 39 yrs</td>
            <td class="c-sal">₹18,750 - 24,825</td>
            <td class="c-vac">1 Post</td>
            <td class="c-last">22-01-2027</td>
            <td class="c-more"><a href="https://www.freejobalert.com/articles/kpesrb-fitter-3094382">View Details</a></td>
          </tr>
        </table>
        """
        site = {"id": "fja_iti", "name": "FreeJobAlert - ITI", "tag": "ITI"}
        items = tracker.parse_job_table(html, site, "https://www.freejobalert.com/search-jobs/iti-government-jobs/", 8)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].organization, "KPESRB")
        self.assertEqual(items[0].qualification, "10TH, ITI")
        self.assertEqual(items[0].last_date, "22-01-2027")
        self.assertEqual(items[0].vacancies, "1 Post")
        self.assertEqual(items[0].url, "https://www.freejobalert.com/articles/kpesrb-fitter-3094382")


class NotificationTests(unittest.TestCase):
    def test_notification_skipped_when_disabled_or_empty(self) -> None:
        cfg = {"notification": {"enabled": False, "provider": "ntfy", "ntfy_topic": "abc"}}
        sent, status = tracker.send_quiet_notification(cfg, 3, "Morning", "https://example.com/")
        self.assertFalse(sent)
        self.assertEqual(status, "disabled")

        cfg_on = {"notification": {"enabled": True, "provider": "ntfy", "ntfy_topic": "abc"}}
        sent2, status2 = tracker.send_quiet_notification(cfg_on, 0, "Morning", "https://example.com/")
        self.assertFalse(sent2)
        self.assertEqual(status2, "skipped_no_new_jobs")

    def test_ntfy_uses_strict_default_normal_priority(self) -> None:
        cfg = {
            "notification": {
                "enabled": True,
                "provider": "ntfy",
                "ntfy_topic": "test-topic",
                "ntfy_server": "https://ntfy.sh",
            }
        }
        mock_req = MagicMock()
        mock_resp = MagicMock()
        mock_resp.raise_for_status.return_value = None
        mock_req.post.return_value = mock_resp

        with patch.object(tracker, "requests", mock_req):
            sent, status = tracker.send_quiet_notification(
                cfg, 4, "Morning", "https://user.github.io/repo/"
            )
        self.assertTrue(sent)
        self.assertEqual(status, "ntfy:sent")
        _, kwargs = mock_req.post.call_args
        self.assertEqual(kwargs["json"]["priority"], 3)
        self.assertIn("4টি নতুন বিজ্ঞপ্তি", kwargs["json"]["message"])
        self.assertEqual(kwargs["json"]["click"], "https://user.github.io/repo/")


if __name__ == "__main__":
    unittest.main()
