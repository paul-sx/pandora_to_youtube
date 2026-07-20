#!/usr/bin/env python3
"""Move Pandora station thumbs-up songs into YouTube Music likes."""

from __future__ import annotations

import argparse
import csv
import getpass
import json
import os
import sys
import time
import unicodedata
from configparser import ConfigParser
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Iterable


DEFAULT_PANDORA_CONFIG = Path(os.environ.get("PYDORA_CFG", "~/.pydora.cfg")).expanduser()
DEFAULT_YTMUSIC_OAUTH_AUTH = Path("oauth.json")
DEFAULT_YTMUSIC_BROWSER_AUTH = Path("browser.json")
DEFAULT_YTMUSIC_OAUTH_CREDENTIALS = Path(
    os.environ.get("YTMUSIC_OAUTH_CREDENTIALS", "oauth_credentials.json")
)
DEFAULT_EXPORT = Path("pandora_liked_songs.csv")
DEFAULT_PANDORA_WEB_API_BASE = "https://www.pandora.com/api"
DEFAULT_PANDORA_FEEDBACK_PAGE_SIZE = 100
PANDORA_WEB_STATION_FEEDBACK_PATH = "v1/station/getStationFeedback"
SENSITIVE_HEADER_PARTS = ("auth", "token", "cookie")
DEBUG_BODY_LINE_LIMIT = 12
DEBUG_BODY_CHAR_LIMIT = 4000
DEBUG_HELP = "Print diagnostic messages for Pandora REST requests and responses."
YTMUSIC_FILTER_RESULT_TYPES = {
    "songs": "song",
    "videos": "video",
}
CSV_FIELDS = [
    "pandora_station",
    "title",
    "artist",
    "pandora_id",
    "feedback_id",
    "date_created",
    "album_art_url",
    "ytmusic_video_id",
    "ytmusic_title",
    "ytmusic_artists",
    "match_score",
    "status",
    "error",
]


@dataclass(frozen=True)
class LikedSong:
    station: str
    title: str
    artist: str
    pandora_id: str = ""
    feedback_id: str = ""
    date_created: str = ""
    album_art_url: str = ""

    @property
    def query(self) -> str:
        return " ".join(part for part in (self.artist, self.title) if part).strip()

    @property
    def dedupe_key(self) -> tuple[str, str]:
        return normalize_text(self.artist), normalize_text(self.title)


@dataclass(frozen=True)
class Match:
    video_id: str
    title: str
    artists: str
    score: float
    result_type: str


class PandoraWebRestClient:
    def __init__(
        self,
        auth_token: str,
        api_base: str = DEFAULT_PANDORA_WEB_API_BASE,
        bootstrap_cookies: bool = True,
        debug: bool = False,
    ):
        requests = require_import("requests", "python3 -m pip install -r requirements.txt")
        self.api_base = api_base.rstrip("/")
        self.debug = debug
        self.requests = requests
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/json, text/plain, */*",
                "Content-Type": "application/json",
                "Origin": "https://www.pandora.com",
                "Referer": "https://www.pandora.com/",
                "User-Agent": (
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"
                ),
                "X-AuthToken": auth_token,
            }
        )
        if bootstrap_cookies:
            self.session.get("https://www.pandora.com/", timeout=30)
            csrf_token = self.session.cookies.get("csrftoken")
            if csrf_token:
                self.session.headers["X-CsrfToken"] = csrf_token

    def post(self, path: str, content: dict[str, Any]) -> dict[str, Any]:
        request = self.requests.Request("POST", self.url(path), json=content)
        prepared = self.session.prepare_request(request)
        if self.debug:
            self.debug_prepared_request(prepared)

        response = self.session.send(prepared, timeout=30)
        if self.debug:
            self.debug_response(response)

        response.raise_for_status()
        return response.json()

    def url(self, path: str) -> str:
        return f"{self.api_base}/{path.lstrip('/')}"

    def prepared_headers(self, path: str, content: dict[str, Any]) -> dict[str, str]:
        request = self.requests.Request("POST", self.url(path), json=content)
        prepared = self.session.prepare_request(request)
        return dict(prepared.headers)

    def debug_prepared_request(self, prepared: Any) -> None:
        debug_message(True, f"{prepared.method} {prepared.url}")
        debug_message(True, "Request headers:")
        for name, value in sorted(prepared.headers.items()):
            debug_message(True, f"  {name}: {redact_header_value(name, value)}")
        debug_body("Request body", prepared.body, prepared.headers)

    def debug_response(self, response: Any) -> None:
        reason = f" {response.reason}" if getattr(response, "reason", None) else ""
        debug_message(True, f"Response: HTTP {response.status_code}{reason}")
        debug_message(True, "Response headers:")
        for name, value in sorted(response.headers.items()):
            debug_message(True, f"  {name}: {redact_header_value(name, value)}")
        debug_body(
            "Response body",
            response.text if is_text_response(response) else None,
            response.headers,
        )

    def get_station_feedback(
        self,
        station_id: str,
        start_index: int,
        page_size: int,
        positive: bool = True,
    ) -> dict[str, Any]:
        content = {
            "pageSize": page_size,
            "startIndex": start_index,
            "stationId": station_id,
            "positive": positive,
        }
        return self.post(PANDORA_WEB_STATION_FEEDBACK_PATH, content)


def debug_message(enabled: bool, message: str) -> None:
    if enabled:
        print(f"[debug] {message}", file=sys.stderr)


def redact_header_value(name: str, value: str) -> str:
    lowered = name.lower()
    if any(part in lowered for part in SENSITIVE_HEADER_PARTS):
        return "<redacted>"
    return value


def is_json_content(headers: Any) -> bool:
    content_type = str(headers.get("Content-Type", "") or headers.get("content-type", ""))
    return "json" in content_type.lower()


def is_text_response(response: Any) -> bool:
    content_type = str(response.headers.get("Content-Type", ""))
    if content_type:
        lowered = content_type.lower()
        return (
            lowered.startswith("text/")
            or "json" in lowered
            or "xml" in lowered
            or "javascript" in lowered
        )
    return bool(response.encoding)


def decode_body(body: Any) -> str:
    if body is None:
        return ""
    if isinstance(body, bytes):
        return body.decode("utf-8", errors="replace")
    return str(body)


def format_debug_body(body: Any, headers: Any) -> str:
    text = decode_body(body)
    if is_json_content(headers) and text:
        try:
            return json.dumps(json.loads(text), indent=2, sort_keys=True)
        except json.JSONDecodeError:
            return text
    return text


def debug_body(title: str, body: Any, headers: Any) -> None:
    if body is None:
        debug_message(True, f"{title}: <not shown; response is not text>")
        return

    text = format_debug_body(body, headers)
    if not text:
        debug_message(True, f"{title}: <empty>")
        return

    debug_message(True, f"{title}:")
    for line in limited_debug_lines(text):
        debug_message(True, f"  {line}")


def limited_debug_lines(
    text: str,
    max_lines: int = DEBUG_BODY_LINE_LIMIT,
    max_chars: int = DEBUG_BODY_CHAR_LIMIT,
) -> list[str]:
    truncated_by_chars = len(text) > max_chars
    if truncated_by_chars:
        text = text[:max_chars]

    lines = text.splitlines() or [""]
    truncated_by_lines = len(lines) > max_lines
    visible = lines[:max_lines]

    if truncated_by_chars or truncated_by_lines:
        reasons = []
        if truncated_by_lines:
            reasons.append(f"{max_lines} lines")
        if truncated_by_chars:
            reasons.append(f"{max_chars} characters")
        visible.append(f"<truncated after {' and '.join(reasons)}>")

    return visible


def require_import(module_name: str, install_hint: str) -> Any:
    try:
        return __import__(module_name, fromlist=["*"])
    except ImportError as exc:
        raise SystemExit(
            f"Missing dependency '{module_name}'. Install dependencies with:\n"
            f"  {install_hint}"
        ) from exc


def normalize_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value or "")
    asciiish = normalized.encode("ascii", "ignore").decode("ascii")
    folded = asciiish.casefold()
    chars = [char if char.isalnum() else " " for char in folded]
    return " ".join("".join(chars).split())


def artist_names(result: dict[str, Any]) -> list[str]:
    artists = result.get("artists")
    if isinstance(artists, list):
        return [
            artist.get("name", "")
            for artist in artists
            if isinstance(artist, dict) and artist.get("name")
        ]

    artist = result.get("artist")
    if isinstance(artist, str) and artist:
        return [artist]

    return []


def score_ytmusic_result(song: LikedSong, result: dict[str, Any]) -> float:
    result_title = str(result.get("title") or "")
    result_artists = artist_names(result)

    title_score = SequenceMatcher(
        None, normalize_text(song.title), normalize_text(result_title)
    ).ratio()

    if result_artists and song.artist:
        artist_score = max(
            SequenceMatcher(None, normalize_text(song.artist), normalize_text(artist)).ratio()
            for artist in result_artists
        )
    else:
        artist_score = 0.5

    type_bonus = 0.04 if result.get("resultType") == "song" else 0.0
    return min(1.0, (title_score * 0.72) + (artist_score * 0.28) + type_bonus)


def best_match(
    song: LikedSong,
    results: Iterable[dict[str, Any]],
    minimum_score: float,
) -> Match | None:
    scored: list[tuple[float, dict[str, Any]]] = []
    for result in results:
        if not result.get("videoId"):
            continue
        scored.append((score_ytmusic_result(song, result), result))

    if not scored:
        return None

    score, result = max(scored, key=lambda item: item[0])
    if score < minimum_score:
        return None

    return Match(
        video_id=str(result["videoId"]),
        title=str(result.get("title") or ""),
        artists=", ".join(artist_names(result)),
        score=score,
        result_type=str(result.get("resultType") or ""),
    )


def is_ytmusic_bad_request(exc: Exception) -> bool:
    message = str(exc)
    return "HTTP 400" in message or "Bad Request" in message


def search_ytmusic(
    ytmusic: Any,
    query: str,
    filter_name: str,
    limit: int,
    debug: bool = False,
) -> list[dict[str, Any]]:
    try:
        return ytmusic.search(query, filter=filter_name, limit=limit)
    except Exception as exc:
        if not is_ytmusic_bad_request(exc):
            raise

        debug_message(
            debug,
            f"YouTube Music rejected filtered search ({filter_name}); retrying unfiltered search: {exc}",
        )

    results = ytmusic.search(query, limit=max(limit, 20))
    result_type = YTMUSIC_FILTER_RESULT_TYPES.get(filter_name)
    if not result_type:
        return results[:limit]

    return [
        result
        for result in results
        if str(result.get("resultType") or "").lower() == result_type
    ][:limit]


def dedupe_songs(songs: Iterable[LikedSong]) -> list[LikedSong]:
    seen: set[tuple[str, str]] = set()
    deduped: list[LikedSong] = []
    for song in songs:
        key = song.dedupe_key
        if key in seen:
            continue
        seen.add(key)
        deduped.append(song)
    return deduped


def build_pandora_client(args: argparse.Namespace) -> Any:
    clientbuilder = require_import(
        "pandora.clientbuilder", "python3 -m pip install -r requirements.txt"
    )

    username = args.pandora_username or os.environ.get("PANDORA_USERNAME")
    password = args.pandora_password or os.environ.get("PANDORA_PASSWORD")
    if args.prompt_pandora_password and not password:
        password = getpass.getpass("Pandora password: ")

    if args.pandora_config:
        config = Path(args.pandora_config).expanduser()
        if config.exists():
            if username and password:
                settings = load_pandora_api_settings(clientbuilder, config)
                client = clientbuilder.SettingsDictBuilder(settings).build()
                client.login(username, password)
            else:
                client = clientbuilder.PydoraConfigFileBuilder(str(config)).build()
            return client

    required_env = {
        "DECRYPTION_KEY": os.environ.get("PANDORA_DECRYPTION_KEY"),
        "ENCRYPTION_KEY": os.environ.get("PANDORA_ENCRYPTION_KEY"),
        "PARTNER_USER": os.environ.get("PANDORA_PARTNER_USER"),
        "PARTNER_PASSWORD": os.environ.get("PANDORA_PARTNER_PASSWORD"),
        "DEVICE": os.environ.get("PANDORA_DEVICE"),
    }
    missing = [name for name, value in required_env.items() if not value]
    if missing:
        raise SystemExit(
            "Pandora config was not found and environment configuration is incomplete.\n"
            f"Looked for: {args.pandora_config}\n"
            f"Missing env vars: {', '.join('PANDORA_' + name for name in missing)}"
        )
    if not username or not password:
        raise SystemExit(
            "Pandora username/password are required. Use --pandora-username and "
            "--prompt-pandora-password, or set PANDORA_USERNAME/PANDORA_PASSWORD."
        )

    client = clientbuilder.SettingsDictBuilder(required_env).build()
    client.login(username, password)
    return client


def load_pandora_api_settings(clientbuilder: Any, path: Path) -> dict[str, str]:
    config = ConfigParser()
    with path.open(encoding="utf-8") as handle:
        config.read_file(handle)

    if not config.has_section("api"):
        raise SystemExit(f"Pandora config does not contain an [api] section: {path}")

    return clientbuilder.SettingsDict(
        (key.upper(), value.strip()) for key, value in config.items("api", raw=True)
    )


def find_station(client: Any, station_selector: str) -> Any:
    stations = list(client.get_station_list())
    selector = normalize_text(station_selector)

    for station in stations:
        if station_selector in {str(station.token), str(station.id)}:
            return station

    exact = [station for station in stations if normalize_text(station.name) == selector]
    if len(exact) == 1:
        return exact[0]

    contains = [station for station in stations if selector in normalize_text(station.name)]
    if len(contains) == 1:
        return contains[0]

    if len(exact) > 1 or len(contains) > 1:
        matches = exact or contains
        choices = "\n".join(f"  - {station.name} ({station.token})" for station in matches)
        raise SystemExit(f"Station name is ambiguous. Matches:\n{choices}")

    sample = "\n".join(f"  - {station.name}" for station in stations[:15])
    raise SystemExit(f"Could not find station '{station_selector}'. Available examples:\n{sample}")


def build_pandora_web_rest_client(
    client: Any,
    args: argparse.Namespace,
) -> PandoraWebRestClient:
    auth_token = getattr(getattr(client, "transport", None), "user_auth_token", None)
    if not auth_token:
        raise SystemExit("Unable to find Pandora user auth token after login.")

    return PandoraWebRestClient(
        auth_token,
        api_base=args.pandora_web_api_base,
        bootstrap_cookies=not args.skip_pandora_web_cookie_bootstrap,
        debug=getattr(args, "debug", False),
    )


def feedback_id(feedback: dict[str, Any]) -> str:
    return str(feedback.get("feedbackId") or feedback.get("pandoraId") or "")


def parse_pandora_date(value: Any) -> str:
    if not value:
        return ""
    if isinstance(value, dict) and isinstance(value.get("time"), (int, float)):
        from datetime import datetime

        return datetime.utcfromtimestamp(value["time"] / 1000).isoformat()
    return str(value)


def raw_feedback_to_liked_song(station_name: str, feedback: dict[str, Any]) -> LikedSong:
    return LikedSong(
        station=station_name,
        title=str(
            feedback.get("songTitle")
            or feedback.get("trackName")
            or feedback.get("title")
            or feedback.get("name")
            or ""
        ),
        artist=str(feedback.get("artistName") or feedback.get("artist") or ""),
        pandora_id=str(feedback.get("pandoraId") or ""),
        feedback_id=str(feedback.get("feedbackId") or feedback.get("id") or ""),
        date_created=parse_pandora_date(feedback.get("feedbackDateCreated") or feedback.get("createdAt")),
        album_art_url=str(
            feedback.get("albumArtUrl") or feedback.get("artUrl") or feedback.get("imageUrl") or ""
        ),
    )


def station_feedback_from_web_response(response: dict[str, Any]) -> list[dict[str, Any]]:
    result = response.get("result") if isinstance(response.get("result"), dict) else {}
    feedback = result.get("feedback") or response.get("feedback") or []
    entities = response.get("entities") if isinstance(response.get("entities"), dict) else {}
    feedback_entities = entities.get("feedback") if isinstance(entities.get("feedback"), dict) else {}

    items: list[dict[str, Any]] = []
    if isinstance(feedback, list):
        for item in feedback:
            if isinstance(item, dict):
                items.append(item)
                continue

            entity = feedback_entities.get(str(item)) or feedback_entities.get(item)
            if isinstance(entity, dict):
                normalized = dict(entity)
                normalized.setdefault("feedbackId", str(item))
                items.append(normalized)

    if not items and isinstance(feedback_entities, dict):
        for item_id, item in feedback_entities.items():
            if isinstance(item, dict):
                normalized = dict(item)
                normalized.setdefault("feedbackId", str(item_id))
                items.append(normalized)

    return items


def total_feedback_from_web_response(response: dict[str, Any]) -> int | None:
    result = response.get("result") if isinstance(response.get("result"), dict) else {}
    total = result.get("total") or response.get("total")
    return total if isinstance(total, int) else None


def fetch_all_thumbs_up_feedback(
    rest_client: PandoraWebRestClient,
    station_id: str,
    station_name: str,
    args: argparse.Namespace,
) -> tuple[str, list[dict[str, Any]], int | None]:
    page_size = getattr(args, "pandora_feedback_page_size", DEFAULT_PANDORA_FEEDBACK_PAGE_SIZE)
    start_index = 0
    total: int | None = None
    all_feedback: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    while total is None or len(all_feedback) < total:
        payload = rest_client.get_station_feedback(
            station_id,
            start_index=start_index,
            page_size=page_size,
            positive=True,
        )
        page_feedback = station_feedback_from_web_response(payload)
        total = total if total is not None else total_feedback_from_web_response(payload)
        if not page_feedback:
            break

        new_items: list[dict[str, Any]] = []
        for item in page_feedback:
            item_id = feedback_id(item)
            if item_id and item_id in seen_ids:
                continue
            if item_id:
                seen_ids.add(item_id)
            new_items.append(item)

        if not new_items:
            break
        all_feedback.extend(new_items)

        if len(all_feedback) >= total:
            break
        start_index += len(page_feedback)

    return station_name, all_feedback, total


def list_stations(args: argparse.Namespace) -> int:
    client = build_pandora_client(args)
    for station in client.get_station_list():
        print(f"{station.name}\t{station.token}")
    return 0


def export_station_likes(args: argparse.Namespace) -> list[LikedSong]:
    client = build_pandora_client(args)
    station_summary = find_station(client, args.station)
    rest_client = build_pandora_web_rest_client(client, args)
    station_id = str(station_summary.id)
    station_name, thumbs_up, total = fetch_all_thumbs_up_feedback(
        rest_client, station_id, station_summary.name, args
    )

    print(
        f"Fetched {len(thumbs_up)} thumbs-up feedback items for station '{station_name}' (Pandora reported {total} total thumbs-up items)."
    )

    songs = []
    for feedback in thumbs_up:
        #print(json.dumps(feedback, indent=2, sort_keys=True))
        #print(f"Processing feedback: {feedback_id(feedback)} - {feedback.get('songName') or feedback.get('title')}")
        song = raw_feedback_to_liked_song(station_name, feedback)
        if song.title or song.artist:
            songs.append(song)
            #print(f"  Added song: {song.artist} - {song.title}")
        else:
            #print(f"  Skipped feedback with no title or artist: {feedback_id(feedback)}")
            pass
    songs = dedupe_songs(songs)
    if args.max_songs:
        songs = songs[: args.max_songs]
    if total is not None and len(songs) < total and not args.max_songs:
        print(
            f"Warning: exported {len(songs)} unique songs, but Pandora reported {total} thumbs-up songs.",
            file=sys.stderr,
        )
    return songs


def write_csv(path: Path, songs: Iterable[LikedSong]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for song in songs:
            writer.writerow(
                {
                    "pandora_station": song.station,
                    "title": song.title,
                    "artist": song.artist,
                    "pandora_id": song.pandora_id,
                    "feedback_id": song.feedback_id,
                    "date_created": song.date_created,
                    "album_art_url": song.album_art_url,
                    "status": "exported",
                }
            )


def read_csv(path: Path) -> list[LikedSong]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        return [
            LikedSong(
                station=row.get("pandora_station", ""),
                title=row.get("title", ""),
                artist=row.get("artist", ""),
                pandora_id=row.get("pandora_id", ""),
                feedback_id=row.get("feedback_id", ""),
                date_created=row.get("date_created", ""),
                album_art_url=row.get("album_art_url", ""),
            )
            for row in reader
            if row.get("title") or row.get("artist")
        ]


def load_json_file(path: Path) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"Invalid JSON file: {path}") from exc

    if not isinstance(data, dict):
        raise SystemExit(f"Expected a JSON object in {path}")
    return data


def extract_ytmusic_oauth_client_fields(data: dict[str, Any]) -> tuple[str | None, str | None]:
    client_id = data.get("client_id")
    client_secret = data.get("client_secret")
    if isinstance(client_id, str) and isinstance(client_secret, str):
        return client_id, client_secret

    for key in ("installed", "web"):
        nested = data.get(key)
        if isinstance(nested, dict):
            client_id = nested.get("client_id")
            client_secret = nested.get("client_secret")
            if isinstance(client_id, str) and isinstance(client_secret, str):
                return client_id, client_secret

    return None, None


def looks_like_ytmusic_browser_auth(data: dict[str, Any]) -> bool:
    keys = {key.lower() for key in data}
    return "cookie" in keys and (
        "authorization" in keys
        or "x-goog-authuser" in keys
        or "x-origin" in keys
        or "origin" in keys
    )


def resolve_ytmusic_auth_file(args: argparse.Namespace) -> Path:
    auth_arg = getattr(args, "ytmusic_auth", None)
    if auth_arg:
        return Path(auth_arg).expanduser()

    env_auth = os.environ.get("YTMUSIC_AUTH")
    if env_auth:
        return Path(env_auth).expanduser()

    candidates = (DEFAULT_YTMUSIC_OAUTH_AUTH, DEFAULT_YTMUSIC_BROWSER_AUTH)
    for candidate in candidates:
        auth_file = candidate.expanduser()
        if auth_file.exists():
            return auth_file

    return DEFAULT_YTMUSIC_OAUTH_AUTH


def load_ytmusic_oauth_credentials(args: argparse.Namespace, auth_file: Path) -> Any | None:
    auth_data = load_json_file(auth_file)

    if looks_like_ytmusic_browser_auth(auth_data):
        return None

    oauth_module = require_import(
        "ytmusicapi.auth.oauth", "python3 -m pip install -r requirements.txt"
    )
    auth_client_id, auth_client_secret = extract_ytmusic_oauth_client_fields(auth_data)
    client_id = (
        args.ytmusic_oauth_client_id
        or os.environ.get("YTMUSIC_OAUTH_CLIENT_ID")
        or auth_client_id
    )
    client_secret = args.ytmusic_oauth_client_secret or os.environ.get(
        "YTMUSIC_OAUTH_CLIENT_SECRET"
    ) or auth_client_secret

    credentials_file = Path(
        getattr(args, "ytmusic_oauth_credentials", DEFAULT_YTMUSIC_OAUTH_CREDENTIALS)
    ).expanduser()
    if credentials_file.exists() and (not client_id or not client_secret):
        file_client_id, file_client_secret = extract_ytmusic_oauth_client_fields(
            load_json_file(credentials_file)
        )
        client_id = client_id or file_client_id
        client_secret = client_secret or file_client_secret

    if bool(client_id) != bool(client_secret):
        raise SystemExit(
            "YouTube Music OAuth requires both client id and client secret. "
            "Provide both --ytmusic-oauth-client-id and --ytmusic-oauth-client-secret, "
            "or set both YTMUSIC_OAUTH_CLIENT_ID and YTMUSIC_OAUTH_CLIENT_SECRET."
        )

    if not client_id or not client_secret:
        raise SystemExit(
            "Your YouTube Music auth file is an OAuth token cache, so ytmusicapi also "
            "needs the OAuth client credentials that created it.\n"
            "Provide them with --ytmusic-oauth-client-id and --ytmusic-oauth-client-secret, "
            "set YTMUSIC_OAUTH_CLIENT_ID/YTMUSIC_OAUTH_CLIENT_SECRET, or create "
            f"{credentials_file} containing client_id and client_secret."
        )

    return oauth_module.OAuthCredentials(client_id=client_id, client_secret=client_secret)


def build_ytmusic_client(args: argparse.Namespace) -> tuple[Any, Any]:
    ytmusicapi = require_import("ytmusicapi", "python3 -m pip install -r requirements.txt")
    enums = require_import(
        "ytmusicapi.models.content.enums", "python3 -m pip install -r requirements.txt"
    )

    auth_file = resolve_ytmusic_auth_file(args)
    if not auth_file.exists():
        raise SystemExit(
            f"YouTube Music auth file not found: {auth_file}\n"
            "Create oauth.json with:\n"
            f"  ytmusicapi oauth --file {DEFAULT_YTMUSIC_OAUTH_AUTH}\n"
            "or create browser.json with:\n"
            "  ytmusicapi browser\n"
            "Then pass a custom path with --ytmusic-auth if needed."
        )

    oauth_credentials = load_ytmusic_oauth_credentials(args, auth_file)
    return ytmusicapi.YTMusic(str(auth_file), oauth_credentials=oauth_credentials), enums.LikeStatus



def import_to_ytmusic(
    args: argparse.Namespace,
    songs: list[LikedSong],
    output_path: Path | None = None,
) -> int:
    ytmusic, like_status = build_ytmusic_client(args)
    rows: list[dict[str, Any]] = []
    imported = 0
    not_found = 0
    failed = 0

    for index, song in enumerate(songs, start=1):
        row = {
            "pandora_station": song.station,
            "title": song.title,
            "artist": song.artist,
            "pandora_id": song.pandora_id,
            "feedback_id": song.feedback_id,
            "date_created": song.date_created,
            "album_art_url": song.album_art_url,
            "status": "pending",
        }
        print(f"[{index}/{len(songs)}] {song.artist} - {song.title}")

        try:
            results = search_ytmusic(
                ytmusic,
                song.query,
                filter_name="songs",
                limit=args.search_limit,
                debug=getattr(args, "debug", False),
            )
            match = best_match(song, results, args.minimum_match_score)

            if not match and args.allow_videos:
                results = search_ytmusic(
                    ytmusic,
                    song.query,
                    filter_name="videos",
                    limit=args.search_limit,
                    debug=getattr(args, "debug", False),
                )
                match = best_match(song, results, args.minimum_match_score)

            if not match:
                not_found += 1
                row.update(status="not_found", error="No confident YouTube Music match")
            else:
                print(
                    f"  Found match: {match.title} by {match.artists} (score={match.score:.3f}, type={match.result_type})"
                )
                row.update(
                    ytmusic_video_id=match.video_id,
                    ytmusic_title=match.title,
                    ytmusic_artists=match.artists,
                    match_score=f"{match.score:.3f}",
                )
                if args.dry_run:
                    row.update(status="dry_run")
                else:
                    ytmusic.rate_song(match.video_id, like_status.LIKE)
                    imported += 1
                    row.update(status="liked")

        except Exception as exc:  # noqa: BLE001 - keep batch transfers moving.
            print(f"Error processing song '{song.artist} - {song.title}': {exc}", file=sys.stderr)
            failed += 1
            row.update(status="error", error=str(exc))

        rows.append(row)
        if args.delay:
            time.sleep(args.delay)

    if output_path:
        with output_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
            writer.writeheader()
            writer.writerows(rows)

    print(
        f"Done. liked={imported}, dry_run={sum(row['status'] == 'dry_run' for row in rows)}, "
        f"not_found={not_found}, failed={failed}"
    )
    return 0 if failed == 0 else 1


def export_command(args: argparse.Namespace) -> int:
    songs = export_station_likes(args)
    output = Path(args.output)
    write_csv(output, songs)
    print(f"Exported {len(songs)} liked songs to {output}")
    return 0


def transfer_command(args: argparse.Namespace) -> int:
    songs = export_station_likes(args)
    output = Path(args.output)
    write_csv(output, songs)
    print(f"Exported {len(songs)} liked songs to {output}")
    if not songs:
        return 0
    return import_to_ytmusic(args, songs, output_path=output)


def import_csv_command(args: argparse.Namespace) -> int:
    songs = dedupe_songs(read_csv(Path(args.input)))
    if args.max_songs:
        songs = songs[: args.max_songs]
    return import_to_ytmusic(args, songs, output_path=Path(args.output) if args.output else None)


def add_pandora_args(parser: argparse.ArgumentParser) -> None:
    add_debug_arg(parser, default=argparse.SUPPRESS)
    parser.add_argument("--pandora-config", default=str(DEFAULT_PANDORA_CONFIG))
    parser.add_argument("--pandora-username")
    parser.add_argument("--pandora-password")
    parser.add_argument("--prompt-pandora-password", action="store_true")
    parser.add_argument(
        "--pandora-feedback-page-size",
        type=int,
        default=DEFAULT_PANDORA_FEEDBACK_PAGE_SIZE,
    )
    parser.add_argument("--pandora-web-api-base", default=DEFAULT_PANDORA_WEB_API_BASE)
    parser.add_argument("--skip-pandora-web-cookie-bootstrap", action="store_true")


def add_debug_arg(parser: argparse.ArgumentParser, default: Any = False) -> None:
    parser.add_argument("--debug", action="store_true", default=default, help=DEBUG_HELP)


def add_ytmusic_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--ytmusic-auth",
        default=None,
        help=(
            "YouTube Music auth JSON file. Defaults to YTMUSIC_AUTH when set, "
            "otherwise the first existing file of oauth.json or browser.json."
        ),
    )
    parser.add_argument(
        "--ytmusic-oauth-credentials",
        default=str(DEFAULT_YTMUSIC_OAUTH_CREDENTIALS),
        help="JSON file containing the OAuth client_id and client_secret used to create the auth file.",
    )
    parser.add_argument("--ytmusic-oauth-client-id")
    parser.add_argument("--ytmusic-oauth-client-secret")
    parser.add_argument("--search-limit", type=int, default=5)
    parser.add_argument("--minimum-match-score", type=float, default=0.82)
    parser.add_argument("--allow-videos", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--delay", type=float, default=0.25)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Export Pandora station thumbs-up songs and like them in YouTube Music."
    )
    add_debug_arg(parser)
    subparsers = parser.add_subparsers(dest="command", required=True)

    list_parser = subparsers.add_parser("list-stations", help="Print Pandora stations")
    add_pandora_args(list_parser)
    list_parser.set_defaults(func=list_stations)

    export_parser = subparsers.add_parser("export", help="Export Pandora station likes to CSV")
    add_pandora_args(export_parser)
    export_parser.add_argument("--station", required=True)
    export_parser.add_argument("--output", default=str(DEFAULT_EXPORT))
    export_parser.add_argument("--max-songs", type=int)
    export_parser.set_defaults(func=export_command)

    transfer_parser = subparsers.add_parser("transfer", help="Export from Pandora and like in YouTube Music")
    add_pandora_args(transfer_parser)
    add_ytmusic_args(transfer_parser)
    transfer_parser.add_argument("--station", required=True)
    transfer_parser.add_argument("--output", default=str(DEFAULT_EXPORT))
    transfer_parser.add_argument("--max-songs", type=int)
    transfer_parser.set_defaults(func=transfer_command)

    import_parser = subparsers.add_parser("import-csv", help="Like songs from an existing export CSV")
    add_ytmusic_args(import_parser)
    import_parser.add_argument("--input", required=True)
    import_parser.add_argument("--output")
    import_parser.add_argument("--max-songs", type=int)
    import_parser.set_defaults(func=import_csv_command)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
