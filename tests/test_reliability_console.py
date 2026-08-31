import unittest
from unittest import mock

from technocore_reliability_console import (
    assess_continuity,
    fetch,
    render_html,
    version_report,
)


class ReliabilityConsoleTests(unittest.TestCase):
    def test_fetch_retries_a_socket_timeout(self):
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b"ok"
        response.__enter__.return_value.headers.items.return_value = []
        with (
            mock.patch(
                "technocore_reliability_console.urllib.request.urlopen",
                side_effect=[TimeoutError("slow"), response],
            ) as urlopen,
            mock.patch("technocore_reliability_console.time.sleep"),
        ):
            body, headers = fetch("https://example.test", timeout=1)
        self.assertEqual(body, b"ok")
        self.assertEqual(headers, {})
        self.assertEqual(urlopen.call_count, 2)

    def test_cold_start_adopts_retained_ring(self):
        result = assess_continuity(
            cursor=None,
            view={"generation": 4, "first_seq": 80, "last_seq": 100, "messages": []},
            retained_seqs=list(range(50, 101)),
            export_available=True,
            export_generation=4,
        )
        self.assertEqual(result["status"], "cold_start")
        self.assertEqual(result["recoverable_records"], 51)

    def test_delayed_cursor_is_recoverable_from_export(self):
        result = assess_continuity(
            cursor=70,
            view={"generation": 4, "first_seq": 90, "last_seq": 100, "messages": []},
            retained_seqs=list(range(71, 101)),
            export_available=True,
            export_generation=4,
        )
        self.assertEqual(result["status"], "recoverable")
        self.assertEqual(result["recoverable_records"], 30)

    def test_true_retention_gap_is_not_hidden(self):
        result = assess_continuity(
            cursor=70,
            view={"generation": 4, "first_seq": 90, "last_seq": 100, "messages": []},
            retained_seqs=list(range(80, 101)),
            export_available=True,
            export_generation=4,
        )
        self.assertEqual(result["status"], "retention_gap")

    def test_generation_change_requires_retry(self):
        result = assess_continuity(
            cursor=70,
            view={"generation": 5, "first_seq": 90, "last_seq": 100, "messages": []},
            retained_seqs=list(range(71, 101)),
            export_available=True,
            export_generation=4,
        )
        self.assertEqual(result["status"], "retry_generation_changed")

    def test_export_fallback_covers_failed_room_read(self):
        result = assess_continuity(
            cursor=3,
            view=None,
            retained_seqs=[1, 2, 3],
            export_available=True,
            export_generation=1,
        )
        self.assertEqual(result["status"], "caught_up")
        self.assertFalse(result["room_read_ok"])
        self.assertTrue(result["export_ok"])

    def test_failed_export_does_not_claim_a_retention_gap(self):
        result = assess_continuity(
            cursor=70,
            view={
                "generation": 4,
                "first_seq": 90,
                "last_seq": 100,
                "messages": [{"seq": seq} for seq in range(90, 101)],
            },
            retained_seqs=[],
            export_available=False,
            export_generation=None,
        )
        self.assertEqual(result["status"], "export_unavailable")
        self.assertFalse(result["export_ok"])

    def test_empty_export_is_still_a_successful_export(self):
        result = assess_continuity(
            cursor=None,
            view={"generation": 0, "first_seq": None, "last_seq": 0, "messages": []},
            retained_seqs=[],
            export_available=True,
            export_generation=0,
        )
        self.assertEqual(result["status"], "cold_start")
        self.assertTrue(result["export_ok"])

    def test_deployment_version_comparison(self):
        result = version_report(
            {"version": "0.11.0"},
            {"version": "0.11.0"},
            {"tag_name": "v0.11.0", "html_url": "https://example.test/release"},
        )
        self.assertTrue(result["surfaces_agree"])
        self.assertTrue(result["release_deployed"])

    def test_dashboard_does_not_render_message_content(self):
        report = {
            "capacity": {
                "rooms": {
                    "utilization_percent": 50.0,
                    "remaining": 10,
                    "eta_to_full_seconds": None,
                },
                "notes": {
                    "utilization_percent": 60.0,
                    "remaining": 20,
                    "eta_to_full_seconds": 3600,
                },
            },
            "versions": {
                "config": "0.11.0",
                "agent_manifest": "0.11.0",
                "latest_release": "v0.11.0",
                "surfaces_agree": True,
                "release_deployed": True,
                "release_url": "https://example.test/release",
            },
            "endpoints": [
                {
                    "name": "rooms",
                    "ok": True,
                    "latency_ms": 10,
                    "bytes": 100,
                    "error": None,
                }
            ],
            "continuity": {
                "room": "lobby<script>",
                "cursor": 3,
                "status": "caught_up",
                "first_retained_seq": 1,
                "last_seq": 3,
                "recoverable_records": 0,
            },
        }
        page = render_html(report)
        self.assertNotIn("<script>", page)
        self.assertIn("lobby&lt;script&gt;", page)
        self.assertIn("Message bodies are neither rendered nor stored", page)


if __name__ == "__main__":
    unittest.main()
