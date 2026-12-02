<div align="center">

<img src="docs/images/hero.gif" width="880" alt="Three brand videos made by studio, playing on phones">

### Product photos in. Scroll-stopping brand videos out.

Studio writes the script, picks the shots, cuts to the beat, drops your product into a lit scene,<br>
captions every word, scores it with music, and learns which edits you actually keep. **All on your own Mac.**

![version](https://img.shields.io/badge/version-1.36-f5c400?style=flat-square)
![tests](https://img.shields.io/badge/tests-322%20passing-2ea44f?style=flat-square)
![platform](https://img.shields.io/badge/macOS-Apple%20Silicon%20·%208%20GB%20is%20enough-111?style=flat-square)
![cost](https://img.shields.io/badge/running%20cost-£0-111?style=flat-square)
![licence](https://img.shields.io/badge/licence-MIT-111?style=flat-square)

[**Set it up in 10 minutes →**](#setup-guide) &nbsp;·&nbsp; [See the tour](#a-quick-tour) &nbsp;·&nbsp; [How it works](#how-it-works)

<sub>The videos above are real studio renders: fictional products on studio's own backdrop scenes, untouched.</sub>

</div>

<br>

<table>
<tr>
<td width="33%" valign="top">

**🎬 An editor with taste**<br>
Two cuts per video, judged on the opener, the energy arc, shot quality and variety. It learns from what you
keep, delete and post, per brand.

</td>
<td width="33%" valign="top">

**🧴 Your product, anywhere**<br>
One photo, even a busy one. SAM 3 finds the product by name, then studio lights it into a scene with a real
shadow and reflection.

</td>
<td width="33%" valign="top">

**🔤 Captions that know where to sit**<br>
Eight looks, word-synced, emphasis on the words that sell, and placed off the product automatically. Never
across your label.

</td>
</tr>
<tr>
<td valign="top">

**🎞️ Looks expensive**<br>
Film grades, halation, light leaks, depth-of-field moves, slow-mo, speed ramps, music that lifts at the peak,
sound mastered to −14 LUFS.

</td>
<td valign="top">

**🔒 Private and free to run**<br>
Renders on your Mac with open models. No credits, no watermark, no subscription. Customers' footage stays local
unless you say otherwise.

</td>
<td valign="top">

**📱 Runs your little studio**<br>
A dashboard on your phone, an installable app, client sign-ups with Stripe, Google Drive intake, backups, and
storage that cleans itself.

</td>
</tr>
</table>

<div align="center">
<br>
<img src="docs/images/scene.gif" width="760" alt="A flat product photo becomes a lit, moving scene">
<br><br>
</div>

## A quick tour

Every video for every brand, in one library: open it on your Mac or your phone.

![The studio library](docs/images/library.jpg)

### 1 · Point it at your clips

Pick a brand, add footage, choose a feel. Everything else (look, effects, music, scenes, sound) waits under
**More options**, and your favourite set-ups become one-tap **presets**.

![New video](docs/images/new.jpg)

### 2 · Your product, in any scene

Studio cuts the product out of a photo (SAM 3 finds it by name, even on a cluttered table; tap it if it picks
the wrong thing), then builds a scene around it: lit from the scene's side, a real shadow from its own shape,
a reflection on glossy floors, and the same grain as the background. Backgrounds come from a prompt (FastMetal,
locally) or a studio set in your brand colour.

![Scenes](docs/images/scenes.jpg)

### 3 · Review, pick, make final

Every render gives you a few variations side by side. Pick the one you'd post, tweak a shot or the captions, and
**make final** at full quality: same script, voice and shots, nothing re-decided.

![A run](docs/images/run.jpg)

### 4 · On your phone

Install it like an app. Swipe through new videos full-screen, pick, share straight to TikTok or Instagram, get a
notification when a render's done.

![Studio on a phone](docs/images/phone.jpg)

### 5 · It learns what works

Log how each post did. Studio shows which hooks, angles and styles win, and its editor leans toward the kinds
of edit you keep and your audience rewards.

![Results and what studio has learned](docs/images/results.jpg)

## How it works

<p align="center"><img src="docs/images/pipeline.svg" width="900" alt="studio pipeline: in, understand, edit, finish, out, and a learning loop"></p>

<details><summary>The same thing, in more detail</summary>

```
clips + photos ─▶ scan & score (sharpness · shake · exposure · motion · duplicates)
               ─▶ Gemini watches each clip: what's in it, its best moment, any problems
               ─▶ photos → scenes (cut out · relit · shadow · reflection · grain)
script ────────▶ voice (Kokoro) ─▶ shots matched to each line, cut in the pauses, snapped to the beat
               ─▶ edit tournament: studio's cut vs Gemini's story + energy cuts, judged on quality, opener,
                  energy arc, variety and the brand's learned taste; a weak opener is swapped for a stronger moment
               ─▶ finish: grade · captions picked for the content · music lifting at the peak · CTA · −14 LUFS
               ─▶ Gemini reviews the cut and suggests swaps; studio keeps only the ones that score higher
               ─▶ every format · review page · your phone
```

</details>

## Setup guide

You need a Mac with Apple Silicon (an 8 GB M1 Air is fine) and about 10 GB free.

**1. Install** (about 10 minutes):

```bash
git clone https://github.com/mahirahmed691/studio.git ~/studio && cd ~/studio
./install.sh --voice --vfx                    # ffmpeg, Ollama, Python, the Kokoro voice, cut-out + depth models
ollama pull qwen2.5:7b                        # the local script writer (Apache 2.0)
```

**2. Give it eyes** (free, two minutes): get a key at [aistudio.google.com](https://aistudio.google.com) (no card), then

```bash
./studio ai setup
```

**3. Make your first brand.** Studio reads your logo, colours, products and tone from your site:

```bash
./studio init my-brand --from-site yourshop.co.uk
```

**4. Make your first video:**

```bash
./studio render my-brand ~/Desktop/clips -n 2 --draft      # two quick variations to choose from
```

**5. Open the dashboard,** on this Mac or your phone on the same Wi-Fi:

```bash
./studio serve
```

**6. Add the optional pieces** you want. One list shows what each adds, its size, and whether it fits:

```bash
./studio setup                # then e.g.  ./studio setup sam    (find products in busy photos)
```

**7. Put it online** (optional): your own address with sign-in, always on:

```bash
./studio tunnel setup studio.yourdomain.co.uk
./studio serve --tunnel --install
```

**8. Back it up:** `./studio backup ~/Google\ Drive/My\ Drive/studio-backups` (then daily, automatically).

`./studio doctor` checks everything at any time. Stuck? It says what to fix.

---

# Reference

## Install details

```bash
git clone https://github.com/mahirahmed691/studio.git ~/studio && cd ~/studio
./install.sh --voice                         # add --vfx for depth camera moves and AI slow-mo (~150 MB)
ollama pull qwen2.5:7b && ollama pull qwen3-vl:4b-instruct
./studio init my-brand                       # brands/my-brand.env, from brands/example.env
# moving from MoneyPrinterTurbo:  ./install.sh --from ~/MoneyPrinterTurbo
```

Both default models are Apache 2.0, so they're fine for commercial work. Some small Qwen models (Qwen2.5 3B, Qwen2.5-VL 3B)
are research-only, so don't switch to those for brand work. See [THIRD_PARTY.md](THIRD_PARTY.md).

`install.sh` is safe to re-run. It installs ffmpeg, ollama and fribidi with Homebrew, makes `.venv` and installs studio in editable mode.
With `--from`, it copies your brand files and assets, links the Kokoro voice (no extra disk) and turns the old Ollama settings into `studio.toml`.

### Updating and rolling back

```bash
./studio update --check      # what's new
./studio update              # pull, reinstall, run checks; rolls itself back if the checks fail
./studio update --rollback   # back to the version before the last update
```

Your brand files (`brands/*.env`) are in git, so changes to them are versioned too. Commit them when you're happy with them.
Media in `brands/assets/` stays local and is git-ignored.

## Taste: how the editor learns

Every video records what kind of edit it is (pace, opener, motion, energy arc, slow-mo, variety, on-script,
photos, which cut won). Picking (★), making final, deleting, and the results you log are votes; a small per-brand
model, borrowing from your other brands while one is new, nudges the judge toward what you keep, by at most one
point in ten, so it chooses between good cuts but never rescues a bad one. On Auto, captions switch to the look you
clearly keep for that brand. **Results → What studio has learned** shows it in plain words;
`./studio taste [brand]` too, and `--reset` forgets a brand's taste.

The judge also rewards a scroll-stopping opener (short and moving) and energy that builds to a peak, and swaps a
weak first shot for the strongest moving moment in your footage when the whole cut scores clearly higher.

## Dashboard

```bash
./studio serve        # opens http://127.0.0.1:7860
```

| Page | What it's for |
|---|---|
| Library | every video as a gallery: filter by brand, search hooks, see what's rendering |
| New video | the render form (clips path or drag-and-drop, script or hook tournament, formats, Arabic, sound) |
| Activity | the queue: live progress, ETA, logs, stop/retry, drop-folder inbox, disk |
| Run page | player with format switcher, script plus Arabic, caption copy, pick-to-post, **shot editor** (swap clips and re-cut), **results** entry |
| Results | what performed, by angle, hook score, caption style, platform, format and language; best openings feed the script writer |
| Brands | every setting as a form, validated before saving, comments kept, commit to git in one click |
| System | health, doctor, updates and rollback |

Dark, light or "match my Mac" sits at the bottom of the sidebar. `[` collapses the sidebar, and N, L, A, R, B and S jump between pages.
The dashboard only listens on this Mac. Renders run one at a time as separate processes, with logs in `.studio/jobs/`.

### From your phone or another computer

```bash
./studio users add mahir --admin     # an account (or create it on the sign-in page, on this Mac)
./studio serve --lan                 # prints the addresses to open, e.g. http://my-mac.local:7860
```

With `--lan`, every page, video and action needs a sign-in. To add someone, send them an **invite link**
(System → Accounts → create invite link): they choose their own username and password, and the link works once
within 48 hours. Admins can also add accounts directly (System → Accounts, or `./studio users add`). Members can render and post, while only admins manage accounts and update studio. There's no public
sign-up. Passwords are stored as scrypt hashes, sessions are HttpOnly cookies that expire after 30 days, and five
wrong passwords lock that device out for 15 minutes. It's plain http, so use it on your home Wi-Fi, or anywhere
through [Tailscale](https://tailscale.com) (encrypted, free for personal use). Don't port-forward it to the internet.
On a phone, the dashboard switches to a bottom tab bar.

**Uploads to your cloud:** `./studio storage setup` (or System → Cloud storage) sends footage uploaded from phones and
your team into a `studio-uploads` folder in Google Drive, iCloud Drive, Dropbox, OneDrive or Box. Studio writes to the
folder the cloud app syncs, so the app does the uploading. In the cloud app, make that folder *available offline* so
renders never wait for a download.

**A live link that works anywhere** (4G, work, a client's laptop) through a free Cloudflare tunnel, with no
router changes:

```bash
brew install cloudflared
./studio serve --tunnel              # prints https://<random>.trycloudflare.com and copies it
```

Sign-in is required, and you need an account before it will start. The link changes each time you run it.

**Your own address that never changes** (the domain's DNS must be on Cloudflare, which is free):

```bash
./studio tunnel setup studio.yourdomain.co.uk    # once: Cloudflare sign-in, tunnel, DNS record, saved in studio.toml
./studio serve --tunnel --install                # always on at https://studio.yourdomain.co.uk
```

`--install` makes it a login item. It starts now and at every login, launchd restarts it if it ever stops, the tunnel
reconnects by itself when the network drops, and the Mac won't sleep while it's plugged in (the screen still can).
`./studio update` restarts it on the new version. `./studio tunnel` shows the status, and `./studio serve --uninstall`
turns it off. Logs are in `~/Library/Logs/studio/serve.log`.

The Mac has to be on, plugged in and open (a MacBook sleeps when its lid is closed unless it's connected to a monitor).

### On your phone

Open your address in Safari (or Chrome) and add it to your Home Screen: Share → **Add to Home Screen**. It opens full
screen like an app. In **Account**, turn on **Notifications** to hear when a render finishes (on iPhone this only
works from the Home Screen app). **▶ Watch** plays your videos full screen: swipe up for the next one, and pick,
share, make final or delete from the side. **Share** sends the video file straight to Instagram, TikTok, WhatsApp
or Photos.

### Public sign-up and the paywall

Off until you turn it on. Customers sign up themselves at `https://<your address>/signup`, after a Cloudflare
Turnstile bot check and a 6-digit code emailed to them. Each customer gets a **walled-off workspace**: only their own
brands, renders and uploads (kept in `.studio/customers/<name>/`, 5 GB each), no folder paths, no System page, up to
3 videos per render and one render at a time, queued behind yours. They get a small free trial (2 renders), then a
monthly subscription through **Stripe Checkout**. Team accounts (you, people you invited) never see the paywall.

```bash
./studio signup setup                      # Turnstile keys + the email account codes come from (Gmail app password works)
./studio signup test you@example.com       # check codes arrive
./studio billing setup --price 9.99        # Stripe secret key (asked, hidden); makes the monthly price and webhook
./studio signup on                         # open: https://<your address>/signup   (./studio signup off closes it)

./studio users                             # everyone, with plan and renders used
./studio users free cara                   # no paywall for cara · ./studio users paywall cara puts it back
./studio billing                           # test/live, price, who's subscribed
```

Roll it out in stages: set billing up with your **test** key first (`sk_test_…`), sign up as a customer yourself, pay
with card `4242 4242 4242 4242`, check `./studio users` shows `active`, then cancel from **Manage billing** and check it
shows `canceled`. Then run `./studio billing setup` again with the live key. To back out at any time:
`./studio signup off` (no new accounts) and `./studio billing off` (nobody can subscribe; nobody loses their videos).

Sign-ups, payments, waivers and refused webhooks are written to `.studio/accounts.log` and the dashboard's log.
Stripe's webhook messages are checked against their signature and timestamp, so nobody can mark themselves as paid.
Secrets live in `studio.toml` (mode 600, never committed).

### Customers' footage in their own Google Drive

Customers connect their Google Drive and choose clips from it (or upload from their phone straight into it). Your
Mac downloads the clips only while rendering, sends the finished videos back to a "studio" folder in their Drive,
keeps just a light 720p copy for the app, and deletes the footage. studio asks Google only for `drive.file`, so it
can see the files a customer picks and the ones it makes, nothing else, and Google doesn't need to review it.

```bash
./studio google setup      # walks through Google Cloud: Drive + Picker APIs, consent screen, OAuth client, API key
./studio google            # status and how many customers are connected
```

### Sharing with clients

On any video, **share with client** copies a link (open the dashboard through your live link first, so the address
works for them). They watch and comment without an account, and each comment is pinned to a moment. Their notes
appear in the video's Comments tab, where you can jump to the moment, reply and tick them off. **Before / after**
shows your raw clip against the finished frame.

## Gemini (the AI that watches your footage)

```bash
./studio ai setup     # paste a free key from aistudio.google.com (no card); picks the newest Flash model
./studio ai           # status
```

With a key, Gemini watches every clip (a tiny low-res copy), rates it, flags shaky/blurry/dark footage and marks the
best moment, which the editor then uses. It also writes the scripts and captions and reviews the cut. If it's
unavailable, the local model takes over. On the free tier Google may use what's sent to improve its products, so
customers' renders stay on the local model unless you run `./studio ai customers on` (best after moving to paid).

## Music

On New video choose **Auto**, **Original score** (Gemini briefs it from your cut, Google's Lyria composes it to the
exact length; may cost a little per song on your Google plan), **My track** (a song you have the rights to:
studio plays its best section and cuts on its beats), **Free library** (real tracks from Openverse that are
licensed for ads; credits go into your post caption when the artist asks for one) or **None**. If an original
score can't be made, studio falls back to the free library, then to its own music bed. Instagram and TikTok mute copyrighted songs they
recognise, so add chart music inside the app when you post.

## Captions

Eight caption looks: Editorial, Pop, Karaoke, Boxed, Cinematic, Story, Impact and Behind. On **Auto** each video gets the one
that fits its content and feel (Gemini picks, with the 1-2 words per line worth emphasising; rules when it's off).
Every video has a **Captions** tab to change the look with a live preview, fix wording, choose emphasised words,
position and size, then re-render just the captions. Brands that set `CAPTION_MODE` keep their own captions; add
`CAPTION_LOOK="auto"` to the brand to switch them over.

**Behind** puts huge words behind the person or product, magazine-cover style. It needs the subject model
(`./install.sh --vfx`), which cuts the subject out of every frame on your Mac. Where the subject would hide more than
about 40% of the words, they come in front for that moment, so they stay readable. Auto picks Behind for fashion
brands once the model is in. `SUBJECT_LAYER=off` in a brand turns the subject layer off.

**Placed off the product.** A look's position (low, mid, high…) is a starting point. Before the captions are drawn,
studio maps where the product sits across the whole video (the subject matte when the model is in, otherwise a quick
edge-and-contrast map) and moves the words to the band it covers least. The call-to-action box does the same. The
look's own position is kept while the product leaves it mostly clear. `run.log` shows the numbers, for example
`caption placement (picture): low 47%, midlow 45%, high 7%, mid 39% → high (was low)`. A position you choose
yourself (Captions tab or `CAPTION_POSITION`) is never moved; `CAPTION_AUTOPLACE=0` turns it off for a brand.

## Scenes (your product in a generated world)

Photos become moving shots: the product or person is cut out of the photo and composited into a background scene,
then cut into the video like any other clip.

```bash
./studio scene cap.jpg -p "rainy neon street at night"        # one photo → cap-scene.mp4
./studio render my-brand ~/clips --scenes                       # every photo in the folder becomes a scene
./studio render my-brand ~/clips --scenes --scene-plate bg.mov  # your own background clip instead
```

The layers: a background plate, a slow camera push with depth of field, a contact shadow, your subject colour-matched
to the scene (its own colours kept) and pushed in faster than the background for parallax, and the scene's light
wrapping its edges. The normal edit then adds the film look, grain, captions (Behind works well here), music and
sound over everything.

Backgrounds come from, best first:

- **FastMetal-5B** (720p, Macs with 16 GB+) or **FastMetal-1.3B** (480p, ~4 GB while generating: the 8 GB tier),
  local video models from FastVideo that run on Apple Silicon. `./studio generate setup` installs the 1.3B
  (~14 GB download, its own Python so studio's is untouched), `./studio generate setup 5b` the bigger one.
  `./studio generate test "a quiet marble kitchen"` tries it. 2-4 minutes per background on an 8 GB Mac: close
  other apps. Studio unloads Ollama first and checks free memory; if there isn't enough it says so and uses:
- **a studio backdrop**: a lit set in the brand's `ACCENT` colour with a drifting key light. Needs nothing.

Backgrounds and scenes are cached, so re-cuts and re-captions are instant.

**Busy photos**: name the product ("black cap") and **SAM 3** finds it even on a cluttered table, then ISNet redraws
its edges. `./studio setup sam` installs it (~1 GB, Meta's SAM License, which allows commercial use);
`./studio sam test photo.jpg "black cap"` writes `photo-cut.jpg` showing what it found. Without it, the most
eye-catching thing is cut out. If the cut-out is implausible (nothing, or nearly the whole photo) the photo stays a
photo and says why. A PNG with a transparent background is used as it is; any other photo needs the subject model
(`./install.sh --vfx`).

**In the app: Scenes** (owner only, phone too): upload a photo, name the product, check what gets cut out (bright,
with a gold edge) and **tap the product** if it picked the wrong thing, then describe the place and make it.
Finished scenes play and download there, and **Use in a video** opens New video with the scene already in the clips. `./studio scene photo.jpg --product "black cap" --pick 0.5,0.6`
does the same from the terminal; `SCENE_PRODUCT` in a brand sets the product for every render. Generated shots are marked
`"generated"` in the plan. Scenes are for the owner's renders (customers can't switch them on: the video model
runs on this Mac). Brand settings: `SCENES=photos`, `SCENE_PROMPT`, `SCENE_PLATE`, `SCENE_SECONDS`,
`SCENE_PLACE=ground|float`, `SCENE_PRODUCT`.

## Just an edit (no brand)

On New video choose **Just an edit** for a personal video: your clips cut to music with captions, in a vibe
(Chill, Hype, Cinematic, Nostalgic) and a length (15–60 s). No brand setup, logo or call to action; the captions are
written about what's in the clips, like you'd caption your own post. Voiceover is optional. They live under
**My edits** in the library.

## Cinematic effects

```bash
./install.sh --vfx                                   # depth + subject models + RIFE, ~330 MB, all local
./studio render my-brand ~/Desktop/clips --look golden
```

With the depth model installed, every shot gets:

- a real camera move with parallax (dolly, orbit or crane)
- depth of field, with a focus pull on hero shots
- a key light on the subject
- lens fringing and anamorphic flare

Up to three cuts become whip pans or zoom-throughs, and slow-mo uses RIFE's AI in-between frames.

Tune it in `brands/<name>.env` or Brands → Effects in the dashboard:
`CAMERA_3D` `DOF` `DOF_FALLOFF` `RACK_FOCUS` `RELIGHT` `LENS` `FLARE` `TRANSITIONS` `TRANSITION_MAX` `INTERPOLATE`, or pick a `LOOK`.
Use `--vfx off` for a plain edit.

**Tuning the blur.** Depth of field has two dials:

| Setting | What it does | Range |
| --- | --- | --- |
| `DOF` | How blurred the background gets | `0` off · `0.35` subtle · `0.6` default · `0.9` strong |
| `DOF_FALLOFF` | How quickly the blur arrives behind the subject | `0` gentle, long roll-off · `0.3` default · `1` abrupt, macro-like |

If labels or edges on the product look soft, lower `DOF_FALLOFF` first: a wider zone around the subject stays sharp,
so a depth model that misjudges a flat label won't blur it. Try one render without changing the brand:
`./studio render my-brand ~/clips --set DOF=0.4 --set DOF_FALLOFF=0.1`. The whip-pan smear between shots is separate:
`TRANSITIONS=off` (or `TRANSITION_MAX=1`) calms it.

### The look

`--look golden` (or `GRADE="golden"`) runs every final through the film look engine, a procedural 3D LUT with highlight roll-off, print-film colour and a honey-amber boost. The other looks are `luxe`, `print`, `noir` and `natural`. Finals also get Rec.709 colour tags, iPhone HDR tone-mapping, clarity and sharpening (`DETAIL`), auto denoise on dark clips (`DENOISE`), exposure and contrast matched across clips (`COLOR_MATCH`), organic grain (`GRAIN`, `GRAIN_SIZE`), hits on the beat (`BEAT_FX`) and a glint across the title (`TITLE_GLINT`).
Not sure which? `./studio looks my-brand ~/Desktop/clips` shows your own frames in every look, side by side, in seconds.
If your brand file sets `GRADE` itself, that wins over `--look`, so remove the line or set it to the look you want.

## Posting

Every final video gets a ready-to-post folder, `posts/v1/{tiktok,reels,shorts,…}`, with the file, a caption written for that platform, hashtags and covers. It's also in the dashboard's **Post** tab.
To post from your phone, set `POST_DIR="~/Library/CloudStorage/GoogleDrive-…/My Drive/ready-to-post"` in the brand file.

## Daily use

```bash
./studio scripts my-brand -n 3                                  # write hooks, edit them
./studio render my-brand ~/Desktop/clips -n 3 -t output/my-brand/scripts-…/ --draft   # 20-second previews
./studio render my-brand ~/Desktop/clips -n 3 -t output/my-brand/scripts-…/           # final
./studio review my-brand                                        # every run, side by side
```

In the dashboard, **⌘K** (or **/**) opens a command palette: jump to any page, video or brand, switch theme, or make the newest draft final; **?** lists the keyboard shortcuts.

In a colour terminal, a render shows what it's working with as it goes: thumbnails of your footage, each video's cut
as a filmstrip, and a card for every finished video with its cover, length, hook score and a clickable file link.
`STUDIO_PICTURES=0` keeps the text but drops the pictures; `STUDIO_PLAIN=1` (or piping to a file) gives plain text.

| Command | |
|---|---|
| `render <brand> <clips>` | `-n` variations · `-t` script file/folder · `-v` your voiceover · `-c` caption mode · `--draft` 540p preview · `--hq` slower, finer encode · `--plan` editable shot plans only · `--use-plan` render a plan · `--no-vision` · `--no-intro` `--no-outro` |
| `scripts <brand>` | hook scripts in the brand voice, one angle each |
| `analyze <clips> [--vision]` | footage report: quality bar, sharpness, shake, brightness, what gets set aside |
| `review <brand>` | gallery of all runs |
| `brands` | validate every brand file (typos and bad values are caught before rendering) |
| `doctor` | check ffmpeg, Kokoro, Ollama, models, fonts |

`./make-video.sh` still works and forwards to `./studio`.

## How the smart edit decides

- **Footage:** each clip is sampled at 6 fps. Sharpness, exposure (crushed/blown) and shake give a score per moment.
  Duplicates (the same shot filmed twice) and the weakest 15% (`DROP_WEAKEST`) are set aside; heroes never are.
  Every shot uses the best-scoring stretch of its clip.
- **Matching:** Gemini (or, locally, `VISION_MODEL`, default `qwen3-vl:4b-instruct`) describes each clip once. The script LLM then
  ranks clips per voiceover line, so "watch this pour" gets the pour. Without the model, clips go in quality order.
- **Cuts:** in the pauses between lines; lines longer than `MAX_SHOT` are cut on a word; then each cut snaps onto
  the music's beat if one is within `BEAT_TOLERANCE` (0.22 s). Only files named `hero-…` are heroes: they open the video.
- **Speed ramps:** up to `RAMP_MAX` (3) shots per video ease from normal speed into `RAMP_SLOW` (3×; 5× for 120/240 fps
  footage) slow motion at the moment of most action, then back. Heroes and shots described as pours, drips, ribbons
  or stirs qualify.
- **Smooth slow-mo:** when slowing would drop below 24 fps, in-between frames are synthesised (motion interpolation).
  Shoot hero shots in Slo-mo and this barely has to work.
- **Sound design:** foley from `brands/assets/sfx/` is matched to each shot by name prefix: `pour-`, `pop-`, `clink-`,
  `crunch-`, `stir-`. A soft whoosh swells into every speed ramp (yours if you add `whoosh-…`, else a built-in one).
- **Variations:** each one reorders the shots so the cuts aren't repeated shot for shot. The hero still opens every one.

## Richer picture and sound

**Sound design kit** (synthesised locally, nothing to license): a sub-bass impact when the title lands plus a shimmer on
the gold word, a tick for every label, a glossy drip at the peak of each pour ramp, a riser into the end card with a
landing hit, a stereo whoosh into ramps, and quiet room tone under everything. `SFX_KIT_LEVEL` scales it.

**Auto music bed:** with no `MUSIC` set, studio composes a warm/bright/dark ambient bed (`MUSIC_MOOD`) sized to the
video: pad alone under the intro, a soft pulse joins with the voice, a lift on the last line, a swell into the end
card. It's a tasteful placeholder rather than a composed track; drop a real one in `brands/assets/music/` to replace it.
Cuts land exactly on its beat.

**Mix:** music widened, voice ducking, glue compression, then loudness to −14 LUFS with a −1.5 dB ceiling.

**Picture:** halation glow on highlights (`GLOW`), warm light leaks into the first line and the end card, sub-pixel zoom
punches on line-change cuts that land on the beat (`BEAT_PUNCH`), and per-clip colour matched to the hero (`COLOR_MATCH`).

## Review page

Opens after every render: your logo, run stats, the post caption with a copy button, each variation in a phone frame with
its title/labels/director chips, a clickable timeline of the cut (speed ramps in gold), the script, and buttons to download,
copy the re-render command or open the plan. **Play all side by side** compares them in sync; ☆ picks are remembered;
keys: 1–3 play, space pause, P pick. `./studio review <brand>` lists every run.

## Animated text

- **Hook title card:** a 2–4 word title (`REAL. RAW. LIBYAN.`) rises in word by word over the opening shot, sharpening
  from a blur, with the last word in the gold gradient. `TITLE_MODE="auto"` lets the AI write it; `fixed` uses `HOOK_TITLE`.
  Captions wait until the title has finished.
- **Labels:** end a script line with `[[100% RAW]]` and that label springs onto the screen as the line is spoken.
  The voice never reads it out. AI-written scripts may add one themselves (`LABELS="1"`).

## Smarter scripts and length

Scripts are written to be spoken, not read: `VOICE_STYLE="natural"` (the default), `"story"` or `"punchy"`. Anything that comes back as ad-copy notes gets one rewrite pass.

- `./studio scripts my-brand -n 3 --clips ~/Desktop/clips` writes hooks around what you actually filmed: the AI sees
  the clip descriptions and is told what isn't in the footage (no toast lines when there's no toast shot).
- **Footage check:** before cutting, every script line is checked against your clips; a line that names something
  nobody filmed (tea, toast, bees, family…) is flagged with what to film or rewrite.
- **Length:** `TARGET_SECONDS="24"` (whole video incl. intro and end card). AI scripts are sized to it; a read that runs
  long is tightened once (shorter pauses, slightly quicker), and if it's still long you're told which line to cut.
- **Speed ramps** go where they mean most: lines about slowness or pouring first, then action clips, then heroes,
  never within two shots of each other.

## AI director

After each video renders, the director reviews it shot by shot: too dark, blown out, soft focus, the same-looking
shot twice in a row (measured), and, with a vision model, whether the product is visible, whether text covers it,
and a 1–5 grade. It swaps weak shots for the next best clip for that line (a measured defect always; the vision model's opinion
never overrides a hero and never forces a repeat), moves captions if they keep covering
the product, and re-cuts once. Its notes and fixes appear on the review page and in `manifest.json`. Skip it with
`--no-direct`.

## Typography

```bash
./studio fonts --install     # free Google Fonts via Homebrew (Playfair, Cormorant, Montserrat, Bebas Neue…)
./studio fonts my-brand         # preview all five caption modes with the brand's fonts and style
```

Name fonts in the brand file (`CAPTION_FONT="Playfair Display SemiBold"`); variable fonts and weights are handled.
`CAPTION_STYLE`: `outline` (bold social), `shadow` (soft, editorial), `glow` (luxe). `CAPTION_TRACKING` adds
letter-spacing; `CAPTION_GRADIENT="#FFF1C2,#D9952A"` paints the spoken word in a honey-gold gradient.
A font that isn't installed falls back to the default with a warning; `./studio brands` lists it.

## Directing a cut by hand

Every render saves `plan-v1.json` (and `--plan` makes them without rendering). Each shot lists its time, the script
line, the clip, the in-point and whether it ramps:

```json
{ "start": 2.9, "end": 4.4, "line_text": "That slow heavy drip…", "clip": "IMG_0403.mp4", "src_in": 1.2, "ramp": false }
```

Change `"clip"` to any file in the folder (set `"src_in": "auto"` to let studio pick the best moment), flip `"ramp"`,
then `./studio render my-brand <clips> --use-plan <plan file or folder>`. The voice is reused, so only your change moves.

## Every format from one render

`--formats all` (or `FORMATS="all"`) makes 4:5, 1:1 and 16:9 next to the 9:16 master: `…-v1-4x5.mp4`, `…-v1-1x1.mp4`, `…-v1-16x9.mp4`.
The master picture is reframed (crop for 4:5/1:1, a blurred pillarbox for 16:9), then captions, title, labels, watermark, intro and end card are laid out natively at that size, not squashed.
Captions sit in each platform's safe zone (9:16 clears the TikTok/Reels caption and button area). With the subject model installed, the 4:5/1:1 crop follows the subject; set `CROP_FOCUS` (0 top … 1 bottom) to fix it yourself.
The review page has format pills: click to preview, ⤓ to download.

## Arabic captions

`--lang en+ar` puts an Arabic line under the English; `--lang ar` is Arabic only (the hook title stays English).
Your local model translates each spoken line (cached). `ARABIC_GLOSSARY` pins words such as the brand name.
To fix wording, edit `arabic-v1.txt` in the run folder and re-render with `--use-plan`. Your lines win as long as the count still matches.
The font defaults to Geeza Pro on a Mac; for Amiri, run `brew install --cask font-amiri` and set `ARABIC_FONT="Amiri Bold"`.
Shaping works out of the box. `brew install fribidi` switches Pillow to full text shaping, and `./studio doctor` shows which one is in use.

## Sound design level

`--sfx off | subtle | balanced | full` (or `SFX=`). The default is `balanced`: action sounds and structural hits at least 1.2 s apart, without sparkles or ticks.
`subtle` keeps only the big moments (title hit, end card). `full` is everything.
Room tone stays unless the level is `off`. Loudness is set by `SFX_VOLUME` (library sounds) and `SFX_KIT_LEVEL` (built-in kit).
The run log shows `sfx balanced: kept 5 of 13 cues`.

## Hook tournament

When the AI writes the scripts, it writes `HOOK_CANDIDATES` (8) and keeps the best `-n`. A judge scores each one on hook (40%), specificity (25%), brand fit (20%) and claim safety (15%).
Penalties the judge can't argue with:

- banned or cliché words
- lines about things you didn't film
- a first line over 10 words
- missing the word budget

Winners must open differently. The scoreboard prints in the terminal and is saved as `tournament.json`, and each card shows its score. `--candidates 0` turns this off.

## Drop-folder automation

```
./studio watch my-brand ~/Movies/studio-inbox --install     # starts at login, restarts if it crashes
./studio watch my-brand ~/Movies/studio-inbox --uninstall
./studio watch my-brand ~/Movies/studio-inbox --once        # render what's there and stop
```

Drop a folder of clips into the inbox. Optional files:

- `script.txt` or a `scripts/` folder
- `job.txt` with extra flags, e.g. `-n 2 --formats all --lang en+ar`, or `--brand other-brand` to switch brand

Once the folder has stopped changing for 20 s, it renders and moves to `done/` (or `failed/` with `error.txt`). Its `render.log` goes with it, you get a notification, and the review page opens.
Safety rails:

- one watcher per inbox
- jobs are claimed atomically
- a crash mid-render retries once, then gives up
- nothing starts with under 3 GB free

`watch.log` and `status.json` in the inbox show what it's doing.

## Setting up the optional pieces

```bash
./studio setup              # every optional piece: what it adds, its size, installed or not, whether it fits
./studio setup sam          # install one (checks there's room first): voice, vfx, gemini, vision, sam, gen, gen5b
```

SAM 3 and the FastMetal video models share one environment (`.venv-ml`), so their common tools are installed
once; downloads skip the Hugging Face chunk cache and pip/uv caches are cleared afterwards.

## Backups

```bash
./studio backup ~/Google\ Drive/My\ Drive/studio-backups   # once: the folder is remembered
./studio backup --restore studio-backup-20261201-153000.zip
```

Accounts, sign-ins, settings, brands, presets and the music library (not videos or footage), zipped and readable
only by you, the last 7 kept. Once a folder is set the dashboard backs up there every day. The zip holds your keys:
keep that folder private.

## Clean-up and disk space

Studio tidies up after itself. Every day (and before a render when the disk is low) it moves **failed renders** and
old plan-only folders to the Trash, and deletes **leftover temp folders**, **cache over its 2 GB cap** (oldest first,
never anything used in the last two days) and old previews and job logs. It also *suggests*, without doing it:
**drafts you've already made final**, **footage uploaded 21+ days ago that no video uses any more** (footage a
re-cut would need is always kept) and, when space is short, Trash items over a week old.

Your renders and footage only ever go to the Trash (restorable for 30 days); only rebuildable files are deleted.
System → Storage shows what can go and cleans up in one click; from the terminal:

```bash
./studio clean --dry-run      # what would go, and why
./studio clean                # the automatic kinds
./studio clean --all          # plus the suggested ones
```

A render won't start with under 1 GB free: it'd fail halfway.

## Extras (looks, brand kits, sound, music)

studio is free and open source. Extras packs add to it: more film looks, brand kits for a niche (café, fashion,
beauty…), sound effects and music beds. A pack is plain data, never code, and installs into `extras/`:

```bash
./studio extras install ~/Downloads/some-pack.zip
./studio extras                              # what's installed
./studio init my-cafe --kit cafe             # a new brand from a pack's kit
./studio looks my-cafe ~/Desktop/clips       # pack looks show up next to the built-in ones
```

A pack's looks can be used as `GRADE`, its sound effects join yours automatically, and its music and LUTs are
used by path (`MUSIC="extras/<pack>/music"`, `LUT="extras/<pack>/luts/x.cube"`). To make your own pack, copy
`examples/extras/starter-pack/` (`make sample-pack` zips it).

## Licence

MIT (see [LICENSE](LICENSE)). Third-party tools and models keep their own licences: [THIRD_PARTY.md](THIRD_PARTY.md).

## Running it in production

studio is built to run unattended as a public site on one Mac. The full playbook is in **[RUNBOOK.md](RUNBOOK.md)**.

| | What you get |
| --- | --- |
| **Observability** | `/healthz`, `/readyz` and a Prometheus `/metrics` endpoint; JSON logs with a request id on every response; a Perfetto trace of every render; a **Live service** card on the System page |
| **Uptime** | `./studio watchdog --install` checks the dashboard and its public address every minute, alerts your phone, and restarts the service |
| **Safe releases** | `./studio deploy`: stage → canary → prod, with a canary you can try yourself (or send a % of visitors to), health gates, and automatic rollback |
| **Security** | CSP, HSTS and friends; per-visitor rate limits; 7-day idle sign-out; secret scanning, dependency audit and bandit in CI |
| **Reliability** | renders survive restarts, stalled renders are stopped and retried, renders wait for memory and go light when it's short, backups are restore-tested weekly |

## Engineering

<p align="center"><img src="docs/images/term-dev.svg" width="820" alt="Developer commands: make check, make test-fast, make fix, make release, and reading a render's stage timings"></p>

<details><summary>Copy the commands</summary>

```sh
make check                 # what CI runs: lint, shell syntax, the full suite
make test-fast             # unit tests only
make fix                   # let ruff fix what it safely can
make release V=x.y.z       # after adding "## x.y.z" to CHANGELOG.md
jq '.stage_seconds' output/<brand>/<run>/manifest.json
```

</details>

- **Releases:** add a `## x.y.z` section to `CHANGELOG.md`, then run `make release V=x.y.z`. This bumps the version, runs lint and tests, then tags and pushes. CI tests the tag and publishes a GitHub release with the zip and notes.
- **CI** (`.github/workflows/ci.yml`):
  - ruff (real-bug rules only) and shell syntax
  - the unit and end-to-end suite on Ubuntu (Python 3.11 and 3.13) and macOS (3.12, Homebrew ffmpeg)
  - brand-file validation and a CLI smoke test
  - a `pip freeze` artifact for each runner, so you can see which versions passed

  Dependabot proposes monthly action and dependency bumps.
- **Local:** `make check` (what CI runs), `make test-fast`, `make fix`.
- Brand files are validated against typed defaults (`vstudio/config.py`), and unknown keys are flagged.
- Everything expensive is cached by content and settings in `.cache/`: analysis, vision, shots, intro cards, translations and judge scores.
- `manifest.json` records settings, scripts, shot lists, models and per-stage timings. `watch.log` and `status.json` cover the inbox.
- Settings for the local AI: `studio.toml` (copy `studio.toml.example`; git-ignored).
