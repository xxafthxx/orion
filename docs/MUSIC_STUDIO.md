# Music Studio

Open **Music Studio** from the desktop HUD. Queue a track with a caption and duration, or open **Queue an album** and supply one distinct arrangement per line. The album planner in the form divides the requested runtime across the supplied tracks. From conversation, say “Generate a 30-second instrumental noir jazz track titled After Closing.” ORION's `produce_music` tool accepts an album title, a total duration and distinct captions. Actual lengths are measured after generation.

The queue and stereo FLAC originals live under `data/music`. Music Studio shows ACE-Step model availability, available RAM and VRAM, progress, saved prompts, audition controls and review decisions. The worker runs one track at a time. In the installed Gradio API an active request cannot be interrupted. Pause or Cancel on that request takes effect after ACE-Step returns. If Orion restarts after storing the remote task ID, it queries that task again. If it restarts before ACE-Step acknowledges a submission, the track is marked interrupted for review. Retry is explicit in that case to avoid generating a duplicate automatically.

The worker checks the Gradio API on port 7860, then the native API on port 8001. If neither port is occupied it starts the installed Python environment with the validated model settings. Available RAM must exceed 4 GiB, and starting a new service requires 6 GiB free GPU memory when NVIDIA telemetry is available. The gate does not stop or unload other applications. Optional config keys in `config.yaml` are `music.install`, `music.inference_steps`, `music.shift` (native API only), `music.min_ram_mib` and `music.min_start_gpu_mib`. An existing authenticated API can use `ORION_ACE_STEP_API_KEY` from Orion's environment. The installed Gradio adapter does not forward the shift setting, so runs through it record the generator's default shift of 1.

For a local review draft, wait until all tracks are complete and select **Render a local draft before track approval**.
The draft is labeled owner audition pending. Rejected tracks cannot enter a draft. For an approved-track package,
approve every track before selecting **Master and render**. The exporter preserves FLAC originals, applies fades
and loudness normalization, writes a stereo master, checks local Chromaprint similarity, and verifies the video
by decoding it and checking stream lengths, resolution and frame count. The YouTube draft includes title options,
a description, cover, thumbnail alternatives, chapter times, disclosure, and dialogue captions when present.

Supply artwork you have permission to use, or enter a prompt for the existing local ComfyUI integration. The
render uses branded artwork as a still at 1080p or 2160p. A failed generation or render retains the last complete
package. The script cue form accepts one line each as `seconds | voice | original text`, with a voice from the
Studio cast. The mixer synthesizes original speech separately, treats it as Cinematic (film dialogue in a dark
room), Natural or Vintage radio, and places and ducks each cue without shortening the music. Cues must fit inside their
track and may not overlap. The original-demo checkbox remains available for a single short opening cue.

Dialogue search submits keywords to the Library of Congress National Screening Room and archives catalogue records. All external dialogue remains quarantined. Commercial distribution needs evidence for the specific excerpt and edition, including script, recording, performance, background music, permissions and intended territories. Catalogue access is only a starting point. Sources for clearance research include the [Library of Congress](https://citizen-dj.labs.loc.gov/loc-national-screening-room/use/), [Bulgarian Copyright and Neighbouring Rights Act](https://www.cem.bg/files/1707898572_copyright_and_neighbouring_rights_act_01122023.pdf), [EU copyright term directive](https://eur-lex.europa.eu/eli/dir/2006/116/oj/eng) and [U.S. Copyright Office](https://www.copyright.gov/music-modernization/pre1972-soundrecordings/). The YouTube package records the AI disclosure in its metadata. See [YouTube's disclosure rules](https://support.google.com/youtube/answer/14328491) and [monetization policy](https://support.google.com/youtube/answer/1311392).

Current technical screening measures duration, loudness, true peak, loudness range, sample rate, channels and detected silence. It cannot certify instrumental purity, musical quality or commercial rights. Audition is the release checkpoint.

The local Music Director can develop track titles, instrumentation, keys, tempo, meter and a visual brief from an album concept. It uses Orion's configured Ollama model. To bypass model planning, supply your own distinct captions.

Public YouTube comparisons use the official Data API when `ORION_YOUTUBE_DATA_API_KEY` is set. View speed is an estimate based on publication age. Private channel or revenue metrics require a separately authorized Analytics integration.

Manual and assisted productions wait for track approval before export. **Automatically render a local review package** runs the export after the track checks pass and writes a draft for audition. The flag never grants publishing authority. For unattended production, Orion's existing scheduler supports an explicitly enabled daily `music.schedule` object with `enabled: true`, `at: "02:00"` in the PC's local time, `minutes: 30`, `title`, and `brief`. It claims one slot per local date and skips the slot when a music queue is still open. Omitting the schedule leaves scheduled production disabled.


**Channel analytics** imports an English YouTube Studio Advanced Mode content CSV. Enter the report's selected
date range. The importer keeps local snapshots separate and ignores aggregate Total rows when showing per-video
results. Estimated revenue and per-1,000-view estimates appear only when the source provides those inputs.
It does not sign in to a channel or access private Analytics without an export.

Chromaprint compares the local tracks in the release and flags close matches for audition. It does not search
external music catalogues or certify the absence of voices or copied material.

When dedicated to Music Studio, an ACE-Step instance started by Orion can be recycled on sustained RAM pressure
between tracks. Opt in with `music.recycle_owned_service_on_low_ram: true`. An existing external service or a
job with unfinished submission or retrieval is excluded. Keep the option disabled if the Gradio server is shared
with another workflow during production.

A desktop rights review can retain exact edition and excerpt, permissions, territories, attribution, and evidence
links alongside the archived catalogue record. Owner attestation and evidence are required to record approval.
Releases currently mix original dialogue only.

## Character voices

Playlists never use ORION's own stock Kokoro voices. Each character is designed once from a written description
with the local Qwen3-TTS VoiceDesign model. The one recording it makes (the "print") is then locked as a clone
reference (Qwen3-TTS Base), so every later line sounds like the same actor. Presets with full voice descriptions
are in `music_casting.PERSONAS`: The Gentleman, The Lady, The Host, The Detective, The Chairman, The Stranger and
The Old Friend. Any other character can be described in conversation ("make a new voice for the music channel: a
weary trumpet player in his sixties"). ORION casts a designed voice straight away, because the owner's request is
the permission. Reject in **Studio cast**, or asking ORION to drop it (`studio_cast_voice`), takes it out again.
If no designed voice is cast when a playlist starts, ORION designs The Gentleman and The Lady first. Voices cloned
from an imported recording still need the owner's attestation and approval in Music Studio. Playlist dialogue uses
`music.dialogue_processing` (default `cinematic`).

## Voices page, scenes and genres (7 Dec 2026)

Music Studio opens on **Voices**: one card per voice, grouped by character, with play buttons for the voice print,
the print over jazz and your own typed line ("Hear it", dry and over jazz). **Design voices** offers ten old-movie
types (`music_casting.PERSONAS`: The Gentleman, The Lady, The Detective, The Chairman, The Stranger, The Old
Friend, The Host, The Dame, The Tough Guy, The Bartender) or your own description, and makes one to four
variations to compare (`VARIATIONS` nudges each to be a different person). Designed variants start as candidates;
**Add to cast** puts one in the cast. Voice jobs run one at a time (`orion/music_voices.py`); before a voice model
starts, Ollama's models are unloaded (`music.casting.unload_llm`, default on) because both do not fit in 12 GB.

**Scenes** (`orion/music_scene.py`): every playlist opens with a few seconds of an old picture, written by the
local model with the cast in one of three forms (the owner's note of 7 Dec 2026: quick, cinematic, with weight):
a **thought** (one character, one or two lines), a quick **exchange** (two characters, two to four lines of at most
12 words) or a **quote** (`orion/music_quotes.py`: lines from books and plays in the public domain in the US and EU,
picked by id and never retyped, credited as "Opening words: ..." in the release description; no film lines, which
are still under copyright). The request's words choose the form ("alone", "a line from Wilde"), else ORION varies
it. Lines get the `film` treatment (`music.scene_processing`) over a generated place (`AMBIENCES`: rain, quiet room,
night street, smoky club, with a soft hiss). The music sits low under the scene; only voices duck it.
The Scenes page records each scene three ways: the locked voice, Chatterbox (voice + emotion) and VoiceDesign (most
expressive). **Use this one** marks a take and makes its acting the one new playlists use (`preferred_engine`,
saved in `data/music/scenes/acting.json`; `music.scene_engine` until the owner picks). ORION's `studio_scene` tool
does the same by voice. The Host never acts in scenes.

**Genres** (`music_director.GENRES`): Executive Noir Jazz (default), Lo-fi Jazz Hop and Bossa Nova Lounge, chosen
from the words of the request ("a lo-fi music-channel playlist"). The genre steers the track captions, the
scene's mood, and the label on artwork, titles and tags.

## Library: playlists, tracks, videos and the Trash (7 Dec 2026)

`orion/music_library.py` + `ui/js/music-library.js`. **Playlists** shows every playlist or album as one card: the
thumbnail (click Watch for the theatre: the video with clickable chapters and the files), the production stages
(Cast, Plan, Music, Artwork, Render, Review), the whole album and each track as waveforms (click anywhere to jump),
and Cancel / Resume (`music_production.cancel` / `resume`: resume carries on from the stage it stopped at and
retries its unfinished music), direction feedback, Edit & export, Delete. **Tracks** shows every track with its
waveform, filters and the old controls plus Delete. Waveforms come from `peaks()` (cached as `<file>.peaks.json`).
**Trash**: Delete moves files to `data/music/trash/<entry>/` with a record of where they were; Restore puts them
back (refused if something new took the place); Delete forever and Empty trash remove files from disk, only on the
owner's confirmed click. Things still being made are refused (cancel first); the first voice (`first-voice`)
and voices still in the cast cannot be deleted. Scenes and dropped voices have Delete on their cards.

## Sound quality and ORION's own ears (7 Dec 2026)

ACE-Step starts through `orion/music_ace_boot.py`, which gives the Gradio API the settings it does not forward:
shift 3 (the turbo model's own default), ODE sampling, and no caption rewriting by the planning model. The DiT runs
at full precision (`music.quantization: none`). Captions ask for a modern hi-fi recording; "vintage, 1950s" made
the band sound like an old record. Every channel track is then listened to (`orion/music_listen.py`, local CLAP plus
a high-end measurement): a take that sounds like an orchestra, synths, rock or a singer anywhere is set aside as
`rejected-N.flac` and made again; after two remakes the best take stays, marked on its card.
Settings: `music.shift`, `infer_method`, `cot_caption`, `inference_steps`, `lm_model`, `quantization`, `music.listen`.

14 Dec 2026: ACE-Step's planning model (`music.thinking`) is off. It laid a hiss and noise wash up to 20 kHz and
ringing high tones over every track ("screeching ... like haunted"); the same caption and seed without it is clean.
The listener no longer rejects "dull" takes (an optional `listen.gate.treble_db`; the approved album would have
failed it), and mastering lifts 4 kHz and up by at most +2.5 dB (`music_package.TOP_BOOST`).

14 Dec 2026, later: the owner's verdict is that the first playlist, the reference playlist (4 Dec, assembled by
Codex), is the best, apart from its second voice (Kokoro bm_george, ORION's own) and the line "I still owe the night a
page". It is now the recipe. ACE-Step runs on its own defaults again, as it did then: shift 1, ODE, int8 weights,
`cot_caption: true` (a no-op: with bpm, key and length given, ACE-Step uses the caption as written). Captions are the arrangement
and the closing rule (no combo-sound sentence). The album keeps each track's own tone and sits at -16 LUFS
(`music.master: reference`; `bright` is the 13 Dec chain). The default words (`dialogue`) are the reference playlist's form:
two-line exchanges, `music.exchange.asker` (first-voice, bm_lewis) then `answerer`, at the start, a third and
three quarters through; said plainly, treated with the 4 Dec chain, ~9 dB under the track while the band ducks
~15 dB (`music_release_media.MIXES`). Candidates for George's part: `data/music-voices-14dec/`.
