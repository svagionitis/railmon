"""Greek-to-Latin transliteration and timetable station name resolution (Layer 2)."""

from datetime import datetime, timezone
import threading
from typing import Any, Dict, List, Optional
import unicodedata

from railmon.domain.timezone import ATHENS_TZ
from railmon.topology.geometry import build_station_index, normalize_station_key
from railmon.topology.loader import load_stations


def format_timetable_time(raw_time: Any, empty_dash: str = "--:--") -> str:
    """Parse raw timestamp or clock string and format into 'HH:MM' in Europe/Athens time."""
    if not raw_time or str(raw_time).lower() in ("none", "null", ""):
        return empty_dash

    s = str(raw_time).strip()
    if len(s) == 5 and s[2] == ":" and s[:2].isdigit() and s[3:].isdigit():
        return s
    if len(s) == 8 and s[2] == ":" and s[5] == ":" and s[:2].isdigit():
        return s[:5]

    try:
        clean_s = s.replace("Z", "+00:00")
        if "T" in clean_s or " " in clean_s:
            dt = datetime.fromisoformat(clean_s)
            if dt.tzinfo is not None:
                dt_athens = dt.astimezone(ATHENS_TZ)
            else:
                dt_athens = dt.replace(tzinfo=timezone.utc).astimezone(ATHENS_TZ)
            return dt_athens.strftime("%H:%M")
    except (ValueError, TypeError, OSError):
        pass

    if "T" in s:
        part = s.split("T")[-1].replace("Z", "").strip()
        if len(part) >= 5 and part[2] == ":" and part[:2].isdigit() and part[3:5].isdigit():
            return part[:5]

    return empty_dash

_GREEK_TO_LATIN_MAP: Dict[str, str] = {
    "α": "a", "β": "v", "γ": "g", "δ": "d", "ε": "e", "ζ": "z", "η": "i",
    "θ": "th", "ι": "i", "κ": "k", "λ": "l", "μ": "m", "ν": "n", "ξ": "x",
    "ο": "o", "π": "p", "ρ": "r", "σ": "s", "ς": "s", "τ": "t", "υ": "y",
    "φ": "f", "χ": "ch", "ψ": "ps", "ω": "o",
    "ά": "a", "έ": "e", "ή": "i", "ί": "i", "ό": "o", "ύ": "y", "ώ": "o",
    "ϊ": "i", "ϋ": "y", "ΐ": "i", "ΰ": "y",
    "Α": "A", "Β": "V", "Γ": "G", "Δ": "D", "Ε": "E", "Ζ": "Z", "Η": "I",
    "Θ": "Th", "Ι": "I", "Κ": "K", "Λ": "L", "Μ": "M", "Ν": "N", "Ξ": "X",
    "Ο": "O", "Π": "P", "Ρ": "R", "Σ": "S", "Τ": "T", "Υ": "Y", "Φ": "F",
    "Χ": "Ch", "Ψ": "Ps", "Ω": "O",
    "Ά": "A", "Έ": "E", "Ή": "I", "Ί": "I", "Ό": "O", "Ύ": "Y", "Ώ": "O",
}

_STATION_INDEX_LOCK = threading.Lock()
_STATION_INDEX_CACHE: Optional[Dict[str, Any]] = None


def _get_station_index() -> Dict[str, Any]:
    """Retrieve or build the thread-safe station index cache without poisoning on error."""
    global _STATION_INDEX_CACHE
    with _STATION_INDEX_LOCK:
        if _STATION_INDEX_CACHE is not None:
            return _STATION_INDEX_CACHE
        try:
            stations = list(load_stations().values())
            _STATION_INDEX_CACHE = build_station_index(stations)
            return _STATION_INDEX_CACHE
        except (OSError, ValueError, KeyError, TypeError):
            return {}


def transliterate_greek_to_latin(text: str) -> str:
    """Convert Greek text to clean 7-bit ASCII Latin characters."""
    if not text:
        return ""
    result: List[str] = []
    i = 0
    n = len(text)
    while i < n:
        if i + 1 < n:
            pair = text[i : i + 2].lower()
            if pair in ("ου", "ού"):
                result.append("Ou" if text[i].isupper() else "ou")
                i += 2
                continue
        ch = text[i]
        result.append(_GREEK_TO_LATIN_MAP.get(ch, ch))
        i += 1
    decomposed = unicodedata.normalize("NFD", "".join(result))
    return "".join(c for c in decomposed if ord(c) < 128)


def resolve_timetable_station_name(
    stop: Any,
    is_ascii: bool = False,
    empty_dash: str = "—",
    single_name: bool = False,
) -> str:
    """Extract and format the calling station name for a timetable stop record."""
    en: Optional[str] = None
    el: Optional[str] = None
    name: Optional[str] = None

    if isinstance(stop, dict):
        en = stop.get("stationNameEnglish") or stop.get("station_name_en")
        el = stop.get("stationNameGreek") or stop.get("station_name_el") or stop.get("name")
        name = stop.get("name") or stop.get("stationName") or stop.get("station_name")
        stn_obj = stop.get("station")
        if isinstance(stn_obj, dict):
            en = en or stn_obj.get("nameEnglish") or stn_obj.get("name_en")
            el = el or stn_obj.get("nameGreek") or stn_obj.get("name_el") or stn_obj.get("name")
        stn_id_obj = stop.get("stationId")
        if isinstance(stn_id_obj, dict):
            names_obj = stn_id_obj.get("names", {})
            if isinstance(names_obj, dict):
                en = en or names_obj.get("en")
                el = el or names_obj.get("el") or names_obj.get("default")
            name = name or stn_id_obj.get("name")
    else:
        en = getattr(stop, "station_name_en", None)
        el = getattr(stop, "station_name_el", None)
        name = getattr(stop, "station_name", None) or getattr(stop, "name", None)

    if not en and (el or name):
        stn_idx = _get_station_index()
        for candidate in (el, name):
            if candidate and isinstance(candidate, str):
                matched = stn_idx.get(normalize_station_key(candidate))
                if matched:
                    en = matched.name_en
                    if not el:
                        el = matched.name_el
                    break

    if not en and (el or name):
        en = transliterate_greek_to_latin(str(el or name or ""))

    if is_ascii or single_name:
        resolved = en or transliterate_greek_to_latin(str(el or name or "")) or empty_dash
        return transliterate_greek_to_latin(resolved) if is_ascii else resolved

    if en and el and en != el:
        return f"{en} / {el}"

    return en or el or name or empty_dash
