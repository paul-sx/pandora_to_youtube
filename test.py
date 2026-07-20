import json
from ytmusicapi import YTMusic, OAuthCredentials

# Read your client credentials
with open("oauth_credentials.json", "r") as f:
    creds = json.load(f)

client_id = creds["client_id"]
client_secret = creds["client_secret"]

# Create the authenticated client
yt = YTMusic(
    "ytauthfile",
    oauth_credentials=OAuthCredentials(
        client_id=client_id,
        client_secret=client_secret,
    ),
)

playlists = yt.get_library_playlists(limit=5)

for playlist in playlists:
    print(playlist["title"])

results = yt.search(
    query="Bohemian Rhapsody Queen",
    filter="songs",
    limit=5,
)

for song in results:
    artists = ", ".join(a["name"] for a in song["artists"])
    print(f"{song['title']} - {artists}")
    print(f"Album: {song.get('album', {}).get('name', '')}")
    print(f"Video ID: {song['videoId']}")
    print()
