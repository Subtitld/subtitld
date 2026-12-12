"""Makes the files in this folder for the binary layouts Subtitle Edit only
reads (modules.layouts.binary): none of them is written by Subtitle Edit,
so each is built here byte by byte as its reader in Subtitle Edit's source
(src/libse/SubtitleFormats/<class>.cs) takes them. What Subtitle Edit reads
from each is in binary_expected.json (tests/se_oracle/run.sh read), and
tests/test_layouts_binary.py holds Subtitld to it.

    python tests/formats_se/extra/make_binary.py
"""
import json
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

# The four cues every fixture holds, as in tests/se_oracle/Program.cs, at 25 fps.
CUES = [(1.0, 3.52, ['Hello world.']), (4.0, 6.24, ['Two lines here,', 'second line.']),
        (10.48, 12.0, ['Italic text.']), (3723.04, 3725.52, ['Past an hour.'])]


def hmsf(seconds, fps=25):
    frames = int(round(seconds * fps))
    whole, frame = divmod(frames, fps)
    return whole // 3600, whole // 60 % 60, whole % 60, frame


def chk():
    """Chk.cs: a 256-byte header starting 1D, a block of 15 cue times, then
    a text block a cue."""
    out = bytearray(b'\x1d' + bytes(255))
    times = bytearray(b'\x02' + bytes(127))
    for index, (start, end, _lines) in enumerate(CUES):
        frame = int(round(start * 25))
        at = 2 + index * 8
        times[at + 3], times[at + 5], times[at + 4] = frame >> 16, (frame >> 8) & 0xFF, frame & 0xFF
        times[at + 6] = int(round((end - start) * 25))
    out += times
    texts = [['Hello world.'], ['Two lines here,', 'second line.'], ['\x03Yellow ÔEcole.'], ['Past an hour.']]
    for number, lines in enumerate(texts, 1):
        raw = b'\xfe\x00\x00'.join(line.encode('cp850') for line in lines) + b'\x00'
        block = bytearray(b'\x01\x00' + bytes((len(raw) + 11,)) + struct.pack('>H', number) + bytes(8) + raw)
        out += block + bytes(128 - len(block))
    return bytes(out)


def avid_stl_numbered():
    """AvidStl.cs's second signature: no "850" header, blocks numbered 1, 2, 3."""
    out = bytearray(bytes(1024))
    for number, (start, end, lines) in enumerate(CUES, 1):
        out += bytes((0, number, 0, 0xFF, 0)) + bytes(hmsf(start)) + bytes(hmsf(end)) + b'\x01\x02\x00'
        raw = '\x8a'.join(lines).encode('latin-1')
        out += raw + b'\x8f' * (112 - len(raw))
    return bytes(out)


def wincaps32():
    """WinCaps32.cs: "FCX", then from byte 100 528-byte blocks 10 00 01 with
    TAEMIT (frames, seconds, minutes) and OFf lines of UTF-16."""
    out = bytearray(b'FCX' + bytes(97))
    for start, end, lines in CUES[:3]:
        block = bytearray(b'\x10\x00\x01' + bytes(5))
        h, m, s, f = hmsf(start)
        h2, m2, s2, f2 = hmsf(end)
        block += b'TAEMIT' + bytes(4) + bytes((f, s, m, 0, f2, s2, m2, 0)) + bytes(4)
        for line in lines:
            raw = line.encode('utf-16-le')
            block += b'OFf\x00' + bytes((len(raw) + 2, 0)) + raw + bytes(2)
        out += block + bytes(528 - len(block))
    return bytes(out + bytes(16))


def iai_sub():
    """IaiSub.cs: "IAI_SUBT", from byte 32 each subtitle after eight FF (or
    1A 00 xx xx 00 00), 16-bit frame counts, lines as length-prefixed records."""
    out = bytearray(b'IAI_SUBT' + bytes(24))
    for index, (start, end, lines) in enumerate(CUES):
        if index == 1:
            out += b'\x1a\x00\x07\x07\x00\x00\x00\x00\x00\x00'
        else:
            out += b'\xff' * 8
        out += struct.pack('<HH', int(round(start * 25)) & 0xFFFF, 0) + struct.pack('<HH', int(round(end * 25)) & 0xFFFF, 0)
        out += bytes(8)
        for line in lines:
            raw = line.encode('ascii')
            out += bytes((len(raw) + 7,)) + bytes(6) + raw
        out += b'\x00'
    return bytes(out + bytes(24))


def elr():
    """ELRStudioClosedCaption.cs: "©Elrom Studio" in UTF-16 at byte 6; a
    caption is 00 00 FE FF FF FF and a number, BCD times before it, lines
    as markers with the text a UTF-16 character every 4 bytes."""
    out = bytearray(b'\x05\x01\x0d\x15\x11\x00' + '©Elrom Studio'.encode('utf-16-le'))
    out += bytes(128 - len(out))

    def bcd(seconds):
        h, m, s, f = hmsf(seconds)
        return bytes(int(str(value), 16) for value in (f, s, m, h))
    for number, (start, end, lines) in enumerate(CUES, 1):
        out += bcd(start) + bytes(4) + bcd(end) + b'\x00\x00\xfe\xff\xff\xff' + bytes((0, 0, number)) + bytes(3)
        for line in lines:
            out += bytes((len(line),)) + b'\x09\x00\x44' + bytes(9)
            for char in line:
                out += char.encode('utf-16-le') + bytes(2)
            out += bytes(3)
    out += bytes(max(64, 700 - len(out)))
    return bytes(out)


def timeline_mvt():
    """TimelineMvt.cs: "TPF", title and two languages ended by 06 and a
    byte, subtitles at 05 00 00 with 32-bit times (1/1800 ms) at 6 and 17."""
    out = bytearray(b'TPF' + bytes(6) + b'Oracle\x06\x00English\x06\x00Russian\x06\x00')
    # Times past 2**31 / 1800 ms (about 20 minutes) do not fit the signed
    # count Subtitle Edit reads: the last cue is moved before that.
    for start, end, lines in CUES[:3] + [(723.04, 725.52, CUES[3][2])]:
        record = bytearray(b'\x05\x00\x00\x00' + bytes(22))
        struct.pack_into('<I', record, 6, int(round(start * 1000 * 1800)) & 0xFFFFFFFF)
        struct.pack_into('<I', record, 17, int(round(end * 1000 * 1800)) & 0xFFFFFFFF)
        second = lines[1] if len(lines) > 1 else 'Привет.'
        out += record + b'\x06\x00' + lines[0].encode('cp1252') + b'\x06\x00' + second.encode('cp1251')
    return bytes(out + b'\x05' + b'\x01' * 40)


def pns():
    """Pns.cs: from byte 40, 16-byte heads (seconds, frame), the text in
    Windows-1250, 05 and 0F around italics."""
    out = bytearray(b'\x01\x00' + b'\xff' * 38)
    texts = [b'Hello world.', b'Two lines here,\r\nsecond line.', b'\x05Italic text.\x0f', b'Past an hour.']
    for (start, end, _lines), raw in zip(CUES, texts):
        head = bytearray(16)
        struct.pack_into('<H', head, 2, int(start))
        head[6] = int(round((start - int(start)) * 25))
        struct.pack_into('<H', head, 8, int(end))
        head[12] = int(round((end - int(end)) * 25))
        head[14] = len(raw)
        out += head + raw
    return bytes(out + b'\xff' * 32)


def tmm():
    """PlayCaptionsFreeEditor.cs: 26-byte records (frames in base 255) and an
    .rtf beside it, a paragraph a subtitle."""
    out = bytearray()
    for start, end, _lines in CUES:
        record = bytearray(26)
        for offset, seconds in ((0, start), (4, end)):
            frames = int(round(seconds * 25))
            record[offset], record[offset + 1], record[offset + 2] = frames % 255, frames // 255 % 255, frames // 65025
        record[24:26] = b'\r\n'
        out += record
    body = '\\par\n\\par\n'.join('\\par\n'.join(lines) for _s, _e, lines in CUES) + '\\par\n\\par\n'
    rtf_text = '{\\rtf1\\ansi\\deff0{\\fonttbl{\\f0 Arial;}}\n\\f0\\fs24 ' + body + '}'
    return bytes(out), rtf_text.encode('ascii')


def video_cd_dat():
    """VideoCdDat.cs: 2048-byte sectors of records, times at 22500 a second,
    a record continued on the next as its second line."""
    sector = bytearray(struct.pack('>ii', 0, 0))
    records = [(1.0, 3.52, 'Hello world.', 0, 400), (4.0, 6.24, 'Two lines here,', 1, 400),
               (4.0, 6.24, 'second line.', 0, 430), (10.48, 12.0, 'At the top.', 0, 100),
               (3723.04, 3725.52, 'Past an hour.', 0, 400), (3723.04, 3725.52, 'Same start.', 0, 430)]
    for start, end, text, flag, y in records:
        raw = text.encode('latin-1') + b'\x00'
        sector += bytes((0, flag)) + struct.pack('>HHiiH', 100, y, int(round(start * 22500)), int(round(end * 22500)),
                                                 len(raw)) + raw
    # A zero byte, then nothing but FF: the end of the records.
    sector += b'\x00' + b'\xff' * (2047 - len(sector))
    return bytes(sector)


def ted20():
    """Ted20.cs: "CAPT\\0" "2.", time records from byte 244 (numbered from 1,
    FF FF FF FF for no end), then 64-byte text blocks FF FF 01 01 01."""
    out = bytearray(b'CAPT\x002.' + bytes(237))
    for number, (start, end, _lines) in enumerate(CUES, 1):
        stop = b'\xff\xff\xff\xff' if number == 2 else bytes(hmsf(end))
        out += struct.pack('<H', number) + bytes(4) + bytes(hmsf(start)) + stop
    out += bytes(14)
    for _start, _end, lines in CUES:
        block = bytearray(b'\xff\xff\x01\x01\x01' + bytes(16)) + ' '.join(lines).encode('ascii') + b'\x03'
        out += block + bytes(64 - len(block))
    return bytes(out + b'\xff' + bytes(80))


def wsb():
    """Wsb.cs: a record a line, the text, "     10     ", and the 16 digits
    of the times before 37 01 01 00."""
    lines = []
    for start, end, text in CUES:
        digits = ''.join(f'{value:02d}' for value in hmsf(start) + hmsf(end))
        lines.append(' '.join(text) + '     10     ' + '\x02\x03' + digits + '7\x01\x01\x00' + '\x04\x05')
    return ('\r\n'.join(lines) + '\r\n').encode('latin-1')


def fte():
    """Fte.cs: from byte 2, 73-byte records: two lines of 31 characters, two
    bytes between, a 7-digit start in milliseconds, two bytes."""
    out = bytearray(b'\x00\x00')
    for start, _end, lines in CUES:
        first, second = (lines + [''])[:2]
        out += first.ljust(31).encode('cp1252') + b'  ' + second.ljust(31).encode('cp1252')
        out += f'{int(round(start * 1000)):07d}'.encode('ascii') + b'\r\n'
    return bytes(out + b'\x00')


def se_image_html():
    """SeImageHtmlIndex.cs: Subtitle Edit's OCR window's HTML index of PNGs,
    "#n:start->end" then the <div> with the <img>."""
    lines = ['<html>', '<head><title>Subtitle images</title></head>', '<body>']
    for number, (start, end, _lines) in enumerate(CUES, 1):
        def clock(seconds):
            millis = int(round(seconds * 1000))
            return f'{millis // 3600000:02d}:{millis // 60000 % 60:02d}:{millis // 1000 % 60:02d},{millis % 1000:03d}'
        lines.append(f"#{number}:{clock(start)}->{clock(end)}<div style='text-align:center'>"
                     f"<img src='{number:04d}.png' /></div><br /><hr />")
    lines += ['</body>', '</html>']
    return ('\r\n'.join(lines) + '\r\n').encode('utf-8')


def png():
    """A small PNG with a white bar, for the HTML index's pictures."""
    sys.path.insert(0, str(HERE.parents[2] / 'src'))
    import os
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtGui import QColor, QImage
    image = QImage(64, 16, QImage.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    for x in range(4, 60):
        for y in range(5, 11):
            image.setPixelColor(x, y, QColor(255, 255, 255, 255))
    return image


def main():
    files = {'Chk.chk': chk(), 'AvidStlNumbered.stl': avid_stl_numbered(), 'WinCaps32.w32': wincaps32(),
             'IaiSub.sub': iai_sub(), 'ELRStudioClosedCaption.elr': elr(), 'TimeLineMvt.mvt': timeline_mvt(),
             'Pns.pns': pns(), 'VideoCdDat.dat': video_cd_dat(), 'Ted20.ted': ted20(), 'Wsb.wsb': wsb(),
             'Fte.fte': fte()}
    times, words = tmm()
    files['PlayCaptionsFreeEditor.tmm'] = times
    files['PlayCaptionsFreeEditor.rtf'] = words
    for name, data in files.items():
        (HERE / name).write_bytes(data)
    pictures = HERE / 'se_image_html'
    pictures.mkdir(exist_ok=True)
    (pictures / 'SeImageHtmlIndex.html').write_bytes(se_image_html())
    image = png()
    for number in range(1, len(CUES) + 1):
        image.save(str(pictures / f'{number:04d}.png'))
    print('\n'.join(sorted(files)))


if __name__ == '__main__':
    main()
