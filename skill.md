# MarkerPilot — Skill File (AI Context)

> Plik dla przyszłego asystenta AI. Zawiera pełny opis architektury, logiki i konwencji aplikacji.  
> Czytaj go przed każdą sesją edycji kodu.

---

## 1. Cel i filozofia aplikacji

**MarkerPilot** to narzędzie dla realizatora foley/SFX pracującego w **Pro Tools**.  
Łączy się z Pro Tools przez API (PTSL/gRPC) i w czasie rzeczywistym:
- odczytuje markery sesji,
- analizuje je według kategorii,
- pomaga operatorowi nawigować, wyszukiwać i planować nagrania.

### ⚠️ Nadrzędna zasada projektowania
> **Aplikacja nie może zakłócać pracy Pro Tools.**

Oznacza to:
- Wszystkie wywołania gRPC i AppleScript uruchamiane są **poza głównym wątkiem UI** (daemon threads, QThread worker).
- Timeout gRPC = **2 sekundy**. Po przekroczeniu → traktuj jak brakujący marker (nie blokuj UI).
- `_activate_protools()` (osascript) zawsze w daemon thread, nigdy synchronicznie.
- Żadne okno aplikacji nie może kraść focusu od Pro Tools bez wyraźnej instrukcji użytkownika.
- Odświeżanie markerów co ~500ms, bez blokowania main thread.

---

## 2. Struktura projektu

```
marker_analysis_tool/
  main_window.py        # Główne okno + cała logika nawigacji (~4600 linii)
  overlay.py            # Wszystkie floating overlays
  planner_window.py     # Okno planera (drag & drop bloki kategorii)
  settings_dialog.py    # Okno ustawień (hotkeys, cue messages, mega kategorie)
  hotkey_manager.py     # CGEventTap — globalne skróty systemowe
  cue_config.py         # Konfiguracja komunikatów cue (CueMessageBinding)
  cue_overlay.py        # Fullscreen overlay dla aktora
  mega_categories.py    # Mega kategorie (grupy tematyczne markerów)
  analysis.py           # Silnik analizy kategorii markerów
  profile_manager.py    # Zarządzanie profilami użytkownika
  semantic_engine.py    # (opcjonalny) semantyczne podobieństwo nazw
  status_window.py      # Małe okno statusu ONLINE/OFFLINE
  ptsl_client/
    grpc_client.py      # Klient gRPC do Pro Tools (PTSL API)
    models.py           # Dataclassy: MemoryLocation, TransportState itp.
  ptsl_stubs/           # Wygenerowane protobuf stuby
```

---

## 3. Architektura i przepływ danych

```
Pro Tools (PTSL/gRPC)
       │
       ▼
  PTSLWorker (QThread)          ← odpytuje co ~500ms
       │  signals:
       │  markers_fetched(list)
       │  transport_state_changed(state)
       │  connection_error(str)
       ▼
  MarkerAnalysisWindow (main thread / Qt)
       │
       ├─ _on_markers_fetched()    ← filtruje, buduje cache, sync filtered_markers
       │       └─ _apply_range_filter_and_update()
       │              └─ _rebuild_analysis_for_threshold()
       │                     └─ build_analysis() → AnalysisResult
       │
       ├─ _update_marker_info_window()    ← aktualizuje MarkerInfoWindow
       ├─ _update_categories_list()       ← aktualizuje listę Top 10
       └─ _refresh_planner_info_overlay() ← aktualizuje PlannerInfoOverlay
```

### Kluczowe zmienne stanu w `MarkerAnalysisWindow`

| Zmienna | Opis |
|---|---|
| `_raw_markers` | Surowe markery z ostatniego fetcha |
| `_cached_markers` | Przefiltrowane (tylko marker locations, opcjonalnie range) |
| `_filtered_markers` | Wyniki aktywnego wyszukiwania/planu |
| `_current_search_index` | Pozycja kursora w `_filtered_markers` (-1 = brak) |
| `_search_query` | Aktywna fraza wyszukiwania |
| `_nav_wrap_pending` | Flaga "soft koniec listy" (→ dwa razy = wrap) |
| `_planner_executing` | Czy plan jest aktywny |
| `_planner_plan` | Lista kroków, każdy krok = lista słów kluczowych |
| `_planner_step` | Aktualny indeks kroku planu |
| `_planner_step_boundaries` | Indeksy w `_filtered_markers` gdzie zaczyna się każdy krok |
| `_prev_raw_marker_count` | Liczba markerów z poprzedniego fetcha (wykrywanie zmiany sesji) |
| `_hotkeys_user_enabled` | Domyślnie **False** — użytkownik włącza przyciskiem ⌨️ |

---

## 4. System kategorii markerów

### 4.1 Konwencja nazewnictwa markerów Pro Tools

| Nazwa markera | Kategoria | Uwaga |
|---|---|---|
| `KRZES` | `krzes` | prosta kategoria |
| `D KRZES` | `krzes` | D = dubel |
| `UD KRZES` | `krzes` | UD prefix |
| `U KRZES` | `krzes` | U prefix |
| `H` | `h` | atmospheric |
| `H PAT` | `h` | H pattern (konfigurowalne) |
| `H CIUCH` | `h` | H pattern |
| `H NIEZNANY` | `nieznany` | H z nieznanym sufiksem → drugie słowo |

### 4.2 `get_category_keyword(name)` — analysis.py

Główna funkcja parsująca. **Zawsze używaj jej do matchowania kategorii** (nie `split()`).

1. Standalone `"H"` → `"h"`
2. Sprawdź `_h_patterns` (plik `h_patterns.json`) — dopasowanie dokładne lub prefix
3. Prefiksy `d`, `ud`, `u` → zwróć **drugie słowo**
4. `H` z nieznanym sufiksem → zwróć **drugie słowo**
5. Domyślnie → pierwsze słowo lowercase

### 4.3 H-patterns

Konfigurowalna lista (`~/.marker_analysis_tool/h_patterns.json`):
```python
DEFAULT_H_PATTERNS = ["h", "h pat", "h kilka", "h jebs", "h ciuch", "h klask",
                      "h wlosy", "h wiele", "h x2", "h twarz", "h przyt", "h klep"]
```

### 4.4 Mega kategorie — mega_categories.py

Grupy tematyczne łączące wiele słów kluczowych (np. BIURO, KUCHNIA, METAL):
- **substring keywords** — słowo kluczowe obecne w nazwie markera
- **exact keywords** — dokładne dopasowanie nazwy
- Normalizacja: sufiksy `U`, `UD`, `D`, `KILKA`, `WIELE`, `OFF`, `NA OFF` ignorowane
- Persystowane: `~/.marker_analysis_tool/mega_categories.json`
- W liście Top 10: poniżej separatora, kolor pomarańczowy

---

## 5. Nawigacja

### Hotkeys (CGEventTap) — domyślnie wyłączone

Użytkownik włącza przyciskiem ⌨️. Skróty działają systemowo (nawet gdy Pro Tools jest na pierwszym planie).

| Akcja | Domyślny skrót |
|---|---|
| Następny marker | `Ctrl+Alt+→` |
| Poprzedni marker | `Ctrl+Alt+←` |
| Otwórz wyszukiwarkę | `Ctrl+Alt+Cmd+F` |
| Cue messages | konfigurowalne w Settings |

**Watchdog** (`_hotkey_watchdog_timer`, co 10s): automatycznie restartuje martwy CGEventTap po śnie/lock screen.

### Logika `go_to_next_marker()`

1. Debounce 200ms (zapobiega podwójnym skokom)
2. Jeśli koniec listy i `_nav_wrap_pending=False` → komunikat "Koniec listy", ustaw flagę, STOP
3. Jeśli flaga ustawiona → wrapuj do początku
4. `_jump_to_marker()` → `"success"` / `"missing"` / `"error"`
5. `"missing"` → usuń z listy, pomiń (max 5 kolejnych brakujących → wymuś refresh)
6. Zaktualizuj `_current_search_index`, `_planner_step`

### `_jump_to_marker(marker)` → str

- `ptsl_client.select_memory_location(number)` — synchronicznie w main thread
- Sukces → `_activate_protools()` w daemon thread (nie blokuje UI)
- `DEADLINE_EXCEEDED`/timeout → zwróć `"missing"` (nie `"error"`)

### Proaktywna synchronizacja usuniętych markerów

W `_on_markers_fetched()`: po każdym fetchu markery których numeru nie ma już w Pro Tools są usuwane z `_filtered_markers`. `_current_search_index` korygowany jest po **numerze markera** (nie indeksie), żeby kursor nie "skoczył".

### Wyszukiwanie po kategorii (ważne!)

**Top 10 kliknięcie** → `_search_and_jump_to_keyword(keyword)`:
- matchuje przez `get_category_keyword(name) == keyword_lower`
- obsługuje H-patterns, D/UD/U prefiksy poprawnie
- **NIE używaj** `name.split()` — to błędnie pomija H-patterns

**Mega kategoria** → `_search_and_jump_to_mega_keywords(name, keywords)`:
- substring match po słowach kluczowych grupy

Po każdym skoku z UI: wywołaj `_update_marker_info_window()`.

---

## 6. Planer

### Koncepcja

Plan = lista kroków. Każdy krok = lista słów kluczowych (OR). Kroki wykonywane sekwencyjnie.

```
Krok 1: [KRZES]         → znajdź wszystkie markery "krzes"
Krok 2: [STOL, BIURKO]  → znajdź "stol" LUB "biurko"
Krok 3: [H]             → znajdź wszystkie "h" markery
```

### Budowanie planu (PlannerWindow)

- `CategoryBlock` — kolorowy chip z nazwą kategorii (drag & drop)
- `PlannerRow` — kontener na bloki (jeden wiersz = jeden krok)
- "Wykonaj plan" → sygnał `plan_execute_requested` → `_execute_planner_plan()`

### `_execute_planner_plan()`

1. Buduje `_filtered_markers` łącząc markery wszystkich kroków
2. Zapisuje `_planner_step_boundaries` (indeksy początku każdego kroku w liście)
3. `_planner_executing = True`, `_planner_step = 0`

### PlannerInfoOverlay (okno STATUS)

- Bieżący krok: złoty `▶ KRZES(23)`
- Poprzednie kroki: szare z przekreśleniem
- **Krok z 0 markerami = zawsze przekreślony** (niezależnie od pozycji)
- Auto-advance: `_refresh_planner_info_overlay()` automatycznie przesuwa `_planner_step` przez wyczerpane kroki i aktualizuje `_planner_step` w main window
- `marker_counts` dict budowany z `get_category_keyword()` na `_cached_markers`

---

## 7. Overlays — overlay.py

| Klasa | Opis |
|---|---|
| `MarkerCountOverlay` | Liczba markerów + prędkość zanikania `/h` |
| `TopCategoriesWindow` | Top 3 kategorie z licznikami, układ H/V |
| `PlannerInfoOverlay` | STATUS planu — kroki z licznikami i przekreśleniami |
| `MarkerInfoWindow` | Markery wokół playhead + zielone sugestie wyszukiwania |

### MarkerInfoWindow — szczegóły

- **Lewa sekcja**: 2 markery przed playhead → białe, BEZ przekreślenia (kontekst czasowy)
- **Prawa sekcja**: 6 markerów po playhead → białe
- **Zielona sekcja**: następne N markerów z `_filtered_markers` → `▸ nazwa`, BEZ przekreśleń
- **Przekreślenia** (zaliczone kroki) → wyłącznie w `PlannerInfoOverlay`, nigdy w `MarkerInfoWindow`

`update_suggestions()` przyjmuje `list[tuple[str, bool]]` gdzie `bool=True` = przekreślony.  
W oknie markerów zawsze przekazuj `(name, False)`.

### Prędkość zanikania markerów (MarkerCountOverlay)

- Rolling window 30 minut, odświeżanie co 30s
- Kolory: czerwony ≤20/h, żółty ≤40/h, zielony ≤60/h, niebieski >60/h
- Wykrywanie zmiany sesji: wzrost liczby markerów o >30% i >20 szt. → `reset_history()`

---

## 8. Cue Messages

- `CueMessageBinding`: tekst, kolor, numer monitora, hotkey, `consume`, `protools_only`
- Persist: `~/.marker_analysis_tool/cue_messages.json`
- HotkeyManager → `CueMessageOverlay.flash(tekst, kolor, monitor)` — fullscreen na ekranie aktora
- Czas wyświetlania i kolor konfigurowalny per-binding

---

## 9. Profile i persystencja

### Pliki konfiguracyjne (`~/.marker_analysis_tool/`)

| Plik | Zawartość |
|---|---|
| `h_patterns.json` | Lista wzorców H-markerów |
| `mega_categories.json` | Mega kategorie |
| `cue_messages.json` | Cue message bindings |
| `hotkey_settings.json` | Konfiguracja skrótów klawiszowych |
| `planner_plans.json` | Zapisane plany |
| `profiles/` | Katalog profili użytkownika |

Pozycje i rozmiary okien: `QtCore.QSettings("MarkerAnalysisTool", "<NazwaOkna>")`.

---

## 10. gRPC / PTSL Client

- `MarkerClient` w `ptsl_client/grpc_client.py`
- Główne metody: `get_memory_locations()`, `select_memory_location(number)`, `get_transport_state()`
- Timeout: **2s** globalnie
- `DEADLINE_EXCEEDED`/timeout → `"missing"` w nawigacji (nie `"error"`)
- Connection error → `_set_online_state(False)` + timer reconnect
- `PTSLWorker(QThread)` → odpytuje co ~500ms, emituje sygnały do main thread (nigdy nie blokuje UI)

---

## 11. Known Issues / TODO

- **`_search_and_jump_to_category`** (~line 3874) — historyczny relikt, nieużywany przez żaden aktywny code path. Można usunąć.
- **Semantic engine** — modele ML obecne (`models/all-MiniLM-L6-v2/`, `argos_model/`, `stanza/`) ale `_update_suggestions()` wyłączone (`no-op`). Do przyszłej reaktywacji.
- **MIDI** — integracja z `rtmidi` obecna, słabo przetestowana.
- **Rate counter** — sesje krótsze niż 30s nie pokazują prędkości (`--/h`). By design.
- **macOS only** — CGEventTap, NSApp, osascript, pyobjc. Na innych systemach hotkeys niedostępne (graceful degradation).
- **PyInstaller build** — `MarkerAnalysisTool.spec` musi ręcznie includować katalogi modeli ML. Zmiana struktury katalogów może zepsuć build.
- **Mega kategorie w planerze** — po kliknięciu mega kategorii STATUS pokazuje jeden pseudo-krok (brak podziału na podkroki).
- **`_search_and_jump_to_keyword` word matching** — używa `get_category_keyword()`. Przy każdej zmianie matchingu pilnuj spójności między tą metodą a `_search_and_jump_to_mega_keywords`.

---

## 12. Konwencje kodowania

- Blokujące operacje (gRPC, osascript) → **zawsze poza main thread**
- `_LOGGER` w każdym module; prefiks `[PERF]` dla logów z pomiarem czasu
- Wyniki nawigacji: string `"success"` / `"missing"` / `"error"` (nie exception)
- Zmienne stanu: prefix `_current_*`, `_filtered_*`, `_planner_*`
- Sygnały Qt: `snake_case = Signal(type)`, connect w `__init__` lub `_setup_*()`
- Katalog projektu: `/Users/bartosz/Documents/SKRYPTY/PROGRAMY/PROTOOLS MARKERS/`
- venv: `.venv/` w katalogu projektu
- Uruchomienie: `python -m marker_analysis_tool`
- Build: `pyinstaller MarkerAnalysisTool.spec --noconfirm` → `dist/MarkerPilot.app`
