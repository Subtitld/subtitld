import os
import hashlib

from subtitld.modules import session


def is_float(element: str) -> bool:
    try:
        float(element)
        return True
    except ValueError:
        return False


def get_timeline_time_str(seconds, ms=False):
    """Function to return timecode from seconds"""
    secs = int(seconds % 60)
    mins = int((seconds / 60) % 60)
    hrs = int((seconds / 60) / 60)
    mss = int(round(float('0.' + str(seconds).split('.', 1)[-1]), 3) * 1000)

    if ms:
        if hrs:
            return "{hh:02d}:{mm:02d}:{ss:02d}.{mss:03d}".format(hh=hrs, mm=mins, ss=secs, mss=mss)
        elif mins:
            return "{mm:02d}:{ss:02d}.{mss:03d}".format(mm=mins, ss=secs, mss=mss)
        else:
            return "{ss:02d}.{mss:03d}".format(ss=secs, mss=mss)
    else:
        if hrs:
            return "{hh:02d}:{mm:02d}:{ss:02d}".format(hh=hrs, mm=mins, ss=secs)
        elif mins:
            return "{mm:02d}:{ss:02d}".format(mm=mins, ss=secs)
        else:
            return "{ss:02d}".format(ss=secs)


def parse_timeline_time_str(text):
    """Seconds from a time as get_timeline_time_str() writes it, typed:
    "04.180", "1:02.5", "01:00:02,000"; None when it is not one."""
    parts = str(text or '').strip().replace(',', '.').split(':')
    if not 1 <= len(parts) <= 3:
        return None
    seconds = 0.0
    for index, part in enumerate(parts):
        last = index == len(parts) - 1
        try:
            value = float(part) if last else int(part)
        except ValueError:
            return None
        if value < 0 or part.strip() != part or not part or (not last and '.' in part):
            return None
        if index and value >= 60:
            return None
        seconds = seconds * 60 + value
    return round(seconds, 3)


def convert_ffmpeg_timecode_to_seconds(timecode):
    """Function to convert ffmpeg timecode to seconds"""
    if timecode:
        final_value = float(timecode.split(':')[-1])
        if timecode.count(':') > 2:
            final_value += int(timecode.split(':')[-2]) * 60.0
        if timecode.count(':') > 3:
            final_value += int(timecode.split(':')[-3]) * 3600.0
        if timecode.count(':') > 4:
            final_value += int(timecode.split(':')[-4]) * 3600.0
        return final_value
    else:
        return False


def get_subtitle_format(subtitle_filepath):
    """The format an extension names, False when none does.

    The first entry to claim an extension keeps it: .sub is MicroDVD and
    .stl is EBU STL, as they were before the player-era formats joined
    the list sharing those extensions. Which format a file really holds
    is a question for its bytes, and file_io asks it there.
    """
    if subtitle_filepath:
        for formt in session.LIST_OF_SUPPORTED_SUBTITLE_EXTENSIONS:
            for ext in session.LIST_OF_SUPPORTED_SUBTITLE_EXTENSIONS[formt]['extensions']:
                if subtitle_filepath.endswith(ext):
                    return formt
    return False


def get_format_from_extension(extension):
    for format in session.LIST_OF_SUPPORTED_SUBTITLE_EXTENSIONS:
        for ext in session.LIST_OF_SUPPORTED_SUBTITLE_EXTENSIONS[format]['extensions']:
            if extension == ext:
                return format
    return 'USF'


def get_cache_key(filepath):
    """Generate a cache key based on file path, size and modification time."""
    try:
        stat = os.stat(filepath)
        file_info = f"{filepath}|{stat.st_size}|{stat.st_mtime}"
        hash_key = hashlib.md5(file_info.encode()).hexdigest()
        return hash_key
    except Exception:
        return None