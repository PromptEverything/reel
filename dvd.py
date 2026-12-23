"""Read DVD title metadata without mounting, extracting, or changing the disc.

Navigation and playback belong to FFmpeg's dvdvideo/libdvdnav demuxer. This
bounded reader only locates IFO files and identifies title aliases and padding.
DVD structures: https://code.videolan.org/videolan/libdvdread
"""
from __future__ import annotations

import contextlib
from pathlib import Path
import re
import struct

BLOCK = 2048
MAX_METADATA = 8 * 1024 * 1024


class DVDError(ValueError):
    pass


def chunk(data, offset, length):
    if offset < 0 or length < 0 or offset + length > len(data):
        raise DVDError('Incomplete DVD title information')
    return data[offset:offset + length]


def u16(data, offset):
    return struct.unpack('>H', chunk(data, offset, 2))[0]


def u32(data, offset):
    return struct.unpack('>I', chunk(data, offset, 4))[0]


def safe_file(path, root):
    """The native DVD reader opens siblings too: reject links and escapes."""
    path, root = Path(path), Path(root).resolve(strict=True)
    path.resolve(strict=True).relative_to(root)
    current = path
    while True:
        if current.is_symlink() or (hasattr(current, 'is_junction') and current.is_junction()):
            raise DVDError('DVD links are not supported; use a regular folder or ISO')
        if current.resolve(strict=True) == root:
            break
        current = current.parent
    if not path.is_file():
        raise DVDError('DVD file is unavailable')
    return path


class Disc:
    def __init__(self, source, root):
        self.source = safe_file(source, root)
        self.root = Path(root)
        self.image = None
        self.files = {}
        if self.source.suffix.lower() == '.iso':
            self.image = self.source.open('rb')
            try:
                self._open_iso()
            except Exception:
                self.image.close()
                raise
        else:
            for p in self.source.parent.iterdir():
                if p.suffix.lower() in ('.ifo', '.bup', '.vob'):
                    safe_file(p, root)
                    self.files[p.name.upper()] = p

    def close(self):
        if self.image:
            self.image.close()

    def _read(self, offset, size):
        if not 0 <= size <= MAX_METADATA or offset < 0 or offset + size > self.source.stat().st_size:
            raise DVDError('Invalid DVD image directory')
        self.image.seek(offset)
        data = self.image.read(size)
        if len(data) != size:
            raise DVDError('Incomplete DVD image')
        return data

    def _directory(self, record):
        extent = int.from_bytes(chunk(record, 2, 4), 'little')
        size = int.from_bytes(chunk(record, 10, 4), 'little')
        data = self._read(extent * BLOCK, size)
        entries = {}
        pos = 0
        while pos < len(data):
            length = data[pos]
            if not length:
                pos = (pos // BLOCK + 1) * BLOCK
                continue
            row = chunk(data, pos, length)
            if length < 34:
                raise DVDError('Invalid DVD image directory entry')
            name = chunk(row, 33, row[32]).decode('ascii', errors='replace').split(';')[0].upper()
            entries[name] = row
            pos += length
        return entries

    def _open_iso(self):
        # DVD-Video images normally carry ISO9660/UDF bridge directories.
        # Do not guess offsets or extract arbitrary files from unknown images.
        for sector in range(16, 48):
            header = self._read(sector * BLOCK, BLOCK)
            if header[1:6] != b'CD001':
                continue
            if header[0] == 1:
                root = self._directory(chunk(header, 156, header[156]))
                if 'VIDEO_TS' not in root:
                    raise DVDError('This ISO does not contain a DVD-Video disc')
                self.files = self._directory(root['VIDEO_TS'])
                return
            if header[0] == 255:
                break
        raise DVDError('This ISO has no readable ISO9660 DVD directory (UDF-only images are not supported yet)')

    def read_ifo(self, name):
        entry = self.files.get(name.upper())
        if entry is None:
            raise DVDError('DVD is missing ' + name)
        if self.image:
            return self._read(int.from_bytes(chunk(entry, 2, 4), 'little') * BLOCK,
                              int.from_bytes(chunk(entry, 10, 4), 'little'))
        if entry.stat().st_size > MAX_METADATA:
            raise DVDError('DVD title information is too large')
        return entry.read_bytes()

    def content_key(self, vts, sequence):
        if not self.image:
            return (vts, sequence)
        # Some images alias the same VOB sectors under several title-set names.
        parts = []
        logical = 0
        for part in range(1, 10):
            record = self.files.get(f'VTS_{vts:02}_{part}.VOB')
            if record is None:
                break
            size = int.from_bytes(chunk(record, 10, 4), 'little') // BLOCK
            extent = int.from_bytes(chunk(record, 2, 4), 'little')
            parts.append((logical, logical + size, extent))
            logical += size
        result = []
        for first, last in sequence:
            if first > last or last >= logical:
                raise DVDError('DVD title refers to missing video data')
            for start, end, extent in parts:
                low, high = max(first, start), min(last + 1, end)
                if low < high:
                    result.append((extent + low - start, extent + high - start))
        return tuple(result)


def dvd_seconds(data):
    def bcd(n):
        if n >> 4 > 9 or n & 15 > 9:
            raise DVDError('Invalid DVD duration')
        return (n >> 4) * 10 + (n & 15)
    hour, minute, second, frames = chunk(data, 0, 4)
    rate = {1: 25, 3: 30000 / 1001}.get(frames >> 6, 25)
    return bcd(hour) * 3600 + bcd(minute) * 60 + bcd(second) + bcd(frames & 63) / rate


def titles(source, root):
    """Return title numbers once per identical content path; omit padding only.

    Same-duration episodes are NOT duplicates. Aliases must reference the same
    entry program and video sector sequence to be collapsed.
    """
    with contextlib.closing(Disc(source, root)) as disc:
        vmg = disc.read_ifo('VIDEO_TS.IFO')
        if chunk(vmg, 0, 12) != b'DVDVIDEO-VMG':
            raise DVDError('Invalid VIDEO_TS.IFO')
        table = u32(vmg, 0xc4) * BLOCK
        count = u16(vmg, table)
        if not 1 <= count <= 99:
            raise DVDError('Invalid DVD title count')
        result, seen, sets = [], set(), {}
        for index in range(count):
            entry = chunk(vmg, table + 8 + 12 * index, 12)
            vts, ttn = entry[6:8]
            if not 1 <= vts <= 99 or not 1 <= ttn <= 99:
                raise DVDError('Invalid DVD title set')
            if vts not in sets:
                sets[vts] = disc.read_ifo(f'VTS_{vts:02}_0.IFO')
            data = sets[vts]
            if chunk(data, 0, 12) != b'DVDVIDEO-VTS':
                raise DVDError('Invalid DVD title information')
            ptt = u32(data, 0xc8) * BLOCK
            pgcit = u32(data, 0xcc) * BLOCK
            if not 1 <= ttn <= u16(data, ptt):
                raise DVDError('Invalid DVD chapter table')
            chapter = ptt + u32(data, ptt + 8 + 4 * (ttn - 1))
            pgcn, pgn = u16(data, chapter), u16(data, chapter + 2)
            if not 1 <= pgcn <= u16(data, pgcit):
                raise DVDError('Invalid DVD program chain')
            pgc = pgcit + u32(data, pgcit + 8 + 8 * (pgcn - 1) + 4)
            header = chunk(data, pgc, 236)
            if not 1 <= pgn <= header[2] or not header[3]:
                continue
            duration = dvd_seconds(header[4:8])
            cells = chunk(data, pgc + u16(header, 232), 24 * header[3])
            chunk(data, pgc + u16(header, 230), header[2])
            sequence = tuple((u32(cells, x + 8), u32(cells, x + 20))
                             for x in range(0, len(cells), 24)
                             if dvd_seconds(cells[x + 4:x + 8]) >= 1)
            sequential = all(a[1] < b[0] for a, b in zip(sequence, sequence[1:]))
            key = (pgn, disc.content_key(vts, sequence))
            if key in seen or duration < 1:
                continue
            seen.add(key)
            result.append({'number': index + 1, 'duration': duration, 'sequential': sequential})
        return result


def fingerprint(source, root):
    source = safe_file(source, root)
    if source.suffix.lower() == '.iso':
        stat = source.stat()
        return stat.st_mtime, stat.st_size
    files = [safe_file(p, root) for p in source.parent.iterdir()
             if p.suffix.lower() in ('.ifo', '.bup', '.vob')]
    stats = [p.stat() for p in files]
    return max(s.st_mtime for s in stats), sum(s.st_size for s in stats)


def input_path(source):
    source = Path(source)
    return source.parent if source.name.upper() == 'VIDEO_TS.IFO' else source


def input_args(source, title):
    if type(title) is not int or not 1 <= title <= 99:
        raise DVDError('Invalid DVD title number')
    return ['-f', 'dvdvideo', '-title', str(title), '-i', str(input_path(source))]


def display_name(value):
    value = re.sub(r'[._]+', ' ', value)
    value = re.split(r'(?i)\s+-\s+(?:\d+\s+Full\s+DVD|PAL\b|NTSC\b|\(?DVD[- ]?[RD])', value)[0]
    return re.sub(r'\s+', ' ', value).strip(' -')[:250]


def names(source, library):
    source, root = Path(source), Path(library['path'])
    folder = source.parent.parent if source.name.upper() == 'VIDEO_TS.IFO' else source.parent
    disc = display_name(folder.name if folder != root else source.stem)
    relative = folder.relative_to(root)
    series = display_name(relative.parts[0]) if relative.parts else disc
    return disc, series if library['kind'] == 'tv' else ''


def movie_collection(source, root):
    """Group a movie's DVD sides inside its folder, never by title alone."""
    source, root = Path(source), Path(root)
    folder = source.parent.parent if source.name.upper() == 'VIDEO_TS.IFO' else source.parent
    folder.relative_to(root)  # Reject catalog paths outside the configured library.
    disc_folder = re.search(r'(?i)(?:^|[ ._-])(?:side|disc|disk|dvd)[ ._-]*(?:[a-z]|\d+)$', folder.name)
    if disc_folder and folder.parent != root:
        folder = folder.parent
    identity = source if folder == root else folder
    name = source.stem if folder == root else folder.name
    name = re.sub(r'[._]+', ' ', name)
    year = re.search(r'\b((?:19|20)\d{2})\b', name)
    title = name[:year.start()] if year and year.start() else name
    title = re.split(r'(?i)\b(?:DVD[ -]?(?:RIP|R|DL)|PAL|NTSC|1080p|720p|2160p)\b', title)[0]
    title = re.sub(r'\s+', ' ', title).strip(' ()[]-') or name
    import hashlib
    key = hashlib.sha256(str(identity).casefold().encode()).hexdigest()[:32]
    return dict(key=key, title=title, year=year[1] if year else '')


def movie_order(item):
    # Feature-length titles precede short supplements; disc/title order is retained.
    parts = re.split(r'(\d+)', item.get('dvd_source', '').casefold())
    natural = tuple((1, int(p)) if p.isdigit() else (0, p) for p in parts)
    return (item.get('duration', 0) < 1200, natural, item.get('dvd_title', 0), item['id'])
