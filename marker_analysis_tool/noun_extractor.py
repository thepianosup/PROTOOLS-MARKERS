"""
Noun extraction and translation utilities for marker names.

Uses argostranslate for offline PL->EN translation.
"""
from __future__ import annotations

import json
import logging
import os
import sys
from functools import lru_cache
from pathlib import Path

# CRITICAL: Set BEFORE any argostranslate imports to disable Stanza/spaCy downloads
# This prevents network requests when running offline
os.environ["ARGOS_CHUNK_TYPE"] = "NONE"
os.environ["ARGOS_STANZA_AVAILABLE"] = "0"

_LOGGER = logging.getLogger(__name__)


def _get_bundled_argos_model_path() -> Path | None:
    """
    Get path to bundled Argos Translate model.
    Works both in development and when bundled with PyInstaller.
    """
    # When running in PyInstaller bundle
    if getattr(sys, 'frozen', False):
        base_path = Path(sys._MEIPASS)
        # Prefer root/argos_model, but also check nested path used in dev tree
        candidate_paths = [base_path / 'argos_model', base_path / 'marker_analysis_tool' / 'argos_model']
    else:
        # Development mode - look relative to this file
        base_path = Path(__file__).parent
        candidate_paths = [base_path / 'argos_model']
    
    for model_path in candidate_paths:
        if model_path.exists():
            _LOGGER.info(f"Found bundled Argos model at: {model_path}")
            return model_path
    _LOGGER.warning(f"Bundled Argos model not found. Checked: {candidate_paths}")
    return None


def _ensure_argos_model_installed() -> bool:
    """
    Ensure the Argos Translate model is available.
    Copies bundled model to argos data dir if not already installed.
    """
    try:
        from argostranslate import settings, package
        import shutil
        
        # Check if model is already installed
        installed = package.get_installed_packages()
        for pkg in installed:
            if pkg.from_code == 'pl' and pkg.to_code == 'en':
                _LOGGER.info("PL->EN model already installed")
                return True
        
        # Model not installed - try to install from bundled path (offline)
        bundled_path = _get_bundled_argos_model_path()
        if bundled_path is None:
            _LOGGER.error("No bundled model found and model not installed")
            return False
        
        try:
            _LOGGER.info(f"Installing bundled model from: {bundled_path}")
            if bundled_path.is_file():
                package.install_from_path(str(bundled_path))
            else:
                metadata_path = bundled_path / "metadata.json"
                package_name = "translate-pl_en-1_9"
                if metadata_path.exists():
                    try:
                        with open(metadata_path) as f:
                            metadata = json.load(f)
                        version = str(metadata.get("package_version", "")).replace('.', '_') or "local"
                        from_code = metadata.get("from_code", "pl") or "pl"
                        to_code = metadata.get("to_code", "en") or "en"
                        package_name = f"translate-{from_code}_{to_code}-{version}"
                    except Exception as meta_exc:
                        _LOGGER.warning(f"Failed to read Argos metadata, using default folder name: {meta_exc}")
                target_dir = Path(settings.package_data_dir)
                target_dir.mkdir(parents=True, exist_ok=True)
                target_model_path = target_dir / package_name
                if target_model_path.exists():
                    shutil.rmtree(target_model_path)
                shutil.copytree(bundled_path, target_model_path)
            _LOGGER.info("Bundled Argos model installed (offline)")
            return True
        except Exception as copy_exc:
            _LOGGER.error(f"Failed to install bundled Argos model: {copy_exc}")
            return False
        
    except Exception as e:
        _LOGGER.error(f"Failed to ensure Argos model: {e}")
        return False

# Technical markers to skip in translation (common SFX/Foley annotations)
_SKIP_WORDS: set[str] = {
    'pd', 'pu', 'u', 'ud', 'd', 'h',  # Direction/action markers
    'PD', 'PU', 'U', 'UD', 'D', 'H',  # Uppercase versions
    'med', 'MED',  # Medium
    # Common Polish verbs/actions that shouldn't be treated as nouns
    'rzuca', 'rzucac', 'bierze', 'brac', 'idzie', 'isc',
    'stawia', 'stawiac', 'kladzie', 'klasc', 'wchodzi', 'wychodzi',
    'otwiera', 'otwierac', 'zamyka', 'zamykac',
    'podnosi', 'podnosic', 'opuszcza', 'opuszczac',
    'ciagnie', 'ciagnac', 'pcha', 'pchac',
    'wklada', 'wkladac', 'wyjmuje', 'wyjmowac',
    'siada', 'siadac', 'wstaje', 'wstawac',
    'lezy', 'lezec', 'stoi', 'stac',
    'biegnie', 'biec', 'chodzi', 'chodzic',
    'skacze', 'skakac', 'pada', 'padac',
    'trzyma', 'trzymac', 'puszcza', 'puszczac',
    'wlacza', 'wlaczac', 'wylacza', 'wylaczac',
    'naciska', 'naciskac', 'wciska', 'wciskac',
    'uderza', 'uderzac', 'stuka', 'stukac',
    'puka', 'pukac', 'trzaska', 'trzaskac',
    'zrzuca', 'zrzucac', 'przewraca', 'przewracac',
}

# Mapping Polish characters to ASCII equivalents for matching
_POLISH_TO_ASCII: dict[str, str] = {
    'ą': 'a', 'ć': 'c', 'ę': 'e', 'ł': 'l', 'ń': 'n',
    'ó': 'o', 'ś': 's', 'ź': 'z', 'ż': 'z',
    'Ą': 'A', 'Ć': 'C', 'Ę': 'E', 'Ł': 'L', 'Ń': 'N',
    'Ó': 'O', 'Ś': 'S', 'Ź': 'Z', 'Ż': 'Z',
}


def _normalize_polish(text: str) -> str:
    """Remove Polish diacritics from text for matching."""
    result = text
    for pl_char, ascii_char in _POLISH_TO_ASCII.items():
        result = result.replace(pl_char, ascii_char)
    return result.lower()


def _remove_polish_diacritics(text: str) -> str:
    """Remove Polish diacritics from text, preserving case."""
    result = text
    for pl_char, ascii_char in _POLISH_TO_ASCII.items():
        result = result.replace(pl_char, ascii_char)
    return result


# Polish words commonly used in Foley/SFX markers
# Maps normalized (ASCII) form -> proper Polish word
_POLISH_WORDS: dict[str, str] = {
    # Writing instruments
    'dlugopis': 'długopis',
    'olowek': 'ołówek',
    'pioro': 'pióro',
    'flamaster': 'flamaster',
    'marker': 'marker',
    'kredka': 'kredka',
    
    # Glasses/eyewear
    'okulary': 'okulary',
    'oksy': 'okulary',
    'oks': 'okulary',
    
    # Glass/cup/bottles
    'szklanka': 'szklanka',
    'szkl': 'szklanka',
    'szkla': 'szklanka',
    'butelka': 'butelka',
    'flaszka': 'butelka',
    'kubek': 'kubek',
    'filizanka': 'filiżanka',
    'dzbanek': 'dzbanek',
    'karafka': 'karafka',
    'termos': 'termos',
    'puszka': 'puszka',
    
    # Jewelry
    'bizuteria': 'biżuteria',
    'bizu': 'biżuteria',
    'bransoletka': 'bransoletka',
    'branso': 'bransoletka',
    'branzo': 'bransoletka',
    'naszyjnik': 'naszyjnik',
    'kolczyk': 'kolczyk',
    'kolczyki': 'kolczyki',
    'pierscionek': 'pierścionek',
    'obraczka': 'obrączka',
    'zegarek': 'zegarek',
    'zegar': 'zegar',
    'lancuszek': 'łańcuszek',
    
    # Clothing
    'kurtka': 'kurtka',
    'kurt': 'kurtka',
    'plaszcz': 'płaszcz',
    'spodnie': 'spodnie',
    'spod': 'spodnie',
    'koszula': 'koszula',
    'bluzka': 'bluzka',
    'sweter': 'sweter',
    'sukienka': 'sukienka',
    'spodnica': 'spódnica',
    'marynarka': 'marynarka',
    'kamizelka': 'kamizelka',
    'rekawiczki': 'rękawiczki',
    'czapka': 'czapka',
    'kapelusz': 'kapelusz',
    'szalik': 'szalik',
    'pasek': 'pasek',
    'krawat': 'krawat',
    'skarpetki': 'skarpetki',
    'skarpety': 'skarpety',
    'bielizna': 'bielizna',
    'pizama': 'piżama',
    'szlafrok': 'szlafrok',
    
    # Footwear
    'buty': 'buty',
    'but': 'buty',
    'klapki': 'klapki',
    'klap': 'klapki',
    'sandaly': 'sandały',
    'sanda': 'sandały',
    'kapcie': 'kapcie',
    'trampki': 'trampki',
    'szpilki': 'szpilki',
    'kozaki': 'kozaki',
    'kalosze': 'kalosze',
    'obcasy': 'obcasy',
    
    # Bags
    'torebka': 'torebka',
    'toreb': 'torebka',
    'plecak': 'plecak',
    'plec': 'plecak',
    'walizka': 'walizka',
    'wali': 'walizka',
    'waliz': 'walizka',
    'torba': 'torba',
    'tor': 'torba',
    'reklamowka': 'reklamówka',
    'siatka': 'siatka',
    'worek': 'worek',
    'wor': 'worek',
    'saszetka': 'saszetka',
    'nerka': 'nerka',
    'aktowka': 'aktówka',
    'teczka': 'teczka',
    
    # Keys/locks
    'klucz': 'klucze',
    'klucze': 'klucze',
    'zamek': 'zamek',
    'zam': 'zamek',
    'kolko': 'kółko',
    'brelok': 'brelok',
    'breloczek': 'brelok',
    'klodka': 'kłódka',
    
    # Tech devices
    'telefon': 'telefon',
    'tel': 'telefon',
    'tele': 'telefon',
    'komorka': 'komórka',
    'smartfon': 'smartfon',
    'komputer': 'komputer',
    'komp': 'komputer',
    'laptop': 'laptop',
    'lapt': 'laptop',
    'lapek': 'laptop',
    'tablet': 'tablet',
    'klawiatura': 'klawiatura',
    'myszka': 'myszka',
    'pilot': 'pilot',
    'sluchawki': 'słuchawki',
    'glosnik': 'głośnik',
    'ladowarka': 'ładowarka',
    'kabel': 'kabel',
    'przewod': 'przewód',
    'wtyczka': 'wtyczka',
    'gniazdko': 'gniazdko',
    'wlacznik': 'włącznik',
    'przelacznik': 'przełącznik',
    'kontakt': 'kontakt',
    'przedluzacz': 'przedłużacz',
    
    # Kitchen items
    'talerz': 'talerz',
    'tale': 'talerz',
    'miska': 'miska',
    'garnek': 'garnek',
    'garn': 'garnek',
    'patelnia': 'patelnia',
    'patel': 'patelnia',
    'rondel': 'rondel',
    'czajnik': 'czajnik',
    'ekspres': 'ekspres',
    'toster': 'toster',
    'mikser': 'mikser',
    'blender': 'blender',
    'lodowka': 'lodówka',
    'piekarnik': 'piekarnik',
    'kuchenka': 'kuchenka',
    'mikrofalowka': 'mikrofalówka',
    'sztucce': 'sztućce',
    'sztuc': 'sztućce',
    'widelec': 'widelec',
    'noz': 'nóż',
    'lyzka': 'łyżka',
    'lyzeczka': 'łyżeczka',
    'deska': 'deska',
    'noze': 'noże',
    
    # Furniture
    'krzeslo': 'krzesło',
    'krzes': 'krzesło',
    'stol': 'stół',
    'stolik': 'stolik',
    'biurko': 'biurko',
    'szafa': 'szafa',
    'szaf': 'szafa',
    'szafka': 'szafka',
    'szafk': 'szafka',
    'komoda': 'komoda',
    'polka': 'półka',
    'regal': 'regał',
    'lozko': 'łóżko',
    'kanapa': 'kanapa',
    'sofa': 'sofa',
    'fotel': 'fotel',
    'pufa': 'pufa',
    'stolek': 'stołek',
    'taboret': 'taboret',
    'zyrandol': 'żyrandol',
    'lampa': 'lampa',
    'lampka': 'lampka',
    'zaslona': 'zasłona',
    'firanka': 'firanka',
    'roleta': 'roleta',
    'zaluzja': 'żaluzja',
    'dywan': 'dywan',
    'chodnik': 'chodnik',
    'lustro': 'lustro',
    'obraz': 'obraz',
    'ramka': 'ramka',
    
    # Doors/windows
    'drzwi': 'drzwi',
    'drzw': 'drzwi',
    'okno': 'okno',
    'okn': 'okno',
    'brama': 'brama',
    'furtka': 'furtka',
    'klamka': 'klamka',
    'zawiasy': 'zawiasy',
    'parapet': 'parapet',
    'futryna': 'futryna',
    'prog': 'próg',
    'szyba': 'szyba',
    
    # Paper/documents/office
    'papier': 'papier',
    'pap': 'papier',
    'gazeta': 'gazeta',
    'gazet': 'gazeta',
    'gaze': 'gazeta',
    'ksiazka': 'książka',
    'ksiaz': 'książka',
    'zeszyt': 'zeszyt',
    'notes': 'notes',
    'notatnik': 'notatnik',
    'kartka': 'kartka',
    'koperta': 'koperta',
    'list': 'list',
    'dokument': 'dokument',
    'dokumenty': 'dokumenty',
    'faktura': 'faktura',
    'umowa': 'umowa',
    'formularz': 'formularz',
    'folder': 'folder',
    'segregator': 'segregator',
    'spinacz': 'spinacz',
    'zszywacz': 'zszywacz',
    'dziurkacz': 'dziurkacz',
    'nozyczki': 'nożyczki',
    'tasma': 'taśma',
    'klej': 'klej',
    'gumka': 'gumka',
    'linijka': 'linijka',
    'temperowka': 'temperówka',
    
    # Vehicles
    'samochod': 'samochód',
    'samoch': 'samochód',
    'samo': 'samochód',
    'sam': 'samochód',
    'auto': 'samochód',
    'rower': 'rower',
    'row': 'rower',
    'motor': 'motor',
    'motocykl': 'motocykl',
    'skuter': 'skuter',
    'hulajnoga': 'hulajnoga',
    'wozek': 'wózek',
    'autobus': 'autobus',
    'tramwaj': 'tramwaj',
    'pociag': 'pociąg',
    
    # Trash/garbage
    'smieci': 'śmieci',
    'smiec': 'śmieci',
    'kosz': 'kosz',
    'kubelek': 'kubeł',
    'kubel': 'kubeł',
    'kontener': 'kontener',
    
    # Sports/toys
    'pilka': 'piłka',
    'pil': 'piłka',
    'rakieta': 'rakieta',
    'kij': 'kij',
    'hantle': 'hantle',
    'mata': 'mata',
    'zabawka': 'zabawka',
    'lalka': 'lalka',
    'klocki': 'klocki',
    'puzzle': 'puzzle',
    'gra': 'gra',
    'plansza': 'plansza',
    'kostka': 'kostka',
    'karty': 'karty',
    
    # Tools
    'mlot': 'młot',
    'mlotek': 'młotek',
    'srubokret': 'śrubokręt',
    'wkretarka': 'wkrętarka',
    'wiertarka': 'wiertarka',
    'pila': 'piła',
    'pilnik': 'pilnik',
    'szczypce': 'szczypce',
    'kombinerki': 'kombinerki',
    'klucz': 'klucz',
    'imadlo': 'imadło',
    'szlifierka': 'szlifierka',
    'poziomica': 'poziomica',
    'miarka': 'miarka',
    'tasma': 'taśma',
    'drabina': 'drabina',
    'siekiera': 'siekiera',
    'lopata': 'łopata',
    'grabie': 'grabie',
    'motyka': 'motyka',
    'sekator': 'sekator',
    'waz': 'wąż',
    'konewka': 'konewka',
    
    # Bathroom
    'szczoteczka': 'szczoteczka',
    'pasta': 'pasta',
    'mydlo': 'mydło',
    'recznik': 'ręcznik',
    'suszarka': 'suszarka',
    'grzebien': 'grzebień',
    'szczotka': 'szczotka',
    'golarka': 'golarka',
    'maszynka': 'maszynka',
    'perfumy': 'perfumy',
    'dezodorant': 'dezodorant',
    'krem': 'krem',
    'szampon': 'szampon',
    'odzywka': 'odżywka',
    'lakier': 'lakier',
    'szminka': 'szminka',
    'puder': 'puder',
    'tusz': 'tusz',
    
    # Medical
    'leki': 'leki',
    'tabletki': 'tabletki',
    'strzykawka': 'strzykawka',
    'bandaz': 'bandaż',
    'plaster': 'plaster',
    'termometr': 'termometr',
    'cisnienomierz': 'ciśnieniomierz',
    'wata': 'wata',
    'gaza': 'gaza',
    'kule': 'kule',
    
    # Misc common
    'parasol': 'parasol',
    'parasolka': 'parasolka',
    'laska': 'laska',
    'kula': 'kula',
    'pudlo': 'pudło',
    'pudelko': 'pudełko',
    'karton': 'karton',
    'opakowanie': 'opakowanie',
    'folia': 'folia',
    'worek': 'worek',
    'sznurek': 'sznurek',
    'lina': 'lina',
    'lancuch': 'łańcuch',
    'swieca': 'świeca',
    'swieczka': 'świeczka',
    'zapalka': 'zapałka',
    'zapalniczka': 'zapalniczka',
    'papieros': 'papieros',
    'cygaro': 'cygaro',
    'popielniczka': 'popielniczka',
    'bidon': 'bidon',
    'lod': 'lód',
    'woda': 'woda',
    'slomka': 'słomka',
    
    # Animals
    'pies': 'pies',
    'kot': 'kot',
    'ptak': 'ptak',
    'ryba': 'ryba',
    'kon': 'koń',
    'krowa': 'krowa',
    'swinia': 'świnia',
    'owca': 'owca',
    'koza': 'koza',
    'kura': 'kura',
    'kogut': 'kogut',
    'kaczka': 'kaczka',
    'ges': 'gęś',
    'krolik': 'królik',
    'chomik': 'chomik',
    'mysz': 'mysz',
    'szczur': 'szczur',
    
    # Body parts
    'glowa': 'głowa',
    'reka': 'ręka',
    'noga': 'noga',
    'stopa': 'stopa',
    'dlon': 'dłoń',
    'palec': 'palec',
    'oko': 'oko',
    'ucho': 'ucho',
    'nos': 'nos',
    'usta': 'usta',
    'zeby': 'zęby',
    'jezyk': 'język',
    'szyja': 'szyja',
    'ramie': 'ramię',
    'bark': 'bark',
    'lokiec': 'łokieć',
    'nadgarstek': 'nadgarstek',
    'kolano': 'kolano',
    'kostka': 'kostka',
    'pieta': 'pięta',
    'plecy': 'plecy',
    'brzuch': 'brzuch',
    'klatka': 'klatka',
    'biodro': 'biodro',
    'udo': 'udo',
    'lydka': 'łydka',
    
    # Food/drinks
    'chleb': 'chleb',
    'bulka': 'bułka',
    'bagietka': 'bagietka',
    'ciasto': 'ciasto',
    'tort': 'tort',
    'ciastko': 'ciastko',
    'herbatnik': 'herbatnik',
    'mieso': 'mięso',
    'szynka': 'szynka',
    'kielbasa': 'kiełbasa',
    'bekon': 'bekon',
    'ryba': 'ryba',
    'jajko': 'jajko',
    'jajka': 'jajka',
    'ser': 'ser',
    'maslo': 'masło',
    'mleko': 'mleko',
    'jogurt': 'jogurt',
    'smietana': 'śmietana',
    'sol': 'sól',
    'pieprz': 'pieprz',
    'cukier': 'cukier',
    'maka': 'mąka',
    'ryz': 'ryż',
    'makaron': 'makaron',
    'zupa': 'zupa',
    'sos': 'sos',
    'olej': 'olej',
    'ocet': 'ocet',
    'keczup': 'keczup',
    'majonez': 'majonez',
    'musztarda': 'musztarda',
    
    # Fruits
    'jablko': 'jabłko',
    'gruszka': 'gruszka',
    'pomarancza': 'pomarańcza',
    'cytryna': 'cytryna',
    'banan': 'banan',
    'winogrono': 'winogrono',
    'truskawka': 'truskawka',
    'malina': 'malina',
    'wisnia': 'wiśnia',
    'czeresnia': 'czereśnia',
    'brzoskwinia': 'brzoskwinia',
    'sliwka': 'śliwka',
    'arbuz': 'arbuz',
    'melon': 'melon',
    'ananas': 'ananas',
    'kiwi': 'kiwi',
    'mango': 'mango',
    
    # Vegetables
    'ziemniak': 'ziemniak',
    'marchew': 'marchew',
    'cebula': 'cebula',
    'czosnek': 'czosnek',
    'pomidor': 'pomidor',
    'ogorek': 'ogórek',
    'papryka': 'papryka',
    'kapusta': 'kapusta',
    'salata': 'sałata',
    'szpinak': 'szpinak',
    'brokul': 'brokuł',
    'kalafior': 'kalafior',
    'groszek': 'groszek',
    'fasola': 'fasola',
    'kukurydza': 'kukurydza',
    'burak': 'burak',
    'seler': 'seler',
    'por': 'por',
    'dynia': 'dynia',
    'cukinia': 'cukinia',
    'baklazan': 'bakłażan',
    'rzodkiewka': 'rzodkiewka',
    'pietruszka': 'pietruszka',
    'koperek': 'koperek',
    'grzyb': 'grzyb',
    'pieczarka': 'pieczarka',
    
    # Drinks
    'woda': 'woda',
    'herbata': 'herbata',
    'kawa': 'kawa',
    'sok': 'sok',
    'piwo': 'piwo',
    'wino': 'wino',
    'wodka': 'wódka',
    'whisky': 'whisky',
    'cola': 'cola',
    'lemoniada': 'lemoniada',
    'napoj': 'napój',
    
    # Nature
    'drzewo': 'drzewo',
    'krzak': 'krzak',
    'kwiat': 'kwiat',
    'trawa': 'trawa',
    'lisc': 'liść',
    'galaz': 'gałąź',
    'korzen': 'korzeń',
    'pien': 'pień',
    'kamien': 'kamień',
    'skala': 'skała',
    'piasek': 'piasek',
    'ziemia': 'ziemia',
    'bloto': 'błoto',
    'woda': 'woda',
    'rzeka': 'rzeka',
    'jezioro': 'jezioro',
    'morze': 'morze',
    'deszcz': 'deszcz',
    'snieg': 'śnieg',
    'lod': 'lód',
    'slonce': 'słońce',
    'ksiezyc': 'księżyc',
    'gwiazda': 'gwiazda',
    'niebo': 'niebo',
    'chmura': 'chmura',
    'wiatr': 'wiatr',
    'burza': 'burza',
    'piorun': 'piorun',
    'grzmot': 'grzmot',
    
    # Buildings/places
    'dom': 'dom',
    'mieszkanie': 'mieszkanie',
    'pokoj': 'pokój',
    'kuchnia': 'kuchnia',
    'lazienka': 'łazienka',
    'toaleta': 'toaleta',
    'sypialnia': 'sypialnia',
    'salon': 'salon',
    'korytarz': 'korytarz',
    'schody': 'schody',
    'piwnica': 'piwnica',
    'strych': 'strych',
    'garaz': 'garaż',
    'balkon': 'balkon',
    'taras': 'taras',
    'ogrod': 'ogród',
    'podworko': 'podwórko',
    'plot': 'płot',
    'sciana': 'ściana',
    'sufit': 'sufit',
    'podloga': 'podłoga',
    'dach': 'dach',
    'komin': 'komin',
}

# Lazy loading of heavy dependencies
_nlp = None
_translator = None


def _get_nlp():
    """Lazy load spaCy model."""
    global _nlp
    if _nlp is None:
        try:
            import spacy
            _nlp = spacy.load("pl_core_news_sm")
            _LOGGER.info("Loaded Polish spaCy model")
        except Exception as e:
            _LOGGER.error(f"Failed to load spaCy model: {e}")
            _nlp = False  # Mark as failed
    return _nlp if _nlp else None


def _get_translator():
    """Lazy load offline translator using argostranslate (no network required)."""
    global _translator
    if _translator is None:
        try:
            # First ensure bundled model is installed
            if not _ensure_argos_model_installed():
                _LOGGER.warning("Could not ensure Argos model is installed")
                _translator = False
                return None
            
            # Import after env vars are set (ARGOS_CHUNK_TYPE=NONE)
            import argostranslate.translate
            
            # Get installed languages - this should now work offline
            installed_languages = argostranslate.translate.get_installed_languages()
            _LOGGER.debug(f"Argos installed languages: {[l.code for l in installed_languages]}")
            
            # Find Polish and English
            pl_lang = None
            en_lang = None
            for lang in installed_languages:
                if lang.code == "pl":
                    pl_lang = lang
                elif lang.code == "en":
                    en_lang = lang
            
            if pl_lang and en_lang:
                # Get translation from Polish to English
                translation = pl_lang.get_translation(en_lang)
                if translation:
                    _translator = translation
                    _LOGGER.info("Initialized Argos Translate PL->EN (offline, no SBD)")
                else:
                    _LOGGER.error("PL->EN translation model not found in argostranslate")
                    _translator = False
            else:
                _LOGGER.error(f"Languages not found: PL={pl_lang}, EN={en_lang}")
                _translator = False
                
        except ImportError:
            _LOGGER.warning("argostranslate not installed, translations will use dictionary only")
            _translator = False
        except Exception as e:
            _LOGGER.error(f"Failed to initialize argostranslate: {e}")
            import traceback
            _LOGGER.debug(f"Argos init traceback: {traceback.format_exc()}")
            _translator = False
            
    return _translator if _translator else None


def _expand_abbreviations(text: str) -> str:
    """
    Expand Polish words (with or without diacritics) to proper Polish form.
    
    Args:
        text: Text that may contain words without Polish characters
        
    Returns:
        Text with words normalized to proper Polish spelling
    """
    words = text.strip().split()
    expanded = []
    
    # Normalize skip words for comparison
    normalized_skip = {_normalize_polish(w) for w in _SKIP_WORDS}
    
    for word in words:
        # Normalize word to ASCII lowercase for lookup
        normalized = _normalize_polish(word)
        
        # Skip words that are verbs/technical markers
        if normalized in normalized_skip:
            expanded.append(word)
            continue
        
        # Check if normalized word exists in our dictionary
        if normalized in _POLISH_WORDS:
            full_word = _POLISH_WORDS[normalized]
            _LOGGER.debug(f"Expanded '{word}' -> '{full_word}'")
            expanded.append(full_word)
        else:
            # Check for partial matches (word starts with known prefix)
            # But only if the word is short (likely an abbreviation)
            found = False
            if len(normalized) <= 6:  # Only try partial match for short words
                for abbrev, full in _POLISH_WORDS.items():
                    # Abbreviation must be at least 3 chars and word shouldn't be too much longer
                    if len(abbrev) >= 3 and normalized.startswith(abbrev) and len(normalized) <= len(abbrev) + 2:
                        _LOGGER.debug(f"Expanded partial '{word}' -> '{full}'")
                        expanded.append(full)
                        found = True
                        break
            if not found:
                expanded.append(word)
    
    return ' '.join(expanded)


def extract_nouns(text: str) -> list[str]:
    """
    Extract nouns from Polish text.
    
    Args:
        text: Polish text to analyze
        
    Returns:
        List of nouns found in the text (lowercase, unique)
    """
    if not text or not text.strip():
        return []
    
    # First expand any abbreviations
    expanded_text = _expand_abbreviations(text)
    if expanded_text != text:
        _LOGGER.debug(f"Expanded text: '{text}' -> '{expanded_text}'")
    
    # Simple word extraction - filters skip words but allows fallback
    def simple_extract(txt: str, filter_skip: bool = True) -> list[str]:
        words = txt.strip().split()
        filtered = [w.lower() for w in words if len(w) > 1]
        if filter_skip:
            filtered = [w for w in filtered if w not in _SKIP_WORDS]
        return filtered
    
    nlp = _get_nlp()
    if nlp is None:
        _LOGGER.warning("spaCy not available, falling back to simple word extraction")
        result = simple_extract(expanded_text)
        # If all words were filtered, use the longest word as fallback
        if not result:
            result = simple_extract(expanded_text, filter_skip=False)
            if result:
                # Return longest word (most likely the noun)
                result = [max(result, key=len)]
        return result
    
    try:
        doc = nlp(expanded_text)
        nouns = []
        
        for token in doc:
            # POS tags in Polish spaCy model:
            # NOUN = rzeczownik (noun)
            # PROPN = nazwa własna (proper noun)
            if token.pos_ in ('NOUN', 'PROPN'):
                # Use lemma (base form) for cleaner results
                noun = token.lemma_.lower()
                # Skip technical markers and short words
                if noun not in nouns and len(noun) > 1 and noun not in _SKIP_WORDS:
                    nouns.append(noun)
        
        # If spaCy found no nouns, use simple extraction as fallback
        if not nouns:
            _LOGGER.debug(f"spaCy found no nouns in '{text}', using fallback")
            nouns = simple_extract(expanded_text)
            # If still nothing (all skip words), take longest word as last resort
            if not nouns:
                all_words = simple_extract(expanded_text, filter_skip=False)
                if all_words:
                    # Return longest word (most likely a noun or meaningful word)
                    nouns = [max(all_words, key=len)]
                    _LOGGER.debug(f"All words were skip words, using longest: {nouns}")
        
        _LOGGER.debug(f"Extracted nouns from '{text}': {nouns}")
        return nouns
        
    except Exception as e:
        _LOGGER.error(f"Error extracting nouns from '{text}': {e}")
        result = simple_extract(text)
        if not result:
            result = simple_extract(text, filter_skip=False)
            if result:
                result = [max(result, key=len)]
        return result


# Common Polish words with multiple English translations and examples
_MULTI_TRANSLATIONS: dict[str, list[tuple[str, str]]] = {
    "torebka": [("BAG", "shopping bag"), ("PURSE", "leather purse"), ("POUCH", "small pouch")],
    "zamek": [("CASTLE", "medieval castle"), ("LOCK", "door lock"), ("ZIPPER", "jacket zipper")],
    "klucz": [("KEY", "door key"), ("WRENCH", "pipe wrench"), ("CLUE", "important clue")],
    "bark": [("SHOULDER", "hurt shoulder"), ("BARGE", "river barge")],
    "kolega": [("FRIEND", "best friend"), ("COLLEAGUE", "work colleague"), ("BUDDY", "old buddy")],
    "dom": [("HOUSE", "big house"), ("HOME", "family home")],
    "pies": [("DOG", "big dog"), ("HOUND", "hunting hound")],
    "kot": [("CAT", "black cat"), ("KITTY", "little kitty")],
    "samochód": [("CAR", "fast car"), ("VEHICLE", "motor vehicle"), ("AUTO", "old auto")],
    "auto": [("CAR", "fast car"), ("AUTO", "vintage auto")],
    "droga": [("ROAD", "long road"), ("WAY", "right way"), ("PATH", "forest path")],
    "głowa": [("HEAD", "hurt head"), ("CHIEF", "team chief")],
    "ręka": [("HAND", "left hand"), ("ARM", "broken arm")],
    "noga": [("LEG", "hurt leg"), ("FOOT", "bare foot")],
    "oko": [("EYE", "blue eye")],
    "serce": [("HEART", "broken heart")],
    "książka": [("BOOK", "old book")],
    "stół": [("TABLE", "wooden table"), ("DESK", "office desk")],
    "krzesło": [("CHAIR", "office chair"), ("SEAT", "front seat")],
    "okno": [("WINDOW", "open window")],
    "drzwi": [("DOOR", "front door"), ("GATE", "main gate")],
    "woda": [("WATER", "cold water")],
    "ogień": [("FIRE", "camp fire"), ("FLAME", "candle flame")],
    "ziemia": [("EARTH", "planet Earth"), ("GROUND", "solid ground"), ("LAND", "farm land")],
    "niebo": [("SKY", "blue sky"), ("HEAVEN", "in heaven")],
    "słońce": [("SUN", "bright sun")],
    "księżyc": [("MOON", "full moon")],
    "gwiazda": [("STAR", "bright star")],
    "drzewo": [("TREE", "tall tree")],
    "kwiat": [("FLOWER", "red flower"), ("BLOOM", "in bloom")],
    "ptak": [("BIRD", "small bird")],
    "ryba": [("FISH", "big fish")],
    "koń": [("HORSE", "wild horse")],
    "krowa": [("COW", "dairy cow")],
    "świnia": [("PIG", "fat pig")],
    # Trash/garbage
    "śmieci": [("TRASH", "throw trash"), ("GARBAGE", "garbage bag"), ("RUBBISH", "rubbish bin")],
    "śmieć": [("TRASH", "throw trash"), ("GARBAGE", "garbage bag"), ("RUBBISH", "rubbish bin")],
    "kosz": [("BIN", "trash bin"), ("BASKET", "wicker basket")],
    "owca": [("SHEEP", "white sheep")],
    "kura": [("CHICKEN", "farm chicken"), ("HEN", "laying hen")],
    "jajko": [("EGG", "fresh egg")],
    "mleko": [("MILK", "fresh milk")],
    "chleb": [("BREAD", "fresh bread")],
    "mięso": [("MEAT", "raw meat")],
    "ser": [("CHEESE", "yellow cheese")],
    "masło": [("BUTTER", "fresh butter")],
    "cukier": [("SUGAR", "white sugar")],
    "sól": [("SALT", "sea salt")],
    "pieprz": [("PEPPER", "black pepper")],
    "jabłko": [("APPLE", "red apple")],
    "gruszka": [("PEAR", "ripe pear")],
    "pomarańcza": [("ORANGE", "fresh orange")],
    "banan": [("BANANA", "yellow banana")],
    "winogrono": [("GRAPE", "sweet grape")],
    "truskawka": [("STRAWBERRY", "fresh strawberry")],
    "malina": [("RASPBERRY", "wild raspberry")],
    "marchew": [("CARROT", "orange carrot")],
    "ziemniak": [("POTATO", "baked potato")],
    "pomidor": [("TOMATO", "red tomato")],
    "ogórek": [("CUCUMBER", "fresh cucumber")],
    "kapusta": [("CABBAGE", "green cabbage")],
    "sałata": [("LETTUCE", "fresh lettuce"), ("SALAD", "green salad")],
    "cebula": [("ONION", "white onion")],
    "czosnek": [("GARLIC", "fresh garlic")],
    # Clothing / Ubrania
    "bluza": [("SWEATSHIRT", "cotton sweatshirt"), ("HOODIE", "hooded hoodie"), ("BLOUSE", "silk blouse")],
    "bluz": [("SWEATSHIRT", "cotton sweatshirt"), ("HOODIE", "hooded hoodie")],
    "ciuch": [("CLOTHES", "casual clothes"), ("GARMENT", "worn garment")],
    "ciuchy": [("CLOTHES", "casual clothes"), ("GARMENTS", "old garments")],
    "kurtka": [("JACKET", "winter jacket"), ("COAT", "warm coat")],
    "kurt": [("JACKET", "winter jacket")],
    "płaszcz": [("COAT", "long coat"), ("OVERCOAT", "wool overcoat")],
    "plaszcz": [("COAT", "long coat"), ("OVERCOAT", "wool overcoat")],
    "spodnie": [("PANTS", "blue pants"), ("TROUSERS", "dress trousers")],
    "spod": [("PANTS", "blue pants")],
    "koszula": [("SHIRT", "white shirt"), ("BLOUSE", "silk blouse")],
    "sweter": [("SWEATER", "wool sweater"), ("JUMPER", "warm jumper")],
    "sukienka": [("DRESS", "red dress"), ("GOWN", "evening gown")],
    "marynarka": [("JACKET", "suit jacket"), ("BLAZER", "navy blazer")],
    "rękawiczki": [("GLOVES", "leather gloves")],
    "rekawiczki": [("GLOVES", "leather gloves")],
    "czapka": [("HAT", "winter hat"), ("CAP", "baseball cap"), ("BEANIE", "wool beanie")],
    "szalik": [("SCARF", "wool scarf")],
    "buty": [("SHOES", "leather shoes"), ("BOOTS", "winter boots")],
    "but": [("SHOE", "leather shoe"), ("BOOT", "winter boot")],
    "skarpetki": [("SOCKS", "cotton socks")],
    "skarpeta": [("SOCK", "cotton sock")],
    "majtki": [("UNDERWEAR", "cotton underwear"), ("PANTIES", "silk panties")],
    "stanik": [("BRA", "sports bra")],
    "kapelusz": [("HAT", "straw hat")],
    "krawat": [("TIE", "silk tie"), ("NECKTIE", "striped necktie")],
    "pasek": [("BELT", "leather belt"), ("STRAP", "watch strap")],
    "kamizelka": [("VEST", "wool vest"), ("WAISTCOAT", "formal waistcoat")],
    "szorty": [("SHORTS", "denim shorts")],
    "spodenki": [("SHORTS", "sport shorts")],
    "dżinsy": [("JEANS", "blue jeans")],
    "dzinsy": [("JEANS", "blue jeans")],
    "jeansy": [("JEANS", "skinny jeans")],
    # Common verbs / Czasowniki
    "zakłada": [("PUTS_ON", "puts on clothes")],
    "zaklada": [("PUTS_ON", "puts on clothes")],
    "zdejmuje": [("TAKES_OFF", "takes off clothes")],
    "wiesza": [("HANGS", "hangs clothes")],
    "kładzie": [("PUTS", "puts down"), ("LAYS", "lays down")],
    "kladzie": [("PUTS", "puts down"), ("LAYS", "lays down")],
    "podnosi": [("PICKS_UP", "picks up item"), ("LIFTS", "lifts object")],
    "otwiera": [("OPENS", "opens door")],
    "zamyka": [("CLOSES", "closes door")],
    "bierze": [("TAKES", "takes item")],
    "daje": [("GIVES", "gives item")],
    "rzuca": [("THROWS", "throws ball")],
    "łapie": [("CATCHES", "catches ball")],
    "lapie": [("CATCHES", "catches ball")],
    "siada": [("SITS", "sits down")],
    "wstaje": [("STANDS_UP", "stands up")],
    "idzie": [("WALKS", "walks slowly")],
    "biegnie": [("RUNS", "runs fast")],
    "skacze": [("JUMPS", "jumps high")],
    "pije": [("DRINKS", "drinks water")],
    "je": [("EATS", "eats food")],
    "pisze": [("WRITES", "writes note")],
    "czyta": [("READS", "reads book")],
    "rusza": [("MOVES", "moves object")],
    "stoi": [("STANDS", "stands still")],
    "leży": [("LIES", "lies down")],
    "lezy": [("LIES", "lies down")],
}


@lru_cache(maxsize=500)
def translate_word(word: str) -> str:
    """
    Translate a single Polish word to English.
    
    Args:
        word: Polish word to translate
        
    Returns:
        English translation (uppercase) or original word if translation fails
    """
    if not word:
        return word
    
    translator = _get_translator()
    if translator is None:
        _LOGGER.warning("Translator not available, returning original word")
        # Remove Polish diacritics when returning original word
        return _remove_polish_diacritics(word).upper()
    
    try:
        translated = translator.translate(word)
        result = translated.upper() if translated else _remove_polish_diacritics(word).upper()
        _LOGGER.debug(f"Translated '{word}' -> '{result}'")
        return result
    except Exception as e:
        _LOGGER.error(f"Translation failed for '{word}': {e}")
        return _remove_polish_diacritics(word).upper()


def get_translations_with_examples(word: str, max_translations: int = 3) -> list[tuple[str, str]]:
    """
    Get multiple English translations for a Polish word with examples.
    
    Args:
        word: Polish word (lowercase)
        max_translations: Maximum number of translations to return
        
    Returns:
        List of (TRANSLATION, example) tuples
    """
    word_lower = word.lower()
    
    # Check if we have predefined translations
    if word_lower in _MULTI_TRANSLATIONS:
        return _MULTI_TRANSLATIONS[word_lower][:max_translations]
    
    # Otherwise use Google Translate for single translation
    translated = translate_word(word_lower)
    return [(translated, "")]


def translate_nouns(nouns: list[str]) -> list[str]:
    """
    Translate a list of Polish nouns to English.
    
    Args:
        nouns: List of Polish nouns
        
    Returns:
        List of English translations (uppercase)
    """
    if not nouns:
        return []
    
    translated = []
    for noun in nouns:
        eng = translate_word(noun)
        if eng not in translated:
            translated.append(eng)
    
    return translated


def extract_and_translate_nouns(text: str, translate: bool = False) -> list[str]:
    """
    Extract nouns from text and optionally translate to English.
    
    Args:
        text: Polish text to analyze
        translate: If True, translate nouns to English
        
    Returns:
        List of nouns (in Polish or English depending on translate flag)
    """
    nouns = extract_nouns(text)
    
    if not nouns:
        return []
    
    if translate:
        return translate_nouns(nouns)
    else:
        # Return uppercase Polish nouns
        return [n.upper() for n in nouns]


def extract_nouns_with_translations(text: str, translate: bool = False, max_translations: int = 3) -> list[tuple[str, list[tuple[str, str]]]]:
    """
    Extract nouns and get their translations with examples.
    
    Args:
        text: Polish text to analyze
        translate: If True, get English translations
        max_translations: Max translations per noun
        
    Returns:
        List of (polish_noun, [(ENGLISH, example), ...]) tuples
    """
    nouns = extract_nouns(text)
    
    if not nouns:
        return []
    
    result = []
    for noun in nouns:
        if translate:
            translations = get_translations_with_examples(noun, max_translations)
        else:
            # Uppercase Polish WITHOUT diacritics (for Pro Tools compatibility)
            polish_no_diacritics = _remove_polish_diacritics(noun).upper()
            translations = [(polish_no_diacritics, "")]
        result.append((noun, translations))
    
    return result
