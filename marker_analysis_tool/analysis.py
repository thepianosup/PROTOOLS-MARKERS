from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping, Protocol

_LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class CategoryDetails:
    keyword: str
    count: int
    percentage: float
    secondary_groups: list[tuple[str, int]]


@dataclass(slots=True)
class AnalysisResult:
    generated_at: datetime
    total_markers: int
    with_comments: int
    without_comments: int
    category_count: int
    filtered_category_count: int
    filter_threshold: int
    top_categories: list[CategoryDetails]
    remaining_categories: int
    report_text: str
    export_json: Mapping[str, object]


class MarkerLike(Protocol):
    name: str
    comments: str | None
    time_properties: Any


def _split_words(value: str) -> list[str]:
    return value.strip().split() if value.strip() else []


# Default H marker patterns — markers matching "H <pattern>" are categorized as "h".
# Unmatched "H xxx" markers will use the second word as their category (like D/UD/U).
DEFAULT_H_PATTERNS: list[str] = [
    "h",
    "h pat",
    "h kilka",
    "h jebs",
    "h ciuch",
    "h klask",
    "h wlosy",
    "h wiele",
    "h x2",
    "h twarz",
    "h przyt",
    "h klep",
]

# Module-level configurable list – set via set_h_patterns()
_h_patterns: list[str] = list(DEFAULT_H_PATTERNS)


def set_h_patterns(patterns: list[str]) -> None:
    """Replace the current H-marker patterns used by get_category_keyword."""
    global _h_patterns
    _h_patterns = [p.lower().strip() for p in patterns if p.strip()]


def get_h_patterns() -> list[str]:
    """Return a copy of the current H-marker patterns."""
    return list(_h_patterns)


_H_PATTERNS_PATH = Path.home() / ".marker_analysis_tool" / "h_patterns.json"


def save_h_patterns(patterns: list[str] | None = None) -> None:
    """Persist H patterns to disk. If *patterns* is None, save the current module list."""
    data = patterns if patterns is not None else _h_patterns
    try:
        _H_PATTERNS_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(_H_PATTERNS_PATH, "w", encoding="utf-8") as f:
            json.dump({"patterns": data}, f, indent=2, ensure_ascii=False)
    except Exception as e:
        _LOGGER.error("Failed to save H patterns: %s", e)


def load_h_patterns() -> list[str]:
    """Load H patterns from disk and apply them. Returns the loaded list."""
    if _H_PATTERNS_PATH.exists():
        try:
            with open(_H_PATTERNS_PATH, encoding="utf-8") as f:
                data = json.load(f)
            patterns = data.get("patterns", DEFAULT_H_PATTERNS)
            set_h_patterns(patterns)
            return list(_h_patterns)
        except Exception as e:
            _LOGGER.error("Failed to load H patterns: %s", e)
    return list(DEFAULT_H_PATTERNS)


def is_marker_location(marker: MarkerLike) -> bool:
    """Return True when a memory location represents a Pro Tools marker."""

    prop = getattr(marker, "time_properties", None)
    if prop is None:
        return True

    if isinstance(prop, str):
        normalized = prop.strip().lower()
        if "marker" not in normalized and normalized not in {"tp_marker", "tproperties_marker", "marker"}:
            return False
    elif isinstance(prop, (int, float)):
        try:
            if int(prop) != 1:
                return False
        except (TypeError, ValueError):  # pragma: no cover - defensive fallback
            return False
    else:
        return False

    # Sprawdzamy czy ma główną lokalizację (MainRuler) zamiast NamedRuler
    # W praktyce Pro Tools może zwracać wszystkie jako NamedRuler, więc ta metoda nie jest niezawodna
    # Lepiej polegać na filtrowaniu nazw klipów w main_window.py
    
    return True


def get_category_keyword(marker_name: str | None) -> str | None:
    if not marker_name:
        return None
    trimmed_name = marker_name.strip()
    if not trimmed_name:
        return None

    words = _split_words(trimmed_name)
    lower_name = trimmed_name.lower()
    first_word_lower = words[0].lower() if words else ""

    # Rule 1: exact "h" (standalone) → "h"
    if lower_name == "h":
        return "h"

    # Rule 2: configurable H patterns — match exact name or name+suffix
    for pattern in _h_patterns:
        pat = pattern.lower().strip()
        if not pat or pat == "h":
            continue  # standalone "h" already handled above
        if lower_name == pat or lower_name.startswith(f"{pat} "):
            return "h"

    # Rule 3: D / UD / U prefixes → second word is category
    d_exceptions = {"d", "ud", "u"}
    if first_word_lower in d_exceptions:
        if len(words) > 1 and words[1].strip():
            return words[1].lower()
        return first_word_lower

    # Rule 4: H with unrecognised suffix → second word is category (like D/UD/U)
    if first_word_lower == "h":
        if len(words) > 1 and words[1].strip():
            return words[1].lower()
        return "h"

    return first_word_lower or "(Błąd Kategorii)"


def _group_secondary_names(original_names: Iterable[str]) -> list[tuple[str, int]]:
    d_exceptions = {"d", "ud", "u"}
    stems: dict[str, dict[str, Any]] = {}

    for item in original_names:
        name = item.strip()
        if not name:
            continue
        words = _split_words(name)
        first_word_lower = words[0].lower() if words else ""

        stem = name.lower()
        if len(words) > 1 and first_word_lower in d_exceptions:
            stem = name[len(words[0]) :].strip().lower()
        if not stem:
            stem = name.lower()

        entry = stems.setdefault(stem, {"count": 0, "names": []})
        entry["count"] = int(entry["count"]) + 1
        names_list = entry.setdefault("names", [])
        if isinstance(names_list, list):
            names_list.append(name)
        else:
            entry["names"] = [name]

    groups: list[tuple[str, int]] = []
    for stem, data in stems.items():
        names: list[str] = list(data.get("names", []))  # type: ignore[arg-type]
        count = int(data.get("count", 0))
        if not names:
            continue

        prefixes = {_split_words(n)[0].lower() for n in names if _split_words(n)}
        prefix_candidates = prefixes & d_exceptions
        if prefix_candidates:
            prefix_string = "/".join(sorted(prefix_candidates))
            label = f"{prefix_string} {stem}" if stem else prefix_string
        elif any(len(_split_words(n)) <= 1 for n in names):
            label = names[0]
        else:
            label = stem or names[0]

        groups.append((label, count))

    groups.sort(key=lambda item: item[1], reverse=True)
    return groups


def build_analysis(markers: Iterable[MarkerLike], *, min_occurrences: int = 0) -> AnalysisResult:
    marker_list = [marker for marker in markers if is_marker_location(marker)]

    if not marker_list:
        raise ValueError("Nie znaleziono markerów typu 'Marker'.")

    marker_names: list[str] = []
    category_map: dict[str, dict[str, Any]] = {}

    for marker in marker_list:
        raw_name = getattr(marker, "name", "") or ""
        name = raw_name.strip()
        if not name:
            continue
        marker_names.append(name)

        keyword = get_category_keyword(name)
        if not keyword:
            continue
        bucket = category_map.setdefault(keyword, {"count": 0, "names": []})
        bucket["count"] = int(bucket.get("count", 0)) + 1
        names_list = bucket.setdefault("names", [])
        if isinstance(names_list, list):
            names_list.append(name)
        else:
            bucket["names"] = [name]

    total = len(marker_names)

    if total == 0:
        raise ValueError("Brak nazw markerów do analizy.")

    with_comments = 0
    for marker in marker_list:
        comment = getattr(marker, "comments", None)
        if isinstance(comment, str) and comment.strip():
            with_comments += 1
    without_comments = len(marker_list) - with_comments

    if not category_map:
        raise ValueError("Nie utworzono żadnych kategorii.")

    sorted_categories = sorted(category_map.items(), key=lambda item: int(item[1]["count"]), reverse=True)

    if min_occurrences > 0:
        filtered_categories = [item for item in sorted_categories if int(item[1]["count"]) >= min_occurrences]
        if not filtered_categories:
            raise ValueError(f"Brak kategorii z min. {min_occurrences} wystąpień.")
    else:
        filtered_categories = sorted_categories

    top_categories: list[CategoryDetails] = []
    secondary_cache: dict[str, list[tuple[str, int]]] = {}

    for keyword, data in filtered_categories[:10]:
        count = int(data["count"])  # type: ignore[index]
        percentage = round((count / total) * 100.0, 1) if total else 0.0
        secondary_full = _group_secondary_names(data.get("names", []))  # type: ignore[arg-type]
        secondary_cache[keyword] = secondary_full
        top_categories.append(
            CategoryDetails(
                keyword=keyword,
                count=count,
                percentage=percentage,
                secondary_groups=secondary_full[:3],
            )
        )

    lines: list[str] = ["📊 TOP 10 KATEGORII MARKERÓW"]
    header = f"📍 Total: {total} | 📂 Kategorii: {len(category_map)}"
    if min_occurrences > 0:
        header += f" | 🎚️ Filtr: {len(filtered_categories)}"
    lines.append(header)
    lines.append("")

    rank_icons = ["🥇", "🥈", "🥉"]
    for idx, details in enumerate(top_categories):
        icon = rank_icons[idx] if idx < len(rank_icons) else f"{idx + 1}."
        prefix = f"{icon} "
        lines.append(f"{prefix}\"{details.keyword.upper()}\" → {details.count} ({details.percentage}%)")
        for sec_idx, (label, occurrence) in enumerate(details.secondary_groups):
            connector = "  └─" if sec_idx == len(details.secondary_groups) - 1 else "  ├─"
            lines.append(f"{connector} {label} → {occurrence}x")
        extra_groups = len(secondary_cache.get(details.keyword, [])) - len(details.secondary_groups)
        if extra_groups > 0:
            lines.append(f"  └─ +{extra_groups} innych")
        lines.append("")

    if len(filtered_categories) > 10:
        remainder = len(filtered_categories) - 10
        message = f"📦 +{remainder} innych kategorii"
        if min_occurrences > 0:
            message += f" (filtr ≥{min_occurrences})"
        lines.append(message)
        lines.append("")

    lines.append("💾 Skopiowano do schowka")

    report_text = "\n".join(lines)

    export_json = {
        "timestamp": datetime.utcnow().isoformat() + "Z",
        "version": "custom-pt-analiza",
        "filter": {
            "minOccurrences": min_occurrences,
            "appliedFilter": bool(min_occurrences > 0),
        },
        "session": {
            "totalMarkers": total,
            "allCategoriesCount": len(category_map),
            "filteredCategoriesCount": len(filtered_categories),
            "withComments": with_comments,
            "withoutComments": without_comments,
            "avgPerCategory": round(total / len(category_map), 1) if category_map else 0.0,
        },
        "top5": [
            {
                "category": details.keyword,
                "count": details.count,
                "percentage": details.percentage,
                "topSamples": list(category_map[details.keyword]["names"])[:10],  # type: ignore[index]
            }
            for details in top_categories
        ],
        "allCategories": [
            {
                "category": keyword,
                "count": int(data["count"]),
                "percentage": round((int(data["count"]) / total) * 100.0, 1) if total else 0.0,
            }
            for keyword, data in filtered_categories
        ],
    }

    return AnalysisResult(
        generated_at=datetime.utcnow(),
        total_markers=total,
        with_comments=with_comments,
        without_comments=without_comments,
        category_count=len(category_map),
        filtered_category_count=len(filtered_categories),
        filter_threshold=min_occurrences,
        top_categories=top_categories,
        remaining_categories=max(len(filtered_categories) - 10, 0),
        report_text=report_text,
        export_json=export_json,
    )
