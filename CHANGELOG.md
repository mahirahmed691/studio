# Changelog

## 1.38.0 — uses what you actually filmed

- **Framed on the subject.** Wide clips (16:9, 4:3) cut to 9:16 kept only the middle third, so whoever stood to the side was cut off. Each shot now finds its subject (faces first via OpenCV, else where the detail is) and crops there, and pans with it, eased and capped, when it moves. 4:5 / 1:1 already followed the subject; now the 9:16 master does too. `SMART_CROP="on"` (default), `"off"` for the old centre crop.
- **Your clips' own sound.** Shots used to be silent under the music. In a personal edit with no voiceover, studio now listens to each clip and lets up to `NAT_MAX` (2) moments through (a laugh, a splash, a cheer) with the music easing down underneath. Shots at normal speed only (slow-mo audio would drift), never over the hook caption, never two back to back. `NAT_SOUND="auto"` in the edits template (`"off"` for brand ads by default).
- **Speech is kept and subtitled.** When someone talks in a clip (faster-whisper, if installed, any language), the shot's in-point is nudged so the phrase isn't cut mid-word, their voice plays, their words become the captions for that moment, and written captions step aside. `tools/align.py` gained `--language auto` and word confidence; low-confidence words are dropped.
- **The day in order.** Clips now carry when they were filmed (the video's creation date, a photo's EXIF date). With `STORY_ORDER="time"` (edits template), the shots after the opener follow the order things happened, never the same clip twice in a row when another can go between, speed ramps left in place, and nothing moves if any clip can't fill its new slot or a capture time is missing.
- New settings are under Brands → Edit (`SMART_CROP`, `STORY_ORDER`) and Sound (`NAT_SOUND`, `NAT_MAX`). Existing edit spaces pick up `NAT_SOUND` and `STORY_ORDER` automatically.

## 1.37.0 — edits that are ready to post

- **Captions written like a creator's, judged like a post.** Personal edits had the ad pipeline's judge ("ruthless ad editor", brand fit, claim safety against facts an edit doesn't have), which rewarded flat lines that just described the picture. Edits now get their own judge (hook 40%, feeling 25%, specific to the footage 20%, flow 15%) that sees what was filmed, and a caption prompt for a point of view, not narration. The first caption is the hook (3–7 words).
- **A few captions that land, not one per shot.** A captions-only edit gets 2–4 captions (by length), spread across the whole video with the first one up at 0.2 s and clean picture between them. A 3-caption edit is still a full 20-second video, not 8 seconds of back-to-back text. With a voiceover it's a full read as before.
- **Loops cleanly.** An edit ends on the next bar of its music (up to 1.6 s past the last caption) with a hard cut instead of a fade to black, and starts on the first frame with no fade in, so TikTok / Reels loop it seamlessly.
- **A clean cover.** The sharpest, best-exposed frame with no caption on it, not whatever was at 1.0 s.
- **A no-music copy** of every final edit (voice kept if there is one) for adding a trending sound in TikTok or Instagram, where those sounds are licensed. In the video page (**⤓ No music**) and in `posts/vN/tiktok|reels/video-no-music.mp4`.
- **Ready to post.** A final video that Gemini's critic rates 7+/10 overall and 7+ on the hook is marked **✓ ready** (Library card, version tab, video page). If no version of a final personal edit passes, studio cuts one more, once, from the best version's captions with different shots (marked **re-cut**).
- **Post captions for edits** are written for a personal post (their voice, 3–5 hashtags about the place or moment), not with the brand-ad prompt.
- **Final by default for edits.** New video remembers quality per kind: edits start at Final, brand ads keep your last choice.
- Older edit spaces (`my-edits`, `edits-*`) pick up settings added to the edits template since they were made, without touching anything already set.
- Captions keep a short label like "pov:" with its line instead of flashing it up alone.

## 1.36.1

- **Fixed: personal edits got a "product" title card made from their brief.** Edits have no product, so the auto title turned the template's SUBJECT into an opener like "MY OWN FOOTAGE: A PERSONAL" over the first shot. Edits now never get an auto title (the edit template also sets `TITLE_MODE="off"`), and auto titles on brand videos are cut on a whole word instead of mid-word at 32 characters.
- **Library:** the count says what it counts ("6 videos made · 2 runs", since each card is a run of variations); picked and hook-score tiles explain how to fill them instead of showing a bare 0 or –; when a search or brand filter hides only drafts, the empty state says how many and has a **Show drafts** link.
- **Results:** "What studio has learned" lists only brands with votes ("1 vote", "3 votes"), and one line names the brands with none instead of repeating the same sentence for each.
- **New video:** the `./studio render …` command preview is team-only, so customers never see the host's command line.

## 1.36.0

- **Command palette:** ⌘K / Ctrl+K or `/` from anywhere (and a search button in the sidebar and on phones). Jump to any page, any video by its hook, any brand's settings, or run an action: switch theme, toggle the sidebar, make the newest draft final. Fuzzy matching that rewards word starts and runs; ↑↓ ↵, Esc. `?` lists every keyboard shortcut.
- **Loading skeletons** instead of "loading…" and "checking…" text on System and Account.
- **Video page:** the version tabs only appear when a run has more than one video; the facts row (length, cut, music, critic) sits as one tidy line; the draft banner stacks properly on phones; sentence-case labels throughout.

## 1.35.0 — refined terminal

A design-system pass across the dashboard, installed app and sign-in page, on desktop and phone, light and dark.
- **Type:** a clean sans-serif for reading and controls; monospace kept for what it means something for: page titles (with the yellow prompt and cursor), numbers, code, small section labels and the dev footers. Body text up from 13 to 14 px.
- **One token layer:** neutral scales per theme (zinc in dark, stone in light) with better contrast for secondary text, one spacing, radius and shadow scale, yellow for action and focus only.
- **Calmer components:** sentence-case buttons at consistent heights (34 px, 42 px on phones) without the `$` and `[ ]` decoration; pill switches; segmented controls with a raised selected state; inputs with a yellow focus ring; section labels as a small yellow marker plus caps instead of `//` and `##`; neutral disabled buttons.
- **Library cards:** the hook is the card's title (no more doubling the caption burned into the cover), with brand, count and time in a mono line below; a soft lift on hover.
- **Shell:** sidebar in sentence case with a yellow edge on the current page; content up to 1480 px wide; a gentle entrance on each page change (off with reduced motion).
- **Sign-in page:** rebuilt to match, with a light theme that follows the device.

## 1.34.1

- Fixed: a `studio.toml` with a typo was read as empty, silently dropping every setting in it — including your named tunnel, so `serve --tunnel` fell back to a temporary link and your own address showed Cloudflare error 1033. Now `serve` and `doctor` say exactly which line is broken, and the always-on dashboard refuses to swap your address for a random link.

## 1.34.0 — production-ready

**Observability**
- `/healthz` (alive, version, uptime) and `/readyz` (disk, ffmpeg, writable folder, render worker) answer without a login; `/metrics` serves Prometheus text on this Mac, or anywhere with `[metrics] token`.
- Metrics: request count and latency by route template, 5xx, renders by outcome, render duration, time per render stage, queue, disk, memory, tunnel, backup age, rate-limit refusals, requeues, the watchdog's view.
- Every response carries an `X-Request-Id` (Cloudflare's ray id when it came through the tunnel), shown on error messages and logged with each request to `.studio/logs/server.jsonl` (JSON lines, rotating). Unhandled errors log their stack trace.
- Every finished job writes `trace.json` (Chrome trace format): History → **trace**, open in Perfetto.
- `studio watchdog [--install]`: checks this Mac and the public address every minute; after two failures it pushes an alert to the admins' phones and restarts the service once, then sends an all-clear with how long it was out.
- System → **Live service**: readiness, the watchdog, traffic and errors with request IDs, memory, backups and restore tests, the live release and canary.

**Safe releases**
- `studio deploy`: stage (a worktree of the new commit, its smoke tests, a staging dashboard on :7870 that shares your data but never renders or tidies) → canary (the live dashboard forwards admins who opt in at `/canary?on=1`, plus `--percent` of visitors; aborts on >2% errors or lost readiness during `--soak`) → prod (waits for a running render, switches the code, restarts, must be ready on the new version within 90 s and stay under 2% errors for 2 min, or it rolls back automatically and pushes an alert). `--status`, `--rollback`, `--abort`. Restart command configurable for Linux (`[deploy] restart`).

**Security**
- CSP (a safe core enforced; the full policy report-only with violations logged, `[security] csp = "enforce"` to switch), HSTS over HTTPS, a strict referrer policy, Permissions-Policy, COOP/CORP, on every response.
- Per-visitor token-bucket rate limits (sign-in 10/min, uploads 40/min, writes 120/min, reads 600/min); people on this Mac are never limited; 429 with Retry-After.
- Sessions end after 7 days unused (30 days at most); session cookies are Secure behind the tunnel.
- CI: gitleaks across the whole history, pip-audit, bandit (high severity), and health/metrics/CSP checks in the dashboard smoke test. Cache-key hashes are marked non-security.

**Reliability**
- A render interrupted by a restart or crash is queued again (once); a render that writes nothing for 20 minutes (`STUDIO_STALL_MIN`) is stopped and retried (once).
- Renders wait up to 3 minutes for 1 GB of free memory, and run without RIFE and the subject layer when under 2 GB.
- `studio backup --test` restores the newest backup into a scratch folder and loads every account, brand and JSON file; it runs weekly on its own and pushes an alert if a backup won't restore.

See **RUNBOOK.md** for day-to-day operation and incident steps.

## 1.33.0

- **A friendlier History in Activity.** One tidy timeline grouped by day (today · yesterday · earlier this week · older), with All / ✓ done / ✖ failed filters (counted, remembered) and "show more" instead of a hard cap of 15.
  - Each row: a ✓ / ✖ / ■ status, the video's cover (Clappy stands in when there isn't one), the brand and what it was, a draft / final / best tag, and the video's opening line.
  - A dev-style footer: `$ #d65803 · 13 h ago · took 16s · exit 0`.
  - Failures read in plain English with what to do next ("Not enough disk space. Free some up in System → Storage, then retry."), with the raw error still in the footer and the full log one click away.
  - Actions sit beside the row on a wide screen and under it in a narrow column or on a phone.

## 1.32.0

- **Best quality in the dashboard.** New video's Output step has a Quality choice — Draft (fast 540p preview) · Final (1080p, ready to post) · Best (1080p with the slower, most careful encode, same as `--hq`) — with a one-line note on each and the time estimate scaled to match. A draft's page has a **Best quality** button beside Make final (it finals the ★ picked videos when only some are picked), and Activity labels it "best-quality final".

## 1.31.1

- Fixed: **Make final** failed with `argument -c/--captions: invalid choice: 'reveal'` when the draft used a caption look built on the "reveal" style (Story). `-c` and the dashboard now accept every caption mode a brand can have, from one list.

## 1.31.0

- **Meet Clappy**, studio's clapperboard. While a render runs it bobs and claps on the Activity card with a speech bubble that changes with the stage ("Squinting at every frame 🧐", "Snip snip ✂️ cutting on the beat", "Sprinkling film grain ✨"…); it naps when nothing's rendering, and rides along in the Library's live strip.
- The stage path has an emoji for each step and the current one bounces; the progress bar is an animated candy stripe.
- A render finishing while you watch: confetti in the house colours, a "🎉 N videos ready" toast, and a "✨ new" tag on it in History. A failure gets a gentler "😵" and a pointer to its log.
- Animations keep their rhythm across the page's 2.5-second refresh, and everything sits still with "reduce motion" on.

## 1.30.0

- **Renders show their pictures in the terminal.** In a colour terminal a render now draws, from half-block characters: a strip of the footage it's using (★ marks heroes), each video's cut as a filmstrip with timings (and "slo" on slow-mo shots) before its shots render, and a card for every finished video: its cover beside the length, hook score bar, angle, caption look, formats, director fixes and a clickable link to the file. The brand line shows its accent colour, grade, look and captions. When every video has a card, the summary table becomes one "✓ N of N ready" line.
- `STUDIO_PICTURES=0` keeps the coloured text without the pictures; plain mode (pipes, logs, CI, `STUDIO_PLAIN=1`) is unchanged.
- Recording the terminal (`STUDIO_RECORD=out.svg`) now captures full colour.

## 1.29.0

- **Softer, lens-like depth of field.** The old blur switched on abruptly: anything slightly off the subject's depth went almost fully blurred, with a hard 3-pixel seam that read as a halo. Now a zone around the subject stays fully sharp, blur grows smoothly with distance (smoothstep), the seam is feathered at a width that scales with the frame, and the two blur levels overlap instead of stepping. It's also kinder when the depth model misjudges a flat label.
- New setting **`DOF_FALLOFF`** (0 gentle, long roll-off · 0.3 default · 1 abrupt, macro-like) alongside `DOF` (strength), in Brands → Effects or `--set DOF_FALLOFF=0.1` for one render. README: "Tuning the blur".
- Cached effect shots are redone once with the new blur (effects cache version 3).

## 1.28.6

- The script model falls back to another installed size of the same model when the configured one is missing (say you swap `qwen2.5:7b` for `qwen2.5:3b` to save disk): renders keep working, with a one-line warning, and `doctor` and System show which model is really in use. It never switches to a different model family.

## 1.28.5

- `./studio doctor` opens with free disk space: a tick at 5 GB or more, a warning when it's tight, and a failure (with what to run) when there isn't room for a render.

## 1.28.4

- The free-space check before a render now fits the render: a 540p draft needs about 0.5 GB of working space, a full render about 1 GB, and a plan-only run almost nothing (it was 1 GB for everything). The message names the exact free space and suggests a draft when a full render won't fit.
- Fixed: a render refused for low disk still left an empty run folder behind; the check now happens before anything is created.

## 1.28.3

- Fixed: **"Send a test" said "No devices signed up yet"** from the Mac, even with your phone signed up. At the Mac you're the built-in owner, but your phone subscribes under your login; the test now reaches the owner's devices and every admin's (the same people who hear when a render finishes), and says how many it reached.
- Fixed: a browser on the Mac itself that turned notifications on never heard when renders finished; this Mac's devices are now included.
- "Send a test" first re-saves this device's subscription with studio, so a browser that says "on" can't be silently missing on the server (signed up under another account, or dropped by the push service). When there really are none, the message says where to turn them on.

## 1.28.2

- The brand buttons on Library, Results and Brands are now one **brand dropdown** (`> BRAND  All brands ▾`): it stays one line however many brands you have, and on a phone it opens the phone's own picker. Real brands come first; edit folders are grouped under "Edits".
- Fixed: two edit folders could both be labelled "My edits". Yours is still "My edits"; other people's read "Edits · name".

## 1.28.1

- **A proper phone layout** for the dashboard and installed app:
  - Library: the stats are one compact strip; filters sit on a tidy grid (brands, search, then sort · drafts · select); card hooks clamp to two lines and the brand and time stack instead of being cut off.
  - One video: the video fills the width instead of sitting in a phone frame inside your phone; the actions are one swipeable row; "Show in Finder" is hidden on phones.
  - Brands: the settings fold into sections (one open at a time, with a field count), so the page is about a sixth as long; the Save bar sticks under the app bar, and the `.env` key names are hidden.
  - System health rows keep their icon beside the text; long commands and paths wrap instead of widening the page; search fields no longer make iOS zoom in; buttons and cards respond to a press instead of a hover lift.
  - "What studio has learned" says it once when nothing is learned yet, instead of one empty line per brand.
- Fixed: a bold word inside an empty-state message ("…under **Results**.") was drawn as a second heading with its own `$` prompt.

## 1.28.0

- **Captions stay off the product.** A caption look's position is now a starting point: before the captions are drawn, studio maps where the product sits across the whole video (the subject matte when the model is installed, otherwise a quick edge-and-contrast map) and moves the words to the band the product covers least. It keeps the look's own position while that stays mostly clear. A position you choose yourself is never moved; `CAPTION_AUTOPLACE=0` turns it off for a brand. `run.log` records each band's coverage and the decision.
- The call-to-action box uses the same map: of the spots clear of the captions, it takes the one the product covers least (a lower spot at 76% was added, still clear of the app buttons).
- README: an animated hero (three real renders playing on phones), a feature grid, an animated photo → scene before/after, and a pipeline diagram with the learning loop in place of the ASCII art. The scripts that draw them are in `docs/make/` (`docs/make/gifs.sh` rebuilds the GIFs).
- README's Engineering section opens with a terminal card in the dashboard's skin (black, mono, yellow prompt, blinking cursor) with the dev commands highlighted; `docs/make/terminal.py` draws it, and the commands stay copyable below.

## 1.27.1

- Fixed: the call-to-action box sat at a fixed 62% down the frame, right on top of the captions for most caption looks; it now goes to the nearest clear spot inside the safe middle of the frame.
- README rewritten for people meeting studio for the first time: what it does, a screenshot tour (desktop and phone), the photo → scene before/after, how it works, and an eight-step setup guide; the reference follows.

## 1.27.0

- **The editor learns your taste**, per brand: every video now records what kind of edit it is (pace, opener, motion, energy arc, slow-mo, variety, on-script, photos, which cut won). Picking (★), making final, deleting, and the results you log (views and engagement against the brand's typical post) are votes; a small per-brand model, blended with your other brands while one is new, nudges the judge toward what you keep, by at most 1 point of 10, so it steers between good cuts but never rescues a bad one. Captions on Auto switch to the look you clearly keep. Votes survive the Trash emptying. See it on **Results → What studio has learned** or `./studio taste [brand] [--reset]`.
- **Smarter cuts**: the judge rewards a scroll-stopping opener (short and moving) and energy that builds to a peak; a weak first shot is swapped for the strongest moving moment in your footage when the whole cut scores clearly higher; Gemini is told the opener needs movement or a striking close-up.
- **Scenes look more real**: the product is relit from the side the scene's light comes from, with a rim on that side; it casts a real shadow from its own shape, falling away from the light; glossy floors get a faint fading reflection; and a crisp product photo gets the scene's fine noise so it doesn't look pasted on.
- **Captions read better**: each phrase stays up long enough to read (borrowing the silence after it, never overlapping the next), rushed fragments join the next phrase when they fit, and tiny gaps are bridged so captions don't blink.
- **Music fits the arc**: when picking where a track starts, a lift landing about two thirds in (where the video peaks) now counts too.

## 1.26.4

- Fixed: making the same scene twice at once (from the terminal and the dashboard, or a Retry while one was running) failed with "Unable to re-open … for shifting data": both runs wrote the same temporary file. Every run now builds in its own temp file and moves the finished one into place, for scenes, backdrops, subject mattes, previews, SAM 3 searches and music downloads.

## 1.26.3

- Scenes, studio backdrops and subject mattes now say *why* an encode failed instead of "scene encode failed": the Mac ran out of memory (macOS stopped ffmpeg), the disk is full, or ffmpeg's own error.

## 1.26.2

- **Tunnel restarts no longer take the site down for minutes** (Cloudflare error 1033): the dashboard now stops its cloudflared when launchd stops it (it used to linger and keep routing the address to a dashboard that wasn't there), stops any such leftover before starting its own, retries in 3 s and never waits more than 20 s between tries (was up to a minute), and the log says *why* cloudflared stopped instead of just "exit 1".

## 1.26.1

- Clean-up: folders from `./studio scripts` (script drafts, no video by design) were counted as failed renders; they're now treated like plan-only folders (suggested after 14 days). Anything moved by 1.26.0 is in the Trash to restore.
- `./studio setup` showed an 8 GB Mac as "9 GB".

## 1.26.0

- **Streamlined New video**: Look, effects, music, scenes and sound now sit under **More options** (open or closed, remembered), with a one-line summary of anything you've changed; the Render bar stays on screen on desktop as well as phones, and on phones it's one compact line. **Presets**: save the current choices with a name (e.g. "Voir Noir drop") and apply them with one tap. The caption look and caption language are no longer both called "Captions", and the command preview shows everything the render will actually do.
- **Scenes → video**: every finished scene has **Use in a video**, which opens New video with it in the clips; scene jobs in Activity open the Scenes page.
- **One environment for the Mac AI models** (`.venv-ml`): SAM 3 and FastMetal share their tools instead of installing them twice (about 1 GB saved); an old separate environment is removed once the shared one has it. Downloads skip the Hugging Face chunk cache and installers' caches are cleared afterwards; clean-up also suggests clearing pip / uv / Homebrew caches.
- **`./studio setup`**: one list of every optional piece, with what it adds, its size, whether it's installed and whether it fits this Mac; `./studio setup <name>` installs one after checking there's room.
- **Other formats one encode lighter**: 4:5, 1:1 and 16:9 are reframed inside the finishing encode instead of being written to a file first: a little faster and one lossy generation fewer.
- **`./studio backup`**: accounts, settings, brands, presets and music to a folder of your choice (remembered, daily from the dashboard, last 7 kept, readable only by you); `--restore` puts one back.
- Phone library: the four stats fit in one row. Scenes page fields match the rest of the app. Doctor: the local vision model is optional when Gemini is on, and the macOS "objc … implemented in both" warning is gone. First-run sign-up page no longer shows sign-in links; the privacy page no longer says "studio · studio".

## 1.25.0

- **Smart clean-up** (`./studio clean [--dry-run] [--all]`, System → Storage, and automatically every day): failed renders and old plan-only folders go to the Trash; leftover temp folders, cache over a 2 GB cap (oldest first, sparing the last two days) and old previews and job logs are deleted. Suggested only: drafts whose videos have all been made final, uploads 21+ days old that no render still uses, and week-old Trash when the disk is low. Anything touched in the last 6 hours is left alone; anything of yours is restorable from the Trash for 30 days, now with the reason it was moved.
- **Disk guard**: a render cleans up first when the disk is low, and won't start with under 1 GB free instead of failing halfway.

## 1.24.0

- **Busy photos**: name the product ("black cap") and SAM 3 finds it on a cluttered table, then ISNet redraws its edges (SAM 3's own edges when the two disagree). Several matches: the likeliest by confidence, size and position, or the one you tapped. Without SAM 3 the most eye-catching thing is cut out, specks dropped, and a tap keeps just that part. Implausible cut-outs (nothing, or nearly the whole photo) leave the photo as a photo, with the reason. `./studio sam setup | status | test <photo> "<product>"`.
- **Scenes page** in the app (owner only): upload a photo, name the product, check the cut-out (bright with a gold edge), tap to fix it, describe the place, make the scene; finished scenes play and download there.
- `scene --product … --pick x,y`, `render --scene-product …`, `SCENE_PRODUCT` in brands (remembered in plans), and a product field in New video's Scenes section.

## 1.23.0

- **Scenes**: a photo becomes a moving shot. The product or person is cut out and composited into a background scene, in layers: the plate, a slow camera push with depth of field, a contact shadow, the subject colour-matched (keeping its real colours) and pushed in faster than the background for parallax, then light wrap on its edges. The film look, grain, captions, music and sound go over everything as usual.
- **Backgrounds from a prompt, locally**: FastMetal (FastVideo's Mac builds of Wan) — the 1.3B model for 8 GB Macs, the 5B at 720p for 16 GB+ — in its own environment (`./studio generate setup`, `generate test`, `generate status`). Before generating, studio unloads Ollama and checks free memory; when there isn't enough, or the model fails, it says why and uses a **studio backdrop** in the brand colour instead. Plate prompts are written by the AI to keep the middle of the frame empty for the subject.
- `./studio scene <photo> -p "…"`, `render --scenes [--scene-prompt …] [--scene-plate clip]`, and a **Scenes** switch on New video (owner only). Plans remember the scene settings, so re-cuts rebuild the same scenes from the cache. Scenes are never set aside as weak footage or flagged as "soft focus" for their deliberately soft background, and are marked `"generated"` in plans.
- Fixed: `--caption-look behind` was missing from the command line's choices.

## 1.22.0

- **Subject layer**: an open model (ISNet, Apache-2.0; U²-Net portable for drafts) cuts the person or product out of every frame on your Mac, no cloud and no cost. `./install.sh --vfx` downloads it (~185 MB). It runs about 8 times per second of video, interpolates between those runs, never blends across a cut, smooths edge flicker, and is cached per edit, so re-captions and other formats reuse it.
- **Behind**, a new caption look: huge words tucked behind the subject, magazine-cover style. Where the subject would hide too much of the words, they come in front for that moment (with short flips smoothed out), so they stay readable. Auto picks it for fashion brands once the model is in; Gemini can pick it for any video with one clear subject. Without the model the look isn't offered.
- **Smart crops**: 4:5 and 1:1 versions follow where the subject sits, unless the brand sets `CROP_FOCUS`.
- `SUBJECT_LAYER=auto|off`; `./studio doctor` shows the subject models.

## 1.21.0

- **Free music library** (Music → Free library, `MUSIC_SOURCE=library`): real tracks from Openverse (Jamendo, Freesound, Wikimedia Commons), no key needed. Only licences that allow ads without binding your video: CC0, CC BY and public domain (CC BY-SA and non-commercial are left out). Picked for the mood (warm/bright/dark, energetic for hype edits), long enough for the video, downloaded once and cached, then played from its best section and cut on its beats.
- **Fallback chain for Original score**: Lyria → the free library → studio's music bed, each step saying why it moved on, so a video never ends up without music because of a quota or plan limit.
- CC BY tracks' credit (title, artist, licence) is added to the TikTok/Instagram captions automatically; the run page shows the track (hover for the credit).

## 1.20.0

- **Real music** (New video → Music, or `MUSIC_SOURCE` in a brand): **Auto** (as before), **Original score**, **My track** or **None**.
- **My track**: upload songs to your track library (or, for customers, pick one from their Google Drive / upload it there). Studio plays the song's **best section**: the busiest stretch, preferring where something arrives (a drop, a chorus), starting on a beat, faded in and out, and cuts the video to its beats. "From the start" plays it from the top instead. Customers' songs are fetched with their footage and deleted with it.
- **Original score**: Gemini writes a composing brief from the actual cut (genre, instruments, BPM, key, where it builds and peaks, a clean ending at the exact length; instrumental under a voiceover) and Google's **Lyria** composes it: the 30-second clip model for short videos, the full-song model beyond that. Cached, so re-cuts and Make final reuse the same track. If it can't (no Gemini key, or Google's plan doesn't include music), the render uses the music bed and says why. Off for customers unless `./studio ai customers on`.
- `MUSIC_START=auto|start`; `./studio render … --set MUSIC=song.mp3 --set MUSIC_SOURCE=track`.

## 1.19.0

- **Caption looks**, whole caption designs made for a kind of content and feel: **Editorial** (soft serif: food, luxury, beauty), **Pop** (big bold words: drops, fitness, fashion ads), **Karaoke** (each word lights up: voiceovers), **Boxed** (text on a solid box: tips, prices, busy footage), **Cinematic** (thin, wide-spaced capitals: moody, premium), **Story** (words appear one by one: vlogs, personal edits), **Impact** (one or two huge words: hype, sport).
- **Picked per video** (`CAPTION_LOOK=auto`, the default for new brands and edits): Gemini reads the script, footage and vibe and picks the look and the 1-2 words per line worth emphasising (rules when Gemini is off: food → Editorial, a person talking → Karaoke, hype edit → Impact…). A brand's own caption font and colours are kept. Brands that already set `CAPTION_MODE` keep their captions exactly as before (`CAPTION_LOOK=brand`) until you choose otherwise.
- **Emphasis**: the words that matter show in the highlight colour, in every look.
- New in the caption renderer: a **box** style and a word-by-word **reveal** mode that builds in place.
- **Caption editor** (a Captions tab on every video): switch the look with a live preview over the playing video, edit the wording, tap words to emphasise them, set position and size, then **Apply**, which makes a new version from the saved plan (every shot comes from the cache, so it's quick). Same word count keeps the timing; reworded lines are re-timed within their line.
- New video: a **Captions** choice (Auto or any look, or off) replaces the old caption modes; Just-an-edit vibes pick looks (Hype → Impact, Cinematic → Cinematic, Chill/Nostalgic → Story).
- `./studio render … --caption-look <look|auto|brand>`.

## 1.18.0

- **Gemini edits, studio judges.** With Gemini on, it cuts every video twice (a *story* cut that follows the words and an *energy* cut that chases the strongest visuals): clip, exact in-point and treatment (normal, slow-mo, speed ramp) per shot. Studio's own judge scores those against its own cut on what it can measure (picture quality inside each chosen window, use of each clip's best moment, repeats, back-to-back clips, reused seconds, problem footage, the opening shot counted 1.6x, fit to the line) and renders the winner. Gemini's in-points are clamped safely inside each clip.
- **Gemini watches the finished cut** like a creative director: a score, a hook score, notes and up to three shot swaps. Each swap is kept only if studio's judge doesn't score the edit lower, then the director re-cuts. With Gemini on it replaces the per-frame local vision check, saving calls.
- The run page shows which cut won (hover for the scoreboard) and Gemini's rating (hover for its notes).

## 1.17.1

- Gemini busy (503 "high demand") no longer stops anything: setup tries the newest Flash models in order and keeps the first that answers, saving the others as backups; renders wait a moment and retry, then use a backup, and only then the local model. A real error (a bad key) isn't retried on every model.

## 1.17.0

- **Gemini as studio's AI** (`./studio ai setup`: a free key from aistudio.google.com; it picks the newest Flash model your key can use). It **watches every clip** through a tiny 360p, 1 frame-a-second copy with the sound: a one-line description, a 1-10 rating, problems (shaky, blurry, dark, nothing happens) and the best moment. Clips it rates 3 or below are set aside (never heroes, never below 6 clips), ratings blend with the measured score, and the editor strongly prefers each clip's best moment. Results are cached per clip.
- Scripts, Just-an-edit captions, the hook tournament, edit plans, the director's review and brand-from-website use Gemini too. Anything that fails (the free tier's per-minute limit, offline) falls back to the local model; the render says so once. Each render ends with Gemini's call and token count.
- **Customers' renders stay on the local model** (Google may use free-tier data to improve its products). `./studio ai customers on` changes that, with a warning; the privacy page's AI section follows the setting.

## 1.16.1

- No more "MallocStackLogging: can't turn off malloc stack logging" lines on macOS: studio doesn't pass that stray debug setting on to ffmpeg, renders or cloudflared.

## 1.16.0

- **Just an edit:** New video now asks **Brand ad** or **Just an edit**. An edit needs no brand: each account gets its own "My edits" space automatically (customers each their own, private). It keeps captions, music, the look, effects and sound design, and drops the logo, call to action, intro and end card.
- **Vibes:** Chill, Hype, Cinematic, Nostalgic set the grade, music mood, how hard cuts hit the beat, caption style and sound level. Length 15/20/30/60 s. **Voiceover** is off by default (captions + music); tick it to have the captions read out.
- Captions for edits are written like people caption their own videos, from what's actually in the clips: first person, casual, no selling, no invented places or names. Or write your own.
- `./studio render … --set KEY=VALUE` changes one setting for one render (repeatable).
- New customers land on New video (Just an edit) instead of being sent to brand setup; brand setup has a "Not a brand? Just edit your own clips" link.

## 1.15.3

- Fix: Brands showed "not found: 'undefined'" for an account with no brand yet (a new customer). It now says there's no brand yet with a Set up my brand button, and new customers are taken to brand setup once, wherever they land first.

## 1.15.2

- `./studio users add <name> --customer [--email you@x] [--free]` makes a customer account from the Mac, to try the customer experience (Drive, paywall) without opening sign-up.

## 1.15.1

- Google client IDs pasted with `https://` (or quotes, or a trailing slash) are cleaned up, including ones already saved; the project number keeps only its digits.

## 1.15.0

- **Customers' own Google Drive:** customers connect their Drive (Google's sign-in, `drive.file` only: studio sees just the files they choose and the ones it makes) and choose footage from it with Google's picker, or upload from their phone straight into "studio/uploads" in their Drive. Footage never goes through, or sits on, this Mac until a render starts.
- When a customer's render runs, this Mac downloads just the chosen clips, renders, then deletes them. Finished (non-draft) videos are uploaded to "studio/<Brand> <date>" in their Drive and each full-size file here is swapped for its 720p preview, so the library, Watch and client links still work. Share streams the full-quality file from their Drive without saving it; Download becomes "Open in Drive". Make final and re-cuts fetch the clips again. If delivery fails, the run page has "Try again".
- Customers can no longer upload to this Mac at all. Team accounts work as before.
- `./studio google setup` walks you through the Google Cloud setup and saves the keys; `./studio google` shows status. A public `/privacy` page (company and contact from `[site]` in studio.toml) covers what Google asks for, including the Limited Use statement.
- Customers never see paths on this Mac or Drive ids in job details.

## 1.14.2

- Watch fills the whole phone screen (edge to edge, like Reels/TikTok) instead of letterboxing 9:16 on taller screens; wider screens still fit the whole frame. No more strip of page under Safari's toolbar.

## 1.14.1

- **Watch is much faster:** it plays light 720p copies (about 2 Mbps, made in the background with the Mac's hardware encoder after each render, and for older videos the first time they're watched) instead of the 1080p finals, which were more than a home connection uploads. Share and Download still send the full-quality original.
- Only the video you're on and its neighbours load; the rest download nothing until you get there. It no longer downloads a whole file in the background to speed up Share, which was fighting playback.
- The feed loads in one request, with a still frame showing straight away.

## 1.14.0

- **Installable app:** add studio to your Home Screen (iPhone: Share → Add to Home Screen; Android/Chrome: Install). It opens full screen with its own icon, and shows a friendly "can't reach your studio" page when the Mac is asleep or you're offline. Nothing private is cached on the phone.
- **Share to your apps:** a Share button on every video sends the file itself through the phone's share sheet (Instagram, TikTok, WhatsApp, Save to Photos…). The swipe feed gets the file ready while you watch, so Share opens straight away.
- **Watch:** a full-screen vertical feed (▶ Watch in the Library or on a run): swipe up for the next video, tap to pause, and pick, share, make final, open or delete from the side. Sound toggles for the whole feed.
- **Notifications:** turn them on in Account; you get "Honey: 3 videos ready" (tap to watch them) or "render failed". They go to whoever started the render (your own and CLI/inbox renders: the admins). The push is an empty, signed wake-up (VAPID ES256, no extra packages); the phone then asks studio, with its own sign-in, what happened, so no video details pass through Apple's or Google's servers. Only real push services are ever contacted, and dead subscriptions are dropped.

## 1.13.3

- `./studio billing setup` warns when it ran with a live key, and its next steps match the mode. Re-running setup removes the previous webhook even when switching between test and live.

## 1.13.2

- `./studio billing setup` says what was wrong with a pasted key (nothing pasted, the publishable key, or something else) and ignores stray spaces and quotes.

## 1.13.1

- `./studio signup test` says which step failed (connecting, encryption, signing in, sending) and what to try, and refuses early when no email password is saved.

## 1.13.0

- **Public sign-up** (off by default): `/signup` with a Cloudflare Turnstile bot check and a 6-digit emailed code (15 min, 5 tries, rate-limited per address and email). Passwords are hashed before a sign-up is even pending. "Forgot password" works the same way. Neither tells anyone whether an email has an account. Customers can sign in with their email. `./studio signup setup | test | on | off`.
- **Customer workspaces:** customers see only their own brands, renders, uploads, jobs, shares and trash; everything else is a 404. They can't give a folder path, point brand settings at files outside their own assets (fonts: system fonts only), change models or the post folder, reach System, storage, updates or Finder, or use the site scanner on anything but the public internet (every redirect is checked too). Their uploads live in `.studio/customers/<name>/` with a 5 GB cap (`[signup] upload_gb`). Renders are capped at 3 videos, one job at a time, and queue behind yours. Customers' brands are hidden from non-admin team accounts.
- **Paywall:** a free trial (2 renders, `--trial`), then a monthly Stripe subscription through Checkout; **Manage billing** opens Stripe's customer portal. `./studio billing setup --price 9.99` checks the key, makes the price and the webhook. Webhooks are verified by signature and timestamp and de-duplicated. Admins can make any customer free (Accounts switch, or `./studio users free <name>`).
- **Phone layout:** a proper bottom tab bar (Library, Activity, a raised **New** button, Brands, More), a slim top bar with a live "rendering" pill and your account, and a **More** sheet (Results, Account & plan, System, theme, sign out) you can drag down to close. Bigger tap targets, 16 px inputs (no iOS zoom), two-column option grids, a sticky Render button, and the bar steps aside while you type.
- **Account page** for everyone (plan, password, sign out). Customers see their plan on New video and get a paywall sheet instead of an error.
- Fix: elements with `hidden` that CSS was still showing (an empty chip next to Render, an empty "reuse an earlier upload").

## 1.12.2

- The always-on log now records the tunnel's health: `tunnel connected via Cloudflare lhr13` for each connection, and cloudflared errors (the same error at most once a minute).
- `./studio tunnel` shows a **last seen** line with the newest of those, so you can tell at a glance if the tunnel is up.

## 1.12.1

- Fix: `./studio tunnel setup` crashed on a Cloudflare account with no tunnels yet (cloudflared prints `null`, not `[]`).

## 1.12.0

- **Your own address:** `./studio tunnel setup studio.yourdomain.co.uk` signs in to Cloudflare, creates (or reuses) a tunnel, points the hostname at it and saves it. After that, `./studio serve --tunnel` uses it automatically (the named tunnel is pointed straight at the dashboard, so there's no config.yml), and invite links default to it.
- **Always on:** `./studio serve --tunnel --install` runs the dashboard as a launchd login item. It starts at login, is kept alive (restarted whenever it stops), runs under `caffeinate -is` so a plugged-in Mac doesn't sleep, and runs at normal priority so renders aren't throttled. `--uninstall` removes it.
- **The tunnel heals itself:** if cloudflared exits (network change, sleep, Cloudflare hiccup), the dashboard restarts it after 5 s, backing off to 60 s while it keeps failing.
- `./studio update` restarts the always-on dashboard on the new version, unless a render is running (then it says how to restart it afterwards).

## 1.11.0

- **Client share links with comments:** **share with client** on any video copies a link the client can open with no account. It shows only that video, and they leave comments pinned to the moment they paused ("0:07: swap this shot"). The video's **Comments** tab shows them with the unresolved count: tap a time to jump there, reply (the client sees replies), mark them **done ✓**, or turn a link off. Links last 30 days, only their hash is stored, and they stop working when turned off, when they expire, or when the video is deleted. Client comments are capped per day.
- **Before / after:** a slider on every video, with your original clip on the left and the same moment of the finished video on the right (grade, effects, captions), cropped the same. It opens on the hero shot and has a chip per shot.
- **Live progress with pictures:** each shot appears in a filmstrip in Activity as it finishes, and the library's live strip shows the latest frame. The progress percentage ignores these, so it stays accurate.

## 1.10.0

- **Brand from your website:** paste a website and studio sets the brand up. It reads the home and about pages, Shopify's and WooCommerce's public product lists, JSON-LD and the site's CSS, then fills in the logo (downloaded as a PNG), brand colour (caption highlight and accent), fonts (used when installed on the Mac), products and prices, voice, audience, tagline, call to action, video angles, hashtags and a niche-matched look (a pack look when one is installed). The local model writes from the site's text only, and **every claim is checked against the site and dropped if it isn't there**, so scripts can't promise awards or origins the brand never stated. Without Ollama, the logo, colours and fonts still come through. `./studio init my-cafe --from-site https://…`, or in the dashboard.
- **First-run guide:** a new dashboard opens at "Set up your brand" (step 1: paste your website; see the logo, colours, voice and the claims scripts may use) and hands over to New video (step 2: add clips) with the new brand, one video and draft already chosen. Brands → **+ new brand** opens it any time.
- Fixes: a `studio.toml` with only `[storage]` or `[render]` no longer hides `config.toml`'s Ollama settings. Turning cloud storage off leaves no empty section behind. Brand-file comments keep a space after long values. `/api/brands/new` is no longer caught by the brand-save route.

## 1.9.0

- **Accounts, and the dashboard on your phone:** `./studio serve --lan` opens the dashboard to your home Wi-Fi or Tailscale, and every page, video and API call then needs a sign-in. `./studio users add|list|passwd|remove|admin` manages accounts. Admins can also add people, reset passwords and remove accounts in System → Accounts, and anyone can change their own password or sign out everywhere. The first account can be created on the sign-in page, but only from the studio Mac itself and only while no account exists. Members can't manage accounts or update studio.
- **Security:** passwords are stored as scrypt hashes, never as text. Session tokens are stored only as a SHA-256 (the files are mode 600). Cookies are HttpOnly and SameSite=Lax, and expire after 30 days. Writes still need the X-Studio header, so other sites can't make requests as you. Five wrong passwords in 15 minutes lock that address out for 15 minutes. The lock is per address, so nobody can lock you out of your own account. A new password, or a removed account, signs those sessions out at once. Pages can't be framed. `serve` without `--lan` is unchanged: this Mac only, no sign-in (`--login` adds one anyway).
- **Cloud storage for uploads:** System → Cloud storage (or `./studio storage setup`) finds the Google Drive, iCloud Drive, Dropbox, OneDrive and Box folders on the Mac. Pick one, and uploads go into `studio-uploads` there, one folder per upload named by date and who sent it, and sync to the cloud. If the cloud app isn't running, uploads stop with a clear message instead of writing a folder that never syncs. Only admins can change it. It's saved in `studio.toml` `[storage]`, and `./studio storage off` keeps uploads on the Mac.
- **Uploading from a phone:** the upload box was drag-and-drop only, which phones can't do. Tapping it now opens the photo library. The New video page shows where uploads go and lets you reuse an earlier upload.
- **Invite links:** admins create a one-time link (System → Accounts → create invite link, or `./studio users invite --url <your link>`). The person opens it, chooses their own username and password, and is signed straight in. Links work once, expire after 48 h, can be revoked, and are stored only as a hash. Guessing invite links counts towards the same lockout as wrong passwords. A taken username or weak password doesn't use up the invite.
- **Live link:** `./studio serve --tunnel` starts a free Cloudflare quick tunnel and prints (and copies) an `https://…trycloudflare.com` link that works anywhere. `--tunnel <name>` uses your own named tunnel, for a fixed address on your domain. Sign-in is always required, and it won't start without an account. Behind a tunnel, lockouts use the real visitor address (only trusted from a local tunnel), so someone on the internet guessing passwords can't lock you out. Requests relayed by a tunnel can never create the first account.
- **Phone layout:** a bottom tab bar, two-column library, and no sideways scrolling on any page.

## 1.8.0

Ready for the public: open source (MIT) with paid extras.

- **`./studio init <brand>`** makes a brand file from `brands/example.env` (a documented, generic example brand), or from a kit in an extras pack (`--kit`). `-s` sets what you sell.
- **Extras packs:** `./studio extras install pack.zip` adds film looks, brand kits, sound effects, music and LUTs. Packs are data only: code and anything else that isn't data is never installed, paths can't escape the pack folder, and a bad look file is skipped, never fatal. Pack looks work as `GRADE`, show in `./studio looks` and in the dashboard, and pack sound effects join yours. There's a free Starter Pack (`examples/extras/starter-pack`, `make sample-pack`) that documents the format for anyone making packs. The System page lists installed packs.
- **Licensing:** MIT `LICENSE`. `THIRD_PARTY.md` lists every tool and model with its licence and whether it can be used commercially. The default vision model is now **Qwen3-VL 4B** (Apache 2.0, fits 8 GB), because Qwen2.5-VL 3B is research-only. Thinking text from Qwen3 models is stripped.
- **`make public DEST=<clone of the public repo>`** exports a clean snapshot (no private brand files from `.publicignore`, no history, with a secret scan) and commits it there for you to review and push.
- **Packs can teach studio new sounds:** `pack.json` can declare `sfx_tags` (e.g. `sizzle` → fry, grill, pan), so a pack's `sizzle-1.wav` plays on frying shots. Built-in tags can be added to, never redefined.
- `make packs` builds the paid packs kept in the private `packs/` folder (left out by `make public`) into `dist/`.
- **Look preview with many looks:** `./studio looks … --pack <pack>` or `--looks a,b,c` to compare a chosen set. With many looks installed, it shows fewer frames and wraps into labelled rows of 8.
- Paid packs (private `packs/`): Food & Drink, Fashion & Streetwear, Beauty & Skincare, Fitness & Wellness. Each has 6 looks, 4 kits and 21–27 synthesised, levelled sounds. A test makes sure no pack's trigger words fire on ordinary shots ("fast" in breakfast, "pan" in pancake).
- README quick start for new users; documented commands use `my-brand`.

## 1.7.0

Picture quality: the grade, colour pipeline and finishing now look like a colourist touched them.

- **Film look engine:** `GRADE` can be `golden`, `luxe`, `print`, `noir` or `natural`. Each is a real 3D LUT built on the fly (33-point, tetrahedral, 16-bit): highlights roll off instead of clipping, there is print-film saturation, honey and amber tones get richer, and there's a split tone and a gentle matte. It is applied last, so light leaks and glow are graded too, while titles and captions keep their true brand colours. `GRADE_STRENGTH` sets 0 to 1. The `LOOK` presets now use it: golden→golden, clean-luxe→luxe, film→print, noir→noir.
- **Colour that matches on every screen:** Rec.709 matrices and tags are applied end to end (shots, effects, slow-mo, formats, intro/outro, overlays, final). Before this, phones could show a slightly different tint and contrast than the preview.
- **iPhone HDR clips:** HLG and PQ footage is tone-mapped to SDR instead of coming out washed-out and grey.
- **Shot matching, part 2:** besides white balance, every clip's black point, midtones and highlights are pulled toward the hero clip (at most 10% per point, and skipped when a clip already matches). Mixed iPhone footage now cuts together as if it came from one shoot. The run log shows how many clips were adjusted.
- **Organic film grain:** grain is generated at a lower resolution and softened so it clumps like real film. It's overlay-blended, so it sits in the midtones and leaves blacks and whites clean. Digital noise used to put the same speckle everywhere. `GRAIN_SIZE` runs from 1 (fine) to 2.5 (16 mm). The film and noir looks use coarser grain.
- **Scripts that sound spoken, not like notes:** a new `VOICE_STYLE` setting. `natural` is the default and writes the way the founder would talk to a friend: full sentences, contractions, I/we/you. `story` is a first-person mini story, and `punchy` is the old short ad lines. A measured check catches note-form (fragment lines, adjective lists, "This is…" lines, nobody talking, very short average sentences) and asks the model for one rewrite, which is kept only if it measurably sounds more spoken and still fits the time. The hook tournament also penalises note-form and shows the reason.
- **Captions break where you'd pause:** on-screen phrases no longer end on "a", "the", "with" or "to", and they prefer starting a new line on "and", "because" or "with".
- **Look preview:** `./studio looks <brand> <clips>` takes your best clips through every look and puts them side by side in one image, prepared and graded exactly like a render (tone-mapping, shot matching, the same LUTs), in seconds. `--strength 0.6` previews subtler looks. Your current grade is outlined.
- **Hardware encoding on Apple Silicon:** shots, effects, slow-mo, intro/outro, reframes and drafts now use the M1's VideoToolbox encoder. It's several times faster and uses almost no CPU or RAM, which matters on an 8 GB Mac. Bitrates are high enough that nothing is lost before the next step re-encodes the file. Finals stay on tuned x264 unless `studio.toml` has `[render] encoder = "hardware"`; `"software"` turns hardware encoding off. It's detected with a test encode and falls back to x264 automatically, and `doctor` shows which encoder is in use.
- **Two-pass loudness:** every finished file, in every format, is measured and corrected to `LOUDNESS` (−14 LUFS) with one linear gain on the audio only; the picture is copied, not re-encoded. True peak stays at −1.5 dBTP or below, and if a big boost would clip, the level is trimmed rather than shipping distortion. The run output shows the result (e.g. `-14.0 LUFS / -1.5 dBTP`).
- **Voiceovers are cached:** the same words in the same voice, speed and pacing are never synthesised twice. Draft → final, or changing a caption, look or edit, reuses the read. Aligning your own voiceover is cached the same way. In testing, a repeat draft went from 86 s to 48 s.
- **Dead air:** in your own voiceover, pauses longer than `DEAD_AIR` (0.6 s by default) are shortened to 0.3 s, and silence at the start and end is trimmed. This happens before anything is timed against the audio, so captions and cuts follow the tightened read. Your original file is never touched. `DEAD_AIR=0` turns it off.
- **Runtime estimates:** `render` and the New video page show how long a render will take, worked out from your own recent runs (same brand and draft/final first).
- **Delete, with undo:** delete a whole run (from its card or its page) or a single video (the video page, or the Delete key). A selection mode lets you delete several at once. Nothing is removed straight away: deletes go to studio's trash (`.studio/trash`), every delete has an Undo, and System → Trash lets you restore items or delete them for good. The trash empties itself after 30 days. Deleting a single video takes everything that belongs to it (formats, cover, post pack, plan, voice, script) and leaves the rest of the run alone; deleting the last video deletes the run. Deletes are refused while a render or final is using that run.
- **Library:** sort by newest, oldest, best hook or picked first. Your brand filter, drafts toggle and sort are remembered.
- **Dashboard restyle:** black and signal yellow, monospace throughout, square edges, `>` prompts and a blinking cursor on headings, `// section` labels, bracketed tags, striped progress bars and a dot-grid background. Light mode keeps the same style on off-white.
- **Detail:** clarity plus contrast-adaptive sharpening on finals (`DETAIL` 0 to 1). Dark clips get auto denoise (`DENOISE=auto|on|off`).
- **Beat hits:** on the music's punch beats you get a light flash, a chroma split and a micro-shake (`BEAT_FX` 0 to 1; 0 turns it off).
- **Title glint:** a light sweep across the title once it lands (`TITLE_GLINT=0` turns it off).
- **Encoder:** High profile, psycho-visual adaptive quantisation and lighter deblocking, so gradients (honey, skin, skies) band less and texture holds after Instagram re-encodes.
- **Fix:** the dashboard no longer dies when the browser stops a video download (1.6.x).

## 1.6.0

- **Match cuts:** each shot's in-point slides (up to `MATCH_SHIFT` s from the quality pick) so the subject sits where the last shot left it, keeps moving the same way and has a similar shape. Pour flows into drip, drip into spoon. A small frame-by-frame read of every clip (subject position, motion, edges) is cached. Ramps, photos and saved plans are left as they are. The dashboard's Shots tab shows a flow score for each cut. `MATCH_CUTS=0` turns it off.
- **Ready-to-post packs:** every final gets `posts/vN/` with a folder per platform: TikTok, Reels, Shorts, plus the Instagram feed (4:5) and YouTube (16:9) when rendered. Each has the right file (hard-linked, so no extra disk), a caption written for that platform (TikTok hooks in the first 80 characters, Instagram in the first 125, a Shorts title under 40), specific hashtags (generic ones like #fyp are dropped, brand `HASHTAGS` are added), the cover, and a 3:4 grid cover for Reels. There's also a `POSTING.md`.
- **Post from your phone:** `POST_DIR` (or `--post-dir`) copies each pack there, for example a Google Drive folder. The dashboard has a Post tab with copy buttons and downloads. `PACKS=final|always|off`.
- **8 GB Macs:** before the picture work, Ollama is asked to unload its models (about 5 GB back), and effects run on at most 3 threads, so nothing swaps.

## 1.5.0

Cinematic effects, the local version of what makes Runway edits feel shot rather than cut. Install with `./install.sh --vfx` (about 150 MB). Every effect is a setting with a strength, and the dashboard has them under Brands → Effects.

- **Depth camera moves:** Depth Anything V2 Small (ONNX, Apache-2.0) estimates depth per shot. Shots then get a dolly-in, dolly-out, orbit or crane with real parallax (near things move more than far ones), replacing the flat push-in. Depth is smoothed so edges don't ripple. Moves never run on guessed depth.
- **Depth of field and rack focus:** the background falls off focus by depth, and hero and slow-mo shots pull focus from background to subject, with a touch of lens breathing.
- **Relight:** a warm key light on the subject, with the background eased down.
- **Lens character:** chromatic fringing towards the edges, an anamorphic streak flare on highlights in the brand accent colour, and gate weave.
- **Transitions:** up to `TRANSITION_MAX` whip-pan and zoom-through cuts, spread across the video and kept clear of the hook title and the last cut.
- **AI slow-mo:** RIFE frame interpolation creates real in-between frames before speed ramps and slow-mo. It falls back to ffmpeg when RIFE isn't installed.
- **Look presets:** `LOOK` = `golden`, `clean-luxe`, `noir` or `film` sets grade, glow, lens and light together. The brand file can still override any part. Also available as `--look`, and in the dashboard.
- **Flags and checks:** `--vfx auto|on|off`. Doctor and the dashboard's System page report the depth model and RIFE.
- **Caching:** processed shots and depth maps are cached, so re-renders are instant. Frames are processed in parallel. A VFX failure on one shot falls back to the plain shot.

## 1.4.0

The dashboard: `./studio serve` opens a local web app at http://127.0.0.1:7860.

- **Library:** a gallery of every run, with covers, hook scores, formats, Arabic and picked badges. It has brand filters, hook search and a live strip for whatever is rendering.
- **Run page:** a phone player with format switching, per-variation tabs, script with Arabic, a copy-caption button and pick-to-post.
- **New video:** brand, clips (a folder path or drag-and-drop upload), your own script(s) or the hook tournament, variations, draft, formats, caption language and style, and sound level. It shows the equivalent CLI command.
- **Activity:** a one-at-a-time render queue with live progress (per-stage events from the renderer, an ETA, the log tail). You can stop, retry and see the history, alongside the drop-folder inbox status, its log, and disk and service status.
- **Shot editor:** swap clips, set in-points and toggle ramps or slow-mo per shot, then re-cut as a new run (the original is kept).
- **Results loop:** log views, likes, saves, shares, comments and orders per post. Insights break results down by angle, hook score, caption style, platform, format and language. The best openings are fed to the script writer.
- **Brands:** a form editor for every setting, with defaults, hints, colour pickers and validation before writing. Comments in the `.env` survive, and one click commits the file to git.
- **System:** health checks (ffmpeg, Ollama and models, voice, Arabic, disk), the full doctor, and update or rollback buttons.
- **Look and layout:** dark and light themes plus "match my Mac", and a collapsible sidebar (`[`). Keyboard shortcuts: N, L, A, R, B, S.
- **Security:** binds to localhost only, rejects foreign Host headers, requires an `X-Studio` header for writes, guards paths on every file route, and keeps 2 GB of disk free on upload.
- The Library also shows runs from other folders: `studio.toml [library] extra` or `serve --library`. `install.sh --from` sets this up for your old MoneyPrinterTurbo renders. Runs made before manifests existed appear too, with a generated poster, and one broken folder can't blank the library.
- Renders now write stage events (`STUDIO_PROGRESS_FILE`) that the dashboard reads for progress.

## 1.3.0

The first release from git, the same code as the v13 zip plus repo tooling.

- **Every format from one render:** `--formats all` adds 4:5, 1:1 and 16:9. Each is reframed, its text is laid out natively and its captions sit in that platform's safe zone. The review page has format pills.
- **Arabic captions:** `--lang en+ar` (Arabic under the English) or `--lang ar`. The local model translates each line (cached), with a brand glossary and hand edits via `arabic-vN.txt`. Shaping works with or without libraqm.
- **Sound design level:** `--sfx off|subtle|balanced|full`. The new default is `balanced` (fewer cues than before; `full` matches 1.2).
- **Hook tournament:** writes `HOOK_CANDIDATES` scripts, judges them on a rubric plus measured penalties and keeps the best `-n`, each opening differently. It saves `tournament.json`.
- **Drop-folder automation:** `studio watch` renders folders dropped into an inbox. It can run at login (launchd) and has crash recovery, a disk guard, `watch.log` and `status.json`.
- **Repo:**
  - `pyproject.toml` and `install.sh`, with migration from a MoneyPrinterTurbo install
  - `studio update` with checks and automatic rollback
  - CI on macOS and Linux, a tagged release workflow, Dependabot
  - `studio.toml` for Ollama settings (MoneyPrinterTurbo's `config.toml` is still read)
- Removed `make-video-legacy.sh`, which depended on MoneyPrinterTurbo.
- 9:16 captions sit slightly higher to clear TikTok and Reels buttons; `SAFE_ZONES="0"` restores the old position.

## 1.2 and earlier (zips v1–v12)

- **Script templates and a smarter script writer:** footage-aware scripts, a coverage check, a target length and a cliché filter.
- **The edit:** clean, cinematic hard cuts, smart clip picking, vision-based shot matching, beat-synced cuts, eased speed ramps, smooth slow-mo and stabilisation.
- **Kokoro voice and captions:** the Kokoro voice, caption modes (min/clean/karaoke/bold/max), typography and animated titles and labels.
- **Sound and picture:**
  - procedural sound design and a music bed
  - ducking, with loudness normalised to −14 LUFS
  - colour matching, glow, light leaks and beat punches
- **Branding:** logo intro, end card and CTA.
- **Planning and review:** an AI director review pass, editable shot plans, a polished review page and a Rich CLI.
