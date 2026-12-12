import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import check_cnx_ad_rule as mod


class FakeSession:
    def __init__(self, responses_by_url, calls, profile):
        self.responses_by_url = responses_by_url
        self.calls = calls
        self.profile = profile

    def get(self, url, timeout=30, headers=None):
        self.calls.append((self.profile, url))
        queue = self.responses_by_url[url]
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item

    def close(self):
        pass


class TestCheckCnxAdRule(unittest.TestCase):
    def _make_fetcher(self, responses_by_url):
        calls = []
        sleeps = []

        def factory(impersonate="chrome", **kwargs):
            return FakeSession(responses_by_url, calls, impersonate)

        fetcher = mod.HttpFetcher(
            retries=4,
            base_backoff=0.01,
            proxy_url="",
            sleep_fn=sleeps.append,
            session_factory=factory,
        )
        return fetcher, calls, sleeps

    def test_loader_apiclass_from_dynsettings_appends_rule(self):
        """Current AdRotate: client-side loader with randomized apiClass."""
        article_url = "https://www.cnx-software.com/2026/12/04/sample-post/"
        article_html = """
        <html><head></head><body>
            <div class="header-highres"><div class="xsussryb" data-gid="1"></div></div>
            <div class="xsussryb" data-gid="26"></div>
            <script id="adrotate-loader-js-extra">
            var dynSettings = {"apiUrl":"https://www.cnx-software.com/wp-json/adrotate","apiClass":"xsussryb","token":"YhfIwqgLf9Y9"};
            </script>
        </body></html>
        """
        responses = {
            mod.WP_API_URL: [SimpleNamespace(status_code=200, text=json.dumps([{"link": article_url}]), headers={})],
            article_url: [SimpleNamespace(status_code=200, text=article_html, headers={})],
            mod.HOME_URL: [SimpleNamespace(status_code=200, text=article_html, headers={})],
        }
        fetcher, _, _ = self._make_fetcher(responses)
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "cnx-software.txt"
            rules.write_text("cnx-software.com##.grampeg-single\n", encoding="utf-8")
            rc = mod.run_check(rules_file=rules, fetcher=fetcher)
            self.assertEqual(rc, 0)
            self.assertEqual(rules.read_text(encoding="utf-8"), "cnx-software.com##.grampeg-single\ncnx-software.com##.xsussryb\n")

    def test_loader_placeholder_dom_when_dynsettings_missing(self):
        article_url = "https://www.cnx-software.com/2026/12/04/placeholders-only/"
        article_html = """
        <html><body>
            <div class="abcxyz" data-gid="1"></div>
            <div class="abcxyz" data-gid="4"></div>
        </body></html>
        """
        responses = {
            mod.WP_API_URL: [SimpleNamespace(status_code=200, text=json.dumps([{"link": article_url}]), headers={})],
            article_url: [SimpleNamespace(status_code=200, text=article_html, headers={})],
            mod.HOME_URL: [SimpleNamespace(status_code=200, text=article_html, headers={})],
        }
        fetcher, _, _ = self._make_fetcher(responses)
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "cnx-software.txt"
            rules.write_text("cnx-software.com##.grampeg-single\n", encoding="utf-8")
            rc = mod.run_check(rules_file=rules, fetcher=fetcher)
            self.assertEqual(rc, 0)
            self.assertEqual(rules.read_text(encoding="utf-8"), "cnx-software.com##.grampeg-single\ncnx-software.com##.abcxyz\n")

    def test_legacy_css_prefix_still_detected(self):
        article_url = "https://www.cnx-software.com/2026/12/04/legacy-css/"
        article_html = """
        <html><head><style>
        @media only screen and (max-width: 480px) {
            .xyzabc-col, .xyzabc-dyn, .xyzabc-single { width:100%; }
        }
        </style></head><body>
            <div class="xyzabc xyzabc-1"><div class="xyzabc-single arampeg-72">Ad</div></div>
        </body></html>
        """
        responses = {
            mod.WP_API_URL: [SimpleNamespace(status_code=200, text=json.dumps([{"link": article_url}]), headers={})],
            article_url: [SimpleNamespace(status_code=200, text=article_html, headers={})],
            mod.HOME_URL: [SimpleNamespace(status_code=200, text=article_html, headers={})],
        }
        fetcher, _, _ = self._make_fetcher(responses)
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "cnx-software.txt"
            rules.write_text("cnx-software.com##.grampeg-single\n", encoding="utf-8")
            rc = mod.run_check(rules_file=rules, fetcher=fetcher)
            self.assertEqual(rc, 0)
            self.assertEqual(rules.read_text(encoding="utf-8"), "cnx-software.com##.grampeg-single\ncnx-software.com##.xyzabc-single\n")

    def test_legacy_dom_fallback_when_inline_css_missing(self):
        article_url = "https://www.cnx-software.com/2026/12/04/dom-only/"
        article_html = """
        <html><body>
            <div class="newad newad-26"><div class="newad-single foo-1">Banner</div></div>
        </body></html>
        """
        responses = {
            mod.WP_API_URL: [SimpleNamespace(status_code=200, text=json.dumps([{"link": article_url}]), headers={})],
            article_url: [SimpleNamespace(status_code=200, text=article_html, headers={})],
            mod.HOME_URL: [SimpleNamespace(status_code=200, text=article_html, headers={})],
        }
        fetcher, _, _ = self._make_fetcher(responses)
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "cnx-software.txt"
            rules.write_text("cnx-software.com##.grampeg-single\n", encoding="utf-8")
            rc = mod.run_check(rules_file=rules, fetcher=fetcher)
            self.assertEqual(rc, 0)
            self.assertEqual(rules.read_text(encoding="utf-8"), "cnx-software.com##.grampeg-single\ncnx-software.com##.newad-single\n")

    def test_existing_rule_kept_when_still_present(self):
        article_url = "https://www.cnx-software.com/2026/12/04/unchanged/"
        article_html = '<div class="grampeg grampeg-1"><div class="grampeg-single">Ad</div></div>'
        responses = {
            mod.WP_API_URL: [SimpleNamespace(status_code=200, text=json.dumps([{"link": article_url}]), headers={})],
            article_url: [SimpleNamespace(status_code=200, text=article_html, headers={})],
            mod.HOME_URL: [SimpleNamespace(status_code=200, text=article_html, headers={})],
        }
        fetcher, _, _ = self._make_fetcher(responses)
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "cnx-software.txt"
            original = "! custom comment\ncnx-software.com##.grampeg-single\n"
            rules.write_text(original, encoding="utf-8")
            rc = mod.run_check(rules_file=rules, fetcher=fetcher)
            self.assertEqual(rc, 0)
            self.assertEqual(rules.read_text(encoding="utf-8"), original)

    def test_retries_and_rotates_profiles_on_transient_403(self):
        article_url = "https://www.cnx-software.com/2026/12/04/retry-post/"
        article_html = '<div class="grampeg grampeg-1"><div class="grampeg-single">Ad</div></div>'
        forbidden = SimpleNamespace(
            status_code=403,
            text="<title>Just a moment...</title>",
            headers={"server": "cloudflare", "cf-mitigated": "challenge", "cf-ray": "abc123"},
        )
        responses = {
            mod.WP_API_URL: [
                forbidden,
                forbidden,
                SimpleNamespace(status_code=200, text=json.dumps([{"link": article_url}]), headers={}),
            ],
            article_url: [SimpleNamespace(status_code=200, text=article_html, headers={})],
            mod.HOME_URL: [SimpleNamespace(status_code=200, text=article_html, headers={})],
        }
        fetcher, calls, sleeps = self._make_fetcher(responses)
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "cnx-software.txt"
            rules.write_text("cnx-software.com##.grampeg-single\n", encoding="utf-8")
            rc = mod.run_check(rules_file=rules, fetcher=fetcher)
            self.assertEqual(rc, 0)
            self.assertEqual([c[0] for c in calls[:3]], ["chrome", "chrome124", "safari"])
            self.assertEqual(len(sleeps), 2)

    def test_persistent_403_returns_nonzero_and_preserves_rules(self):
        forbidden = SimpleNamespace(
            status_code=403,
            text="<title>Just a moment...</title>",
            headers={"server": "cloudflare", "cf-mitigated": "challenge"},
        )
        responses = {
            mod.WP_API_URL: [forbidden],
            mod.FEED_URL: [forbidden],
            mod.HOME_URL: [forbidden],
        }
        fetcher, _, _ = self._make_fetcher(responses)
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "cnx-software.txt"
            original = "cnx-software.com##.grampeg-single\n"
            rules.write_text(original, encoding="utf-8")
            rc = mod.run_check(rules_file=rules, fetcher=fetcher)
            self.assertEqual(rc, 1)
            self.assertEqual(rules.read_text(encoding="utf-8"), original)

    def test_wp_api_and_feed_fallback_to_homepage(self):
        article_url = "https://www.cnx-software.com/2026/12/04/home-fallback/"
        home_html = f'<a href="{article_url}" rel="bookmark">Title</a>'
        article_html = '<div class="grampeg grampeg-1"><div class="grampeg-single">Ad</div></div>'
        responses = {
            mod.WP_API_URL: [SimpleNamespace(status_code=404, text="Not Found", headers={})],
            mod.FEED_URL: [SimpleNamespace(status_code=404, text="Not Found", headers={})],
            mod.HOME_URL: [SimpleNamespace(status_code=200, text=home_html, headers={})],
            article_url: [SimpleNamespace(status_code=200, text=article_html, headers={})],
        }
        fetcher, _, _ = self._make_fetcher(responses)
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "cnx-software.txt"
            rules.write_text("cnx-software.com##.grampeg-single\n", encoding="utf-8")
            rc = mod.run_check(rules_file=rules, fetcher=fetcher)
            self.assertEqual(rc, 0)

    def test_missing_rule_and_no_adrotate_returns_nonzero_without_overwriting(self):
        article_url = "https://www.cnx-software.com/2026/12/04/no-ads/"
        article_html = '<div class="wpd-thread-wrapper"><script id="eio-lazy-load-js"></script></div>'
        responses = {
            mod.WP_API_URL: [SimpleNamespace(status_code=200, text=json.dumps([{"link": article_url}]), headers={})],
            article_url: [SimpleNamespace(status_code=200, text=article_html, headers={})],
            mod.HOME_URL: [SimpleNamespace(status_code=200, text=article_html, headers={})],
        }
        fetcher, _, _ = self._make_fetcher(responses)
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "cnx-software.txt"
            original = "cnx-software.com##.grampeg-single\n"
            rules.write_text(original, encoding="utf-8")
            rc = mod.run_check(rules_file=rules, fetcher=fetcher)
            self.assertEqual(rc, 1)
            self.assertEqual(rules.read_text(encoding="utf-8"), original)


    def _run_two_pages(self, home_class, article_class, original):
        article_url = "https://www.cnx-software.com/2026/12/12/two-pages/"

        def page(cls):
            text = f'<div class="{cls}" data-gid="1"></div>'
            return SimpleNamespace(status_code=200, text=text, headers={})

        responses = {
            mod.WP_API_URL: [SimpleNamespace(status_code=200, text=json.dumps([{"link": article_url}]), headers={})],
            mod.HOME_URL: [page(home_class)],
            article_url: [page(article_class)],
        }
        fetcher, _, _ = self._make_fetcher(responses)
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "cnx-software.txt"
            rules.write_text(original, encoding="utf-8")
            rc = mod.run_check(rules_file=rules, fetcher=fetcher)
            return rc, rules.read_text(encoding="utf-8")

    def test_homepage_class_added_when_article_class_already_listed(self):
        rc, text = self._run_two_pages("aeolhjoa", "xsussryb", "cnx-software.com##.xsussryb\n")
        self.assertEqual(rc, 0)
        self.assertEqual(text, "cnx-software.com##.xsussryb\ncnx-software.com##.aeolhjoa\n")

    def test_hand_written_lines_survive_append(self):
        original = "! comment\n||menu.cnx-software.com^"
        rc, text = self._run_two_pages("abcdef", "abcdef", original)
        self.assertEqual(rc, 0)
        self.assertEqual(text, original + "\ncnx-software.com##.abcdef\n")

    def test_either_page_failing_returns_nonzero_and_preserves_rules(self):
        article_url = "https://www.cnx-software.com/2026/12/12/partial/"
        ok = SimpleNamespace(status_code=200, text='<div class="abcdef" data-gid="1"></div>', headers={})
        bad = SimpleNamespace(status_code=403, text="blocked", headers={})
        for failing in (mod.HOME_URL, article_url):
            with self.subTest(failing=failing), tempfile.TemporaryDirectory() as tmp:
                responses = {
                    mod.WP_API_URL: [SimpleNamespace(status_code=200, text=json.dumps([{"link": article_url}]), headers={})],
                    mod.HOME_URL: [ok],
                    article_url: [ok],
                }
                responses[failing] = [bad]
                fetcher, _, _ = self._make_fetcher(responses)
                rules = Path(tmp) / "cnx-software.txt"
                rules.write_bytes(b"cnx-software.com##.old\n")
                self.assertEqual(mod.run_check(rules_file=rules, fetcher=fetcher), 1)
                self.assertEqual(rules.read_bytes(), b"cnx-software.com##.old\n")

    def test_other_domain_rule_does_not_count_as_coverage(self):
        rc, text = self._run_two_pages("abcdef", "abcdef", "example.com##.abcdef\n")
        self.assertEqual(rc, 0)
        self.assertEqual(text, "example.com##.abcdef\ncnx-software.com##.abcdef\n")

    def test_generic_and_multi_domain_rules_count_as_coverage(self):
        for original in (
            "##.abcdef\n",
            "*##.abcdef\n",
            "www.cnx-software.com##.abcdef\n",
            "cnx-software.*##.abcdef\n",
            "example.com,cnx-software.com##.abcdef\n",
        ):
            with self.subTest(original=original):
                self.assertEqual(self._run_two_pages("abcdef", "abcdef", original), (0, original))

    def test_empty_rules_file_gets_valid_rule(self):
        rc, text = self._run_two_pages("abcdef", "abcdef", "")
        self.assertEqual((rc, text), (0, "cnx-software.com##.abcdef\n"))

    def test_append_preserves_crlf_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "cnx-software.txt"
            for original in (b"! note\r\n", b"! note\r\n||x.example^"):
                rules.write_bytes(original)
                mod.append_rules(rules, {".abcdef"})
                sep = b"" if original.endswith(b"\n") else b"\r\n"
                self.assertEqual(rules.read_bytes(), original + sep + b"cnx-software.com##.abcdef\r\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
