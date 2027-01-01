# twitstractormf

Hi, I'm Sbtn, CEO and founder of MFApplications. X/Twitter has the media. You want the media. **twitstractormf** is the MFApplications extractor for X/Twitter — a Python library and CLI that pulls photos, videos, mixed carousels, profile avatars, and banners with stable naming. No hand-wringing. No mysterious thumbnails pretending to be videos. Point it at a profile, feed it your own authenticated session, and it ships files.

Part of the **ExtractorsMF / ScrapMF** family. Same family rules, same ruthless efficiency.

## What it pulls (X edition)

- Photos and videos from a profile, including mixed photo/video carousels.
- GIFs delivered as video, kept as videos — never confused with a JPEG thumbnail.
- Profile avatar and banner (`--profile`, `--profile-pic-only`, `--include profile`).
- One content type or both profile assets, with exclusions when you only want one.
- A limited run when you feel like being reasonable (`--limit`), or URL-only dry runs (`--get-urls`).

## What you need

- Python >= 3.10.
- Core deps: `httpx[http2]`, `pydantic`, `typer`, `rich`, `playwright`. Posts and
  profile images both require browser discovery.
- Your **own authorized X/Twitter session** as a Netscape `cookies.txt` export or a supported local browser profile.
- Optional extras:
  - `antibot`: `curl_cffi` for TLS impersonation (`--impersonate`).
  - `browser` / `avatar`: backward-compatible aliases (already included in core).

> Profile-image/timeline discovery opens a short-lived authenticated browser page. Install Playwright Chromium once, or reuse your own installed Chromium browser (Brave/Chrome/Chromium/Edge are auto-detected; you can also set `CHROMIUM_PATH`/`BRAVE_PATH`):
>
> ```bash
> uv sync --extra browser
> uv run playwright install chromium
> # optional: force a specific browser
> export CHROMIUM_PATH=/usr/bin/brave-browser
> ```

## Install

```bash
pip install twitstractormf               # library + CLI
pip install 'twitstractormf[antibot]'    # optional TLS impersonation (curl_cffi)
```

From source:

```bash
git clone https://github.com/ExtractorsMF/TwitstractorMF.git
cd TwitstractorMF
uv sync
uv run playwright install chromium      # one-time browser for X discovery
uv sync --extra antibot                  # optional TLS impersonation
```

## Quickstart

Library:

```python
from twitstractormf import Twitscraper

with Twitscraper(cookies="cookies.txt", archive=True) as scraper:
    profile = scraper.get_profile("user")
    if profile.profile_pic_url:
        print(profile.profile_pic_url)
    if profile.banner_url:
        print(profile.banner_url)

    posts = scraper.get_posts("user", limit=20)
    for post in posts:
        for media in post.media:
            scraper.download(
                media, dest="./dl", username=post.username, date_iso=post.datetime_iso
            )

    scraper.download_profile_pic("user", dest="./dl")
    scraper.download_banner("user", dest="./dl")
```

CLI:

```bash
twitstractormf --cookies cookies.txt --dest ./dl @user
twitstractormf --cookies-from-browser librewolf --dest ./dl @user
twitstractormf --cookies cookies.txt --limit 50 --dest ./dl @user
twitstractormf --cookies cookies.txt --get-urls --dest ./dl @user
twitstractormf --cookies cookies.txt --profile --dest ./dl @user
twitstractormf --cookies cookies.txt --profile --exclude banner --dest ./dl @user
twitstractormf --cookies cookies.txt --include posts,profile --dest ./dl @user
twitstractormf --version
```

## Options that actually matter

### Target and authentication

| Option | Description | Default |
|---|---|---|
| `target` | Username (`@user`) or an X/Twitter profile URL (`x.com` / `twitter.com`). | (required) |
| `--cookies`, `-c` | Netscape `cookies.txt` file. | — |
| `--cookies-from-browser` | Read cookies from a local browser DB: `librewolf`, `brave`, `brave-origin`, `brave-origin-beta`, `brave-origin-nightly`, `brave-beta`, `brave-nightly`, `chrome`, `chromium`, `edge`, `firefox`, `opera`, or `vivaldi`. | — |
| `--impersonate` | TLS impersonation target via `curl_cffi` (e.g. `chrome`). Requires the `antibot` extra. | none |

```bash
twitstractormf --cookies cookies.txt --dest ./dl @user
twitstractormf --cookies-from-browser librewolf --dest ./dl @user
twitstractormf --cookies cookies.txt --impersonate chrome --dest ./dl @user
```

> Cookies are secrets. Don't commit them. Don't bake them into images. Don't print them in logs. Use your head.

Sessions stored only under `.twitter.com` are mirrored to an `x.com` scope for the API and profile flow; they are never sent to `twimg.com` CDNs.

`--impersonate <target>` switches the GraphQL listing transport and CDN download clients to `curl_cffi` with that TLS/HTTP2 fingerprint (validated before any work; missing extra fails early with an actionable error). Browser discovery still runs through Playwright Chromium. CDN downloads never receive session cookies on either backend.

### What to download

| Option | Description | Default |
|---|---|---|
| `--limit`, `-l` | Maximum number of posts to process. | all |
| `--media-limit` | Maximum selected media items to process, across posts/profile; includes skipped/blocked items. Does not change `--limit` (posts). | all |
| `--max-pages` | Maximum timeline pages per source (photo/video). Bounded to 1–5. Omit to use the maximum safe budget. | `5` (max) |
| `--include`, `-i` | Content types to include (repeatable): `posts`, `profile` (avatar + banner), `avatar`, `banner`. | based on flags |
| `--exclude` | Content types to exclude: `posts`, `profile`, `avatar`, `banner`. | — |
| `--photos-only` | Download photos from posts only (no implicit avatar/banner). | off |
| `--videos-only` | Download videos from posts only (no implicit avatar/banner). | off |
| `--profile` | Download avatar and banner only. | off |
| `--profile-pic-only` | Download the avatar only. | off |

```bash
twitstractormf --cookies cookies.txt --dest ./dl @user --limit 50
twitstractormf --cookies cookies.txt --dest ./dl @user --photos-only
twitstractormf --cookies cookies.txt --dest ./dl @user --videos-only
twitstractormf --cookies cookies.txt --dest ./dl @user --photos-only --media-limit 1
twitstractormf --cookies cookies.txt --dest ./dl @user --profile
twitstractormf --cookies cookies.txt --dest ./dl @user --profile --exclude banner
twitstractormf --cookies cookies.txt --dest ./dl @user --profile --exclude avatar
twitstractormf --cookies cookies.txt --include posts,banner --dest ./dl @user
```

> `--profile` is the shortcut for avatar and banner; use `--exclude banner` or `--exclude avatar` to keep just one. `--profile-pic-only` remains the avatar-only shortcut. `--photos-only` and `--videos-only` select posts only unless `--include` explicitly selects profile assets too. Do not combine a profile-only shortcut with a post-media-only shortcut. When `--include` is passed, it controls content scope and prints a warning if a shortcut is present; photo/video filters still apply *inside posts* to preserve existing commands such as `--include posts --photos-only`. Excluding all selected content is an error. A profile with no banner is reported with a warning — it never substitutes another image.

`--limit 1` selects one **post**, so a three-photo carousel still yields three images. Add `--media-limit 1` to process at most one selected image, including in `--get-urls` mode. The limit is on items *attempted*, not successful new downloads: an existing/skipped first item still consumes it. If posts and profile are explicitly combined, posts are processed first. The `media:` summary counts discovered items, which can exceed the selected media limit.

With `--photos-only` or `--videos-only`, `--limit` counts posts containing that media type within the bounded `--max-pages` listing, not posts of the other type. It does not expand the page budget to find a match.

The media-only shortcuts observe and replay only the corresponding verified
timeline, with a bounded first-page author-ID check for either source. They
still report coverage as partial; unfiltered posts use both sources to resolve
mixed carousels. If the requested source is missing or its owner cannot be
verified, the extractor stops instead of falling back to an unverified image
or inventing an endpoint.

### Output and naming

| Option | Description | Default |
|---|---|---|
| `--dest`, `-d` | Download root directory. | `./dl` |
| `--get-urls` | Print verified media URLs instead of downloading (dry run). | off |
| `--filename-template` | Filename template. Variables: `{post_id}`, `{media_id}`, `{username}`, `{category}`, `{subcategory}`, `{extension}`, `{date:%Y-%m-%d}`, `{num:02d}`, `{version}`, `{file_id}`. | posts: date+id+num; profile: stable id |
| `--directory-template` | Directory template. Variables: `{username}`, `{user}`, `{category}`, `{subcategory}`, `{scrapmf_root}` (legacy `{scarpmf_root}` also works). | `--dest` |
| `--archive` | Keep a download ledger at `<dest>/.archive` keyed by `(post_id, index)` so reruns skip already recorded media. | off |
| `--overwrite` | Overwrite existing files. | off |
| `--no-adopt-existing` | Do not adopt files already on disk under an older name. | off |

Post media is grouped by type under the download root, and profile assets always land in a `profile/` directory:

```text
<dest>/
├── .archive/
│   └── dedup.jsonl
├── profile/
│   ├── <username>_<image_id>.<ext>
│   └── <username>_banner_<version>.<ext>
├── photos/
│   └── <YYYY-MM-DD>_<tweet_id>_<num>.<ext>
└── videos/
    └── <YYYY-MM-DD>_<tweet_id>_<num>.<ext>
```

If a post has no publication date, the default falls back to `<tweet_id>_<num>.<ext>`.

- If `--dest` (or a `--directory-template` result) already names `photos`, `videos`, `profile`, or `posts`, the downloader respects that directory instead of nesting another content folder.
- The archive ledger stays at `<dest>/.archive`, one ledger for all content types, even when files land in `photos/`, `videos/`, and `profile/`.

- Avatar names use the **image upload ID** from `profile_images/<image_id>/...`, not the account ID.
- Banner names use the banner version from `profile_banners/<account_id>/<version>/...`; the extension comes from the verified response MIME because the URL has none.
- New avatar or banner versions get new filenames and distinct archive keys, preserving older versions.
- `--directory-template` renders the layout before the content folder is applied. A template using `{subcategory}` (for example `{scrapmf_root}/{category}/{username}/{subcategory}`) resolves to `profile`, `photos`, or `videos` directly and is never nested twice (`profile/profile`, `photos/photos`).
- `--photos-only` and `--videos-only` filter post media types; they do not drop profile assets selected separately with `--include profile`.

```bash
twitstractormf --cookies cookies.txt --dest ./dl @user --get-urls
twitstractormf --cookies cookies.txt --dest ./dl @user --archive
twitstractormf --cookies cookies.txt --dest ./dl @user \
  --directory-template "{scrapmf_root}/{category}/{username}/{subcategory}" \
  --filename-template "{date:%Y-%m-%d}_{post_id}_{num:02d}.{extension}"
```

### Limits and safety

| Option | Description | Default |
|---|---|---|
| `--cooldown` | Wait between downloads (ms). | `3000` |
| `--batch-cooldown` | Extra wait after a batch of downloads (ms). | `120000` |
| `--rps` | Maximum start rate for serialized timeline replays and CDN transfers (including retries); the slower of this and `--cooldown` applies. Browser-internal requests are not individually paced. | `0.25` |
| `--no-rate-limit` | Disable rate limits. Not recommended unless you enjoy problems. | off |
| `--stop-on-restriction` | Fail closed on site restrictions; no retries/fallback bypass. | off |
| `--verbose`, `-v` | Show progress messages. | off |

Profile-image discovery is intentionally bounded: one short-lived profile page visit, no scrolling, no timeline replay, no cookie persistence, and the image CDN never receives your session cookies. Missing, placeholder, mismatched, or ambiguous profile images fail closed instead of inventing a result. Transient CDN 5xx/network failures retry up to 3 times with bounded backoff; 401/403/429 and other 4xx responses never retry. None of that makes X immune to account restrictions — keep requests reasonable and use `--stop-on-restriction` for unattended jobs.

The CLI now shares a request pacer across browser *visits*, authenticated timeline replays and CDN transfers. It waits after browser discovery before replaying or downloading; an independent batch pause follows every 100 successful transfers. The browser itself can still issue several requests during a visit; those requests have hard count limits (140 total, 24 X API for timeline discovery) but **no per-request delay**. Two consecutive blocked/failed media items stop further downloads, with an error and uncertain-coverage warning. A 401/403/429 stops immediately when `--stop-on-restriction` is set.

**A large profile is not an unlimited download.** Listing is limited to 1–5 pages **per source** (`--max-pages`); when omitted, the extractor uses the maximum safe budget (`5`). Even without `--limit`, full coverage and a verified end-of-profile signal are not available. `--archive` prevents repeat *file downloads* across runs, but it does not remember the last timeline page or skip initial browser/API requests. No cookies, signed URLs, or opaque cursors are stored as resumable checkpoints. Do not automate repeated runs expecting them to advance past page 5. To run a smaller bounded pass, set `--max-pages 1` through `4` deliberately and keep `--stop-on-restriction` enabled. No setting guarantees protection against platform limits.

## Output contract (ScrapMF-friendly)

- **stdout**: one line per downloaded file or URL. Clean. Machine-readable. No Rich wrapping.
- **stderr**: progress, warnings, and the final `summary — ...` line.
- **Partial listing errors**: already verified items may still be reported or downloaded, but the CLI warns and exits with code 1 after its summary. A bounded run without an error still warns that full profile coverage has not been proven.
- **Missing video tab**: an unfiltered post run with only a verified photo
  timeline can process photos, but reports video coverage as missing and exits
  with code 1. `--photos-only` does not require the video source. Conversely,
  `--videos-only` requires a verified video source, not the photo source. It
  never guesses a video endpoint or treats poster images as MP4 files.
- **Timeline/DOM mismatch**: if X visibly links an owned photo but the observed photo timeline has no posts, the extractor stops with an explicit error. The link alone cannot establish whether a post is a reply or repost, so no unverified DOM fallback is downloaded.
- **Sensitive-profile notice**: for a requested media profile, the browser can confirm X's recognized "view profile" content warning through its own UI. Login, access and rate-limit challenges are never treated as this notice. If X sends an empty timeline before populated responses, the extractor replays the first verified response containing posts.
- **`--get-urls`**: dry run, prints selected verified URLs only — no downloads, no output directory, no profile folder created.
- **`--stop-on-restriction`**: if X throws a restriction/challenge, it stops hard with exit code 1 and does not retry its way around it.
- **Missing profile assets**: a warning is emitted on stderr and nothing is fabricated.

## How NOT to use this (don't be that developer)

- **Don't drop the unique ID from filenames.** Default naming exists for a reason. If your custom `--filename-template` removes `{post_id}` / `{media_id}` (for example `{username}.{extension}`), you are asking for collisions, overwrites, and chaos.
- **Don't expect `--archive` to save a bad naming scheme.** Archive dedupes by stable media identity, but your filename template still needs to make sense.
- **Don't confuse thumbnails with videos.** The extractor never swaps a video thumbnail JPEG for an MP4. If a real video variant cannot be verified, it is not reported as a playable video.
- **Don't use `--no-rate-limit` on big runs.** That's not "faster", that's how you get blocked.
- **Don't ignore `--stop-on-restriction` in unattended jobs.** If you need fail-closed behavior, turn it on.
- **Don't commit cookies.** Not in git, not in Docker images, not in logs. Secrets are secrets.
- **Don't confuse `--get-urls` with download mode.** It's a dry run. It prints URLs. It does not magically save files.

## Docker

One image. No nonsense.

- Image: build locally with `docker build -t twitstractormf .` (Debian slim).
- Includes Playwright and system Chromium for browser-backed profile/timeline discovery. Browser-cookie import and impersonation remain optional extras; the image accepts Netscape cookie exports.

```bash
docker run --rm \
  -v "$PWD/cookies.txt:/cookies.txt:ro" \
  -v "$PWD/dl:/dl" \
  twitstractormf \
  --cookies /cookies.txt --dest /dl @usuario
```

> In containers, mount a `cookies.txt` file. `--cookies-from-browser` usually won't work inside a container because your browser lives on the host.
CI builds and smokes the image without publishing it. A new semantic release also publishes
`ghcr.io/extractorsmf/twitstractormf:<version>` and `:latest` for amd64 and arm64.

### Automated releases

On a push to `main`, Python Semantic Release reads commits since the latest `v*` tag:
`feat:` bumps the minor version, `fix:`, `perf:` and `refactor:` bump the patch
version, and a breaking change bumps the major version. Other commits (including
`chore:`) do not create a release. The release workflow tests the project, updates
`pyproject.toml`, `twitstractormf/__init__.py` and `uv.lock` together, then pushes
the version commit and tag, creates a GitHub Release with wheel and sdist, and
publishes the GHCR image. The existing `v1.0.1` release remains the starting tag.
No PyPI publishing is configured yet.

## Development

```bash
uv sync --extra dev
uv run pytest -q
uv run ruff check .
uv run mypy twitstractormf scripts
uv build
```

## License

GPL-3.0-only. Ship fast. Keep it efficient.

---

Created by **mfapplications** ([@sbtn_mf](https://www.instagram.com/sbtn_mf)).

## Support

If you find twitstractormf useful, you can support its development:

[![Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/mfapplications)

- Ko-fi: https://ko-fi.com/mfapplications

Development isn't about why. It's about why not. Now go archive something.
