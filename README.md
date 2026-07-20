# Pandora to YouTube Music Likes

Small CLI for exporting thumbs-up songs from one Pandora station and rating the
matched tracks as liked songs in YouTube Music.

Pandora does not provide a supported public API for this workflow. This tool
uses `pydora`, which needs Pandora partner keys in a `~/.pydora.cfg` file or in
environment variables.

## Notes

This tool was initially generated with Codex. It didn't work. After some debugging
and revisions it was made to work to some degree.  The browser.json auth for 
ytmusicapi seems to work properly, but the oauth has been failing when tested.
Your experience may vary. 

The Pandora part uses the REST api in order to get more than the most recent 100
liked songs. It still authenticates/logs in the same way.  

Pydora-config did not work correctly for me.  This was traced to the pydora library
configure.py file KEYS_URL.  The url built into the package was returning a 404
message. I don't know if that was/will be fixed, but to get it to work, the line
just needed to be changed to a copy of the file that actually existed, such as
"https://raw.githubusercontent.com/PromyLOPh/pandora-apidoc/refs/heads/master/json/partners.rst"

Rerunning the tool is generally fine as it will just re-like the songs on YouTube
that you have liked on Pandora. It does not check whether the song is already
liked on YouTube or not.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
```

Create YouTube Music auth with either browser headers or OAuth.

Browser headers are usually the simplest option.

1. Open Google Chrome and sign in at <https://music.youtube.com>.
2. Open Developer Tools with `View > Developer > Developer Tools`.
3. Select the `Network` tab.
4. Refresh YouTube Music or click around until requests appear.
5. Select a request to `music.youtube.com/youtubei/v1/...`.
6. Right-click the request and choose `Copy > Copy as fetch (Node.js)`.
7. Paste that copied text into a temporary file.
8. Keep only the headers object from the copied `fetch(...)` call and save it as
   `browser.json`.

The final `browser.json` file should look like this shape:

```json
{
  "accept": "*/*",
  "authorization": "SAPISIDHASH ...",
  "content-type": "application/json",
  "cookie": "...",
  "origin": "https://music.youtube.com",
  "referer": "https://music.youtube.com/",
  "x-goog-authuser": "0",
  "x-goog-visitor-id": "...",
  "x-origin": "https://music.youtube.com"
}
```

`browser.json` contains active YouTube Music cookies, so do not commit it to git
or share it.

You can also create `browser.json` with ytmusicapi's helper:

```bash
ytmusicapi browser
```

Follow the prompts to paste request headers from an authenticated YouTube Music
browser session. This creates `browser.json`, which this script can load
directly without OAuth client credentials.

OAuth is the other supported option:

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
