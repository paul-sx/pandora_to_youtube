# Pandora to YouTube Music Likes

Small CLI for exporting thumbs-up songs from one Pandora station and rating the
matched tracks as liked songs in YouTube Music.

Pandora does not provide a supported public API for this workflow. This tool
uses `pydora`, which needs Pandora partner keys in a `~/.pydora.cfg` file or in
environment variables.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
```

Create YouTube Music auth with either OAuth or browser headers.

OAuth:

```bash
ytmusicapi oauth --file oauth.json --client-id "your-client-id" --client-secret "your-client-secret"
```

`ytmusicapi` requires the same OAuth client id and secret when loading that
OAuth token later. Provide them to this script with either:

```bash
python3 pandora_to_youtube.py transfer --station "Station Name" \
  --ytmusic-auth oauth.json \
  --ytmusic-oauth-client-id "your-client-id" \
  --ytmusic-oauth-client-secret "your-client-secret"
```

or create `oauth_credentials.json`:

```json
{
  "client_id": "your-client-id",
  "client_secret": "your-client-secret"
}
```

You can also point at a different credentials file with
`--ytmusic-oauth-credentials`, or set `YTMUSIC_OAUTH_CLIENT_ID` and
`YTMUSIC_OAUTH_CLIENT_SECRET`.

Browser headers:

```bash
ytmusicapi browser
```

Follow the prompts to paste request headers from an authenticated YouTube Music
browser session. This creates `browser.json`, which this script can load
directly without OAuth client credentials.

By default, the import and transfer commands use `YTMUSIC_AUTH` when set,
otherwise they use the first auth file found in the current directory:
`oauth.json`, then `browser.json`. You can always choose a file explicitly:

```bash
python3 pandora_to_youtube.py transfer --station "Station Name" --ytmusic-auth browser.json
```

Create Pandora auth either with `pydora-configure` or a config like:

```ini
[api]
api_host = tuner.pandora.com/services/json/
encryption_key = your_partner_encryption_key
decryption_key = your_partner_decryption_key
username = your_partner_username
password = your_partner_password
device = your_partner_device
default_audio_quality = mediumQuality

[user]
username = your_pandora_email
password = your_pandora_password
```

## Usage

List stations:

```bash
python3 pandora_to_youtube.py list-stations
```

Transfer one station:

```bash
python3 pandora_to_youtube.py transfer --station "Station Name"
```

Dry run first:

```bash
python3 pandora_to_youtube.py transfer --station "Station Name" --dry-run
```

Export only:

```bash
python3 pandora_to_youtube.py export --station "Station Name" --output pandora_liked_songs.csv
```

The exporter pages through Pandora thumbs-up feedback using the newer web
client REST endpoint at `POST /api/v1/station/getStationFeedback`.

```bash
python3 pandora_to_youtube.py export --station "Station Name" --pandora-feedback-page-size 100
```

Turn on debug output for Pandora REST requests:

```bash
python3 pandora_to_youtube.py export --station "Station Name" --debug
```

Debug output is written to stderr. It includes request headers, JSON request
bodies, response status codes, response headers, and the first few lines of
text response bodies. Auth, token, and cookie header values are redacted, and
truncated bodies are marked clearly.

Import from a previous CSV:

```bash
python3 pandora_to_youtube.py import-csv --input pandora_liked_songs.csv
```

The CSV is updated with YouTube Music match metadata and a per-song status, so
unmatched songs can be reviewed manually.

If YouTube Music rejects a filtered search request with HTTP 400, the importer
automatically retries with a plain unfiltered search and filters the returned
results locally.
