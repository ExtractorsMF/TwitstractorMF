# twitstractormf

An ExtractorsMF Python library and CLI for Twitter/X media, currently in **early development**.
The public package, CLI flags, pure timeline parser, identity-safe source merger, bounded
injected walker and offline tests are in place. A library caller can transfer an **already
resolved** X media URL through `Twitscraper.download()`. An opt-in persistent archive is
available for these direct transfers. An internal authenticated X timeline transport accepts
*ephemeral, session-observed* request metadata; **automatic discovery and CLI-driven
post downloads are not implemented yet.** Explicit profile-image selections can
discover an avatar and banner from one normal authenticated profile visit. Post
selections fail explicitly rather than claiming unresolved media is empty or complete.

## Install and inspect

Python 3.10 or newer:

```sh
uv sync --extra dev
uv run twitstractormf --help
uv run twitstractormf --version
uv run pytest -q
```

The library surface is `Twitscraper`, `Post`, `Media`, `Profile` and `__version__`.
For now `Twitscraper.get_posts()` raises `NotImplementedError`; `get_profile()` and
`download_profile_pic()` and `download_banner()` support profile images, not
post listing. A caller who already has
a verified `Media` may call `Twitscraper.download(media, dest)` to stream it to a directory.
This transfer rejects off-domain URLs, redirects, mismatched content types and incomplete
or oversized responses, and writes via a temporary file. It never guesses a video URL from
its thumbnail; it does not implement retries, rate limiting or profile scraping. Cookies passed
as a mapping to `Twitscraper` are scoped to `x.com` rather than sent to the `twimg.com` CDN.
`Twitscraper(archive=True).download(media, dest)` records completed or explicitly adopted files
under `<dest>/.archive/dedup.jsonl`, keyed by `(post_id, index)`. Profile images are written to
`<dest>/profile/` while the ledger stays at `<dest>/.archive/`, not inside `profile/`. If outputs
are in `<root>/photos` or `<root>/videos`, pass `archive_root=root` to share **one** ledger. A failed
archive write returns `FAILED` with the downloaded path (the file is not discarded); an
archived entry is only reused when its recorded file still exists. The CLI's
profile-image path supports this archive; post listing does not. No legacy
TwitstractorMF archive exists to migrate.

### Profile images (optional browser)

Install the optional browser and Firefox once:

```sh
uv sync --extra dev --extra avatar
uv run playwright install firefox
```

With your **own** authorized Netscape cookies export outside this repository:

```sh
uv run twitstractormf username --profile \
  --cookies /path/to/your/cookies.txt --dest ./dl --stop-on-restriction
```

`--profile` downloads avatar and banner in one page visit. Use
`--profile --exclude banner` for only the avatar or
`--profile --exclude avatar` for only the banner. `--profile-pic-only` remains
a compatible avatar-only shortcut. `--include profile` still selects both;
`--include avatar` or `--include banner` selects one, and an explicit `--include`
takes precedence over the shortcut flags. Excluding both profile assets is an
error. A missing banner produces a warning and never substitutes another
image. There is no
scroll, timeline replay or video download. `--dest` is the download root:
avatar and banner are always saved under `<dest>/profile/` (for example
`./dl/profile/<username>_<image_id>.jpg` and
`./dl/profile/<username>_banner_<version>.jpg`), whether selected together or
separately. `--directory-template` renders the layout before the profile folder
is applied; a template using `{subcategory}` such as
`{scrapmf_root}/{category}/{username}/{subcategory}` already ends in `profile`,
so `profile/profile` is never created, while `{username}` places files under
`<dest>/<username>/profile/`. The profile avatar must have a
numeric **image upload ID** in
`pbs.twimg.com/profile_images/<image_id>/...`; by default it is saved as
`<username>_<image_id>.<ext>` (the ID is not the user's account ID). A new
avatar ID gets a new filename and a separate opt-in archive key, preserving
older images and existing `<username>_profile.<ext>` files. If the image ID
is missing, or on login, access restriction or ambiguous page, the command
fails rather than inventing an ID or claiming success. The banner is verified
under `pbs.twimg.com/profile_banners/<account_id>/<version>/<size>`; its observed
image MIME supplies the extension (the URL has none). The default filename
is `<username>_banner_<version>.<ext>` and new versions have distinct archive keys.
`--get-urls` prints the selected verified image URLs without saving files or
creating the output directory or profile folder. Browser cookies stay in memory and are never
sent to the image CDN. `--cookies-from-browser librewolf` is also supported
when LibreWolf's cookie database is unlocked. Browser rate limits and site
account restrictions are still possible; no software can guarantee otherwise.
The pure parser can be exercised with **synthetic** GraphQL payloads:

```python
from twitstractormf._internal.parsing.timeline import parse_timeline_page

page = parse_timeline_page(payload, username="sample", owner_user_id="42", source="photo")
for post in page.posts:
    print(post.id, [media.id for media in post.media])
```

An injected, bounded walker can reconcile two *already authorized* timeline sources
offline. It matches a missing mixed-carousel video only when both the tweet ID and
platform media ID match. It does not discover endpoints or send requests itself,
and defaults to at most one page per source (maximum five). Every walk reports uncertain coverage
until a reliable end-of-profile signal is known.
`_internal/scrape/transport.py` can supply that walk with authenticated X requests when
given matching metadata observed in the signed-in web client. It validates the HTTPS host,
operation, profile, cookies and cursor, rejects redirects and restrictions, and neither
hardcodes nor persists query IDs or bearer tokens. **Runtime discovery from a browser has
not been connected**; do not treat this internal adapter as an
independently working `get_posts()` call or provide credentials as CLI arguments.
`_internal/scrape/discovery.py` is only an in-memory, passive validator of **already completed**
browser responses: it requires valid responses from both photo and video timelines and
rejects restrictions, changed schemas and conflicting requests. It does not navigate or
make a request. A browser runner that would provide a page and manage its lifetime
for **post listing** is still missing; the profile-image browser flow is separate.
Observing only the photo timeline is not sufficient to enable live post extraction.
`_internal/scrape/browser_adapter.py` can now subscribe to the `response` events of a
**caller-owned, already open** synchronous browser page. It never opens or navigates the page,
never reads the Cookie header, and unsubscribes when observation completes or fails.
It is not a standalone browser runner: its caller must stop/close the page on a restriction,
and live post listing remains disabled until the photo and video sources are independently verified.
It also treats an X-wide 429, other authenticated API restrictions, or an X login/access page
as a stop signal even when they are not responses from the two media timelines.
The transport defaults to **two requests total**, sequential pacing (at least 4 seconds
between starts) and no automatic retries; the hard budget still applies when pacing is
disabled. Any restriction permanently stops further requests on that transport, including
when `--stop-on-restriction` is not enabled. These precautions reduce load but **cannot
guarantee that X will not restrict an account**. No live X requests were made to validate
these safeguards. The walker also stops querying other sources after a request or schema error
and reports partial coverage rather than attempting a fallback.

## Intended behavior

- Target: `@username` or an `x.com`/`twitter.com` profile URL.
- Posts: original author's photos and videos, including mixed carousels; no replies, third-party
  reposted media, likes, DMs or searches. GIFs delivered as video are treated as videos.
- `--include posts,profile,banner` and `--exclude` select content. `banner` is X-specific.
- Same common CLI flags, machine-readable stdout, stderr summary, `--get-urls`, filename
  templates, opt-in archive and fail-closed mode as the other ExtractorsMF packages.
- The requested profile's avatar and banner are optional: missing assets are not fabricated.
- Profile assets are saved under `<dest>/profile/`; a template ending in `profile` is not nested twice.

The observed `UserPhotoTimeline` can contain a **video plus a photo**. Its video thumbnail is a
JPEG on `pbs.twimg.com`, not a playable video. If no MP4 variant is supplied, the parser reports
the video as unresolved and never returns the thumbnail as a `Media(type="video")`. Resolving
that video, authenticating requests without recording secrets, validating photo quality, and
characterizing end-of-pagination are prerequisites for live extraction.
In one controlled navigation on 2026-12-29 (no scrolling, media transfers or
GraphQL replay), X returned `UserPhotoTimeline` with `screenName` in its
`variables` parameter: the first response had 2 publications and 4 photos.
There was no observed `UserVideoTimeline` or video in that first page. No
restriction status appeared. This confirms one photo response shape, **not**
complete media coverage, the rest of pagination or a mixed-video MP4 source.
On a later controlled single-page check, `scripts/verify_photo_page.py` validated
the embedded author's handle and ID, passed the response to the Python parser,
and downloaded one photo (108791 bytes, valid JPEG signature) into an
automatically deleted temporary directory. No timeline replay, scrolling or
video download occurred; only the first page was checked. The script accepts
already-observed JSON on stdin; it never starts a browser or makes timeline
requests. Its `--download-one` switch performs at most one bounded CDN transfer
after identity validation. With `--dest /your/selected/directory` it retains
that one verified photo; without `--dest` the file is deleted after the
diagnostic. Feed the already authorized response through a pipe/in-memory
producer, **not** a saved JSON fixture: responses can contain private data.
The diagnostic prints only aggregate status, not media URLs or profile IDs.
Owner verification now lives in `_internal/parsing/verified_photo.py`, so the
future listing pipeline can use the same fail-closed parser; an empty first
page without verified profile identity is not treated as an empty profile.
`TwitsAPI.parse_verified_photo_page(payload, username=...)` exposes this
one-page parse to an in-memory caller and always marks `last_report.truncated`
because videos and later pages have not been verified.
This is an opt-in single-response tool, not automatic post scraping. The
standard CLI can download profile images only; post extraction remains
disabled until the video source and partial-coverage policy are settled.

No real profile, personal cookie, session header, API query ID or signed media URL belongs in
tests or the repository. `load_from_browser("librewolf")` reads its default profile (or its
only profile with a cookie database) directly, without exporting a new cookies file. If the
browser locks its database, close it or use a Netscape export. The optional `browser-cookie3`
extra supports other browsers, but may make temporary database copies while they are open.
The same `--cookies-from-browser` CLI flag is wired to the profile-image path.
A Netscape file outside the project remains the already verified session input.
Neither cookie source alone supplies all the current X API request metadata
needed for post listing.

## Development

```sh
uv run pytest -q
uv run ruff check .
uv run mypy twitstractormf scripts
uv build
```

License: GPL-3.0-only.
