"""
Suggestion Engine v2 - Intelligent marker recommendation system.

Analyzes marker names and suggests ACTUAL SEARCHABLE KEYWORDS based on:
1. Semantic similarity (category grouping)
2. Real marker keyword counts

KEY CHANGE: Suggestions are real keywords found in markers, not abstract categories.
Example: If marker is "PENDRIVE USB", suggest "LAPTOP (12)" because there are 12 markers containing "LAPTOP".
"""

import re
from typing import List, Dict, Tuple, Optional, Set
from dataclasses import dataclass
from collections import defaultdict


@dataclass
class MarkerSuggestion:
    """A suggestion for what to search next."""
    keyword: str  # Actual searchable keyword (e.g. LAPTOP, DLUGOPIS)
    count: int  # How many markers contain this keyword
    reason: str  # Why this is suggested
    score: float  # 0.0 - 1.0, higher = better match


class SuggestionEngine:
    """
    Engine for generating intelligent marker suggestions.
    
    Analyzes marker names to extract keywords and suggests related
    keywords based on semantic categories.
    """
    
    # Markers to ignore (organizational markers)
    IGNORE_MARKERS = {'RECAP', 'SET'}
    
    # Action prefixes - these are NOT searchable keywords (actions, not objects)
    ACTION_PREFIXES = {
        'H', 'D', 'U', 'UD', 'PD', 'PU', 'T', 'OFF', 
        'KILKA', 'WIELE',
        'SPOT',  # spot marker - nie traktuj jako słowo kluczowe
        'PAT',  # poklepywanie/uderzenie lekkie
        'JEBS', 'JEBSY',  # uderzenia
        'SZARP', 'SZARPIE',  # szarpanie
        'PRZYT',  # przytrzymanie
        'RUB',  # rub/pocieranie
        'TAP',  # tapnięcie
        'GRAB', 'GRABS',  # chwytanie
        'HANDLE', 'HANDLING',  # obsługa
        'MVMT', 'MOVEMENT',  # ruch
        'FOLEY',  # foley marker
        'BG', 'BACKGROUND',  # tło
        'SFX', 'FX',  # efekty
        'AMB', 'AMBIENCE',  # ambience
        'SET',  # set marker - ignoruj w sugestiach
    }
    
    # Keywords grouped by semantic category
    # Each keyword in a category can suggest other keywords from same/related categories
    KEYWORD_CATEGORIES = {
        'ELEKTRONIKA': [
            'PENDRIVE', 'USB', 'KABEL', 'LAPTOP', 'KOMPUTER', 'KLAWIATURA', 'KLAW',
            'MYSZ', 'MYSZKA', 'MONITOR', 'EKRAN', 'PLYTA', 'DYSK', 'DRUKARKA', 
            'SKANER', 'ROUTER', 'MODEM', 'LADOWARKA', 'ZASILACZ', 'POWERBANK',
            'TABLET', 'IPAD', 'SLUCHAWKI'
        ],
        'TELEFON': [
            'TELEFON', 'TELE', 'KOMORKA', 'SMARTFON', 'IPHONE'
        ],
        'AUDIO': [
            'SLUCHAWKI', 'GLOSNIK', 'RADIO', 'MIKROFON', 'KOLUMNA', 'WZMACNIACZ'
        ],
        'TV': [
            'TELEWIZOR', 'TV', 'PILOT', 'KAMERA', 'APARAT', 'STATYW', 'PROJEKTOR'
        ],
        'PAPIER': [
            'PAPIER', 'MAPA', 'GAZETA', 'CZASOPISMO', 'LIST', 'KOPERTA', 'KSIAZKA',
            'ZESZYT', 'NOTATNIK', 'KARTKA', 'DOKUMENT', 'FAKTURA', 'RACHUNEK',
            'KALENDARZ', 'PLAKAT', 'FOLDER', 'BROSZURA', 'ULOTKA', 'VISITOWKA',
            'KARTA', 'TECZKA', 'SEGREGATOR', 'AKTA'
        ],
        'PISANIE': [
            'DLUGOPIS', 'OLOWEK', 'PIORO', 'MAZAK', 'MARKER', 'KREDKA', 
            'GUMKA', 'TEMPEROWKA', 'PISAK'
        ],
        'BIURO': [
            'ZSZYWACZ', 'DZIURKACZ', 'NOZYCZKI', 'TASMA', 'KLEJ', 'PIECZATKA',
            'KALKULATOR', 'SPINACZ', 'PINEZKA', 'LINIJKA'
        ],
        'KRZESLO': [
            'KRZESLO', 'KRZES', 'FOTEL', 'TABORET', 'HOKER', 'PUFA'
        ],
        'STOL': [
            'STOL', 'BIURKO', 'LADA', 'STOLIK', 'BLAT', 'KONTUAR'
        ],
        'SZAFA': [
            'SZAFA', 'SZAFKA', 'GARDEROBA', 'WIESZAK'
        ],
        'SZUFLADA': [
            'SZUFLADA', 'KOMODA', 'POLKA'
        ],
        'REGAL': [
            'REGAL', 'POLKA', 'BIBLIOTECZKA'
        ],
        'LAMPA': [
            'LAMPA', 'LAMPKA', 'SWIATLO', 'ZAROWKA', 'KINKIET', 'ZYRANDOL'
        ],
        'LOZKO': [
            'LOZKO', 'LOZE', 'MATERAC'
        ],
        'SOFA': [
            'KANAPA', 'SOFA', 'WERSALKA', 'TAPCZAN', 'PUFA'
        ],
        'DRZWI': [
            'DRZWI', 'KLAMKA', 'ZAMEK', 'KLUCZ', 'ZAWIASA', 'SKRZYDLO'
        ],
        'OKNO': [
            'OKNO', 'SZYBA', 'FIRANKA', 'ZASLONA', 'ROLETA', 'ZALUZJA', 'PARAPET'
        ],
        'BUTELKA': [
            'BUTELKA', 'FLASZKA', 'BANKA', 'KARAFKA'
        ],
        'SZKLO': [
            'SZKLANKA', 'KIELISZEK', 'SZKLO', 'PUCHAR', 'KUFEL'
        ],
        'KUBEK': [
            'KUBEK', 'FILIZANKA', 'CZARKA'
        ],
        'TALERZ': [
            'TALERZ', 'TALERZYK', 'POLMISEK', 'TACA'
        ],
        'MISKA': [
            'MISKA', 'MISECZKA', 'SALATERKA'
        ],
        'GARNEK': [
            'GARNEK', 'RONDEL', 'KOCIOLEK', 'GARNUSZEK'
        ],
        'PATELNIA': [
            'PATELNIA', 'WOK', 'GRILLOWA'
        ],
        'SZTUCCE': [
            'SZTUCCE', 'NOZ', 'WIDELEC', 'LYZKA', 'LYZECZKA', 'LOPAT'
        ],
        'KUCHNIA': [
            'LODOWKA', 'PIEKARNIK', 'KUCHENKA', 'MIKROFALA', 'TOSTER', 'BLENDER',
            'MIKSER', 'ROBOT', 'ZMYWARKA', 'OKAP', 'OTWIERACZ', 'KORKOCIAG',
            'CZAJNIK', 'DZBANEK', 'TERMOS', 'EKSPRES'
        ],
        'OPAKOWANIE': [
            'SLOIK', 'PUSZKA', 'KONSERWA', 'PUDELKO', 'KARTON', 'WOREK', 
            'TORBA', 'REKLAMOWKA', 'FOLIA', 'STYROPIAN', 'FLAKON', 'TUBUS'
        ],
        'BRON': [
            'BRON', 'GUN', 'PISTOLET', 'KARABIN', 'STRZAL', 'NABOJ', 
            'AMUNICJA', 'MAGAZYNEK', 'KABURA', 'KOLBA', 'SPUST', 'LUFA'
        ],
        'CIUCHY': [
            'CIUCH', 'CIUCHY', 'UBRANIE', 'KURTKA', 'PLASZCZ', 'SWETER', 'KOSZULA',
            'BLUZA', 'SPODNIE', 'SUKIENKA', 'SPODNICA', 'MARYNARKA', 'KAMIZELKA',
            'KRAWAT', 'PASEK', 'SZAL', 'APASZKA', 'CHUSTA', 'KOSZULKA'
        ],
        'BUTY': [
            'BUTY', 'BUT', 'OBUWIE', 'SANDALY', 'KALOSZE', 'TRZEWIKI',
            'ADIDASY', 'TENISOWKI', 'KAPCIE', 'KOZAKI', 'SZPILKI', 'TRAMPKI'
        ],
        'AKCESORIA': [
            'SKARPETKI', 'SKARPETY', 'CZAPKA', 'KAPELUSZ', 'REKAWICZKI', 'OKULARY',
            'ZEGAREK', 'PIERSCIONEK', 'NASZYJNIK', 'KOLCZYKI', 'BRANSOLETA',
            'PORTFEL', 'TOREBKA', 'PLECAK', 'WALIZKA', 'TORBA'
        ],
        'POSCIEL': [
            'PODUSZKA', 'KOLDRA', 'KOC', 'PRZESCIERADLO', 'POSCIEL', 'NARZUTA'
        ],
        'PODLOGA': [
            'DYWAN', 'WYKLADZINA', 'PARKIET', 'PANELE', 'PLYTKI', 'CHODNIK'
        ],
        'MEDYCZNE': [
            'MED', 'STRZYKAWKA', 'BANDAZ', 'PLASTER', 'LEK', 'APTECZKA',
            'TERMOMETR', 'CISNIENIOMIERZ', 'INHALATOR', 'KROPLE', 'SYROP',
            'MASC', 'PIGULKA', 'TABLETKA', 'STETOSKOP'
        ],
        'SPORT': [
            'PILKA', 'RAKIETA', 'KIJ', 'ROWER', 'DESKA', 'NARTY', 'LYZWY',
            'HANTLE', 'SZTANGA', 'SKAKANKA', 'MATA', 'KASK', 'ROLKI'
        ],
        'NARZEDZIA': [
            'MLOT', 'MLOTOK', 'SRUBOKRET', 'SZCZYPCE', 'KOMBINERKI', 'PILA',
            'WIERTARKA', 'SZLIFIERKA', 'POZIOMICA', 'MIARKA', 'KLUCZ', 'OBCEGI'
        ],
        'OGROD': [
            'GRABIE', 'LOPATA', 'MOTYKA', 'KOSIARKA', 'SEKATOR', 'KONEWKA',
            'WAZ', 'DONICZKA', 'GRABKI', 'TACZKA'
        ],
        'TRANSPORT': [
            'WOZEK', 'SAMOCHOD', 'AUTO', 'MOTOR', 'SKUTER', 'HULAJNOGA', 'RIKSZA'
        ],
        'ROZNE': [
            'PARASOL', 'LASKA', 'KULA', 'LATARKA', 'ZAPALNICZKA', 'ZAPALKA',
            'SWIECA', 'ZNICZ', 'WIATRAK', 'LUPA'
        ],
    }
    
    # Related categories - items that often appear together
    RELATED_CATEGORIES = {
        'ELEKTRONIKA': ['TELEFON', 'AUDIO', 'TV', 'BIURO'],
        'TELEFON': ['ELEKTRONIKA', 'AUDIO', 'AKCESORIA'],
        'AUDIO': ['ELEKTRONIKA', 'TV', 'TELEFON'],
        'TV': ['ELEKTRONIKA', 'AUDIO', 'SOFA'],
        'PAPIER': ['PISANIE', 'BIURO', 'STOL'],
        'PISANIE': ['PAPIER', 'BIURO', 'STOL'],
        'BIURO': ['PAPIER', 'PISANIE', 'ELEKTRONIKA', 'STOL', 'SZUFLADA'],
        'KRZESLO': ['STOL', 'BIURO', 'SZAFA'],
        'STOL': ['KRZESLO', 'TALERZ', 'SZTUCCE', 'KUBEK', 'SZKLO', 'PAPIER', 'BIURO'],
        'SZAFA': ['CIUCHY', 'SZUFLADA', 'DRZWI'],
        'SZUFLADA': ['SZAFA', 'STOL', 'BIURO'],
        'REGAL': ['PAPIER', 'OPAKOWANIE'],
        'LAMPA': ['STOL', 'LOZKO', 'SOFA'],
        'LOZKO': ['POSCIEL', 'LAMPA'],
        'SOFA': ['TV', 'LAMPA', 'POSCIEL'],
        'DRZWI': ['OKNO', 'SZAFA', 'KRZESLO'],
        'OKNO': ['DRZWI'],
        'BUTELKA': ['KUBEK', 'SZKLO', 'KUCHNIA', 'OPAKOWANIE'],
        'SZKLO': ['BUTELKA', 'KUBEK', 'TALERZ'],
        'KUBEK': ['BUTELKA', 'SZKLO', 'TALERZ', 'KUCHNIA'],
        'TALERZ': ['MISKA', 'SZTUCCE', 'STOL'],
        'MISKA': ['TALERZ', 'KUCHNIA'],
        'GARNEK': ['PATELNIA', 'KUCHNIA', 'SZTUCCE'],
        'PATELNIA': ['GARNEK', 'KUCHNIA'],
        'SZTUCCE': ['TALERZ', 'STOL', 'KUCHNIA'],
        'KUCHNIA': ['GARNEK', 'PATELNIA', 'TALERZ', 'SZTUCCE', 'OPAKOWANIE'],
        'OPAKOWANIE': ['KUCHNIA', 'BUTELKA', 'SZUFLADA'],
        'CIUCHY': ['BUTY', 'AKCESORIA', 'SZAFA'],
        'BUTY': ['CIUCHY', 'AKCESORIA'],
        'AKCESORIA': ['CIUCHY', 'BUTY', 'TELEFON'],
        'POSCIEL': ['LOZKO', 'SOFA'],
        'PODLOGA': ['STOL', 'KRZESLO'],
        'MEDYCZNE': ['OPAKOWANIE'],
        'BRON': [],
        'SPORT': ['CIUCHY', 'BUTY'],
        'NARZEDZIA': ['OGROD', 'SZUFLADA'],
        'OGROD': ['NARZEDZIA'],
        'TRANSPORT': ['AKCESORIA'],
        'ROZNE': [],
    }
    
    def __init__(self):
        self._markers: List[dict] = []
        # keyword -> count of markers containing this keyword
        self._keyword_counts: Dict[str, int] = defaultdict(int)
        # keyword -> category
        self._keyword_to_category: Dict[str, str] = {}
        # Build reverse lookup
        self._build_keyword_lookup()
        
    def _build_keyword_lookup(self):
        """Build reverse lookup from keyword to category."""
        for category, keywords in self.KEYWORD_CATEGORIES.items():
            for kw in keywords:
                self._keyword_to_category[kw.upper()] = category
        
    def set_markers(self, markers: List) -> None:
        """
        Set the list of markers to analyze and count keywords.
        """
        self._markers = []
        self._keyword_counts = defaultdict(int)
        
        for idx, marker in enumerate(markers):
            # Handle different marker formats
            if hasattr(marker, 'name'):
                name = marker.name
            elif isinstance(marker, dict) and 'name' in marker:
                name = marker['name']
            else:
                name = str(marker)
            
            # Skip organizational markers
            if self._should_ignore(name):
                continue
            
            self._markers.append({
                'name': name,
                'original_index': idx,
            })
            
            # Extract and count keywords from marker name
            keywords = self._extract_keywords(name)
            for kw in keywords:
                self._keyword_counts[kw] += 1
    
    def _should_ignore(self, name: str) -> bool:
        """Check if marker should be ignored."""
        name_upper = name.upper().strip()
        for ignore in self.IGNORE_MARKERS:
            if name_upper == ignore or name_upper.startswith(ignore + ' '):
                return True
        return False
    
    def _extract_keywords(self, name: str) -> Set[str]:
        """
        Extract searchable keywords from marker name.
        Returns only significant words (not action prefixes).
        """
        words = name.upper().strip().split()
        keywords = set()
        
        for word in words:
            # Skip action prefixes
            if word in self.ACTION_PREFIXES:
                continue
            # Skip very short words (likely abbreviations)
            if len(word) < 2:
                continue
            # Skip numeric words
            if word.isdigit():
                continue
            keywords.add(word)
        
        return keywords
    
    def _find_keyword_category(self, keyword: str) -> Optional[str]:
        """Find category for a keyword using fuzzy matching."""
        kw_upper = keyword.upper()
        
        # Direct match
        if kw_upper in self._keyword_to_category:
            return self._keyword_to_category[kw_upper]
        
        # Prefix match - check if keyword starts with any known keyword
        for known_kw, category in self._keyword_to_category.items():
            if kw_upper.startswith(known_kw) or known_kw.startswith(kw_upper):
                return category
        
        return None
    
    def _find_category_for_marker(self, marker_name: str) -> Optional[str]:
        """Find category for a marker based on its keywords."""
        keywords = self._extract_keywords(marker_name)
        
        for kw in keywords:
            category = self._find_keyword_category(kw)
            if category:
                return category
        
        return None
    
    # Known action prefixes that modify objects (H=hand, D=down, U=up, etc.)
    MOVEMENT_ACTIONS = {'H', 'D', 'U', 'UD', 'PD', 'PU'}
    
    def _get_keywords_in_category(self, category: str) -> List[str]:
        """Get all keywords from KEYWORD_CATEGORIES for a category."""
        return self.KEYWORD_CATEGORIES.get(category, [])
    
    def _find_action_variants(self, marker_name: str, max_results: int = 3) -> List[MarkerSuggestion]:
        """
        For markers starting with action prefix (H, D, U, UD, PD, PU),
        find other action variants of the same object.
        
        E.g., for "D KRZES" find "H KRZES", "U KRZES", "UD KRZES"
        """
        words = marker_name.upper().strip().split()
        if not words:
            return []
        
        first_word = words[0]
        
        # Check if first word is an action prefix
        if first_word not in self.MOVEMENT_ACTIONS:
            return []
        
        # Get the object part (everything after the action)
        if len(words) < 2:
            # Just action like "H" - find most common objects used with this action
            return self._find_objects_for_action(first_word, max_results)
        
        object_part = ' '.join(words[1:])
        
        # Find other actions with the same object
        suggestions = []
        seen_actions = {first_word}
        
        for action in self.MOVEMENT_ACTIONS:
            if action in seen_actions:
                continue
            
            search_pattern = f"{action} {object_part}"
            count = self._count_markers_starting_with(search_pattern)
            if count > 0:
                seen_actions.add(action)
                suggestions.append(MarkerSuggestion(
                    keyword=search_pattern,
                    count=count,
                    reason=f"Inna akcja ({action})",
                    score=0.95
                ))
        
        # Sort by count
        suggestions.sort(key=lambda s: -s.count)
        return suggestions[:max_results]
    
    def _find_objects_for_action(self, action: str, max_results: int = 3) -> List[MarkerSuggestion]:
        """
        For a lone action like "H", find the most common objects used with it.
        E.g., for "H" find "H STOL", "H KRZES", "H METAL"
        """
        # Count all markers starting with this action
        object_counts: Dict[str, int] = {}
        
        for marker in self._markers:
            name = marker['name'].upper().strip()
            words = name.split()
            if words and words[0] == action and len(words) >= 2:
                # Get the main object (second word)
                obj = words[1]
                if obj not in self.ACTION_PREFIXES:
                    full_pattern = f"{action} {obj}"
                    object_counts[full_pattern] = object_counts.get(full_pattern, 0) + 1
        
        # Sort by count and return top ones
        sorted_objects = sorted(object_counts.items(), key=lambda x: -x[1])
        
        suggestions = []
        for pattern, count in sorted_objects[:max_results]:
            suggestions.append(MarkerSuggestion(
                keyword=pattern,
                count=count,
                reason=f"Popularne z {action}",
                score=0.9
            ))
        
        return suggestions
    
    def _find_actions_for_object(self, object_word: str, max_results: int = 3) -> List[MarkerSuggestion]:
        """
        For a standalone object like "KRZES", find most common actions used with it.
        E.g., for "KRZES" find "D KRZES", "U KRZES", "UD KRZES", "H KRZES"
        """
        object_upper = object_word.upper()
        action_counts: Dict[str, int] = {}
        
        for marker in self._markers:
            name = marker['name'].upper().strip()
            words = name.split()
            # Check if marker starts with action + our object
            if len(words) >= 2 and words[0] in self.MOVEMENT_ACTIONS:
                # Check if second word matches our object (exact or prefix)
                if words[1] == object_upper or words[1].startswith(object_upper):
                    pattern = f"{words[0]} {words[1]}"
                    action_counts[pattern] = action_counts.get(pattern, 0) + 1
        
        # Sort by count and return top ones
        sorted_actions = sorted(action_counts.items(), key=lambda x: -x[1])
        
        suggestions = []
        for pattern, count in sorted_actions[:max_results]:
            action = pattern.split()[0]
            suggestions.append(MarkerSuggestion(
                keyword=pattern,
                count=count,
                reason=f"Akcja {action}",
                score=0.95
            ))
        
        return suggestions
    
    def _count_markers_starting_with(self, prefix: str) -> int:
        """Count markers that start with given prefix."""
        prefix_upper = prefix.upper()
        count = 0
        for marker in self._markers:
            if marker['name'].upper().startswith(prefix_upper):
                count += 1
        return count
    
    def get_suggestions(self, current_marker_name: str, 
                        max_suggestions: int = 2) -> List[MarkerSuggestion]:
        """
        Get suggestions for what to search next based on current marker.
        
        Priority:
        1. For action markers (H, D, U, UD, PD, PU) - suggest other action variants
        2. For object markers - suggest from same category
        3. Fallback to popular keywords
        
        Args:
            current_marker_name: Name of the current/nearest marker
            max_suggestions: Maximum number of suggestions to return
            
        Returns:
            List of MarkerSuggestion objects, sorted by relevance score
        """
        if not self._markers:
            return []
        
        suggestions = []
        seen_keywords = set()
        
        # Check if marker starts with action prefix (H, D, U, UD, PD, PU)
        words = current_marker_name.upper().strip().split()
        first_word = words[0] if words else ""
        
        # PRIORITY 1: For action markers, find other action variants
        if first_word in self.MOVEMENT_ACTIONS:
            action_suggestions = self._find_action_variants(current_marker_name, max_suggestions)
            if action_suggestions:
                return action_suggestions[:max_suggestions]
        
        # PRIORITY 2: For single object keywords (like KRZES, STOL), find action variants
        current_keywords = self._extract_keywords(current_marker_name)
        
        # If marker is just an object (not starting with action), suggest actions with it
        if len(current_keywords) == 1 and first_word not in self.MOVEMENT_ACTIONS:
            object_word = list(current_keywords)[0]
            action_suggestions = self._find_actions_for_object(object_word, max_suggestions)
            if action_suggestions:
                return action_suggestions[:max_suggestions]
        
        # PRIORITY 3: Extract keywords and find same category suggestions
        current_category = self._find_category_for_marker(current_marker_name)
        
        # Mark current keywords as "seen" so they won't be suggested
        for kw in current_keywords:
            seen_keywords.add(kw)
        
        # Find other keywords from SAME category that exist in markers
        if current_category:
            category_keywords = self._get_keywords_in_category(current_category)
            same_cat_suggestions = []
            
            for kw in category_keywords:
                kw_upper = kw.upper()
                if kw_upper in seen_keywords:
                    continue
                if kw_upper in current_keywords:
                    continue
                
                count, actual_kw = self._count_markers_with_keyword(kw_upper)
                # Skip if actual_kw is same as any current keyword (avoid duplicates)
                if actual_kw in seen_keywords or actual_kw in current_keywords:
                    continue
                if count > 0:
                    seen_keywords.add(actual_kw)
                    same_cat_suggestions.append(MarkerSuggestion(
                        keyword=actual_kw,
                        count=count,
                        reason=f"Ta sama kategoria ({current_category})",
                        score=0.9
                    ))
            
            # Sort by count and take top ones
            same_cat_suggestions.sort(key=lambda s: -s.count)
            suggestions.extend(same_cat_suggestions[:max_suggestions])
        
        # PRIORITY 4: Fallback to popular keywords if no suggestions yet
        if len(suggestions) == 0:
            top_keywords = sorted(
                self._keyword_counts.items(),
                key=lambda x: -x[1]
            )
            for kw, count in top_keywords:
                if kw in seen_keywords:
                    continue
                if kw in current_keywords:
                    continue
                if count > 0:
                    seen_keywords.add(kw)
                    suggestions.append(MarkerSuggestion(
                        keyword=kw,
                        count=count,
                        reason="Popularne",
                        score=0.5
                    ))
                    if len(suggestions) >= max_suggestions:
                        break
        
        # Sort by score and count
        suggestions.sort(key=lambda s: (-s.score, -s.count))
        return suggestions[:max_suggestions]
    
    def _count_markers_with_keyword(self, keyword: str) -> tuple[int, str]:
        """
        Count how many markers contain this keyword (or start with it).
        Uses prefix matching for flexibility.
        
        Returns:
            Tuple of (count, actual_keyword_found) - actual_keyword_found is the
            most common real word from markers that was matched.
        """
        kw_upper = keyword.upper()
        
        # Track which actual words matched and how often
        matched_words: Dict[str, int] = {}
        
        # For short keywords (<=3 chars), only do exact match to avoid false positives
        # e.g., "KOC" should not match "KOCIOLEK"
        exact_only = len(kw_upper) <= 3
        
        for marker in self._markers:
            words = marker['name'].upper().split()
            for word in words:
                matched = False
                matched_word = None
                
                # Exact match - always allowed
                if word == kw_upper:
                    matched = True
                    matched_word = word
                # Prefix match - only for longer keywords (>3 chars)
                elif not exact_only and word.startswith(kw_upper):
                    matched = True
                    matched_word = word
                # Reverse prefix match - keyword starts with marker word (min 4 chars)
                elif not exact_only and kw_upper.startswith(word) and len(word) >= 4:
                    matched = True
                    matched_word = word
                
                if matched and matched_word:
                    matched_words[matched_word] = matched_words.get(matched_word, 0) + 1
                    break  # Only count once per marker
        
        if not matched_words:
            return 0, kw_upper
        
        # Total count is sum of all matches
        total_count = sum(matched_words.values())
        
        # Return the most common matched word
        most_common_word = max(matched_words.keys(), key=lambda w: matched_words[w])
        
        return total_count, most_common_word
    
    def get_keyword_stats(self) -> Dict[str, int]:
        """Get statistics about keyword counts."""
        return dict(sorted(self._keyword_counts.items(), key=lambda x: -x[1]))
    
    def get_marker_category(self, marker_name: str) -> Optional[str]:
        """Get the category for a specific marker name."""
        return self._find_category_for_marker(marker_name)
