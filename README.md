# Shorts Studio

A local pipeline that turns a topic into a finished vertical Short: script -> voiceover ->
stock b-roll -> karaoke captions -> mixed audio -> 1080x1920 MP4, optionally uploaded straight
to YouTube. It is the same shape of setup as the reel you sent: a folder of scripts doing the
work, Postiz swapped for the YouTube API so there is nothing extra to host.

```
topic â”€â”€â–º LLM script â”€â”€â–º edge-tts voice â”€â”€â–º Pexels b-roll â”€â”€â–º ffmpeg â”€â”€â–º out/*.mp4 â”€â”€â–º YouTube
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

`run.py selftest` runs 57 checks (no keys, no network, no ffmpeg, nothing uploaded, yt-dlp mocked)
covering the fallback chain, the cooldown, caption timing and style, the b-roll picker, the YouTube
request body and the clipping logic (allow-list, 20-60s window, sentence snapping, hook grounding,
hook/credit placement, split geometry, facecam scoring, moment validation/scoring, the transcript
cache, rerendering, the approval queue with a mocked publisher, and the fetch gate). One of them
really transcribes the bundled test wav with faster-whisper; it is skipped when the package or model
is not installed. Run it after you change anything in `pipeline/`.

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

# blurred backdrop instead of cropping, and upload as private drafts
.\.venv\Scripts\python.exe run.py clip --file "D:\vods\stream.mp4" --channel your-channel --layout pad --upload --privacy private
```

| Flag | Default | Meaning |
|---|---|---|
| `--file` | required | source video (local file) |
| `--channel` | required | streamer name; must be listed in `allowed_sources` |
| `--count` | `clips_per_video` | how many clips |
| `--min-len` / `--max-len` | 20 / 60 | clip length window in seconds; every clip is forced into it |
| `--layout` | `auto` | `auto` = `split` when a facecam box is known, else `crop`; `pad` keeps the whole frame over a blurred copy |
| `--facecam` | from config | `x:y:w:h` webcam box in source pixels (expanded by `facecam_margin` so heads are not cut) |
| `--split-ratio` | `split_ratio` | creator pane share of the frame; 0.45 = 45% top, 55% bottom |
| `--bottom` | - | loop this video, muted, as the bottom pane (talking-only mode) |
| `--captions` | `auto` | `auto` uses faster-whisper when installed, `off` skips transcription |
| `--upload`, `--privacy`, `--keep-work` | | same as `make` |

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

### Only allowed sources

`allowed_sources` in `config.json` is an allow-list, and it starts **empty** - so the first
`clip` run refuses everything. That is deliberate: only clip a channel that gave you permission
or runs an official clipping campaign.

```json
"allowed_sources": {
  "your-channel": {
    "facecam": "40:40:400:400",
    "credit": "@your-channel",
    "url": "https://youtube.com/@your-channel",
    "campaign": "Whop Content Rewards",
    "notes": "20-60s only, credit in the description, never repost a full VOD"
  }
}
```

- The key is the channel. `@Your.Channel`, `your channel` and `https://youtube.com/@your-channel` all match it.
- `facecam` is used when you do not pass `--facecam`.
- `credit` defaults to `@<channel>`.
- `url` is the source link written into the description. Leave it out and the description just
  says `Clip from @<channel>` - it is never invented.
- `campaign` and `notes` are printed at the start of every run, so the rules are in front of you
  while you cut.

An unknown channel is refused by name, listing what is allowed:

```
! refusing to clip 'somebody-else': not in allowed_sources. Allowed: your-channel.
Add it to config.json only if that streamer gave you permission or runs an official clipping
campaign, and record their rules in its "notes".
```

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

8. **Chat spikes (stub).** `clip.chat_spikes(source, duration)` is the interface for a chat-activity
   signal: it returns `[(timestamp, score 0..1), ...]`. It returns `[]` for now (TODO: parse a chat
   replay sitting next to the source and bucket it into ~10s bins). `combined_score` already accepts
   the signal, so filling the stub in changes the ranking without touching the pipeline.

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
| `--no-hook` | drop the hook text for this version |
| `--captions` / `--no-captions` | force karaoke captions on or off (the credit is always burned) |

What it does **not** do: pick new moments, call Gemini, write a new title/description, or
transcribe audio. The hook, credit, description, tags and title are copied from the original
sidecar, and captions are rebuilt from the **cached** transcript. If that cache is missing it warns
and renders without captions rather than re-transcribing.

Three safety rules:

- **The original is never overwritten.** You get `...-v2.mp4` (then `-v3`, ...) plus its own
  sidecar, which records `rerendered_from`, `rerendered_at`, `metadata_reused` and a `changes`
  block showing the old and new value of every field that differs.
- **The allow-list is re-checked.** A channel that was removed from `allowed_sources` cannot be
  rerendered, exactly like it cannot be clipped.
- **Old sidecars are refused, not guessed.** A clip is only rerenderable when its sidecar carries
  `source`, `start`, `duration`, `channel`, `layout`, `facecam`, `split_ratio`, `hook` and
  `credit`. Anything older says which fields are missing and tells you to run `clip` again.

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
| `run.py queue list` | shows every queued clip and its status (pending / approved / rejected / uploaded / superseded) |
| `run.py queue approve <id>` | approves a pending clip, after the allow-list + permission + credit checks |
| `run.py queue reject <id> --reason "..."` | rejects a clip; it stays on disk with the reason |
| `run.py queue publish <id> --dry-run` | publishes one approved clip (dry run by default is your call - no flag means real) |
| `run.py fetch --channel <name> --url <link>` | downloads one video from an allowed channel (1080p max), optionally `--clip` |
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
| `split_ratio` | share of the frame given to the creator pane in `--layout split` (0.45 = 45% top); `--split-ratio` overrides it per run |
| `facecam_margin` | how much the facecam box is grown so heads are not cut (0.10 = 10% of its size) |
| `captions` | `true` burns captions into clips; `--captions off` still overrides it (the credit is always burned) |
| `hook.*` | `enabled`, `seconds` (2.0), `size`, `y` (170), `max_bottom_ratio` (0.35), box colour/alpha and radius |
| `credit.*` | `size`, `outline` and `margin_v` (320px above the bottom) for the on-screen credit |
| `clips_per_video` | default `--count` for `run.py clip` (how many moments survive the ranking) |
| `require_approval` | `true` (default) queues new clips as pending; `false` auto-approves them |
| `publish.youtube.privacy` | default privacy for `queue publish` (`private`) |
| `publish.youtube.daily_limit` | uploads per UTC day before the quota guard refuses (`6`) |
| `paths.queue` | where the approval queue lives (`queue`) |
| `fetch.max_hours` | refuse a download longer than this (`4`) |
| `allowed_sources[<channel>].permission_type` | `campaign` / `written` / `public_policy` - why clipping is allowed |
| `allowed_sources[<channel>].proof` | where that permission is recorded (URL or note) |
| `allowed_sources[<channel>].channel_id` | optional `UC...` id; when set, `fetch` matches it exactly instead of the name |
| `moments.enabled` | `false` skips the transcript + LLM pass and uses the loudness picker only |
| `moments.chunk_seconds` / `moments.overlap_seconds` | transcription chunk size (600s) and overlap (15s) - lower the chunk on a low-RAM machine |
| `moments.window_words` / `moments.max_windows` | transcript words per LLM request (12000) and how many requests a long VOD may spend (12) |
| `allowed_sources` | who you may clip, their facecam box, credit, source url and campaign rules (see "Clipping mode") |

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
`C:\Users\RESHAM\AppData\Local\Programs\Python\Python312\python.exe -m venv .venv`.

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
https://console.cloud.google.com/auth/audience â†’ **Test users** â†’ **+ ADD USERS**, or click
**Publish app**. Then rerun the upload. `run.py` now also stops after 10 minutes instead of waiting
forever, and says so.

**Captions look wrong.** Font names must exist on the machine. `Arial Black` and `Impact` are
safe on Windows; set `caption.font` accordingly.

**`clip` logged a clip but `out/` has no `.mp4`.** ffmpeg runs inside `work/<run>/` so the `.ass`
file can be referenced by bare name, which means the output path has to be absolute (it is, since
the 2026-11 fix). If a clip run dies halfway, its `work/<run>/` folder is kept on purpose so you
can look at the command that failed; `--keep-work` keeps it on success too.

## Approval queue and publishing

Nothing is uploaded just because it was rendered. Every clip from `clip` and `rerender` lands in
`queue/pending/` with its sidecar, and only these move it:

```text
pending -> approved   run.py queue approve <id>
pending -> rejected   run.py queue reject <id> --reason "off-brand"
approved -> uploaded  run.py queue publish <id>
```

```powershell
run.py queue list                       # id, status, length, channel, hook
run.py queue approve 20261119-010108-demo-6min-clip1
run.py queue publish 20261119-010108-demo-6min-clip1 --dry-run
```

The status lives in the sidecar (`queue.status`), not in a separate database, so one file per clip
means there is no second place that can disagree. Ids resolve like `rerender` ids: the full stem or
a unique prefix, and an ambiguous prefix lists every match with its status instead of guessing.

`require_approval` in `config.json` defaults to `true`. Setting it to `false` queues clips straight
as `approved` so `queue publish` can run unattended - the publish-time safety checks still apply,
so this skips the human step, not the guard rails.

**One version at a time.** Rerendering a clip queues the new version as pending and marks the one
it replaces `superseded`. A superseded clip cannot be approved, so two versions of the same clip
can never both go out.

### Publishing

`publishers/base.py` defines the interface: `publish(clip, dry_run=False)` returning a
`PublishResult(platform, video_id, url, privacy)`. Adding a platform is one subclass plus one line
in `get_publisher` - the queue, the CLI and the safety checks never learn which platform it is.

| Platform | State |
|---|---|
| `youtube` | working. Wraps the existing upload, default privacy `private`, daily quota guard |
| `instagram` | stub that refuses with what Reels actually needs (see below) |

A `--dry-run` runs every check - allow-list, permission, credit, title length, quota - and reports
what *would* happen without contacting the platform. The quota is checked even on a dry run,
because a green dry run that the real call would fail is worse than no dry run.

**Quota guard.** YouTube charges 1600 of the 10,000 free daily API units per upload, so about six
uploads a day is the real ceiling. `publish.youtube.daily_limit` defaults to `6`; when it is
reached `queue publish` refuses with an explanation instead of failing inside the API. Counts are
kept in `state.json`, per platform, per UTC day.

### Safety at publish time

Approving and publishing both re-check everything, because `config.json` can change in between:

1. **The channel is still in `allowed_sources`.** Removing an entry stops everything already queued
   for it.
2. **The entry records `permission_type` and `proof`.** `permission_type` must be one of `campaign`,
   `written` or `public_policy`, and `proof` is where that permission lives (a campaign page, a
   written reply, a public policy URL). This is the difference between "I was allowed to" and "I
   assumed I was allowed to". `queue approve --permission-type ... --proof ...` records them when
   the config has not been updated yet.
3. **The description carries the credit line and the source link**, and the **title is 100
   characters or fewer**. A credit burned into the frame but missing from the description is the
   shape most campaigns reject, so both are checked.

An allow-list entry now looks like:

```json
"allowed_sources": {
  "your-channel": {
    "facecam": "40:40:400:400",
    "credit": "@your-channel",
    "url": "https://youtube.com/@your-channel",
    "campaign": "Whop Content Rewards",
    "permission_type": "campaign",
    "proof": "https://whop.com/creator-rewards/your-channel",
    "notes": "20-60s only, credit in the description, never repost a full VOD"
  }
}
```

## Fetching from a link

`run.py clip` takes a local file. `run.py fetch` takes a **link**, downloads it with yt-dlp, and
optionally clips it - but only from a channel you are already allowed to clip.

```powershell
# download only, at 1080p max, metadata saved beside the file
run.py fetch --channel your-channel --url "https://www.youtube.com/watch?v=..."

# download and immediately cut clips into the approval queue
run.py fetch --channel your-channel --url "https://..." --clip
```

**The order of checks is the point.** Nothing is downloaded until all of these pass:

1. **The channel is in `allowed_sources` with `permission_type` and `proof`** - the same gate as
   `clip` and `queue publish`.
2. **The link's metadata is read first** (`yt-dlp --dump-json`, no video bytes), and the uploader
   must match `--channel`. A link to somebody else's video is refused here rather than after a
   2 GB download. Matching is loose on punctuation and case, so `@Your.Channel` and `your_channel`
   are one channel - but a genuinely different uploader is always refused, and the message shows
   whose video it actually is.

   **Add `channel_id` and the match becomes exact.** A display name can be changed, and an
   impostor can copy it; the `UC...` id cannot be. When the allow-list entry records one, `fetch`
   compares `channel_id` exactly and ignores the name entirely. Without it, `fetch` falls back to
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

That exact URL is what the publish check looks for, so a downloaded clip is publishable without
editing anything by hand.

> **On downloading other people's streams:** this is deliberately gated to channels with recorded
> permission. Fetching a random link is how clipping channels get struck - and an official
> clipping campaign usually requires you to use their own download link anyway.

## Later: Instagram / TikTok

`publishers/instagram.py` is a stub on purpose. Reels cannot be published the way Shorts can:

- the account must be a **Business or Creator** account - a personal account cannot publish
  through the API at all - and it must be **linked to a Facebook Page**;
- the app needs **App Review for `instagram_content_publish`**;
- publishing is a two-step container flow, not one upload:
  1. `POST /{ig-user-id}/media` with `media_type=REELS` + `video_url`
  2. `POST /{ig-user-id}/media_publish` with the `creation_id` from step 1
- the video must be reachable over **public HTTPS** (Instagram fetches it; this pipeline only has a
  local file), so hosting is a prerequisite - an S3/Drive link, not localhost;
- there is a per-account posting limit, roughly 25 API-published posts per 24 hours.

For TikTok, `publishers/base.py` is the seam, and Postiz (what the reel uses) is an option if you
would rather run a scheduler than talk to each API yourself.
