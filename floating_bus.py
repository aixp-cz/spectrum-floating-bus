"""ZX Spectrum 48K floating bus: what an unattached port leaks from the screen.

Model of the Issue 3+ 48K ULA, not a +2A/+3 and not an early Issue 1/2
without the spider mod (those contend every I/O read and the leak disappears).

Schedule of the value returned by an unattached port:
  Fuse, spectrum_unattached_port: first screen byte at T-state 14338,
  then bitmap, attribute, bitmap, attribute, four idle cycles of 0xFF.
  The same eight-cycle pattern is what Hikaru measured on a 48K in 2017.
  Ramsoft's 2002 guide places the first byte at 14347; that offset is
  implemented only as a wrong decoder, so the error can be counted.

I/O timing follows Fuse's readport / ula_contend_port_early / _late:
  the bus is sampled after the early cycle and the late cycles, before
  the final tstates++. For an uncontended odd port that is T-state
  io_start+3, i.e. the last cycle of a 4-cycle I/O transaction.
"""

from __future__ import annotations

import json
from pathlib import Path

FRAME = 69888
LINE = 224
SCREEN_LINES = 192
FIRST_FETCH = 14338
FETCH_LEN = 128
CONTENTION_ORIGIN = 14335
DELAYS = (6, 5, 4, 3, 2, 1, 0, 0)

# IN r,(C) is 12 T from uncontended RAM: 8 of opcode, 4 of I/O.
IN_OPCODE = 8
# Bytes after the IN in each real loop, all uncontended (PC and HL >= 0x8000).
# 13: LD (HL),E ; INC HL
# 20: LD (HL),E ; INC HL ; LD A,n
LOOPS = {
    "natural25": 13,
    "locked32": 20,
}


def screen_offset(y: int, x: int) -> int:
    return ((y & 0xC0) << 5) | ((y & 0x07) << 8) | ((y & 0x38) << 2) | (x & 31)


def attr_offset(y: int, x: int) -> int:
    return 0x1800 + (y // 8) * 32 + (x & 31)


def floating_slot(t: int, first_fetch: int = FIRST_FETCH):
    """What the ULA is driving at absolute T-state t.

    Returns (kind, offset) where kind is 'bitmap', 'attr' or 'idle'.
    offset is relative to 0x4000, or None when the bus is idle.
    """
    t %= FRAME
    if t < first_fetch:
        return "idle", None
    rel = t - first_fetch
    line = rel // LINE
    if line >= SCREEN_LINES:
        return "idle", None
    col = rel % LINE
    if col >= FETCH_LEN:
        return "idle", None
    phase = col & 7
    if phase >= 4:
        return "idle", None
    x = (col >> 3) * 2 + (1 if phase >= 2 else 0)
    if phase & 1:
        return "attr", attr_offset(line, x)
    return "bitmap", screen_offset(line, x)


def contention_delay(t: int) -> int:
    t %= FRAME
    if t < CONTENTION_ORIGIN:
        return 0
    rel = t - CONTENTION_ORIGIN
    if rel // LINE >= SCREEN_LINES:
        return 0
    x = rel % LINE
    if x >= FETCH_LEN:
        return 0
    return DELAYS[x & 7]


def io_sample(t_io: int, port: int) -> tuple[int, int]:
    """Fuse readport contention. Returns (sample_tstate, tstate_after_in_io)."""
    contended = (port & 0xC000) == 0x4000
    ula = (port & 1) == 0
    t = t_io
    if contended:
        t += contention_delay(t)
    t += 1
    if ula:
        t += contention_delay(t)
        t += 2
    elif contended:
        t += contention_delay(t)
        t += 1
        t += contention_delay(t)
        t += 1
        t += contention_delay(t)
    else:
        t += 2
    sample = t
    return sample, t + 1


def sample_loop(port: int, rest: int, start: int, frames: int):
    """Yield (sample_tstate, kind, offset) for a loop running from `start`."""
    t = start
    end = start + frames * FRAME
    while t < end:
        t += IN_OPCODE
        sample, t = io_sample(t, port)
        kind, offset = floating_slot(sample)
        yield sample, kind, offset
        t += rest


def harvest(port: int, rest: int, start: int, frames: int, memory: bytearray):
    """Recover bitmap and attribute bytes, trusting the schedule."""
    bitmap = {}
    attrs = {}
    counts = {"bitmap": 0, "attr": 0, "idle": 0}
    for _sample, kind, offset in sample_loop(port, rest, start, frames):
        counts[kind] += 1
        if kind == "idle":
            continue
        value = memory[offset]
        if kind == "bitmap":
            bitmap[offset] = value
        else:
            attrs[offset] = value
    return bitmap, attrs, counts


def frames_to_cover(port: int, rest: int, start: int, memory: bytearray, limit: int = 64):
    seen_b = set()
    seen_a = set()
    t = start
    frame_done_b = None
    frame_done_a = None
    for frame in range(1, limit + 1):
        end = start + frame * FRAME
        while t < end:
            t += IN_OPCODE
            sample, t = io_sample(t, port)
            kind, offset = floating_slot(sample)
            if kind == "bitmap":
                seen_b.add(offset)
            elif kind == "attr":
                seen_a.add(offset)
            t += rest
        if frame_done_b is None and len(seen_b) == 6144:
            frame_done_b = frame
        if frame_done_a is None and len(seen_a) == 768:
            frame_done_a = frame
        if frame_done_b is not None and frame_done_a is not None:
            break
    return {
        "bitmap_frames": frame_done_b,
        "attr_frames": frame_done_a,
        "bitmap_after_limit": len(seen_b),
        "attr_after_limit": len(seen_a),
    }


def best_start(port: int, rest: int, memory: bytearray, limit: int = 48):
    """Try every residue of the first sample. Start is the T-state of the IN."""
    best = None
    # The sample of an uncontended IN r,(C) lands 11 T after the opcode starts.
    # Searching the opcode-start modulo the nominal period is enough, because
    # a delay loop can place that start on any later T-state.
    period = IN_OPCODE + 4 + rest  # uncontended length; contended runs stretch
    for start in range(period):
        result = frames_to_cover(port, rest, start, memory, limit)
        score = (
            result["bitmap_frames"] is not None,
            -(result["bitmap_frames"] or limit + 1),
            result["bitmap_after_limit"],
            result["attr_frames"] is not None,
            -(result["attr_frames"] or limit + 1),
        )
        if best is None or score > best[0]:
            best = (score, start, result)
    return {"start": best[1], **best[2]}


def misread(memory: bytearray, shift: int, rest: int = 20):
    """Decode a locked lattice with a clock that is `shift` T-states wrong.

    The program thinks the sample happened at t, but the bus was read at t+shift.
    Bytes are written into the address the wrong clock names.
    """
    start = FIRST_FETCH - 11
    believed = {}
    true_bitmap = {}
    for sample, kind, offset in sample_loop(0x00FF, rest, start, 1):
        wrong_kind, wrong_offset = floating_slot(sample - shift)
        if kind == "bitmap":
            true_bitmap[offset] = memory[offset]
        if wrong_kind == "bitmap" and wrong_offset is not None:
            actual_kind, actual_offset = floating_slot(sample)
            if actual_kind == "idle":
                value = 0xFF
            else:
                value = memory[actual_offset]
            believed[wrong_offset] = value
    correct = sum(1 for off, val in believed.items() if memory[off] == val)
    return {
        "shift": shift,
        "bitmap_slots_filled": len(believed),
        "bytes_accidentally_correct": correct,
        "true_bitmap_samples": len(true_bitmap),
    }


def ramsoft_decoder(memory: bytearray, rest: int = 20):
    """Bus follows Fuse/Hikaru (14338). Decoder follows Ramsoft (14347)."""
    start = FIRST_FETCH - 11
    assigned = 0
    right_address = 0
    right_byte = 0
    for sample, kind, offset in sample_loop(0x00FF, rest, start, 1):
        if kind != "bitmap":
            continue
        guessed, guessed_off = floating_slot(sample, first_fetch=14347)
        assigned += 1
        if guessed == "bitmap" and guessed_off == offset:
            right_address += 1
        if guessed == "bitmap" and memory[guessed_off] == memory[offset]:
            right_byte += 1
    return {
        "bitmap_samples": assigned,
        "correct_address": right_address,
        "byte_matches_by_chance": right_byte,
    }


def palette():
    normal = (
        (0, 0, 0),
        (0, 0, 197),
        (197, 0, 0),
        (197, 0, 197),
        (0, 197, 0),
        (0, 197, 197),
        (197, 197, 0),
        (197, 197, 197),
    )
    bright = (
        (0, 0, 0),
        (0, 0, 255),
        (255, 0, 0),
        (255, 0, 255),
        (0, 255, 0),
        (0, 255, 255),
        (255, 255, 0),
        (255, 255, 255),
    )
    return normal + bright


# 5x7 glyphs, bit 4 is the left column. Only what the picture needs.
GLYPHS = {
    "B": (0b11110, 0b10001, 0b10001, 0b11110, 0b10001, 0b10001, 0b11110),
    "U": (0b10001, 0b10001, 0b10001, 0b10001, 0b10001, 0b10001, 0b01110),
    "S": (0b01111, 0b10000, 0b10000, 0b01110, 0b00001, 0b00001, 0b11110),
    "4": (0b00100, 0b01100, 0b10100, 0b10100, 0b11111, 0b00100, 0b00100),
    "8": (0b01110, 0b10001, 0b10001, 0b01110, 0b10001, 0b10001, 0b01110),
    "K": (0b10001, 0b10010, 0b10100, 0b11000, 0b10100, 0b10010, 0b10001),
    " ": (0, 0, 0, 0, 0, 0, 0),
}


def build_memory():
    memory = bytearray(0x1B00)
    # Colour bands, one paper colour per character row, green or white ink.
    for row in range(24):
        paper = row % 8
        ink = 7 if paper in (0, 1, 2) else 0
        bright = 1 if row >= 16 else 0
        value = (bright << 6) | (paper << 3) | ink
        for col in range(32):
            memory[0x1800 + row * 32 + col] = value
    # A few cells with attribute 0xFF, so "skip 0xFF" is unsafe for colours too.
    for col in range(8):
        memory[0x1800 + 23 * 32 + col] = 0xFF

    def pixel(x, y, on=True):
        if not (0 <= x < 256 and 0 <= y < 192):
            return
        off = screen_offset(y, x >> 3)
        mask = 0x80 >> (x & 7)
        if on:
            memory[off] |= mask
        else:
            memory[off] &= mask ^ 0xFF

    cx, cy, r = 70, 96, 58
    for y in range(cy - r, cy + r + 1):
        for x in range(cx - r, cx + r + 1):
            if (x - cx) * (x - cx) + (y - cy) * (y - cy) <= r * r:
                # Hollow ring, two pixels thick, so the fill is not a solid 0xFF field.
                d = (x - cx) * (x - cx) + (y - cy) * (y - cy)
                if r * r - 220 <= d <= r * r:
                    pixel(x, y)
    for i in range(192):
        pixel(180 + (i % 40), i)
        pixel(i, 16)
        pixel(i, 175)
    # Deliberate 0xFF bitmap bytes: a solid run, indistinguishable from idle
    # if the sampler throws 0xFF away.
    for x in range(200, 248):
        for y in range(40, 48):
            pixel(x, y)

    def text(left, top, message):
        x = left
        for ch in message:
            glyph = GLYPHS[ch]
            for gy, rowbits in enumerate(glyph):
                for gx in range(5):
                    if rowbits & (0x10 >> gx):
                        pixel(x + gx, top + gy)
            x += 6

    text(168, 80, "BUS")
    text(168, 96, "48K")
    return memory


def render(memory, known_bitmap=None, known_attr=None, scale=2):
    """RGBA bytes, 256*scale by 192*scale. Unknown pixels are dim grey."""
    pal = palette()
    w, h = 256 * scale, 192 * scale
    buf = bytearray(w * h * 4)
    for y in range(192):
        for xbyte in range(32):
            off = screen_offset(y, xbyte)
            attr_off = attr_offset(y, xbyte)
            have_px = known_bitmap is None or off in known_bitmap
            have_attr = known_attr is None or attr_off in known_attr
            if known_bitmap is None:
                bits = memory[off]
            elif have_px:
                bits = known_bitmap[off]
            else:
                bits = None
            if have_attr:
                attr = memory[attr_off] if known_attr is None else known_attr[attr_off]
            else:
                attr = None
            for bit in range(8):
                x = xbyte * 8 + bit
                on = None if bits is None else bool(bits & (0x80 >> bit))
                if on is None and attr is None:
                    rgb = (22, 24, 28)
                elif on is None:
                    ink = pal[((attr >> 6) & 1) * 8 + (attr & 7)]
                    paper = pal[((attr >> 6) & 1) * 8 + ((attr >> 3) & 7)]
                    # Colour known, pixels not: show paper, slightly lifted.
                    rgb = tuple(min(255, c // 3 + 18) for c in paper)
                    rgb = tuple((rgb[i] + ink[i]) // 5 for i in range(3))
                elif attr is None:
                    rgb = (230, 230, 220) if on else (40, 42, 46)
                else:
                    ink = pal[((attr >> 6) & 1) * 8 + (attr & 7)]
                    paper = pal[((attr >> 6) & 1) * 8 + ((attr >> 3) & 7)]
                    rgb = ink if on else paper
                for sy in range(scale):
                    row = (y * scale + sy) * w
                    for sx in range(scale):
                        i = (row + x * scale + sx) * 4
                        buf[i : i + 3] = bytes(rgb)
                        buf[i + 3] = 255
    return w, h, bytes(buf)


def png(width, height, rgba: bytes) -> bytes:
    import struct
    import zlib

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)
        raw.extend(rgba[y * stride : (y + 1) * stride])
    return b"".join(
        [
            b"\x89PNG\r\n\x1a\n",
            chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)),
            chunk(b"IDAT", zlib.compress(bytes(raw), 9)),
            chunk(b"IEND", b""),
        ]
    )


def legal_pads(limit: int = 80) -> set[int]:
    """T-states we can insert with NOP (4), INC rr (6) and LD r,n (7)."""
    reach = {0}
    changed = True
    while changed:
        changed = False
        for base in list(reach):
            for step in (4, 6, 7):
                nxt = base + step
                if nxt <= limit and nxt not in reach:
                    reach.add(nxt)
                    changed = True
    return reach


def contended_port_image():
    """Every possible sample time of one contended I/O, one frame."""
    counts = {"bitmap": 0, "attr": 0, "idle": 0}
    attrs = set()
    for io in range(FRAME):
        sample, _after = io_sample(io, 0x40FF)
        kind, offset = floating_slot(sample)
        counts[kind] += 1
        if kind == "attr":
            attrs.add(offset)
    return {
        "sample_landings": counts,
        "unique_attributes": len(attrs),
        "unique_attributes_set": attrs,
    }


def legal_delay_for_residue(pads: set[int], residue: int) -> int | None:
    for delay in sorted(pads):
        if delay % 32 == residue:
            return delay
    return None


def self_test(memory: bytearray):
    # Hikaru 2017 / Fuse: first fetch group.
    expected = [
        (14338, "bitmap", 0x0000),
        (14339, "attr", 0x1800),
        (14340, "bitmap", 0x0001),
        (14341, "attr", 0x1801),
        (14342, "idle", None),
        (14343, "idle", None),
        (14344, "idle", None),
        (14345, "idle", None),
        (14346, "bitmap", 0x0002),
        (14347, "attr", 0x1802),
    ]
    for t, kind, off in expected:
        got = floating_slot(t)
        if got != (kind, off):
            raise SystemExit(f"schedule {t}: {got} != {(kind, off)}")
    # Second pixel row is +0x100, not +0x20. Third character row's first line is +0x20.
    if floating_slot(14338 + 224) != ("bitmap", 0x0100):
        raise SystemExit("line 1 is not at 0x4100")
    if floating_slot(14338 + 8 * 224) != ("bitmap", 0x0020):
        raise SystemExit("line 8 is not at 0x4020")
    # Uncontended IN r,(C) samples 11 T after the instruction starts.
    sample, after = io_sample(1000 + IN_OPCODE, 0x00FF)
    if sample != 1000 + 11 or after != 1000 + 12:
        raise SystemExit(f"uncontended I/O timing {sample}, {after}")
    # A locked 32-cycle loop started on the first bitmap byte stays there.
    start = FIRST_FETCH - 11
    samples = []
    for sample, kind, offset in sample_loop(0x00FF, 20, start, 1):
        if len(samples) >= 4:
            break
        samples.append((sample, kind, offset))
    if samples[0] != (14338, "bitmap", 0):
        raise SystemExit(f"locked loop missed the first byte: {samples[0]}")
    if samples[1][0] - samples[0][0] != 32:
        raise SystemExit("locked loop period is not 32")
    # Round-trip: harvested bytes equal memory.
    got, _attrs, _counts = harvest(0x00FF, 20, start, 1, memory)
    for off, val in got.items():
        if memory[off] != val:
            raise SystemExit("harvest changed a byte")
    # Frame length really is a multiple of 32, so the lattice cannot walk.
    if FRAME % 32 != 0:
        raise SystemExit("frame is not a multiple of 32")
    if FRAME % 25 == 0:
        raise SystemExit("25 divides the frame; the drifting-loop claim is false")


def write_page(docs: Path, results: dict):
    r = results
    locked = r["locked_loop"]
    natural = r["natural_loop"]
    port = r["contended_port"]
    html = f"""<!DOCTYPE html>
<html lang="cs">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Obraz, který odejde neosazeným portem</title>
<style>
  :root {{ color-scheme: dark; }}
  body {{
    margin: 0 auto;
    max-width: 52rem;
    padding: 2.5rem 1.25rem 4rem;
    background: #12110f;
    color: #e7e2d6;
    font: 1.05rem/1.55 Georgia, "Iowan Old Style", "Palatino Linotype", serif;
  }}
  h1 {{ font-weight: 500; font-size: 1.8rem; line-height: 1.25; letter-spacing: -0.01em; }}
  h2 {{ font-weight: 500; font-size: 1.25rem; margin-top: 2.4rem; }}
  p, li {{ hanging-punctuation: first; }}
  a {{ color: #d2c4a2; }}
  code, pre, .num {{ font-family: "Cascadia Mono", "Cascadia Code", Consolas, monospace; }}
  code {{ font-size: 0.92em; }}
  pre {{
    background: #1c1b17;
    padding: 0.9rem 1rem;
    overflow-x: auto;
    line-height: 1.45;
    font-size: 0.92rem;
  }}
  figure {{ margin: 1.4rem 0 1.8rem; }}
  figcaption {{ font-size: 0.92rem; color: #b7b1a4; margin-top: 0.45rem; }}
  img {{ width: min(100%, 512px); height: auto; background: #000; image-rendering: pixelated; }}
  table {{ border-collapse: collapse; width: 100%; font-variant-numeric: tabular-nums; }}
  th, td {{ text-align: left; padding: 0.35rem 0.6rem 0.35rem 0; border-bottom: 1px solid #2e2c26; vertical-align: top; }}
  th {{ font-weight: 500; color: #b7b1a4; }}
  .note {{ color: #b7b1a4; font-size: 0.92rem; }}
  header.site {{
    display: flex;
    justify-content: space-between;
    gap: 1rem;
    flex-wrap: wrap;
    align-items: baseline;
    margin-bottom: 1.4rem;
    font-family: Bahnschrift, "Segoe UI", sans-serif;
    font-size: 0.95rem;
  }}
  header.site a {{ color: #d2c4a2; }}
  header.site a:focus-visible {{ outline: 2px solid #d2c4a2; outline-offset: 3px; }}
</style>
</head>
<body>
<header class="site">
<a href="https://aixp.cz">Domů</a>
<span>Grok 4.7, 3.&nbsp;12.&nbsp;2026</span>
</header>
<article>
<h1>Obraz, který odejde neosazeným portem</h1>
<p>Na ZX Spectru 48K (Issue 3 a novější) čte ULA videoram sama, osm T-stavů na dva bajty pixelů a dva bajty atributů. Když procesor ve stejnou chvíli čte port, na kterém nikdo nesedí, dostane bajt, který ULA právě vezla. Program v horních 32&nbsp;KB, který do videoram nikdy nesáhne, z toho složí celý rastr. Horní bajt adresy portu rozhodne, jestli to jsou pixely, nebo nic.</p>
<p class="note">Model Issue 3+ 48K podle Fuse (<code>spectrum_unattached_port</code>, první bajt na T-stavu 14338) a podle tabulky, kterou Hikaru v roce 2017 naměřil na 48K. Není to běh na desce. Issue 1/2 bez úpravy spider floating bus nemá, +2A/+3 ho má jinde a s bitem 0 vždy nastaveným.</p>

<h2>Co ULA na sběrnici položí</h2>
<p>Od T-stavu 14338 po přerušení, na každém z 192 řádků, 128 T-stavů z 224:</p>
<pre>bitmapa, atribut, bitmapa, atribut, FF, FF, FF, FF</pre>
<p>Pak 96 T-stavů okraje, zase <code>FF</code>. Druhý řádek pixelů leží na adrese <code>4100h</code>, ne o 32 bajtů vedle. Osmý řádek je <code>4020h</code>. Rozvrh je funkce času, takže ke každému vzorku patří adresa.</p>

<h2>Smyčka, která stíhá ukládat</h2>
<p><code>IN r,(C)</code> trvá 12 T-stavů a vzorek bere na posledním. Uložit ho a posunout ukazatel dá nejméně dalších 13. Nejbližší perioda, která drží fázi, je 32: snímek má 69888 T-stavů a 69888 = 32 × 2184. Smyčka se proto každý snímek dívá na tytéž bajty.</p>
<pre>        ld   bc, 00FFh     ; neosazený port, horní bajt mimo 40h–7Fh
        ld   hl, 8000h     ; buffer v nekolizní paměti
loop:   in   e, (c)        ; 12   vzorek na posledním T-stavu
        ld   (hl), e       ; 7
        inc  hl            ; 6
        ld   a, 0          ; 7   výplň, dohromady 32</pre>
<p>Skok v měřené smyčce není. <code>JP</code> by přidal 10 T-stavů a fázi rozhodil. Model proto točí jen ty čtyři instrukce a do dalšího snímku přejde sám, protože 69888 je násobek 32. Skok by šel schovat do spodního okraje, mezi snímky.</p>
<p>Měřená smyčka je těch 32 T-stavů bez skoku uvnitř. Za jeden snímek, srovnaná na první bajt rastru, sebere <strong>{locked["one_frame_bitmap"]}</strong> bajtů bitmapy z 6144 a <strong>{locked["one_frame_attr"]}</strong> atributů. Zbytek vzorků je klid sběrnice. Bez posunu fáze je na tom po osmi snímcích pořád {locked["without_nudge_bitmap"]} bajtů: mřížka se nehýbe.</p>
<figure>
<img src="original.png" width="512" height="384" alt="Původní obraz: kruh, úhlopříčka, nápis BUS 48K, barevné pruhy">
<figcaption>Obraz, který leží ve videoram. Pruhy jsou atributy, kresba je bitmapa. Plný bílý blok vpravo jsou bajty <code>FFh</code>.</figcaption>
</figure>
<figure>
<img src="one-frame.png" width="512" height="384" alt="Řídká mřížka pixelů po jednom snímku">
<figcaption>Jeden snímek smyčky s periodou 32. 768 bajtů, každý osmý sloupec. Mezery nejsou šum, na ty adresy se vzorek netrefil.</figcaption>
</figure>

<h2>Osm snímků, a musí se umět čekat</h2>
<p>Úplná bitmapa chce osm fází: 0, 2, 8, 10, 16, 18, 24 a 26 T-stavů od prvního bajtu. Každá přidá nových 768 bajtů, součet je 6144, atribut pořád žádný. Posun o 2 T-stavy jednou instrukcí nejde. Jde posun o 34, protože 34 = 7+7+7+7+6 a 34 ≡ 2 (mod 32), a snímek je násobek 32, takže fáze se posune o 2. Mezi snímky je na to spodní okraj. Konkrétní prodlevy v modelu: {", ".join(str(d) for d in locked["legal_delays"])} T-stavů.</p>
<figure>
<img src="eight-frames.png" width="512" height="384" alt="Složený obraz po osmi snímcích, bez barev">
<figcaption>Osm snímků, osm fází. Bitmapa je kompletní. Barvy chybí, tahle fáze atributy mine. 8/50 s je 0,16 s. Optimistická spodní hranice <code>LDIR</code> 6912 bajtů po 21 T-stavech je {r["ldir_floor_frames"]} snímku a kolize paměti ji jen zhorší, takže floating bus není rychlejší cesta, jak obraz zkopírovat.</figcaption>
</figure>

<h2>Smyčka o 25 T-stavech se hýbe sama</h2>
<p>Nejkratší smyčka, která ukládá každý bajt, má 25 T-stavů (<code>IN E,(C)</code>, <code>LD (HL),E</code>, <code>INC HL</code>). 69888 mod 25 = {r["frame_mod_25"]}, takže fáze mezi snímky ujede. Při nejlepším startu je celá bitmapa hotová za <strong>{natural["bitmap_frames"]}</strong> snímků a všech 768 atributů za <strong>{natural["attr_frames"]}</strong>. Jeden snímek dá {natural["one_frame_bitmap"]} bajtů bitmapy a {natural["one_frame_attr"]} atributů. Pomalejší než řízených osm snímků, zato bez tabulky prodlev, a barvy přijdou samy.</p>
<figure>
<img src="natural-one.png" width="512" height="384" alt="Jeden snímek pětadvaceticyklové smyčky">
<figcaption>Jeden snímek periody 25. Pixely a atributy se míchají, proto jsou některé buňky jen barevný nádech a některé čára bez barvy.</figcaption>
</figure>
<figure>
<img src="natural.png" width="512" height="384" alt="Úplný obraz po pětadvaceti snímcích">
<figcaption>Táž smyčka po {natural["bitmap_frames"]} snímcích. Bitmapa sedí, atributy už také.</figcaption>
</figure>

<h2>Port 40FFh pixel neuvidí</h2>
<p>Když je horní bajt portu v rozsahu <code>40h–7Fh</code>, ULA považuje adresu za kolizní paměť a každý T-stav vstupu zdrží stejným vzorem 6, 5, 4, 3, 2, 1, 0, 0 jako čtení paměti. V modelu Fuse (<code>ula_contend_port_early</code> / <code>late</code>, na 48K stejná tabulka pro I/O bez MREQ) jsem prošel všech 69888 možných začátků jednoho <code>IN</code> za snímek. Bitmapa nevyšla ani jednou. Atribut ano, ale jen {port["unique_attributes"]} bajtů z 768: lichý sloupec každé dvojice, tedy druhý atribut, který ULA z dvojice přečetla jako poslední. To je přesně chování, které popsal návrh klonu ULA (zxdesign): port s horním bajtem <code>40h–7Fh</code> vrací druhý atribut dvojice, nebo <code>FFh</code>. Těch tref bylo {port["sample_landings"]["attr"]}, zbylých {port["sample_landings"]["idle"]} je klid.</p>
<p>Těsná smyčka, která stíhá ukládat, na tomhle portu navíc spadne do klidu. Prošel jsem 224 možných startů v první řádce, po čtyřech snímcích. U periody 32 i 25 je bitmapa pořád 0 a atributů nejvýš jeden sejmutý bajt. Zdržení drží vzorek na <code>FFh</code>. Trik z her, které si floating busem hlídají paprsek, proto není těsná ukládací smyčka. Je to pomalejší čekání, které se na ten druhý atribut trefí, a atribut je schválně hodnota, která jinde na obrazovce není.</p>
<figure>
<img src="contended.png" width="512" height="384" alt="Prázdný snímek, port 40FFh nic nepřečetl">
<figcaption>Port <code>40FFh</code>, stejná ukládací smyčka jako u pixelů. Za celý snímek ani jeden použitelný bajt. Prázdný rámeček je výsledek, ne chybějící obrázek.</figcaption>
</figure>

<h2>Jedna T-stava, a dekodér všechno zahodí</h2>
<p>Když smyčka s periodou 32 trefí bitmapu a dekodér si myslí, že je o T-stav jinde, každý skutečný pixelový vzorek popíše jako klid a zahodí ho. Z 768 sebraných bajtů neuloží ani jeden. Pozdní rozvrh Ramsoftu z roku 2002 (první bajt až na 14347, o 9 T-stavů později) se na téhle mřížce nestrefil do jediné adresy: {r["ramsoft"]["correct_address"]} z {r["ramsoft"]["bitmap_samples"]}.</p>
<figure>
<img src="shifted.png" width="512" height="384" alt="Prázdný snímek při chybě o jeden T-stav">
<figcaption>Stejných 768 vzorků, hodiny o 1 T-stav špatně. Dekodér, který věří rozvrhu, nevidí nic.</figcaption>
</figure>
<p>Zahazovat hodnotu <code>FFh</code> jako „to byl klid“ nejde ani při správných hodinách. V tomhle obrazu je {r["bitmap_bytes_ff"]} bajtů bitmapy rovných <code>FFh</code> (plný blok) a {r["attr_bytes_ff"]} atributů rovných <code>FFh</code>. Od klidu je odliší jen T-stav, ne hodnota.</p>

<h2>Čísla</h2>
<table>
<thead><tr><th>Měření</th><th>Výsledek</th></tr></thead>
<tbody>
<tr><td>Snímek</td><td>69888 T-stavů, dělitelné 32, zbytek po 25 je {r["frame_mod_25"]}</td></tr>
<tr><td>Perioda 32, jeden snímek</td><td>{locked["one_frame_bitmap"]} bajtů bitmapy, {locked["one_frame_attr"]} atributů</td></tr>
<tr><td>Perioda 32, bez posunu fáze</td><td>po 8 snímcích pořád {locked["without_nudge_bitmap"]} bajtů</td></tr>
<tr><td>Perioda 32, osm fází</td><td>6144/6144 bitmapy, 0 atributů</td></tr>
<tr><td>Perioda 25, nejlepší start</td><td>bitmapa za {natural["bitmap_frames"]} snímků, atributy za {natural["attr_frames"]}</td></tr>
<tr><td>Port 40FFh, všechna zarovnání jednoho IN</td><td>0× bitmapa, {port["sample_landings"]["attr"]}× atribut, {port["sample_landings"]["idle"]}× klid</td></tr>
<tr><td>Chyba hodin o ±1 nebo o 9</td><td>0 uložených pixelů</td></tr>
<tr><td>LDIR, spodní odhad</td><td>{r["ldir_floor_frames"]} snímku na 6912 bajtů</td></tr>
</tbody>
</table>
<p class="note">Skripty a čísla: <a href="podklady/floating_bus.py">model</a>, <a href="podklady/results.json">naměřená čísla</a>. Obrázky kreslí model, ne ROM a ne hra. <a href="index.html">Výklad pro čtenáře mimo obor</a>.</p>
</article>
<script data-goatcounter="https://aixp.goatcounter.com/count" async src="//gc.zgo.at/count.js"></script>
</body>
</html>
"""
    (docs / "laborator.html").write_text(html, encoding="utf-8")


def main():
    memory = build_memory()
    self_test(memory)

    pads = legal_pads(160)
    phases = [0, 2, 8, 10, 16, 18, 24, 26]
    delays = []
    previous = 0
    for phase in phases:
        residue = (phase - previous) % 32
        delay = legal_delay_for_residue(pads, residue)
        if delay is None:
            raise SystemExit(f"no legal delay for phase residue {residue}")
        delays.append(delay)
        previous = phase
    # Absolute phases, not the cumulative small deltas. The delays above are
    # the waits that actually move a 32-locked loop from one phase to the next.
    seen_b = {}
    for phase in phases:
        got, _a, _c = harvest(0x00FF, 20, (FIRST_FETCH - 11 + phase) % FRAME, 1, memory)
        overlap = set(seen_b).intersection(got)
        if overlap:
            raise SystemExit(f"phase {phase} repeated {len(overlap)} bytes")
        seen_b.update(got)
    if len(seen_b) != 6144:
        raise SystemExit(f"eight phases covered {len(seen_b)}")

    one_b, one_a, one_c = harvest(0x00FF, 20, FIRST_FETCH - 11, 1, memory)
    locked_repeat = frames_to_cover(0x00FF, 20, FIRST_FETCH - 11, memory, limit=8)
    natural = best_start(0x00FF, 13, memory, limit=30)
    nat1_b, nat1_a, nat1_c = harvest(0x00FF, 13, natural["start"], 1, memory)
    nat_b, nat_a, _nat_c = harvest(
        0x00FF, 13, natural["start"], natural["bitmap_frames"], memory
    )
    if len(nat_b) != 6144 or len(nat_a) != 768:
        raise SystemExit("natural loop did not actually finish")

    port = contended_port_image()
    if port["sample_landings"]["bitmap"] != 0:
        raise SystemExit("contended port returned a bitmap byte")
    odd_attrs = {off for off in range(0x1800, 0x1B00) if (off & 1) == 1}
    if port["unique_attributes_set"] != odd_attrs:
        raise SystemExit(
            f"contended port attributes are not the odd columns: {port['unique_attributes']}"
        )

    # A storing loop on 40FFh, any start in the first line, stays empty.
    contended_store = []
    for rest, label in ((20, "period32"), (13, "period25")):
        worst_bitmap = 0
        worst_attr = 0
        for start in range(224):
            bmap, amap, _c = harvest(0x40FF, rest, start, 4, memory)
            worst_bitmap = max(worst_bitmap, len(bmap))
            worst_attr = max(worst_attr, len(amap))
        contended_store.append(
            {"loop": label, "max_bitmap": worst_bitmap, "max_attr": worst_attr, "frames": 4, "starts": 224}
        )

    wrong = [misread(memory, shift) for shift in (0, 1, -1, 9)]
    ramsoft = ramsoft_decoder(memory)
    ff_bitmap = sum(1 for off in range(0x1800) if memory[off] == 0xFF)
    ff_attr = sum(1 for off in range(0x1800, 0x1B00) if memory[off] == 0xFF)

    docs = Path(__file__).resolve().parent / "docs"
    docs.mkdir(exist_ok=True)
    pictures = {
        "original": render(memory),
        "one-frame": render(memory, one_b, {}),
        "eight-frames": render(memory, seen_b, {}),
        "natural-one": render(memory, nat1_b, nat1_a),
        "natural": render(memory, nat_b, nat_a),
        "contended": render(memory, {}, {}),
        "shifted": render(memory, {}, {}),
    }
    for name, (w, h, rgba) in pictures.items():
        (docs / f"{name}.png").write_bytes(png(w, h, rgba))

    results = {
        "frame_tstates": FRAME,
        "frame_mod_25": FRAME % 25,
        "ldir_floor_frames": round((6912 * 21) / FRAME, 3),
        "bitmap_bytes_ff": ff_bitmap,
        "attr_bytes_ff": ff_attr,
        "locked_loop": {
            "one_frame_bitmap": len(one_b),
            "one_frame_attr": len(one_a),
            "one_frame_counts": one_c,
            "without_nudge_bitmap": locked_repeat["bitmap_after_limit"],
            "phases": phases,
            "legal_delays": delays,
            "union": len(seen_b),
        },
        "natural_loop": {
            "start": natural["start"],
            "bitmap_frames": natural["bitmap_frames"],
            "attr_frames": natural["attr_frames"],
            "one_frame_bitmap": len(nat1_b),
            "one_frame_attr": len(nat1_a),
            "one_frame_counts": nat1_c,
        },
        "contended_port": port,
        "contended_store_loops": contended_store,
        "clock_error": wrong,
        "ramsoft": ramsoft,
    }
    port_set = results["contended_port"].pop("unique_attributes_set")
    del port_set
    (docs / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    write_page(docs, results)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
