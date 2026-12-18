"""Original spoken cues and image derivatives for Music Studio releases."""
from __future__ import annotations

import hashlib
import math
import shutil
from dataclasses import dataclass
from pathlib import Path

import soundfile
from PIL import Image, ImageDraw, ImageFont, ImageOps

from . import config, images

# Dialogue treatments, applied before the voice is placed over the music.
PROCESSING = {
    "natural": "",
    # Film dialogue: close-mic warmth and presence, gentle levelling, a short dark room so the actor sits in a
    # place rather than in a booth. Full bandwidth, unlike the radio treatment.
    "cinematic": ("highpass=f=70,equalizer=f=160:t=q:w=1.1:g=2,equalizer=f=380:t=q:w=1.4:g=-1.5,"
                  "equalizer=f=3200:t=q:w=1.2:g=1.8,lowpass=f=12500,"
                  "acompressor=threshold=0.12:ratio=2.6:attack=12:release=220:makeup=1.6,"
                  "aecho=0.86:0.5:23|41|67:0.11|0.07|0.045,volume=1.05,"),
    "vintage": ("highpass=f=140,lowpass=f=4600,acompressor=threshold=0.16:ratio=2.2:attack=16:release=190,"
                "aecho=0.88:0.88:42:0.14,volume=1.08,"),
    # A 1940s picture: optical-soundtrack band, a little nasal mid push, a soft wow, a sound-stage room.
    "film": ("highpass=f=190,lowpass=f=5400,equalizer=f=1700:t=q:w=1.3:g=3,equalizer=f=320:t=q:w=1:g=-2,"
             "acompressor=threshold=0.14:ratio=3.2:attack=8:release=160:makeup=1.8,"
             "aecho=0.84:0.45:31|57:0.12|0.07,volume=1.1,"),
}
# the reference playlist (4 Dec 2026, the owner's best playlist): this chain on plain Kokoro takes.
PROCESSING["classic"] = PROCESSING["vintage"]

# Places a scene can happen in, made from filtered noise so nothing is borrowed. A bed is a hint of the place,
# far under the voices: the owner heard the first rain (pink noise to 6.5 kHz at -32 LUFS, film hiss on top) as
# "static", "too much" (7 Dec 2026). Now about 10 dB lower, kept below 3.5 kHz, and breathing slowly.
AMBIENCES = {
    "rain": "anoisesrc=c=pink:r=48000:a=0.55,highpass=f=350,lowpass=f=3400,volume=0.1,tremolo=f=0.11:d=0.25[a];"
            "anoisesrc=c=brown:r=48000:a=0.6,lowpass=f=240,volume=0.09[b]",
    "quiet_room": "anoisesrc=c=brown:r=48000:a=0.5,lowpass=f=220,volume=0.07[a];"
                  "anoisesrc=c=pink:r=48000:a=0.3,highpass=f=2500,lowpass=f=6000,volume=0.004[b]",
    "night_street": "anoisesrc=c=brown:r=48000:a=0.7,lowpass=f=380,volume=0.1,tremolo=f=0.1:d=0.6[a];"
                    "anoisesrc=c=pink:r=48000:a=0.3,bandpass=f=900:w=600,volume=0.02,tremolo=f=0.13:d=0.8[b]",
    "smoky_club": "anoisesrc=c=pink:r=48000:a=0.6,bandpass=f=550:w=500,volume=0.045,tremolo=f=3.1:d=0.35,"
                  "tremolo=f=0.37:d=0.5[a];anoisesrc=c=brown:r=48000:a=0.5,lowpass=f=200,volume=0.05[b]",
}
# Only a whisper of optical-track hiss: crackle was heard as clicking, louder hiss as static (owner, 7 Dec 2026).
GRAIN = "anoisesrc=c=pink:r=48000:a=0.25,highpass=f=3200,lowpass=f=8000,volume=0.002[g]"


def render_ambience(name, length, directory, stem, run):
    """A stereo bed of `length` seconds for one place, with film grain, faded in and out."""
    if name not in AMBIENCES:
        raise ValueError("Unknown ambience.")
    fade = min(1.5, length / 4)
    graph = (f"{AMBIENCES[name]};{GRAIN};[a][b][g]amix=inputs=3:normalize=0,"
             f"atrim=duration={length:.3f},afade=d={fade:.2f},afade=t=out:st={length - fade:.3f}:d={fade:.2f},"
             "aformat=sample_rates=48000:channel_layouts=stereo[out]")
    run(["-nostdin", "-filter_complex", graph, "-map", "[out]", "-ar", "48000", "-ac", "2", stem],
        directory, "laying the scene's ambience")


@dataclass(frozen=True)
class Cue:
    seconds: float
    text: str
    voice: str = "first-voice"
    emotion: str = "underplayed"
    processing: str = "vintage"
    ambience: str = ""          # set for a scene's background bed instead of a spoken line
    engine: str = ""            # acting engine for this line: "" (the voice's own), "chatterbox" or "design"
    intensity: float = .45      # how hard the line is played, 0 to 1 (used by the acting engines)
    length: float = 0           # seconds of ambience

    def __post_init__(self):
        if not math.isfinite(self.seconds) or self.seconds < 0:
            raise ValueError("Dialogue offsets must be finite and at least zero.")
        if self.ambience:
            if self.ambience not in AMBIENCES or not 1 <= self.length <= 180:
                raise ValueError("Choose a known ambience lasting one to 180 seconds.")
            return
        if not 1 <= len(self.text.strip()) <= 500:
            raise ValueError("Each original dialogue line needs 1–500 characters.")
        from . import music_casting
        music_casting.directory(self.voice)
        if self.processing not in PROCESSING:
            raise ValueError("Choose natural, cinematic or vintage dialogue processing.")
        if len(self.emotion) > 160:
            raise ValueError("Use a short acting direction.")


def artwork_source(image_id):
    return images.info(image_id) if image_id else None


def branding(title, source_file, output, size, variant=False, label="Executive Noir Jazz"):
    """Use the original artwork as a background and typeset an independent release graphic."""
    with Image.open(source_file) as source:
        image = ImageOps.fit(source.convert("RGB"), size, Image.Resampling.LANCZOS,
                             centering=(.68 if variant else .5, .47))
    width, height = size
    shade = Image.new("RGBA", (1, height))
    shade.putdata([(12, 16, 20, round(210 * min(1, max(0, (i / height - .32) / .64)) ** 1.4))
                   for i in range(height)])
    image = Image.alpha_composite(image.convert("RGBA"), shade.resize(size))
    draw = ImageDraw.Draw(image)
    ivory, gold = "#f4ead5", "#c5a36d"

    def font(name, size):
        return ImageFont.truetype(f"C:/Windows/Fonts/{name}.ttf", max(12, int(size * height)))

    x, y = int(width * .066), int(height * .77)
    display = label if variant else title
    typeface = font("georgia", .095 if variant else .105)
    while typeface.getlength(display) > width * .88 and typeface.size > 12:
        typeface = font("georgia", (typeface.size - 2) / height)
    eyebrow = title.upper() if variant else "YOUR MUSIC CHANNEL"
    footer = "YOUR MUSIC CHANNEL" if variant else label.upper()
    draw.text((x, y - .09 * height), eyebrow, font=font("arial", .026), anchor="ls", fill=gold)
    draw.text((x, y), display, font=typeface, anchor="ls", fill=ivory, stroke_width=1, stroke_fill="#171a1c")
    draw.text((x, y + .09 * height), footer, font=font("arial", .027), anchor="ls", fill=gold)
    release = image.convert("RGB")
    if output.suffix == ".jpg":
        release.save(output, "JPEG", quality=91, optimize=True)
    else:
        release.save(output)


def image_derivatives(source, title, directory, width, height, fallback, label="Executive Noir Jazz"):
    targets = {"cover.png": (1440, 1440), "thumbnail.jpg": (1280, 720),
               "thumbnail-alt.jpg": (1280, 720), "background.png": (width, height)}
    if not source:
        for name, size in targets.items():
            fallback(title, directory / name, *size)
        return {"source": "Original typeset artwork rendered by Orion"}
    original = directory / "artwork-original.png"
    shutil.copyfile(source["path"], original)
    for name, size in targets.items():
        branding(title, original, directory / name, size, name == "thumbnail-alt.jpg", label)
    return {"source": source["kind"], "name": source["name"], "image_id": source["id"],
            "sha256": hashlib.sha256(original.read_bytes()).hexdigest()}


def take(cue):
    """The cached recording of one spoken cue, made on first use. Scenes call this to time their lines."""
    from . import music_casting
    voice = music_casting.approved(cue.voice)
    identity = {key: value for key, value in voice.items() if key not in {"status", "line", "audition", "cast_by"}}
    performance = (cue.text, cue.emotion) if not cue.engine else (cue.text, cue.emotion, cue.engine, cue.intensity)
    key = hashlib.sha256(repr((identity, *performance)).encode()).hexdigest()
    cache = music_casting.directory(cue.voice) / f"take-{key}.wav"
    if not cache.is_file():
        pending = cache.with_suffix(".tmp.wav")
        music_casting.synth(cue.voice, cue.text, pending, emotion=cue.emotion, intensity=cue.intensity,
                            engine=cue.engine)
        pending.replace(cache)
    return cache, voice


def produce_dialogue(cues, directory, duration):
    config.ensure_dirs()
    recorded = []
    end = 0.0
    spoken = sorted((line for line in cues if not line.ambience), key=lambda line: line.seconds)
    for i, cue in enumerate(spoken, 1):
        if cue.seconds < end:
            raise ValueError("Dialogue cues overlap. Leave more space between lines.")
        stem = f"dialogue-{i:02}.wav"
        cache, voice = take(cue)
        shutil.copyfile(cache, directory / stem)
        length = soundfile.info(directory / stem).duration
        end = cue.seconds + length + .15
        if end > duration:
            raise ValueError("A dialogue cue extends beyond the end of the album.")
        recorded.append({"offset": cue.seconds, "duration": round(length, 4), "voice": cue.voice,
                         "text": cue.text, "emotion": cue.emotion, "processing": cue.processing, "backend": voice["backend"], "stem": stem})
    for i, cue in enumerate((line for line in cues if line.ambience), 1):
        from . import music_package
        stem = f"ambience-{i:02}.wav"
        if cue.seconds + cue.length > duration:
            raise ValueError("A scene's ambience runs past the end of the album.")
        render_ambience(cue.ambience, cue.length, directory, stem, music_package.run)
        recorded.append({"offset": cue.seconds, "duration": round(cue.length, 4), "voice": "", "text": "",
                         "ambience": cue.ambience, "processing": "natural", "stem": stem})
    return recorded


# Every line sits at this loudness after its treatment: a touch above the music, which the album matches at -18 LUFS
# (music_package.TRACK_LUFS). The raw takes came in near -23 LUFS, and the music ducked about 14 dB under them, so a
# scene was a quiet voice over rain with the band gone (owner, 7 Dec 2026: the rain "too much", "not properly mixed").
VOICE_LUFS = -17.0
DUCK = "threshold=0.05:ratio=2.5:attack=22:release=680"
# the reference playlist measured otherwise (14 Dec 2026): its lines sit about 9 dB under the track (-25 LUFS against -16) and the
# band drops about 15 dB while one is said, then comes back: overheard, not announced. Tracks meet at -18 here.
MIXES = {"classic": (-26.0, "threshold=0.02:ratio=5:attack=22:release=680")}


def mix_segment(original, destination, dialogue, start, directory, run):
    """Lay voices (and any scene ambience) over one track. Only the voices duck the music: by about 6 dB, or as Last
    Light did (`MIXES`)."""
    from .music_package import loudness
    inputs, filters, voices, layers = [], [], [], []
    for i, cue in enumerate(dialogue, 1):
        delay = round((cue["offset"] - start) * 1000)
        label = f"layer{i}" if cue.get("ambience") else f"voice{i}"
        (layers if cue.get("ambience") else voices).append(f"[{label}]")
        stem, gain = cue["stem"], ""
        if not cue.get("ambience"):
            processing = PROCESSING[cue.get("processing", "vintage")]
            stem = f"voiced-{i:02}-{Path(cue['stem']).stem}.wav"
            run(["-nostdin", "-i", cue["stem"], "-af", f"aformat=sample_rates=48000:channel_layouts=stereo,"
                 f"{processing}anull", stem], directory, "treating the dialogue")
            level = MIXES.get(cue.get("processing"), (VOICE_LUFS,))[0]
            gain = f"volume={max(-12.0, min(18.0, level - loudness(Path(directory) / stem))):.2f}dB,"
        inputs += ["-i", stem]
        filters.append(f"[{i}:a]aformat=sample_rates=48000:channel_layouts=stereo,"
                       f"{gain}adelay={delay}:all=1,apad[{label}]")
    if voices:
        filters.append("".join(voices) + f"amix=inputs={len(voices)}:normalize=0,asplit=2[side][spoken]")
        duck = next((MIXES[cue["processing"]][1] for cue in dialogue if cue.get("processing") in MIXES), DUCK)
        filters.append(f"[0:a][side]sidechaincompress={duck}[bed]")
        parts = ["[bed]", "[spoken]", *layers]
    else:
        parts = ["[0:a]", *layers]
    # The ducked bed and an ambience layer mixed together end ~50 ms early (ffmpeg 9, 13 Dec 2026: 4,797,488 of
    # 4,800,000 samples), and the package refuses a track that changed length. Pad and cut to the track's own
    # sample count: the few samples added fall in its fade-out, so they are silence.
    frames = soundfile.info(Path(directory) / original).frames
    filters.append("".join(parts) + f"amix=inputs={len(parts)}:duration=first:normalize=0,"
                   f"apad,atrim=end_sample={frames}[out]")
    run(["-nostdin", "-i", original, *inputs, "-filter_complex", ";".join(filters), "-map", "[out]",
         destination], directory, "mixing and ducking original dialogue")
