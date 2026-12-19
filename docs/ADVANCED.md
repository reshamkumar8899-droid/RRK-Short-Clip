# Shorts Studio: the technical guide

For normal use, read the [README](../README.md). This page is for people who want the details or the command line.

A local pipeline that turns a topic into a finished vertical Short: script -> voiceover ->
stock b-roll -> karaoke captions -> mixed audio -> 1080x1920 MP4, optionally uploaded straight
to YouTube. It is the same shape of setup as the reel you sent: a folder of scripts doing the
work, Postiz swapped for the YouTube API so there is nothing extra to host.

```
topic ──► LLM script ──► edge-tts voice ──► Pexels b-roll ──► ffmpeg ──► out/*.mp4 ──► YouTube
          (Gemini)       (+ word timings)    (portrait clips)    (captions,   (+ .json
                                                                mix, encode)   metadata)
```

## Quick start

Needs Python 3.10+ (this machine uses 3.12) and `ffmpeg`/`ffprobe` on PATH.

```powershell
cd shorts-studio
.\.venv\Scripts\python.exe run.py doctor
```

`doctor` tells you exactly what is missing. Add `--live` to also ping every model in the LLM
chain, which is the fastest way to see whether Gemini is just busy right now:

```powershell
.\.venv\Scripts\python.exe run.py doctor --live
```

`run.py selftest` runs offline checks (no keys, no network, no ffmpeg, nothing uploaded,
yt-dlp mocked) covering the fallback chain, cooldown, caption timing/style, the b-roll picker,
the YouTube request body, clipping logic (20-60s window, sentence snapping, hook grounding,
hook/credit placement, split geometry, facecam scoring, moment validation/scoring, transcript
cache), rerendering, publishing with a mocked publisher, and the fetch path. One check really
transcribes the bundled test wav with faster-whisper; it is skipped when the package or model is
not installed. Run it after you change anything in `pipeline/`.

Then:

```powershell
# one video, no upload
.\.venv\Scripts\python.exe run.py make --topic "why your savings account is quietly losing you money"

# one video, straight to YouTube as a private draft
.\.venv\Scripts\python.exe run.py make --topic "..." --upload --privacy private

# three videos from auto-generated ideas
.\.venv\Scripts\python.exe run.py batch -n 3
```

Output lands in `out/` as `<timestamp>-<slug>.mp4` plus a matching `.json` with the title,
description and tags.

## Web Clip Studio

There is a browser version of the studio at `/studio`: the pink/cyan editor look from the
reference reel, wired to the real clips in `out/`. It is not a mock — the gallery, thumbnails,
trim, re-cut, hook editing, upload check and new clip jobs all call the pipeline.

Start **`Start Shorts Studio.cmd`** and open http://127.0.0.1:8000/studio. It runs one FastAPI server which also serves the built
web app, then opens the browser. Or run it yourself:

```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/studio. The landing page links there too. Only one process is needed:
`backend/main.py` serves `frontend/dist` at the root, so there is no separate dev server to start.
After changing the UI run `npm run build` in `frontend/` (`Start Shorts Studio.cmd` builds it automatically when
`dist/` is missing).

For frontend development with hot reload, run `npm run dev` in `frontend/` and use
http://localhost:5173/studio; Vite proxies `/api` to the backend on :8000.

What the page does, against the same `out/` folder the CLI uses:

| Control | Endpoint | What really happens |
|---|---|---|
| gallery + posters | `GET /api/studio/overview` | reads every `out/*.mp4` and its `.json` sidecar, renders cached ffmpeg thumbnails |
| new clip (link / file) | `POST /api/studio/jobs` | detects live or recorded sources and runs a bounded review batch in a background job; the log streams in the dialog |
| re-cut | `POST /api/studio/clips/{f}/rerender` | runs `run.py rerender` with the chosen style and split ratio |
| edit hook | `POST /api/studio/clips/{f}/hook` | writes the hook into the sidecar, so the next re-cut burns it |
| facecam box | `POST /api/studio/clips/{f}/detect-facecam` | returns the four corner candidates from the pipeline detector |
| pick on frame | `GET /api/studio/clips/{f}/source-frame` | returns a source frame; drag a rectangle on it to set `x:y:w:h` exactly |
| trim | `POST /api/studio/clips/{f}/trim` | runs the trim pipeline and writes `-trimmed.mp4` next to the original |
| upload check | `POST /api/studio/clips/{f}/upload` | runs the real publisher in `dry_run` mode |
| 22 tools panel | `GET /api/studio/overview` | reports ready / missing / external per tool by scanning the repo venv |

### Make a batch and publish your pick

1. Open http://127.0.0.1:8000/studio → **new clip**. Paste the YouTube link, choose 3–10 clips and a template, then click **make clips**. A live link captures the next minute per requested clip. A completed stream or ordinary video uses the download pipeline. The job reports the actual count when filters exclude candidates.
2. Choose a result under **Review your clips**. Play it, re-cut it or trim with fractional seconds. The editor offers five additional templates for interviews, reactions, karaoke and classic subtitles. The classic look adapts the [Subtitle Edit ASS reference style](https://github.com/SubtitleEdit/subtitleedit/blob/main/docs/reference/assa.md) for vertical video. Their accent colors come from the [Catppuccin palette](https://github.com/catppuccin/palette).
3. Under **Publish a clip**, choose a destination and connect the account. Review the displayed account, title, description, tags and cover. YouTube starts at private. Instagram posts to the connected professional account. Use the upload button on the selected clip.
4. To use vidIQ before public release, click **Prepare private YouTube upload for vidIQ**. Studio uploads the selected clip privately and opens its edit page. For an existing upload, use **Optimize in YouTube Studio with vidIQ**. Use the installed vidIQ extension’s **Magic Fill**, review the suggestions, and save. Returning to the editor loads the saved metadata for Instagram. You can also import it again and change the existing Short’s visibility from the editor. An optional Chrome/Edge helper in `integrations/vidiq` (Extensions → Developer mode → Load unpacked) clicks Magic Fill on this handoff when the control is visible. If vidIQ changes its interface or the tool is unavailable for the plan, use its toolbar directly. [vidIQ extension guide](https://support.vidiq.com/en/articles/13892020-uploading-and-editing-on-youtube-with-vidiq)

**YouTube connection.** Enable YouTube Data API v3 in your Google Cloud project and create a Desktop OAuth client. Select its downloaded JSON in Studio or use the configured client file. If the consent screen is in testing, add your Google account as a test user. Google opens a browser to let you choose the channel. The editor saves the connection locally in the ignored secrets directory. It requests YouTube upload and management access to identify the channel, read saved metadata, set thumbnails and update the selected upload’s visibility. Cover application waits for video processing and can be retried independently. [Google thumbnail API](https://developers.google.com/youtube/data/reference/rest/v3/thumbnails/set)

**Instagram connection.** Use a Meta app configured for Facebook Login for Business, a professional Instagram account linked to a Facebook Page and a Page access token with the required Instagram publishing permissions. Paste the token into the local connection form. Studio verifies the linked profile and uploads the MP4 directly to Meta, waits for processing, then publishes. Expired tokens can be replaced by reconnecting. Disconnect removes the local account file. [Meta publishing guide](https://developers.facebook.com/docs/instagram-platform/content-publishing/)

Studio controls run on localhost. The clip gallery at `/dashboard` uses the demo login `admin` / `admin`, which only works from this computer. To use your own login, configure `DEMO_MODE=false`, `ADMIN_USERNAME`, `ADMIN_PASSWORD_HASH` (bcrypt) and `SECRET_KEY` in the backend environment.

## The RRK Clips app (phone and PC)

One app for every device: add a link or a video, watch the progress, review the clips, and choose which
become public. The source is `frontend/src/app`, its API is `backend/routes/mobile.py`.

| Device | How |
|---|---|
| Windows | double-click **`Start Shorts Studio.cmd`** or the desktop shortcut (no password on this PC) |
| Android | install `release/RRK-Clips.apk`, then enter the server address and password |
| iPhone | open the server address in Safari, then Share -> *Add to Home Screen* |

The phone app needs a server with an `https://` address. Server mode is set with environment variables:
`SERVER_MODE=true`, `DEMO_MODE=false`, `SECRET_KEY`, `ADMIN_PASSWORD_HASH` (bcrypt) and
`ACCESS_TOKEN_EXPIRE_MINUTES=43200` (30 days). It refuses to start without a password of its own. The
desktop Studio stays closed to the internet. In server mode the app also runs Autopilot on its schedule.

Rebuild the Android app: `npm run build && npx cap sync android` in `frontend/`, then
`gradlew assembleRelease` in `frontend/android/` with JDK 21. The signing key is in
`%USERPROFILE%/RRKClips-signing`. Keep a copy: without it, updates cannot replace the installed app.

### Phone over a private link (Tailscale, free)

The PC can stay the server. Install Tailscale on the PC and the phone with the same account, then:

1. `backend/.env`: `DEMO_MODE=false`, `SECRET_KEY`, `ADMIN_PASSWORD_HASH` (bcrypt) and
   `ACCESS_TOKEN_EXPIRE_MINUTES=43200`. The browser on the PC still signs in by itself.
2. `tailscale serve --bg 8000` gives `https://<pc>.<tailnet>.ts.net`, reachable only by your own devices.
   Type that address and the password into the phone app. `tailscale serve --https=443 off` stops it.

Requests that come through a proxy carry forwarding headers (`X-Forwarded-For`, `Tailscale-User-*`), so
they never count as "this PC": they need the password, and the PC-only `/api/studio` pages refuse them
(`backend/routes/local_access.py`).

## Tools in the app

| Tool | Where | What it does | Code |
|---|---|---|---|
| Heat graph | Create -> **Pick the moments** | Scores every few seconds of a long video or stream from YouTube's most-replayed graph, live chat, timestamped comments, loudness and reactions, then lists the moments hottest first. Tick some and make them in one go. | `pipeline/heat.py`, `backend/routes/moments.py`, `HeatGraph.tsx` |
| Clip editor | Clip -> **Edit clip** | One-tap looks, trim, layout (full, split with facecam, card, bubble, fit), caption style and place, hook, frame, emoji stickers and sounds. Exports a new clip. | `pipeline/editor.py`, `backend/routes/editor.py`, `ClipEditor.tsx` |
| Cover maker | Clip -> **Make cover** | 10 headline styles over any frame of the clip, with emoji. The saved cover is used when the clip is uploaded; custom covers need a verified channel (youtube.com/verify). | `pipeline/cover.py`, `backend/routes/cover.py`, `CoverMaker.tsx` |
| Before you post | Clip screen | Length, shape, title, hashtags, permission from the creator (saved per channel), credit line, a guess at music, something of your own, cover. "Fix first" items also block **Make public** on the server. | `pipeline/precheck.py`, `backend/routes/precheck.py`, `PostCheck.tsx` |
| Free up space | Settings -> **Free up space**, or Clips | Shows what the downloads, clips and temporary files take, and deletes what you pick. Refuses while a job runs and keeps files touched in the last 30 minutes, transcripts and scans. | `pipeline/cleanup.py`, `backend/routes/storage.py`, `StoragePanel.tsx` |

Permissions you give in **Before you post** are kept in `work/permissions.json`; measured sound levels
in `work/precheck-sound.json`; covers in `work/covers/`.

## Automatic mode

Open Shorts Studio and **paste a video link** on the Create page (or use `run.py auto menu`): the video is downloaded, clipped, and the
clips are uploaded as private, with nothing else to click. Several links can be pasted at once,
separated by spaces. A link that cannot be finished now is tried again by the schedule.

To have new videos found for you, add channels and turn the schedule on. Every 12 hours Windows then
starts one run, with no window:

1. it reads each channel in `channels.txt` (one link or `@name` per line);
2. if a channel is live, it watches the chat for up to an hour and clips the strongest moments;
3. it clips new videos and finished streams. A newly added channel starts with its latest video only;
4. it uploads every clip to YouTube as **private** and shows a notification. Review each clip and make
   it public yourself, in YouTube Studio or Web Studio.

Connect YouTube once in **Settings → Connect YouTube** (or choose `7` in `run.py auto menu`). Until then clips are still made and wait. The menu shows when the sign-in has expired.
While the Google app is in *Testing* mode that sign-in expires after 7 days, so publish the app on the
[Audience page](https://console.cloud.google.com/auth/audience) to keep it working unattended.

**vidIQ titles.** The vidIQ browser extension cannot run unattended, so the clips use vidIQ's own service
for programs instead. Paste an API key in **Settings → vidIQ** (or choose `6` in `run.py auto menu`). Get it from *app.vidiq.com > Account
Settings > MCP*. Every new clip then gets the best-scored vidIQ title that is true for the clip, plus a
description, hashtags and tags built on vidIQ's search keywords. It sends vidIQ the draft title,
description and search phrase, and uses about 10 of your vidIQ credits per clip. Without a key, or when
the credits are used up, the normal AI text is used. `"vidiq": {"enabled": false}` in `config.json`
turns it off.

| Command | What it does |
|---|---|
| `run.py auto vidiq` | connect vidIQ |
| `run.py auto youtube` | sign in to YouTube for the private uploads |
| `run.py auto link "<video link>"` | clip that video now |
| `run.py auto add @name` / `remove @name` | edit the channel list |
| `run.py auto on` / `off` | start or stop the schedule (`--every 12 --at 09:00`) |
| `run.py auto run` | one run right now |
| `run.py auto status` | channels, next run, last result, waiting clips |

The `auto` section of `config.json` sets the limits. A run stops making clips once the daily YouTube
limit (`publish.youtube.daily_limit`, 6) is covered. Source videos this mode downloaded are deleted
after `keep_days` (14; `0` keeps them), and their clips can no longer be re-cut after that. The PC must
be on; a run missed while it was off or asleep starts when it is back. The log is `work/auto/auto.log`.

Only use videos and channels you own or have permission to clip.

## Clipping mode (long video -> vertical shorts)

The second mode: give it a video you own or have permission to use, and it finds the loud moments,
cuts them, reframes to 1080x1920 and writes the same `.json` sidecar.

```powershell
# three 20-60s clips; auto = split when a facecam is known, else crop
.\.venv\Scripts\python.exe run.py clip --file "D:\vods\stream.mp4" --channel your-channel

# split-screen with an explicit box (x:y:w:h in source pixels), 40% creator pane
.\.venv\Scripts\python.exe run.py clip --file "D:\vods\stream.mp4" --channel your-channel --layout split --facecam 40:40:400:400 --split-ratio 0.4

# talking-only video: loop a gameplay clip, muted, under the whole source
.\.venv\Scripts\python.exe run.py clip --file "D:\talks\podcast.mp4" --channel your-channel --bottom "D:\broll\parkour.mp4"

# blurred backdrop instead of cropping
.\.venv\Scripts\python.exe run.py clip --file "D:\vods\stream.mp4" --channel your-channel --layout pad

# clips are never uploaded automatically: review one, then upload it as a private draft
.\.venv\Scripts\python.exe run.py upload --file out\<clip>.mp4 --privacy private
```

| Flag | Default | Meaning |
|---|---|---|
| `--file` | required | source video (local file) |
| `--channel` | - | streamer name used for the credit and optional metadata |
| `--count` | `clips_per_video` | how many clips |
| `--min-len` / `--max-len` | 20 / 60 | clip length window in seconds; every clip is forced into it |
| `--layout` | `auto` | `auto` = `split` when a facecam box is known, else `crop`; `pad` keeps the whole frame over a blurred copy |
| `--facecam` | from config | `x:y:w:h` webcam box in source pixels (expanded by `facecam_margin` so heads are not cut) |
| `--split-ratio` | `split_ratio` | creator pane share of the frame; 0.45 = 45% top, 55% bottom |
| `--style` | `layout.style` | `card`, `reel` or `plain`. `reel` = full-screen game, top hook, large low captions, credit |
| `--lut` | `video.lut` | `.cube` LUT path or a name under `assets/openshot/luts` |
| `--bottom` | - | loop this video, muted, as the bottom pane (talking-only mode) |
| `--captions` | `auto` | `auto` uses faster-whisper when installed, `off` skips transcription |
| `--keep-work` | | keep intermediate files in `work/` |

### Reel template

Use `--style reel` (or choose **Template 1** in the menu) for the reference-reel look: the game fills
the whole 1080x1920 frame, the hook sits in a rounded box at the top, captions are large and low,
and the credit stays above the bottom UI.

If a facecam box is known - auto-detected, saved in `allowed_sources`, or passed with `--facecam` -
reel keeps the game full-screen and overlays the webcam as a rounded bubble in the top-right corner,
so a reaction is never cropped away. When auto-detection misses a stream's layout, set the box in the
web studio (see **Web Clip Studio**: the `facecam box` field, **detect**, or **pick on frame**) and
re-cut. `card` uses the same box for its split: facecam card on top, game below.

```powershell
run.py clip --file "D:\vods\stream.mp4" --style reel
run.py rerender 20261118-234802-demo-6min-clip1 --style reel   # convert an existing clip
```

The menu's **[1] Make clips from a LINK** and **[2] Make clips from a FILE** ask which template to
use; Reel is the default and Card is option 2. The extra text line at the very bottom of the
reference image is the source video's own subtitle, not something this pipeline adds.

### Split layout and facecam detection

`split` is the default whenever a facecam box is known: 1080x1920, 30fps, creator on top, game
below. Pane heights come from `split_ratio` (default 0.45), rounded to even pixels so libx264 is
happy, and clamped to 0.25-0.75 so neither pane can vanish.

The box is looked up in this order:

1. `--facecam x:y:w:h`
2. `allowed_sources[<channel>].facecam`
3. auto-detection - a static rectangle in a corner whose inner edges persist in every sampled
   frame **and** form a crisp line (much stronger than the pixels either side of it)
4. otherwise `crop`, with a warning

The box is then grown by `facecam_margin` (default 0.10 = 10% of its width and height) so the top
of a head is not clipped. Auto-detection is deliberately conservative: a wrong box crops the face
out of every clip, while refusing only costs one `--facecam` flag.

**Every auto-detect run writes `work\preview.png`** - one frame with the box drawn on it, green
when accepted, red when it was only a candidate and the render fell back to `crop`. It lives
outside the per-run work folder, so it survives cleanup. Check it before trusting a box:

```
facecam auto-detected (br corner, 27.1x edge contrast, 5.6x peak): 858:403:422:317
  check the box here: C:\shorts-studio\work\preview.png
layout: split (auto)
```

When it refuses:

```
! auto-detect could not find a facecam: best guess 787:350:493:370 scored 7.1x edge contrast / 1.0x peak
(needs 2.0x, 1.5x peak and a clear winner)
!   look at C:\shorts-studio\work\preview.png - the candidate is drawn in red
!   then pass --facecam x:y:w:h or add it to allowed_sources[<channel>]
layout: crop (auto) - no facecam, cropping instead
```

### `--bottom`: talking-only videos

With `--bottom <file>` the source fills the top pane and a no-copyright gameplay clip is looped,
**muted**, in the bottom pane. Audio always comes from the original clip. The output length is
pinned to the clip window, so a looped input cannot overshoot it. `--bottom` needs `split` (or
`auto`); `crop` and `pad` reject it.

### Optional channel metadata

`allowed_sources` is no longer a gate. Any channel can be clipped; the map is only a convenience
for a credit line, a source URL and a facecam box:

```json
"allowed_sources": {
  "your-channel": {
    "facecam": "40:40:400:400",
    "credit": "@your-channel",
    "url": "https://youtube.com/@your-channel",
    "notes": "20-60s only, credit in the description"
  }
}
```

- The key is the channel. `@Your.Channel`, `your channel` and `https://youtube.com/@your-channel` all match it.
- `facecam` is used when you do not pass `--facecam`.
- `credit` defaults to `@<channel>`.
- `url` is the source link written into the description. Leave it out and the description just
  says `Clip from @<channel>` - it is never invented.
- An unknown channel is accepted and gets a default `@<channel>` credit.

You are responsible for having the rights to the footage you clip. There is no permission check.

Every clip is also forced into the 20-60s window. A source shorter than `--min-len` is refused
outright rather than producing a too-short clip.

### Which moments get clipped

The whole video is transcribed once, and the LLM picks the moments from that transcript:

1. **Transcription, in chunks.** faster-whisper runs over the audio in ~10-minute chunks
   (`moments.chunk_seconds`), with a 15s overlap (`moments.overlap_seconds`) so no word is cut in
   half - the duplicated words in the overlap are kept only once. Chunking keeps memory flat on a
   two-hour VOD. Progress is printed per chunk, because this is the slow part on CPU:

   ```
   transcribing the full video: 7 chunk(s) of ~10 min (this is the slow part on CPU)
     chunk 1/7: 0-600s -> 1682 words (61.4s)
   ```

2. **Cached on disk.** The word timings go to `work/cache/transcript-<hash>.json`, keyed by the
   file's path, size, mtime and the Whisper model. A re-run or a re-render reuses it (and so does
   caption slicing), so the slow part happens once per source file. Delete the file to force a fresh
   transcription; a different format version is ignored rather than trusted.

3. **LLM pass.** The timestamped transcript is sent in windows that fit the context
   (`moments.window_words`, 12k words each; `moments.max_windows` caps a very long VOD), with this
   prompt:

   > Find the 10 moments in this video most likely to go viral as a 30-60 second short. For each one
   > give: start and end timestamp, a one-line reason, and a 5-word hook caption. Sort from strongest
   > to weakest. Return JSON only.

   Lines are stamped `[H:MM:SS]`, so every timestamp that comes back is absolute, not "30s into the
   chunk".

4. **Validation.** Nothing is trusted: a moment is dropped when a timestamp does not parse, starts
   before 0, ends past the video, ends before it starts, or is outside 20-60s. The 20-60s rule is
   enforced here whatever `--min-len`/`--max-len` say, because that is the Shorts format.

5. **Combined score.** `score = 0.55 * llm_rank + 0.30 * loudness + 0.15 * chat`, with the weights
   renormalised over the signals that exist. `llm_rank` is 1.0 for the strongest moment in an answer
   and drops by 0.1 per place; `loudness` is the mean RMS of the window mapped from -60..0 dBFS to
   0..1.

6. **Snapping and de-overlap.** Both ends are moved onto sentence boundaries (within 8s), anything
   the snap pushes out of 20-60s is dropped, and the strongest non-overlapping moments are kept up to
   `clips_per_video`.

7. **Fallback.** If the LLM fails, returns nothing usable, or has no key, the loudness picker from
   the previous phase takes over and warns:

   ```
   ! no usable LLM moments; falling back to the loudness picker
   ```

8. **Chat spikes.** When a finished live stream was downloaded with its chat replay
   (`<video>.live_chat.json`), `clip.chat_spikes(source, duration)` turns it into
   `[(timestamp, score 0..1), ...]`. Busy moments then count towards the score above, and the
   strongest peaks become candidates of their own. Without a replay it returns `[]`.

In the web studio a batch always aims for the number of clips you asked for. The picked moments stay
where they are and the free time between them is filled with its loudest sections. Videos shorter
than 20s per requested clip get shorter clips.

The planned moments are logged before rendering, with time, score and the LLM's reason:

```
planned 3 clip(s):
  1. 412.6-450.3s (37.7s) score 0.79 - the host reacts to the one stat nobody expects | hook: this number breaks your brain
```

Captions need speech-to-text, which your generated videos don't (they have edge-tts word timings).
For clips: `pip install faster-whisper` (about 200 MB, plus a ~75 MB `base` model downloaded on
first use). Without it everything still works, just with no captions. `run.py doctor` does not
trust the import: it transcribes a short spoken test wav and prints the exception if that fails.

### Captions in clips

Captions are on whenever `"captions": true` (the default); `--captions off` is the only way to skip
them. The look:

- bold white text with a thick black outline (`caption.outline`, default 8), active word in yellow
  (`caption.spoken_color`)
- word-by-word karaoke: the fill sweeps through the current word as it is spoken
- 1-4 words on screen (`words_per_caption` is clamped to 4)
- in `split` mode the line is centred **on the seam between the two panes**, so it reads across both
  halves without covering either one
- in `crop`/`pad` it stays in the lower third (`caption.margin_v`)

Long lines are shrunk to fit: each line's width is estimated before it is written and gets a
smaller `\fs` when needed (never below 56px, so it stays readable on a phone). Wrapping is on
(`WrapStyle: 0`), so a caption cannot run off the left or right edge.

```
captions centred on the pane seam (y=864)
```

### Hook and credit

**Hook.** The LLM writes a 5-word hook from the clip's own transcript, and the hook is only kept
when it passes both checks: exactly 5 words, and every content word in it was actually said in the
clip. A hook that invents a claim is thrown away rather than shown. If the LLM is down, the clip
still renders - just without a hook, with a warning.

"Actually said" is judged generously on purpose, because a strict match threw away good hooks:

- **Numbers match in either form.** Whisper writes `10`, the LLM writes `ten`; both are the same
  claim, so they are compared as digits.
- **Inflections are allowed.** `buying` is accepted when `buy` was said. Only real endings count
  (`s`, `es`, `ed`, `d`, `ing`, `ly`, `er`, `est`, `ies`, `ied`) - `buyer` is *not* grounded.
- **A one-word overshoot is trimmed.** If the model returns 6 words, a stopword (`the`, `is`,
  `your`...) is dropped from whichever end has one. A content word is never dropped, so
  `scientists proved this shocking trick` is still refused outright.
- **Trailing punctuation is stripped.** A hook is an on-screen caption, not a sentence, so a full
  stop the model adds anyway does not survive.

It is burned for the first 2 seconds in a rounded box: bold white text, dark box, top edge at
`hook.y` (170px, so the phone's UI never covers it). The top pane is the facecam, so the box is
also kept above `hook.max_bottom_ratio` (35%) of that pane - the hair/background band above the
eye-line - and inside the left/right edges.

**Credit.** `credit @<channel>` is burned near the bottom for the whole clip, with its baseline
`credit.margin_v` (320px) above the bottom edge, where the Shorts/Reels title and buttons sit. The
credit is not optional: it is burned even with `--captions off` (that flag only turns off karaoke).
The same credit goes into the description as `Clip from @<channel> - <url>`, and the sidecar keeps
`credit`, `source_url` and `hook`.

**On "clipping other people's streams":** this takes a local file. Downloading someone else's
stream is what earns the copyright strikes, and clipping campaigns (Whop, etc.) require the
creator's permission and credit. Use it on your own recordings, or on footage you have the rights
to.

### Rerendering a clip

Sometimes a clip is right but the framing is wrong: the split is too tight, the facecam box is
off, or the hook needs to go. `rerender` rebuilds one clip from its sidecar without spending an
LLM call or searching for moments again.

```powershell
# the clip id is the file name stem, or any unique prefix of it
.\.venv\Scripts\python.exe run.py rerender 20261118-234802-demo-6min-clip1 --split-ratio 0.4
```

| Flag | Effect |
|---|---|
| `--facecam x:y:w:h` | overrides the recorded webcam box (also switches a crop to a split) |
| `--split-ratio 0.4` | creator pane share of the frame, 0.25-0.75 |
| `--style card\|reel\|plain` | change the visual template; `reel` converts the clip to full-screen |
| `--lut <name\|path>` | apply a `.cube` LUT (from `assets/openshot/luts` or a path) |
| `--no-hook` | drop the hook text for this version |
| `--captions` / `--no-captions` | force karaoke captions on or off (the credit is always burned) |

What it does **not** do: pick new moments, call Gemini, write a new title/description, or
transcribe audio. The hook, credit, description, tags and title are copied from the original
sidecar, and captions are rebuilt from the **cached** transcript. If that cache is missing it warns
and renders without captions rather than re-transcribing.

Three rules:

- **The original is never overwritten.** You get `...-v2.mp4` (then `-v3`, ...) plus its own
  sidecar, which records `rerendered_from`, `rerendered_at`, `metadata_reused` and a `changes`
  block showing the old and new value of every field that differs.
- **Old sidecars are refused, not guessed.** A clip is only rerenderable when its sidecar carries
  `source`, `start`, `duration`, `channel`, `layout`, `facecam`, `split_ratio`, `hook` and
  `credit`. Anything older says which fields are missing and tells you to run `clip` again.
- **The new version is written next to the original in `out/`.** Nothing is queued.

An ambiguous or unknown id lists the candidates instead of picking one for you:

```text
! 'clip' is ambiguous - it matches 2 clips. Use a longer prefix or the full stem:
  20261118-234802-demo-6min-clip1
  20261118-234802-demo-6min-clip2
```

## Keys (all free)

Copy `.env.example` to `.env` and fill in what you have. Everything is optional except for
the features it powers - the pipeline degrades instead of crashing.

| Key | Powers | Where |
|---|---|---|
| `GEMINI_API_KEY` | real scripts and topic ideas | https://aistudio.google.com/apikey |
| `PEXELS_API_KEY` | real b-roll footage (first choice) | https://www.pexels.com/api/ |
| `PIXABAY_API_KEY` | b-roll fallback when Pexels has no key or no match | https://pixabay.com/api/docs/ |
| OAuth client JSON | YouTube upload | see below |

Without an LLM key you get a generic template script; without a b-roll key you get animated
gradient backgrounds. Good enough to test the whole chain before spending anything.

### YouTube upload (one time, ~5 minutes)

1. https://console.cloud.google.com -> create a project.
2. **APIs & Services -> Library** -> enable **YouTube Data API v3**.
3. **OAuth consent screen** -> External -> add yourself as a test user.
4. **Credentials -> Create credentials -> OAuth client ID -> Desktop app**.
5. Download the JSON, save it as `secrets/client_secret.json`.
6. Run any `--upload` command; a browser opens once, and `secrets/token.json` is cached.

New API projects are unverified, so uploads are limited to your own channel's test users and
videos may start private. That is normal - flip them public in YouTube Studio or pass
`--privacy public` once you are happy.

## Commands

| Command | What it does |
|---|---|
| `run.py doctor` | checks ffmpeg/libass, keys, music, OAuth files (`--live` also pings each model) |
| `run.py selftest` | offline regression checks: fallback chain, cooldown, caption timing and style, hook/credit placement, b-roll picker, upload body, clip maths, moment validation, the transcript cache and rerendering |
| `run.py clip --file x.mp4` | cuts vertical shorts out of a long video (see "Clipping mode") |
| `run.py rerender <clip_id>` | rebuilds one clip with a new layout or split ratio (no LLM, no new moment search) |
| `run.py trim --file out/x.mp4 --start 0:00:02 --end 0:00:08` | writes `x-trimmed.mp4` + sidecar; `--start` defaults to 0, `--end` to the clip end |
| `run.py upload --file out/x.mp4 --template "YouTube Private"` | uploads an existing clip in one step using a named template from `upload.templates` |
| `run.py upload --file out/x.mp4 --dry-run` | shows what would be uploaded without sending anything |
| `run.py fetch --url <link>` | downloads one video (1080p max), optionally `--clip`; `--channel <name>` is optional and only verifies the uploader |
| `run.py fetch --url <finished-live-link>` | VOD of a finished live stream; downloads its chat replay and uses chat spikes as moment candidates (`--no-live-chat` disables) |
| `run.py livehunt --url <live-link>` | watches a running stream's chat and clips the spikes; works while the stream is still live, for moments inside its rewind window (usually the last hour) |
| `run.py cleanup` | lists downloaded videos that no clip in `out/` uses; `--delete` removes them |
| `run.py ideas -n 10` | prints topic ideas (skips topics already used) |
| `run.py make --topic "..."` | renders one video |
| `run.py batch -n 3` | ideas -> videos, one after another |
| `run.py upload --file out/x.mp4` | uploads an existing render (uses its `.json` sidecar) |
| `run.py voices --filter en-GB` | lists edge-tts voices you can put in `config.json` |

Flags: `--upload`, `--privacy public|unlisted|private`, `--keep-work` (keeps the intermediate
clips in `work/`), `--force-upload`.

`--upload` refuses to publish a placeholder: if the script came from the offline template or any
scene has no voiceover, the video stays local with a warning. `--force-upload` overrides that.

## config.json

The knobs worth touching:

| Field | Meaning |
|---|---|
| `niche`, `audience`, `tone` | fed straight into the script prompt - this is what makes the channel feel like a channel |
| `voice`, `rate`, `pitch` | edge-tts voice. `en-US-AndrewMultilingualNeural` is the documentary-ish one; `en-US-GuyNeural` is punchier |
| `words_per_caption` | words per caption line (3-5 is the Shorts sweet spot) |
| `caption.*` | font, size, outline, colours. `spoken_color` is the active-word highlight (yellow); `margin_l`/`margin_r` keep text off the edges; `margin_v` is the lower-third position used outside `split` |
| `music_volume` | 0.08-0.15 keeps the bed under the voice |
| `photo_zoom` | slow Ken Burns push on still images |
| `llm.provider` | `gemini`, `openai`, `openrouter`, `groq`, `ollama` or `custom` (+ `llm.base_url`) |
| `llm.model` | Gemini model id. Google retires models; if you get an HTTP 404 the error tells you to update this (currently `gemini-3.8-flash`) |
| `llm.fallback_models` | tried in order when the primary answers 429/503/404 (default `gemini-3.6-flash`, then `gemini-flash-lite-latest`) |
| `upload.privacy` | default privacy for new uploads |
| `upload.templates` | named one-click presets: `name`, `platform`, `privacy`, optional `title_prefix`/`title_suffix`, `description_prefix`/`description_suffix`, `tags` |
| `split_ratio` | share of the frame given to the creator pane in `--layout split` (0.45 = 45% top); `--split-ratio` overrides it per run |
| `facecam_margin` | how much the facecam box is grown so heads are not cut (0.10 = 10% of its size) |
| `captions` | `enabled`, `script` (`roman`/`original`), `fill_gaps`, `position` (`seam`/`bottom`); `--captions off` still overrides it (the credit is always burned) |
| `hook.*` | `enabled`, `seconds` (2.0), `size`, `y` (170), `max_bottom_ratio` (0.35), box colour/alpha and radius |
| `credit.*` | `size`, `outline` and `margin_v` (320px above the bottom) for the on-screen credit |
| `clips_per_video` | default `--count` for `run.py clip` (how many moments survive the ranking) |
| `publish.youtube.privacy` | default privacy for YouTube uploads (`private`) |
| `publish.youtube.daily_limit` | uploads per UTC day before the quota guard refuses (`6`) |
| `fetch.max_hours` | refuse a download longer than this (`4`); with `--start/--end` it applies to the saved range |
| `watermark.*` | `enabled`, `text` or `image` (a PNG in `assets/watermark`), `position` (six corners + centre), `opacity`, `size`. Drawn under the hook, captions and credit, always inside the frame |
| `sfx.*` | `enabled`, `volume` (capped at 0.6 so it never competes with the voice), `max_per_clip`. Files live in `assets/sfx` (royalty-free only); an empty folder is a silent no-op |
| `allowed_sources[<channel>].channel_id` | optional `UC...` id; when set, `fetch` matches it exactly instead of the name |
| `moments.enabled` | `false` skips the transcript + LLM pass and uses the loudness picker only |
| `moments.chunk_seconds` / `moments.overlap_seconds` | transcription chunk size (600s) and overlap (15s) - lower the chunk on a low-RAM machine |
| `moments.window_words` / `moments.max_windows` | transcript words per LLM request (12000) and how many requests a long VOD may spend (12) |
| `allowed_sources` | optional channel metadata: facecam box, credit, source url and notes (see "Clipping mode") |

## How it fits together

| File | Job |
|---|---|
| `run.py` | CLI |
| `pipeline/make.py` | orchestrates one video |
| `pipeline/script.py` | prompt, JSON validation, offline template |
| `pipeline/tts.py` | edge-tts + word timings + retries |
| `pipeline/visuals.py` | Pexels + Pixabay search, download, cache |
| `pipeline/captions.py` | builds the `.ass` file: karaoke captions, hook box, credit line |
| `pipeline/render.py` | per-scene clips, concat, caption burn, audio mix |
| `pipeline/clip.py` | clipping mode: probe, loudness scan, chunked transcription + cache, LLM moment picking and scoring, sentence snapping, hook, reframing |
| `pipeline/upload.py` | YouTube resumable upload |
| `pipeline/state.py` | `state.json` ledger so batch mode never repeats a topic |
| `pipeline/auto.py` | Autopilot: channels, live streams, links and uploads as private |
| `pipeline/heat.py` | heat graph and moments |
| `pipeline/editor.py`, `pipeline/cover.py` | clip editor and cover maker |
| `pipeline/precheck.py`, `pipeline/upload_guards.py` | before-you-post check and upload blockers |
| `pipeline/cleanup.py` | free up space |
| `backend/` | FastAPI server for the app (`/api/app/...`) and the desktop Studio (`/api/studio/...`) |
| `frontend/src/app` | the app (React); `frontend/dist` is the built copy the server shows |

Intermediate files go to `work/<run>/` and are deleted after a successful render. The one exception is
`work/cache/`: clip transcripts live there on purpose, so a re-run never transcribes the same video
twice.

## Troubleshooting

**`NoAudioReceived` from edge-tts.** Microsoft's endpoint intermittently returns no audio from
some networks. Each scene is retried 6 times (`tts_attempts`); if all fail you get a silent
track with estimated caption timings. If it happens constantly, switch voice or run through a
different connection.

**`No module named ...` / pip build errors.** Your `python` on PATH is MSYS2 (`C:\msys64`),
which cannot install normal Windows wheels. Use the bundled venv:
`.\.venv\Scripts\python.exe`. If you rebuild it, use
`py -3.12 -m venv .venv`.

**`Unrecognized option 'filter_complex_script'`.** Old code path; current `render.py` passes the
filter graph inline. Update if you see it.

**HTTP 404 from Gemini.** Google retired that model. The error names the model; set `llm.model` in
`config.json` to a current one (`gemini-3.6-flash`, `gemini-3.8-flash`, ...) from
https://ai.google.dev/gemini-api/docs/models.

**HTTP 429/503 from Gemini.** The free tier answers "high demand" fairly often. `_post` in
`pipeline/llm.py` retries 429/5xx once after 3s (timeouts are not retried - the model already had
its full 90s), then walks `llm.fallback_models` in order. A model that failed is skipped for the
next 10 minutes of the same process, so `batch -n 5` only pays the discovery cost once. If every
model fails the video still renders, but with the offline template script (so `--upload` stays
blocked until you rerun). `run.py doctor --live` shows which models answer right now.

**Captions drift later in the video.** Should not happen: each scene's voice is padded by the same
0.08s tail as its clip, and the voice track is placed at absolute offsets rather than concatenated
(mp3 concat adds padding frames). If you change `SCENE_TAIL` in `make.py`, keep both sides in sync.

**"Access blocked: <app> has not completed the Google verification process" (403).** The OAuth
app is in Testing mode and your Google account is not a test user. Add it at
https://console.cloud.google.com/auth/audience → **Test users** → **+ ADD USERS**, or click
**Publish app**. Then rerun the upload. `run.py` now also stops after 10 minutes instead of waiting
forever, and says so.

**Captions look wrong.** Font names must exist on the machine. `Arial Black` and `Impact` are
safe on Windows; set `caption.font` accordingly.

**`clip` logged a clip but `out/` has no `.mp4`.** ffmpeg runs inside `work/<run>/` so the `.ass`
file can be referenced by bare name, which means the output path has to be absolute (it is, since
the 2026-11 fix). If a clip run dies halfway, its `work/<run>/` folder is kept on purpose so you
can look at the command that failed; `--keep-work` keeps it on success too.

## Uploading

Clips stay in `out/`. There is no approval queue: uploading is an explicit action.

```powershell
run.py upload --file out/20261119-010108-demo-6min-clip1.mp4 --template "YouTube Private"
run.py upload --file out/20261119-010108-demo-6min-clip1.mp4 --dry-run
```

Templates are named presets in `config.json`; add as many as you want:

```json
"upload": {
  "privacy": "private",
  "templates": [
    {"name": "YouTube Private",  "platform": "youtube", "privacy": "private"},
    {"name": "YouTube Unlisted", "platform": "youtube", "privacy": "unlisted"},
    {"name": "YouTube Public",   "platform": "youtube", "privacy": "public"}
  ]
}
```

Optional template fields: `title_prefix`, `title_suffix`, `description_prefix`,
`description_suffix`, and `tags` (added to the clip's tags). The menu's **[4] Upload a clip**
lists the templates, then the clips in `out/`, and uploads the chosen pair.

### Publishing

`publishers/base.py` defines the interface: `publish(clip, dry_run=False)` returning a
`PublishResult(platform, video_id, url, privacy)`. Adding a platform is one subclass plus one
line in `get_publisher`.

| Platform | State |
|---|---|
| `youtube` | working. Wraps the existing upload, default privacy `private`, daily quota guard |
| `instagram` | local-file Reels publishing for a connected professional account |

A `--dry-run` checks the quota and the placeholder/silent-voice guards, and reports what
*would* happen without contacting the platform.

**Quota guard.** YouTube charges 1600 of the 10,000 free daily API units per upload, so about six
uploads a day is the real ceiling. `publish.youtube.daily_limit` defaults to `6`; when it is
reached, the upload is refused with an explanation. Counts are kept in `state.json`, per platform,
per UTC day.

There is no permission or allow-list check at upload time: `publisher.publish` only refuses
offline-template scripts, silent voice tracks (`--force-upload` overrides these in `make`), and
quota exhaustion.

## Fetching from a link

`run.py clip` takes a local file. `run.py fetch` takes a **link**, downloads it with yt-dlp, and
optionally clips it. The channel is read from the video's metadata, so you only need the URL:

```powershell
# download only, at 1080p max, metadata saved beside the file
run.py fetch --url "https://www.youtube.com/watch?v=..."

# download and immediately cut clips into out/
run.py fetch --url "https://..." --clip

# optional: pin the expected uploader and refuse anything else
run.py fetch --channel your-channel --url "https://..."
```

**The order of checks is the point.** Nothing is downloaded until these pass:

1. **The link's metadata is read first** (`yt-dlp --dump-json`, no video bytes). If you passed
   `--channel`, the uploader must match it. A link to somebody else's video is refused here rather
   than after a 2 GB download. Matching is loose on punctuation and case, so `@Your.Channel` and
   `your_channel` are one channel - but a genuinely different uploader is always refused, and the
   message shows whose video it actually is. Without `--channel`, the uploader is taken from the
   video and used for the credit.

   **Add `channel_id` and the match becomes exact.** A display name can be changed, and an
   impostor can copy it; the `UC...` id cannot be. When you pass `--channel` and the allow-list
   entry records one, `fetch` compares `channel_id` exactly and ignores the name entirely. Without it, `fetch` falls back to
   the name match and warns that an id would be safer.

   ```json
   "your-channel": { "channel_id": "UCuAXFkgsw1L7xaCfnd5JJOw", ... }
   ```

   Find the id with `yt-dlp --dump-json <any video url> | findstr channel_id`, or from the
   channel's page source.
3. **A live stream that is still running is refused** - there is no end to clip. A finished stream
   (`was_live`) is fine; that is a VOD.
4. **Videos longer than `fetch.max_hours` (default 4) are refused**, with both numbers in the
   message.

Only then is the video fetched: best video at or below **1080p** plus the best audio, merged to
mp4, into `work/downloads/`. The metadata (title, channel, channel id, url, duration, dimensions)
is written next to the video as `<name>.fetch.json`.

**The URL flows into the description.** `--clip` passes the exact video URL through the clip
pipeline, so the sidecar gets `source_url` and the description ends with:

```text
Clip from @your-channel - https://www.youtube.com/watch?v=...
```

> **On downloading other people's streams:** there is no permission gate now. You are responsible
> for having the rights to the footage you download and clip.

## Live streams and chat engagement

**Finished live streams** are supported. Pass the stream/VOD link; `fetch` downloads the video and,
when `fetch.live_chat` is true (default), also the `live_chat` replay with yt-dlp. The chat file sits
next to the video as `<name>.live_chat.json`, so `clip` finds it automatically.

Chat messages are weighted (normal = 1, membership = 2, paid = 3), bucketed every 10 seconds, and
smoothed over 30 seconds (`moments.chat_bucket` / `moments.chat_window`). Strong chat peaks:

- become candidate 30-second windows even when the LLM did not propose them;
- re-rank LLM moments through `combined_score` (LLM + loudness + chat);
- show up in the sidecar as `chat` and in the log as `chat replay: ...`.

If you already have a local video, put `video.live_chat.json` next to it and run `clip --file ...`.
A section download gets a `<name>.chat_offset.json` so the chat timestamps line up with the range.

**Live streams still running are still refused.** There is no reliable way to record both the video
and its live chat in one pass here; wait until the stream ends and fetch the VOD, or use a separate
live recorder and then clip the recording. `fetch --no-live-chat` keeps the old audio/LLM-only path.

## OpenShot assets and LUT grading

The `assets/openshot/` folder contains a curated subset of OpenShot's rendering assets: 50 `.cube`
LUTs, 50 SVG titles, 7 SVG transition masks and 1,239 OpenMoji SVGs. See
[`assets/openshot/README.md`](assets/openshot/README.md) for source paths, counts and licensing
(OpenShot is GPLv3; OpenMoji is CC BY-SA 4.0).

Apply a LUT to a clip (before the watermark/captions are burned):

```powershell
run.py clip --file "D:\vods\stream.mp4" --style reel --lut teal_cinema
run.py rerender <clip_id> --style reel --lut "cinematic_&_blockbuster/teal_&_orange_cinema"
```

`--lut` also accepts a full `.cube` path. Bare names are searched recursively under
`assets/openshot/luts/`, so the category folder is optional. Set `video.lut` in `config.json` to
make a LUT the default. Titles, transitions and emoji sprites are copied for future overlays; only
LUTs are wired into rendering right now.

## Preview and manual trim

Menu **[7] Preview / trim a clip** lists the clips in `out/`; choose one, then `p` opens it in your
default player or `t` trims it. Trimming asks for a start and end (HH:MM:SS, MM:SS or seconds),
writes `<name>-trimmed.mp4` next to the original, updates the sidecar's `start`/`duration`, and
leaves the original untouched. It can preview the trimmed file when done.

```powershell
run.py trim --file "out\20261119-202319-ev14-2ayyi-ishowspeed-getting-wild-clip3.mp4" --start 0:00:02 --end 0:00:08
```

The other comparison rows (manual multi-track timeline, transitions, animations, speed changes,
audio mixing, ComfyUI noise/scene/background tools) are not part of this pipeline yet.

## Other destinations

YouTube Shorts and Instagram Reels are supported in the web studio. Additional publishers can implement the interface in `publishers/base.py`.
