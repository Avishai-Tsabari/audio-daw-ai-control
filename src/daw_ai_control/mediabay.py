"""Search Cubase's MediaBay index (a SQLite file) without going through Cubase.

The database format is Steinberg's and undocumented. It was read from Cubase
16; columns are looked up at run time and missing ones are skipped, so a
changed format degrades instead of failing outright.
"""

from __future__ import annotations

import glob
import os
import sqlite3
from pathlib import Path

DB_ENV = "DAW_MEDIABAY_DB"
MAX_LIMIT = 100

# Friendly names for the MediaBay "MediaType" values most worth searching.
MEDIA_TYPES = {
    "audio": ["Audio"],
    "midi_loop": ["MidiLoop"],
    "midi": ["Midi"],
    "preset": ["VstPreset"],
    "track_preset": ["TrackPreset|Audio", "TrackPreset|Instrument", "TrackPreset|Sampler",
                     "TrackPreset|Midi", "TrackPreset|Multi"],
    "fx_chain": ["FxChainPreset"],
    "strip_preset": ["StripPreset"],
    "pattern": ["Patterns|Instrument", "PatternBank|Instrument"],
    "chord_pads": ["ChordPads"],
    "groove_agent": ["GAInstrument", "GAStyle"],
}
# Columns searched by free text, in the order they are reported.
TEXT_COLUMNS = ["FileName", "MusicalCategory", "MusicalInstrument", "MusicalStyle", "MusicalSubStyle",
                "MusicalCharacter", "MediaKeywords", "MediaLibraryName", "PlugInName"]
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
_PITCH = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


class MediaBayError(Exception):
    pass


def find_database() -> Path:
    """The MediaBay index: $DAW_MEDIABAY_DB, else the shared MediaBay Server
    database (Cubase 12 and later), else the newest per-application one."""
    override = os.environ.get(DB_ENV)
    if override:
        path = Path(override)
        if not path.is_file():
            raise MediaBayError(f"{DB_ENV} points to {path}, which does not exist")
        return path
    local = os.environ.get("LOCALAPPDATA", "")
    shared = Path(local) / "Steinberg" / "Steinberg MediaBay Server" / "mediabay3.db"
    if local and shared.is_file():
        return shared
    roaming = os.environ.get("APPDATA", "")
    found = glob.glob(os.path.join(roaming, "Steinberg", "Cubase*", "mediabay3.db")) if roaming else []
    if found:
        return Path(max(found, key=os.path.getmtime))
    raise MediaBayError("No MediaBay database found. Open MediaBay in Cubase once so it builds its "
                        f"index, or set {DB_ENV} to the path of mediabay3.db.")


def parse_key(text: str) -> int:
    """'G#', 'Ab', 'g# minor', 'F#m' -> pitch class 0-11."""
    word = text.strip().split()[0] if text.strip() else ""
    if not word or word[0].upper() not in _PITCH:
        raise MediaBayError(f"key '{text}' is not a note name like C, F# or Bb")
    pitch = _PITCH[word[0].upper()]
    for mark in word[1:]:
        if mark in "#♯":
            pitch += 1
        elif mark in "b♭":
            pitch -= 1
        else:
            break
    return pitch % 12


def search(text: str | None = None, media_type: str | None = None, category: str | None = None,
           style: str | None = None, key: str | None = None, tempo_min: float | None = None,
           tempo_max: float | None = None, limit: int = 25) -> dict:
    path = find_database()
    limit = max(1, min(int(limit), MAX_LIMIT))
    try:
        con = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error as error:
        raise MediaBayError(f"cannot open the MediaBay database {path}: {error}") from None
    try:
        return _search(con, text, media_type, category, style, key, tempo_min, tempo_max, limit)
    except sqlite3.OperationalError as error:
        raise MediaBayError(f"cannot read the MediaBay database ({error}). If MediaBay is "
                            "rescanning, wait for it to finish and try again.") from None
    finally:
        con.close()


def _search(con, text, media_type, category, style, key, tempo_min, tempo_max, limit) -> dict:
    columns = {row[1] for row in con.execute("PRAGMA table_info(media)")}
    if not {"FileName", "url"} <= columns:
        raise MediaBayError("The MediaBay database has a format this version does not know.")
    have = lambda name: name in columns  # noqa: E731
    where, args = [], []

    def any_like(names: list[str], value: str) -> None:
        names = [n for n in names if have(n)]
        where.append("(" + " OR ".join(f'"{n}" LIKE ? ESCAPE \'\\\'' for n in names) + ")")
        pattern = "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        args.extend([pattern] * len(names))

    if have("MediaType"):
        if media_type:
            wanted = MEDIA_TYPES.get(media_type.lower().replace(" ", "_"), [media_type])
            where.append(f'"MediaType" IN ({",".join("?" * len(wanted))})')
            args.extend(wanted)
        else:
            where.append("COALESCE(\"MediaType\", '') <> 'Folder'")
    for word in (text or "").split():
        any_like(TEXT_COLUMNS, word)
    if category:
        any_like(["MusicalCategory", "MusicalInstrument"], category)
    if style:
        any_like(["MusicalStyle", "MusicalSubStyle"], style)
    if key is not None and have("MusicalRootKey"):
        where.append('"MusicalRootKey" >= 0 AND "MusicalRootKey" % 12 = ?')
        args.append(parse_key(key))
    if have("MusicalTempo"):
        if tempo_min is not None:
            where.append('"MusicalTempo" >= ?')
            args.append(float(tempo_min))
        if tempo_max is not None:
            where.append('"MusicalTempo" <= ?')
            args.append(float(tempo_max))

    wanted_cols = ["FileName", "MediaType", "MusicalInstrument", "MusicalCategory", "MusicalSubStyle",
                   "MusicalStyle", "MusicalCharacter", "MusicalTempo", "MusicalBeats", "MusicalSignature",
                   "MusicalRootKey", "MediaLibraryName", "MediaRating", "PlugInName", "MediaDuration",
                   "url", "volume_id"]
    select = [c for c in wanted_cols if have(c)]
    clause = " WHERE " + " AND ".join(where) if where else ""
    total = con.execute(f"SELECT COUNT(*) FROM media{clause}", args).fetchone()[0]
    order = ' ORDER BY COALESCE("MediaRating", 0) DESC, "FileName"' if have("MediaRating") else ' ORDER BY "FileName"'
    rows = con.execute(f'SELECT {",".join(chr(34) + c + chr(34) for c in select)} FROM media'
                       f"{clause}{order} LIMIT ?", args + [limit]).fetchall()
    roots = _volume_roots(con)
    return {"matched": total, "shown": len(rows),
            "results": [_describe(dict(zip(select, row)), roots) for row in rows]}


def _volume_roots(con) -> dict[int, str]:
    try:
        return {vid: root for vid, root in con.execute("SELECT id, root FROM volumes")}
    except sqlite3.Error:
        return {}


def _describe(row: dict, roots: dict[int, str]) -> dict:
    out = {"name": row.get("FileName"), "type": row.get("MediaType")}
    category = row.get("MusicalInstrument") or row.get("MusicalCategory")
    if category:
        out["category"] = category.replace("|", " / ")
    style = row.get("MusicalSubStyle") or row.get("MusicalStyle")
    if style:
        out["style"] = style.replace("|", " / ")
    for field, column in (("character", "MusicalCharacter"), ("library", "MediaLibraryName"),
                          ("plugin", "PlugInName"), ("signature", "MusicalSignature")):
        if row.get(column):
            out[field] = row[column]
    if row.get("MusicalTempo"):
        out["tempo"] = round(row["MusicalTempo"], 2)
    if row.get("MusicalBeats"):
        out["beats"] = row["MusicalBeats"]
    root = row.get("MusicalRootKey")
    if isinstance(root, int) and root >= 0:
        out["key"] = NOTE_NAMES[root % 12]
    if row.get("MediaRating"):
        out["rating"] = row["MediaRating"]
    if row.get("MediaDuration"):
        out["seconds"] = round(row["MediaDuration"], 2)
    out["location"] = _location(row.get("url") or "", roots)
    return out


def _location(url: str, roots: dict[int, str]) -> str:
    """A file path for loose files on disk; 'library' for content inside a
    Steinberg .vstsound container, which only MediaBay can open."""
    if url.startswith("file://"):
        volume, _, rest = url[len("file://"):].partition("/")
        try:
            root = roots.get(int(volume, 16))
        except ValueError:
            root = None
        if root:
            path = os.path.join(root + os.sep, rest.replace("/", os.sep))
            return path if os.path.exists(path) else f"missing file: {path}"
        return "file (location unknown)"
    if url.startswith("vstsound://"):
        return "library"
    return url.split(":", 1)[0] or "unknown"
