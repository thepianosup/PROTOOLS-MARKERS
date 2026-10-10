# MarkerPilot

Program wspomagający pracę nad **efektami synchronicznymi** w Pro Tools (foley / SFX).
Pokazuje dodatkowe ekraniki i informacje dla **imitatora** oraz **listę batchy do zagrania w markerach**.
Dzięki temu nie trzeba nic szukać ręcznie w Pro Tools – praca idzie znacznie szybciej.

---

## 1. Jak to działa w skrócie

- Program łączy się z Pro Tools przez **PTSL** (oficjalne API Avida) i na bieżąco czyta markery z sesji.
- Markery są grupowane po kategoriach (np. `KRZES`, `H PAT`, `D DRZWI`).
- Widać: listę markerów, najczęstsze kategorie, podpowiedzi i plan pracy.
- Ekraniki (overlaye) pokazują informacje dla operatora i **komunikaty cue dla aktora/imitatora**.
- Program tylko czyta i podpowiada – **nie blokuje Pro Tools**.

## 2. Wymagania

- macOS
- Pro Tools (uruchomiony, z włączonym PTSL – Pro Tools Scripting)
- Python **3.13** (testowane na 3.13.5)
- Internet tylko do pierwszej instalacji bibliotek i (opcjonalnie) pobrania modeli

## 3. Instalacja od zera (przywracanie z GitHuba)

```bash
git clone https://github.com/thepianosup/PROTOOLS-MARKERS.git
cd PROTOOLS-MARKERS
python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Opcjonalne modele językowe – patrz sekcja 8.

## 4. Uruchamianie

```bash
cd PROTOOLS-MARKERS
source .venv/bin/activate
python -m marker_analysis_tool
```

albo bez aktywacji środowiska:

```bash
.venv/bin/python run_marker_tool.py
```

Po starcie:
1. Otwórz sesję w Pro Tools.
2. Status w oknie programu powinien być **ONLINE** (zielony). **OFFLINE** (czerwony) = brak połączenia.

## 5. Funkcje

| Funkcja | Co robi |
|---------|---------|
| **Lista markerów** | Wszystkie markery z sesji. Kliknięcie = skok do markera w Pro Tools. |
| **Top 10 kategorii** | Najczęstsze kategorie – kliknięcie przeskakuje do następnego markera z tej kategorii. |
| **Mega kategorie** | Grupy tematyczne (np. BIURO, KUCHNIA, METAL) – znajdują wszystkie pasujące markery. |
| **Wyszukiwarka** | Szukanie markerów po nazwie lub kategorii. |
| **Planer** | Układasz plan z kolorowych bloków kategorii (przeciągnij i upuść) i wykonujesz go krok po kroku. |
| **Ekran STATUS** | Widać aktualny krok planu, liczniki markerów i kroki już zaliczone. |
| **Ekran markerów** | Podgląd markerów wokół kursora + zielone podpowiedzi, co nagrywać dalej. |
| **Cue messages** | Komunikaty na pełnym ekranie (np. dla aktora/imitatora) wywoływane skrótem; tekst, kolor i monitor do ustawienia. |
| **Licznik markerów** | Ile markerów przybyło i tempo pracy (markery/h). |
| **Profile** | Zapisane ustawienia mega kategorii dla różnych projektów (przyciski + i −). |
| **Checkbox EN** | Tłumaczy nazwy kategorii na angielski (wymaga modelu tłumaczenia – sekcja 8a). |

## 6. Skróty klawiszowe

Najpierw włącz globalne skróty przyciskiem **⌨️** (domyślnie wyłączone).

| Skrót | Akcja |
|-------|-------|
| `Ctrl+Alt+→` | Następny marker |
| `Ctrl+Alt+←` | Poprzedni marker |
| `Ctrl+Alt+Cmd+F` | Wyszukiwarka |
| `↑` / `↓`, `Enter` | Nawigacja po liście i skok do markera |

- Skróty działają systemowo – także gdy aktywne jest Pro Tools.
- macOS może poprosić o zgodę: **Ustawienia systemowe → Prywatność i bezpieczeństwo → Dostępność** (dla Terminala / VS Code / Pythona).
- Skróty do komunikatów cue ustawiasz w Ustawieniach (⚙).

## 7. Ustawienia i pliki użytkownika

Ustawienia trzymane są **poza projektem**, w katalogu domowym:

```
~/.marker_analysis_tool/
├── h_patterns.json          – wzorce markerów H
├── mega_categories.json     – mega kategorie
├── cue_messages.json        – komunikaty cue
├── hotkey_settings.json     – skróty klawiszowe
├── planner_plans.json      – zapisane plany (jeśli zapisane)
├── profiles.json + profiles/ – profile
├── project_folders.json     – foldery projektów
└── markerpilot-debug.log    – log diagnostyczny
```

> **Ważne:** te pliki **nie są** w repozytorium Git. Jeśli chcesz je zachować, zrób kopię ręcznie (sekcja 10).

## 8. Modele ML (opcjonalne – nie ma ich w repozytorium)

Repozytorium celowo nie zawiera modeli (razem ok. 170 MB). Program działa bez nich, ale część funkcji językowych wymaga pobrania:

### a) Tłumacz PL→EN (Argos) – m.in. nazwy kategorii po angielsku

```bash
source .venv/bin/activate
python - <<'PY'
import argostranslate.package as pkg
pkg.update_package_index()
pakiet = [p for p in pkg.get_available_packages() if p.from_code == "pl" and p.to_code == "en"][0]
pkg.install_from_path(pakiet.download())
print("OK – zainstalowano tłumacza PL→EN")
PY
```

Jeśli masz kopię katalogu `argos_model/`, możesz ją po prostu skopiować do `marker_analysis_tool/argos_model/` – program zainstaluje model automatycznie, bez internetu.

### b) Model semantyczny MiniLM (podpowiedzi podobnych nazw – funkcja obecnie wyłączona)

```bash
source .venv/bin/activate
python marker_analysis_tool/download_model.py
```

Pobiera `all-MiniLM-L6-v2` z HuggingFace do `marker_analysis_tool/models/`.

## 9. Czego nie ma w repozytorium

| Pominięte | Dlaczego | Jak odtworzyć |
|-----------|----------|---------------|
| `.venv/` (2,4 GB) | lokalne środowisko | `python3.13 -m venv .venv` + `pip install -r requirements.txt` |
| `build/`, `dist/` | pliki budowania (688 MB, zawierają plik >100 MB) | `pyinstaller MarkerAnalysisTool.spec --noconfirm` |
| `marker_analysis_tool/models/` i `argos_model/` | duże modele (~170 MB) | sekcja 8 |
| `PTSL_SDK_CPP.../` | zewnętrzny SDK Avida (~30 MB) | pobierz z witryny Avida; do działania nie jest potrzebny – stuby PTSL są w repo |
| logi (`*.log`, `LOGS .../`, `logi awaria.txt`) | diagnostyka | nie odtwarza się |
| `tmp_ai_test.py` | plik tymczasowy | nie odtwarza się |

## 10. Kopia zapasowa na GitHubie (przed usunięciem projektu z dysku)

Zanim usuniesz katalog projektu, wypchnij wszystko na GitHuba:

```bash
cd "PROTOOLS MARKERS"
git add -A
git commit -m "aktualizacja przed archiwizacją"
git push
```

Uwagi:
- `git commit` bez `-m` otwiera edytor wiadomości – commit skończy się dopiero, gdy **zapiszesz i zamkniesz** jego kartę. Dlatego wygodniej używać `git commit -m "..."`.
- Po `git push` sprawdź na GitHubie, że wszystkie pliki są widoczne.
- Skopiuj osobno ustawienia użytkownika (nie są w repo):

```bash
cp -R ~/.marker_analysis_tool ~/Desktop/markerpilot-ustawienia-kopia
```

### Przywracanie projektu po sklonowaniu

1. Instalacja – sekcja 3.
2. Tłumacz PL→EN – sekcja 8a (jeśli potrzebny).
3. Opcjonalnie skopiuj z powrotem `~/.marker_analysis_tool` (profile, skróty, cue).

## 11. Budowanie aplikacji .app (opcjonalne)

```bash
source .venv/bin/activate
pyinstaller MarkerAnalysisTool.spec --noconfirm
```

Wynik: `dist/MarkerPilot.app`.

Uwaga: build celowo **nie zawiera** bibliotek ML (`argostranslate`, `torch` itd.) ani modeli – tłumaczenia i podpowiedzi semantyczne działają tylko przy uruchamianiu z kodu źródłowego. Do budowy potrzebny jest plik `icon.icns` – jest w repozytorium.

## 12. Rozwiązywanie problemów

| Problem | Co zrobić |
|---------|-----------|
| **OFFLINE** | Uruchom Pro Tools i upewnij się, że PTSL (Pro Tools Scripting) jest włączony. |
| Brak markerów na liście | Kliknij w okno Pro Tools i wróć – lista odświeża się sama (ok. 0,5 s). |
| Skróty nie działają | Włącz je przyciskiem ⌨️ i nadaj uprawnienia w Dostępności (sekcja 6). |
| Coś działa wolno / błędy | Sprawdź log `~/.marker_analysis_tool/markerpilot-debug.log`. |
| Brak tłumaczeń PL→EN | Zainstaluj model tłumacza (sekcja 8a). |

## 13. Struktura projektu (skrót)

```
marker_analysis_tool/
├── main.py                 – start programu
├── main_window.py          – główne okno i logika nawigacji
├── overlay.py              – ekraniki (status, markery, licznik)
├── planner_window.py       – planer (bloki kategorii)
├── settings_dialog.py      – ustawienia
├── hotkey_manager.py       – globalne skróty (macOS)
├── cue_config.py           – konfiguracja komunikatów cue
├── cue_overlay.py          – pełnoekranowe komunikaty dla aktora
├── mega_categories.py      – mega kategorie
├── analysis.py             – analiza kategorii markerów
├── noun_extractor.py       – słowa kluczowe i tłumaczenia
├── semantic_engine.py      – semantyka (opcjonalna)
├── status_window.py        – małe okno statusu ONLINE/OFFLINE
├── download_model.py       – pobieranie modelu MiniLM
└── ptsl_client/ + ptsl_stubs/ – komunikacja z Pro Tools (PTSL/gRPC)

MarkerAnalysisTool.spec   – konfiguracja budowania .app
requirements.txt          – lista bibliotek Pythona
skill.md, Protools_skills.md, MarkerPilot_Manual.md – dokumentacja techniczna
```

---

Dokumentacja dla rozwijających program: `skill.md` (architektura i zasady) oraz `Protools_skills.md`.
