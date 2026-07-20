import os
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from pandora_to_youtube import (
    LikedSong,
    best_match,
    build_parser,
    dedupe_songs,
    fetch_all_thumbs_up_feedback,
    format_debug_body,
    extract_ytmusic_oauth_client_fields,
    limited_debug_lines,
    looks_like_ytmusic_browser_auth,
    normalize_text,
    redact_header_value,
    resolve_ytmusic_auth_file,
    search_ytmusic,
)


class FakePandoraWebRestClient:
    def __init__(self):
        self.calls = []
        self.feedback = [
            {
                "feedbackId": str(index),
                "songName": f"Song {index}",
                "artistName": "Artist",
            }
            for index in range(250)
        ]

    def get_station_feedback(self, station_id, start_index, page_size, positive=True):
        self.calls.append(
            {
                "station_id": station_id,
                "start_index": start_index,
                "page_size": page_size,
                "positive": positive,
            }
        )
        page = self.feedback[start_index : start_index + page_size]
        return {
            "result": {
                "total": len(self.feedback),
                "feedback": [item["feedbackId"] for item in page],
            },
            "entities": {
                "feedback": {
                    item["feedbackId"]: item
                    for item in page
                }
            },
        }


class FakeYTMusicSearchClient:
    def __init__(self):
        self.calls = []

    def search(self, query, filter=None, limit=20):
        self.calls.append({"query": query, "filter": filter, "limit": limit})
        if filter:
            raise Exception(
                "Server returned HTTP 400: Bad Request.\n"
                "Request contains an invalid argument."
            )
        return [
            {
                "resultType": "video",
                "videoId": "video",
                "title": "Brain Stew",
                "artists": [{"name": "Green Day"}],
            },
            {
                "resultType": "song",
                "videoId": "song",
                "title": "Brain Stew",
                "artists": [{"name": "Green Day"}],
            },
        ]


class PandoraToYoutubeTests(unittest.TestCase):
    def test_normalize_text_folds_case_punctuation_and_accents(self):
        self.assertEqual(normalize_text("Beyonce - Deja Vu!"), "beyonce deja vu")

    def test_dedupe_songs_uses_artist_and_title(self):
        songs = [
            LikedSong(station="A", artist="Oasis", title="Wonderwall"),
            LikedSong(station="A", artist="oasis", title="Wonderwall!"),
            LikedSong(station="A", artist="Oasis", title="Champagne Supernova"),
        ]

        self.assertEqual(
            [song.title for song in dedupe_songs(songs)],
            ["Wonderwall", "Champagne Supernova"],
        )

    def test_best_match_prefers_close_title_and_artist(self):
        song = LikedSong(station="A", artist="Massive Attack", title="Teardrop")
        results = [
            {
                "resultType": "song",
                "videoId": "good",
                "title": "Teardrop",
                "artists": [{"name": "Massive Attack"}],
            },
            {
                "resultType": "song",
                "videoId": "bad",
                "title": "Teardrops",
                "artists": [{"name": "Womack & Womack"}],
            },
        ]

        match = best_match(song, results, minimum_score=0.82)

        self.assertIsNotNone(match)
        self.assertEqual(match.video_id, "good")

    def test_fetch_all_thumbs_up_feedback_pages_past_first_100(self):
        client = FakePandoraWebRestClient()
        args = Namespace(pandora_feedback_page_size=100)

        station_name, feedback, total = fetch_all_thumbs_up_feedback(
            client, "12345", "Paged Station", args
        )

        self.assertEqual(station_name, "Paged Station")
        self.assertEqual(total, 250)
        self.assertEqual(len(feedback), 250)
        self.assertEqual(feedback[-1]["songName"], "Song 249")
        self.assertGreaterEqual(len(client.calls), 3)
        self.assertEqual(client.calls[1]["start_index"], 100)
        self.assertTrue(all(call["positive"] for call in client.calls))

    def test_debug_flag_works_before_subcommand(self):
        args = build_parser().parse_args(["--debug", "export", "--station", "A"])

        self.assertTrue(args.debug)

    def test_debug_flag_works_inside_pandora_subcommand(self):
        args = build_parser().parse_args(["export", "--station", "A", "--debug"])

        self.assertTrue(args.debug)

    def test_redact_header_value_hides_auth_tokens_and_cookies(self):
        self.assertEqual(redact_header_value("X-AuthToken", "secret"), "<redacted>")
        self.assertEqual(redact_header_value("X-CsrfToken", "secret"), "<redacted>")
        self.assertEqual(redact_header_value("Cookie", "csrftoken=secret"), "<redacted>")
        self.assertEqual(redact_header_value("Accept", "application/json"), "application/json")

    def test_format_debug_body_pretty_prints_json(self):
        body = b'{"stationId":"12345","positive":true,"pageSize":100}'

        formatted = format_debug_body(body, {"Content-Type": "application/json"})

        self.assertIn('\n  "pageSize": 100,', formatted)
        self.assertIn('\n  "positive": true,', formatted)
        self.assertIn('\n  "stationId": "12345"', formatted)

    def test_limited_debug_lines_marks_line_truncation(self):
        lines = limited_debug_lines("one\ntwo\nthree", max_lines=2, max_chars=100)

        self.assertEqual(lines, ["one", "two", "<truncated after 2 lines>"])

    def test_limited_debug_lines_marks_character_truncation(self):
        lines = limited_debug_lines("abcdef", max_lines=10, max_chars=3)

        self.assertEqual(lines, ["abc", "<truncated after 3 characters>"])

    def test_extract_ytmusic_oauth_client_fields_from_plain_json(self):
        client_id, client_secret = extract_ytmusic_oauth_client_fields(
            {"client_id": "id", "client_secret": "secret"}
        )

        self.assertEqual(client_id, "id")
        self.assertEqual(client_secret, "secret")

    def test_extract_ytmusic_oauth_client_fields_from_google_installed_json(self):
        client_id, client_secret = extract_ytmusic_oauth_client_fields(
            {"installed": {"client_id": "id", "client_secret": "secret"}}
        )

        self.assertEqual(client_id, "id")
        self.assertEqual(client_secret, "secret")

    def test_looks_like_ytmusic_browser_auth_accepts_browser_headers(self):
        self.assertTrue(
            looks_like_ytmusic_browser_auth(
                {
                    "Cookie": "SID=abc",
                    "X-Goog-AuthUser": "0",
                    "x-origin": "https://music.youtube.com",
                }
            )
        )

    def test_looks_like_ytmusic_browser_auth_rejects_oauth_tokens(self):
        self.assertFalse(
            looks_like_ytmusic_browser_auth(
                {
                    "access_token": "token",
                    "refresh_token": "refresh",
                    "expires_at": 123,
                }
            )
        )

    def test_resolve_ytmusic_auth_file_prefers_oauth_json(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch.dict(
            os.environ, {}, clear=False
        ):
            os.environ.pop("YTMUSIC_AUTH", None)
            previous_cwd = os.getcwd()
            try:
                os.chdir(tmpdir)
                Path("oauth.json").write_text("{}", encoding="utf-8")
                Path("browser.json").write_text("{}", encoding="utf-8")

                self.assertEqual(
                    resolve_ytmusic_auth_file(Namespace(ytmusic_auth=None)),
                    Path("oauth.json"),
                )
            finally:
                os.chdir(previous_cwd)

    def test_resolve_ytmusic_auth_file_uses_browser_json_when_oauth_missing(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch.dict(
            os.environ, {}, clear=False
        ):
            os.environ.pop("YTMUSIC_AUTH", None)
            previous_cwd = os.getcwd()
            try:
                os.chdir(tmpdir)
                Path("browser.json").write_text("{}", encoding="utf-8")

                self.assertEqual(
                    resolve_ytmusic_auth_file(Namespace(ytmusic_auth=None)),
                    Path("browser.json"),
                )
            finally:
                os.chdir(previous_cwd)

    def test_search_ytmusic_retries_unfiltered_after_bad_request(self):
        client = FakeYTMusicSearchClient()

        results = search_ytmusic(client, "Green Day Brain Stew", "songs", limit=5)

        self.assertEqual([call["filter"] for call in client.calls], ["songs", None])
        self.assertEqual([result["videoId"] for result in results], ["song"])

    def test_search_ytmusic_reraises_non_bad_request_errors(self):
        class BrokenClient:
            def search(self, query, filter=None, limit=20):
                raise RuntimeError("network down")

        with self.assertRaises(RuntimeError):
            search_ytmusic(BrokenClient(), "Green Day Brain Stew", "songs", limit=5)


if __name__ == "__main__":
    unittest.main()
