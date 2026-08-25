# MarkerPilot — Umiejętności Agenta AI (Protools Skills)

## 1. Przegląd Aplikacji

**MarkerPilot** (dawniej MarkerAnalysisTool) to desktopowa aplikacja macOS napisana w Pythonie (PySide6/Qt), zaprojektowana jako narzędzie wspomagające pracę operatora Pro Tools w studiu foley/dialogowym. Aplikacja łączy się z Pro Tools przez protokół **PTSL (Pro Tools Scripting Link)** za pomocą gRPC, umożliwiając odczyt markerów, nawigację po nich, analizę semantyczną, planowanie sekwencji markerów oraz wyświetlanie nakładek informacyjnych.

**Wersja:** oparta na kodzie z 2025-2026
**Platforma:** macOS (wykorzystuje Quartz, Cocoa, AppleScript)
**Język:** Python 3.x z PySide6, gRPC, rtmidi, pyautogui

---

## 2. Wygląd GUI — Szczegółowy Opis

### 2.1. Okno Główne (MainWindow)

Okno główne ma tytuł **"MarkerPilot"**, domyślny rozmiar **720×500 px**. Stylistka: ciemny motyw (tło #1e1e1e, tekst #d4d4d4, przyciski #404040 z hover #505050).

#### 2.1.1. Rząd 1 — Akcje Główne i Sterowanie

Od lewej do prawej:

| Element | Opis |
|---------|------|
| **📋 Kopiuj** | Kopiuje raport analizy do schowka. Wyszarzone gdy brak wyniku. |
| **Selektor profili** (QComboBox) | Wybór aktywnego profilu konfiguracji (skróty, mega kategorie, cue messages). Min. szerokość 110 px. |
| **+** / **−** | Dodawanie/usuwanie profili. Przycisk "−" nieaktywny dla profilu domyślnego. Profile przechowywane w katalogu konfiguracyjnym aplikacji. |
| **⚙** | Przycisk ustawień (30×30 px, stały rozmiar). Otwiera SettingsDialog. |
| **📋 Plan** (checkable) | Otwiera/zamyka okno Planatora (PlannerWindow) — drag-and drop sekwencer kategorii markerów. |
| **📋 Info** (checkable) | Pokazuje/ukrywa nakładkę PlannerInfoOverlay z krokami aktualnego planu. |
| **● ONLINE / ● OFFLINE** | Wskaźnik połączenia z Pro Tools. Zielony (#4CAF50) = online, Czerwony (#FF5252) = offline. Automatyczna rekonekcja co 4 sekundy. |

#### 2.1.2. Rząd 2 — Przełączniki Okien Pomocniczych i Skróty

| Element | Opis |
|---------|------|
| **📊 Licznik** (checkable) | Pokazuje/ukrywa MarkerCountOverlay — pływające okno z liczbą markerów i tempem znikania na godzinę (rolling 30-minutowe okno). Prawy przycisk myszy → przełączanie widoczności tempa. |
| **📍 Markery** (checkable) | Pokazuje/ukrywa MarkerInfoWindow — pływające okno z markerami przed/za aktualną pozycją playhead (2 przed, 4-6 za). Prawy przycisk → układ poziomy/pionowy. |
| **🏆 Top 3** (checkable) | Pokazuje/ukrywa TopCategoriesWindow — top 3 kategorie markerów. Prawy przycisk → układ poziomy/pionowy. |
| **ℹ️ Status** (checkable) | Pokazuje/ukrywa StatusWindow — wskaźnik stanu transportu (idle/playing/recording/preroll) z paskiem postępu preroll. |
| **⌨️ ON/OFF** (checkable) | Włącza/wyłącza globalne skróty klawiszowe (domyślnie OFF). W stanie ON przycisk jest niebieski (#0078d4). |
| **🎹 MIDI** (checkbox) | Wysyła MIDI Note On (C4, velocity 100) podczas nagrywania. Wymaga biblioteki rtmidi. Otwiera pierwszy dostępny port MIDI Out lub tworzy wirtualny port "MarkerPilot MIDI". |
| **⚠️** | Przycisk sprawdzania uprawnień systemowych (Input Monitoring + Accessibility). Widoczny tylko gdy wykryto problem. |
| **🔆 + suwak + %** | Kontrola przezroczystości wszystkich okien pomocniczych (zakres 20–100%, domyślnie 80%). Suwak 80 px szerokości. |

#### 2.1.3. Rząd 3 — Filtr Zakresu Czasowego

| Element | Opis |
|---------|------|
| **ZAKRES** | Etykieta |
| **TC od** (QLineEdit, readonly) | Wyświetla timecode początku zakresu. Wypełniany przez przycisk WCZYTAJ lub automatycznie z selekcji timeline. |
| **TC do** (QLineEdit, readonly) | Timecode końca zakresu. |
| **WCZYTAJ** | Pobiera zakres z selekcji timeline w Pro Tools (get_timeline_selection) i konwertuje timecode na sample. |
| **RESET** | Czyści filtr zakresu. |
| **Ignoruj H** (checkbox) | Pomija markery zawierające token "H" (np. "H", "H PAT", "H METAL") — markery pomocnicze niewidoczne w głównej analizie. |

#### 2.1.4. Panel Boczny — Top 10 Kategorii i Sugestie

Lewy panel o szerokości **210 px** zawiera:

- **Top 10 Kategorii** (QGroupBox) — lista klikalnych kategorii z liczebnością. Format: `" 1.  KRZES            (123)"` z monospace fontem (Menlo 10pt). Kliknięcie → wyszukuje wszystkie markery danej kategorii i przeskakuje do pierwszego.
  - Po separatorze (szara linia 2 px) następują **MEGA KATEGORIE** — grupy kategorii (pomarańczowy tekst #FFA500, pogrubiony). Kliknięcie → wyszukuje substringowo po słowach kluczowych mega kategorii.

- **💡 SUGESTIA** (QGroupBox, zielony border #90EE90) — dwie klikalne etykiety sugestii z sugestią kolejnego markera. **Obecnie ukryte** (funkcjonalność wyłączona).

#### 2.1.5. Główny Obszar — Raport Analizy

QPlainTextEdit (readonly) z ciemnym tłem (#1e1e1e), tekst #d4d4d4, font Menlo/Monaco/Courier New 13pt. Wyświetla:

1. **Nagłówek** z timestampem wygenerowania, liczbą markerów, liczbą z/bez komentarzy
2. **Top 10 kategorii** — keyword, liczba, procent, podgrupy (secondary groups)
3. **Pełna lista kategorii** — posortowana malejąco po liczebności
4. **Lista markerów bez komentarza** — z ich nazwami
5. **Sekcja PROPOZYCJE DO ZAGRANIA RAZEM** (mega kategorie) — szczegółowy breakdown: nazwa kategorii mega, łączna liczba, poszczególne markery z ich liczebnością

#### 2.1.6. Pasek Statusu (QStatusBar)

Wyświetla komunikaty o stanie: liczba wczytanych markerów, wyniki wyszukiwania, postęp nawigacji, błędy połączenia.

#### 2.1.7. Tryb Zamknięcia i Zasobnik Systemowy

- **Zamknięcie okna (×)** → ukrywa okno (nie kończy aplikacji). Wszystkie okna pomocnicze też się chowają.
- **Zasobnik systemowy (QSystemTrayIcon)** — ikona w menu barze macOS z menu:
  - "Pokaż okno główne"
  - "⚙️ Ustawienia..."
  - "🔐 Uprawnienia systemowe..."
  - "Zakończ"
- Dwuklik na ikonę tray → pokazuje okno główne.
- Aplikacja kontynuuje działanie w tle (globalne skróty, odświeżanie markerów).

### 2.2. Okno Wyszukiwania Markerów (MarkerSearchDialog)

Wywoływane globalnym skrótem (domyślnie **Cmd+Alt+Ctrl+F**) lub przez UI.

- **Rozmiar:** 400×50 px
- **Wygląd:** Tool window, frameless, stays-on-top, tło #282828, border 2px #646464
- **Pole wyszukiwania:** QLineEdit, tło #323232, tekst biały 14pt, placeholder "Wpisz nazwę (użyj + dla wielu)"
- **Licznik:** QLabel (50 px szer.) pokazujący liczbę dopasowań `(N)`, kolor #FFA500
- **Logika wyszukiwania (OR search z `+`):**
  - Tokeny rozdzielane `+` → marker pasuje jeśli zawiera **dowolny** z tokenów
  - `"tekst"` w cudzysłowie → dokładne dopasowanie nazwy
  - `token-` z minusem na końcu → dokładne dopasowanie (np. `H-` znajdzie tylko marker "H", nie "H PAT")
  - Normalizacja polskich znaków (ą→a, ć→c, ę→e, ł→l, ń→n, ó→o, ś→s, ź→z, ż→z)
- **Enter** → akceptuje, zamyka dialog, przeskakuje do pierwszego markera z wyników
- **Escape** → zamyka dialog bez akcji
- Przy każdym otwarciu dialog jest odświeżany (czyszczone pole, nowa instancja)

### 2.3. Okno Markerów (MarkerInfoWindow)

Pływające okno pokazujące markery wokół aktualnej pozycji kursora.

- **Wygląd:** Frameless, stays-on-top, przezroczyste (domyślnie 50%, konfigurowane globalnym suwakiem), tło #282828 z zaokrąglonymi rogami (10 px), biały tekst
- **Zawartość:**
  - **Lewa strona (przed playhead):** do 2 markerów (chronologicznie, najbliższy pierwszy)
  - **Separator** (szara linia 2 px lub w układzie poziomym — pionowa)
  - **Prawa strona (za playhead):** 4 markery (lub 6 jeśli brak lewych)
  - **Drugi separator** (biały, pokazywany tylko gdy są sugestie)
  - **Sugestie** (do 3): następne markery z aktualnego wyszukiwania/planu, zielony tekst (#98FB98), z prefixem ▸. Odwiedzone markery: szary tekst z przekreśleniem i ✓.
- **Interakcja:**
  - Przeciąganie za dowolny punkt okna
  - Context menu (prawy przycisk) → przełączanie układu poziomego/pionowego
  - Dynamiczny font size: max(12, min(height/12, width/12))
- **Zapis geometrii:** QSettings — pozycja i rozmiar zapisywane przy przesunięciu, zmianie rozmiaru, zamknięciu
- **Flash:** przy pokazaniu okna miga na biało (2000 ms, interwał 200 ms)

### 2.4. Nakładka Licznika (MarkerCountOverlay)

- **Wygląd:** Frameless, stays-on-top, przezroczyste, możliwość przeciągania i resize za krawędzie (8 px margines)
- **Zawartość:** Duży, pogrubiony tekst z aktualną liczbą markerów. Opcjonalnie poniżej tempo znikania na godzinę z kolorowym kodowaniem:
  - Czerwony: ≤20/h
  - Żółty: 21-40/h
  - Zielony: 41-60/h
  - Niebieski: 61-500/h
  - ">500/h"
- **Historia tempa:** Rolling window 30 minut, max 4000 wpisów, odświeżanie co 30 sekund
- **Reset historii:** Przy wykryciu zmiany sesji (skok liczby markerów >30% lub >20)

### 2.5. Nakładka Top 3 (TopCategoriesWindow)

- **Wygląd:** Podobnie do MarkerCountOverlay — frameless, stays-on-top, przezroczyste, resize
- **Zawartość:** Trzy kategorie w formacie `"NAZWA: liczba"`, dynamiczny font size
- **Układ:** Pionowy lub poziomy (przełączany context menu)
- **Zapis geometrii:** QSettings

### 2.6. Nakładka Plannera (PlannerInfoOverlay)

- **Wygląd:** Frameless, stays-on-top, przezroczyste
- **Zawartość:** Kroki planu (max 8 widocznych) w formacie `keyword(liczba)+keyword(liczba)...` ze strzałkami między krokami. Aktualny krok podświetlony.
- **Zachowanie:** Przy braku planu a aktywnym wyszukiwaniu — pokazuje query i liczbę dopasowań. Przy pustym planie i braku wyszukiwania — puste.

### 2.7. Okno Statusu (StatusWindow)

- **Wygląd:** Frameless, stays-on-top, przezroczyste (domyślnie 80%)
- **Zawartość:**
  - **Idle:** Szary półprzezroczysty pasek
  - **Playing:** Zielony pasek animowany
  - **Recording:** Czerwony pasek + migająca czerwona kropka
  - **Preroll:** Żółty/pomarańczowy pasek postępu (od 0% do 100%) symulujący preroll
- **Preroll:** Długość pobierana z timeline selection (różnica `in_time - pre_roll_start_time`), domyślnie 2000 ms. Timer odświeża co 30 ms dla płynnej animacji.

### 2.8. Nakładka Cue Message (CueMessageOverlay)

- **Wygląd:** Pełnoekranowe, półprzezroczyste tło z dużym tekstem
- **Wyświetlanie:** 1000 ms, konfigurowalny kolor tła i tekstu
- **Pozycja:** Wybór monitora (screen index) w ustawieniach
- **Trigger:** Przez globalne skróty skonfigurowane w SettingsDialog

### 2.9. Okno Planatora (PlannerWindow)

- **Wygląd:** Osobne okno z listą dostępnych kategorii (z liczebnością) i obszarem budowania planu
- **Budowa planu:**
  - **Lewa strona:** Lista kategorii z checkboxami i liczebnością, wsparcie drag-select (przeciąganie by zaznaczyć/odznaczyć wiele)
  - **Prawa strona:** Obszar planu (QVBoxLayout) — rzędy zawierające bloki kategorii
  - **CategoryBlock:** Przeciągalny chip (QFrame) z nazwą kategorii (UPPERCASE), kolorowym tłem (12 kolorów), przyciskiem × do usuwania. Drag & drop między rzędami i wewnątrz rzędów (MIME type: `application/x-planner-block`).
  - **Przycisk "+"** dodaje nowy pusty rząd
- **Logika planu:**
  - **Rzędy (pionowo)** = kroki wykonywane **sekwencyjnie** (krok 1, potem krok 2...)
  - **Bloki w jednym rzędzie (poziomo)** = kategorie przeszukiwane **razem** (OR)
- **Wynik:** `list[list[str]]` — zewnętrzna lista = kroki, wewnętrzna = kategorie w kroku
- **Wykonanie planu:** Sygnał `plan_execute_requested` → MainWindow przeszukuje cache markerów, sortuje po czasie, tworzy `_filtered_markers` i `_planner_step_boundaries`, ustawia flagę `_planner_executing = True`

### 2.10. Okno Ustawień (SettingsDialog)

Zakładki:
- **Skróty klawiszowe:** Konfiguracja HotkeyBinding dla Search, Prev, Next + 4 cue messages. Każdy binding: checkbox Enable, checkboxy modyfikatorów (Cmd, Alt, Ctrl, Shift), combobox klawisza, checkbox Consume (czy blokować event przed dotarciem do Pro Tools), checkbox "Tylko gdy PT aktywne"
- **Mega Kategorie:** Zakładki per kategoria, edytory QTextEdit dla słów kluczowych (substring) i dokładnych dopasowań (w cudzysłowie), przycisk "Przywróć domyślne"
- **Cue Messages:** Konfiguracja 4 komunikatów: tekst, kolor, indeks ekranu, skrót klawiszowy

---

## 3. Komunikacja z Pro Tools — PTSL (Pro Tools Scripting Link)

### 3.1. Architektura gRPC

Aplikacja komunikuje się z Pro Tools przez **PTSL** — protokół gRPC oparty na Protocol Buffers.

**Konfiguracja połączenia:**
- **Domyślny host:** `127.0.0.1`
- **Domyślny port:** `39390`
- **Limit wiadomości:** 100 MB (send i receive)
- **Keepalive:** ping co 30 s, timeout 10 s, brak wait_for_ready
- **Timeout komend:** 10 s dla większości, 2 s dla `select_memory_location` (by szybko wykryć usunięte markery)
- **Automatyczna rekonekcja:** Timer co 4 sekundy sprawdza stan połączenia, wykonuje `connect() → host_ready_check() → register_connection()`

**Rejestracja połączenia:**
```python
register_connection(company_name="SoundFlow", application_name="MarkerPilot")
```

### 3.2. PTSLClient — Metody

#### Memory Locations (Markery)

| Metoda | Opis | Timeout |
|--------|------|---------|
| `get_memory_locations()` | Pobiera wszystkie memory locations (paginacja, strona 1000). Zwraca listę obiektów z atrybutami: `name`, `number`, `start_time`, `time_properties`, `reference`, `comments` | 10 s |
| `create_memory_location(name, time, color, comments, time_properties)` | Tworzy nowy marker | 10 s |
| `edit_memory_location(number, name, comments, color)` | Edytuje istniejący marker | 10 s |
| `select_memory_location(number)` | Przeskakuje kursor do markera o danym numerze | **2 s** (szybkie wykrywanie braku) |

#### Timeline Selection

| Metoda | Opis |
|--------|------|
| `get_timeline_selection()` | Zwraca dict z kluczami: `in_time`, `out_time`, `length`, `pre_roll_enabled`, `pre_roll_start_time` |
| `set_timeline_selection(in_time, out_time)` | Ustawia selekcję timeline |
| `get_edit_selection()` | Pobiera edit selection |

#### Kontrola Transportu

| Metoda | Opis |
|--------|------|
| `get_transport_state()` | Zwraca string stanu transportu: `TS_TransportPlaying`, `TS_TransportRecording`, `TS_TransportStopped`, `TS_TransportPrimed`, `TS_TransportIsCueing`... |
| `get_transport_armed()` | Zwraca bool — czy record-armed |

#### Zarządzanie Ścieżkami

| Metoda | Opis |
|--------|------|
| `get_track_list()` | Pobiera listę wszystkich ścieżek (paginacja, filtr TLFilter_All) |
| `get_selected_tracks()` | Zwraca nazwy zaznaczonych ścieżek |
| `select_tracks_by_name(list[str])` | Zaznacza ścieżki po nazwach |
| `select_all_tracks()` | Zaznacza wszystkie ścieżki |
| `get_empty_tracks()` | Znajduje ścieżki bez klipów |
| `rename_track(old, new)` | Zmienia nazwę ścieżki |
| `delete_selected_tracks_via_menu()` | Usuwa zaznaczone ścieżki przez menu |

#### Klipy

| Metoda | Opis |
|--------|------|
| `get_clip_list()` | Pobiera listę klipów (full_name, root_name) |

#### Sesja

| Metoda | Opis |
|--------|------|
| `get_session_name()` | Nazwa bieżącej sesji |
| `get_session_audio_format()` | Format audio sesji (sample rate, bit depth) |

#### Konwersja Czasu

| Metoda | Opis |
|--------|------|
| `get_time_as_type(location, target_type)` | Konwertuje timecode ↔ samples używając TimelineLocation |

#### Eksport

| Metoda | Opis |
|--------|------|
| `export_clips_as_files(...)` | Eksport klipów jako pliki audio |
| `export_mix(...)` | Eksport miksu |
| `export_selected_tracks_as_aaf_omf(...)` | Eksport AAF/OMF |

### 3.3. Worker Thread (PTSLWorker)

Wszystkie wywołania PTSL są wykonywane w **osobnym wątku** (`QThread`), by nie blokować GUI.

**Sygnały (Worker → Main Thread):**

| Sygnał | Typ | Opis |
|--------|-----|------|
| `markers_fetched` | `list` | Lista pobranych markerów |
| `markers_error` | `str` | Komunikat błędu pobierania markerów |
| `timeline_fetched` | `dict` | Dict z danymi timeline selection |
| `transport_fetched` | `str, bool` | Stan transportu + flaga record-armed |
| `navigate_done` | `str, str` | Wynik nawigacji ("success"/"missing"/"error") + nazwa markera |

**Sygnały (Main Thread → Worker):**

| Sygnał | Typ | Wywołanie |
|--------|-----|-----------|
| `request_markers` | `()` | `get_memory_locations()` |
| `request_timeline` | `()` | `get_timeline_selection()` |
| `request_transport` | `()` | `get_transport_state()` + `get_transport_armed()` |
| `request_navigate` | `int, str` | `select_memory_location(number)` |

**Zabezpieczenia:**
- Flagi `_busy` dla każdego typu requestu (zapobieganie nakładaniu)
- `_running` do bezpiecznego zatrzymania wątku
- Połączenia sygnałów przez `Qt.QueuedConnection` (thread safety)
- Performance logging: ostrzeżenia dla wywołań >1 s (markery, nawigacja) lub >0.5 s (timeline, transport)

### 3.4. Odświeżanie i Polling

| Timer | Interwał | Akcja |
|-------|----------|-------|
| `_auto_refresh_timer` | **500 ms** | Żądanie pobrania markerów |
| `_transport_timer` | **120 ms** | Żądanie stanu transportu (tylko gdy StatusWindow lub MarkerInfoWindow widoczne, lub MIDI włączone) |
| Timeline poll | **250 ms** (throttle) | Żądanie timeline (tylko gdy marker info window widoczne) |
| `_hotkey_watchdog_timer` | **5 s** | Sprawdzanie czy CGEventTap wciąż działa |
| `_reconnect_timer` | **4 s** | Automatyczna próba rekonekcji gdy offline |

### 3.5. Wykrywanie Stanu Online/Offline

- `_is_online` przełącza się na podstawie sukcesów/porażek pobierania markerów
- Tolerancja do **3 kolejnych błędów** przed przejściem w offline (sesja PT potrzebuje 2-5 wywołań by się ustabilizować po zmianie)
- Przy 4+ błędach → offline + start timera rekonekcji
- Błędy typu "connection refused", "registerconnection", "no open session", "hostready" → natychmiastowe offline
- Przy rekonekcji: czyszczenie filtru zakresu (bo należy do starej sesji), reset sygnatury cache

---

## 4. System Skrótów Klawiszowych (Hotkey System)

### 4.1. Architektura CGEventTap

MarkerPilot używa **macOS CGEventTap** do przechwytywania klawiszy na poziomie systemowym — działają nawet gdy aplikacja jest w tle, a Pro Tools na pierwszym planie.

**Kluczowe komponenty:**

1. **HotkeyManager** (`hotkey_manager.py`) — zarządza wątkiem monitorowania CGEventTap
2. **HotkeySettings** — przechowuje konfigurację bindingów
3. **HotkeyBinding** — pojedynczy skrót: klawisz + modyfikatory + opcje

**Cykl życia CGEventTap:**
- Tworzenie w osobnym wątku (`threading.Thread`, daemon)
- Event tap typu `kCGHIDEventTap` (nasłuchuje zdarzeń HID)
- Callback wywoływany dla każdego zdarzenia klawiatury
- Porównanie klawisza i modyfikatorów z zarejestrowanymi bindingami
- Jeśli `consume=True` → event jest "zjadany" (nie dociera do Pro Tools/aktywnej aplikacji)
- `protools_only=True` → skrót działa tylko gdy Pro Tools jest na pierwszym planie

**Watchdog (5 s):**
- Sprawdza czy wątek CGEventTap żyje
- Sprawdza czy tap nie został wyłączony przez macOS (np. po blokadzie ekranu, spowolnieniu procesu)
- Przypadek 1: tap wyłączony ale wątek żywy → `re_enable_tap()` (tanie, szybkie)
- Przypadek 2: wątek martwy → pełny restart (`stop()` + `start()`)

### 4.2. Domyślne Skróty

| Funkcja | Domyślny skrót | Opis |
|---------|---------------|------|
| **Search** | Cmd+Alt+Ctrl+F | Otwiera MarkerSearchDialog |
| **Next Marker** | Cmd+Alt+Ctrl+→ | Następny marker w wynikach wyszukiwania |
| **Previous Marker** | Cmd+Alt+Ctrl+← | Poprzedni marker w wynikach wyszukiwania |
| **Cue Message 1-4** | (konfigurowalne) | Wyświetla CueMessageOverlay z komunikatem |

**Wszystkie skróty są w pełni konfigurowalne** przez SettingsDialog:
- Klawisz (z listy KEY_CODES: litery A-Z, cyfry, strzałki, F1-F12, spacja, Enter, Tab, Escape, znaki specjalne)
- Modyfikatory: Cmd, Alt, Ctrl, Shift (dowolna kombinacja)
- `enabled` — można wyłączyć pojedynczy binding
- `consume` — czy blokować event (domyślnie True)
- `protools_only` — czy ograniczyć do aktywnego PT (domyślnie False)

### 4.3. Uprawnienia macOS

Skróty globalne wymagają dwóch uprawnień w macOS:
1. **Monitorowanie danych wejściowych** (Input Monitoring) — do przechwytywania klawiszy
2. **Ułatwienia dostępu** (Accessibility) — do CGEventTap

Przy pierwszym uruchomieniu lub wykryciu braku uprawnień:
- Wyświetlany jest komunikat z instrukcjami
- Przycisk otwiera Ustawienia Systemowe → Prywatność
- `CGPreflightListenEventAccess()` i `CGRequestListenEventAccess()` do sprawdzania/żądania uprawnień

### 4.4. Stan Skrótów

- **Domyślnie OFF** — użytkownik musi ręcznie włączyć przyciskiem ⌨️
- Stan zapisywany w `_hotkeys_user_enabled` i `_hotkeys_running`
- Przycisk ⌨️ pokazuje "⌨️ ON" (niebieski, checked) lub "⌨️ OFF" (szary, unchecked)
- Przy włączaniu: próba `start()`, przy błędzie → komunikat o uprawnieniach
- Przy wyłączaniu: `stop()` + komunikat "Skróty globalne wyłączone"
- Automatyczne wyłączanie podczas otwarcia SettingsDialog (by uniknąć konfliktów)

---

## 5. Nawigacja Markerami

### 5.1. Wyszukiwanie

1. Użytkownik otwiera MarkerSearchDialog (skrót lub programowo)
2. Wpisuje zapytanie — wyniki aktualizują się na żywo (reaktywne, przy każdej zmianie tekstu)
3. Po zatwierdzeniu (Enter):
   - `_filtered_markers` = posortowane po `start_time` dopasowania
   - `_current_search_index` = 0
   - Automatyczny przeskok do pierwszego markera w Pro Tools (`select_memory_location`)
   - Jeśli marker został usunięty → próba przejścia do następnego
   - Wyświetlenie komunikatu `[1/N] NAZWA_MARKERA`

### 5.2. Nawigacja Next/Previous

**go_to_next_marker():**
1. Debounce 200 ms (zapobieganie podwójnym skokom)
2. Sprawdzenie czy są wyniki wyszukiwania
3. **Soft-wrap na końcu listy:** pierwsze naciśnięcie → na końcu wyświetla "Koniec listy — naciśnij → ponownie". Drugie naciśnięcie → wrap na początek
4. Próba przeskoku przez `_jump_to_marker()`
5. Jeśli marker "missing" → usunięcie z `_filtered_markers`, próba następnego (max 5 skipów, potem wymuszone odświeżenie)
6. Po udanym skoku → `_activate_protools()` (osascript w daemon thread)
7. Wyświetlenie statusu `[index+1/total] NAZWA`

**go_to_previous_marker():**
- Działa analogicznie, ale ← zawsze kasuje flagę `_nav_wrap_pending`
- Wrap z pozycji 0 na koniec listy z komunikatem "Wracasz na koniec listy"

### 5.3. Nawigacja z Planem

Gdy aktywny jest plan (flaga `_planner_executing`):
- `_get_planner_step_info(idx)` sprawdza do którego kroku należy bieżący indeks
- W komunikacie statusu dodawane "| Krok N: KEYWORD1 + KEYWORD2"
- PlannerInfoOverlay aktualizuje podświetlenie bieżącego kroku
- Przy braku pozostałych markerów w kroku → auto-advance do następnego

### 5.4. Nawigacja przez Kategorie i Mega Kategorie

- Kliknięcie kategorii w panelu Top 10 → `_search_and_jump_to_keyword()`: dokładne dopasowanie po category keyword (używając `get_category_keyword()` z analysis.py)
- Kliknięcie mega kategorii → `_search_and_jump_to_mega_keywords()`: substring match po słowach kluczowych mega kategorii
- Oba tworzą nowe `_filtered_markers`, przeskakują do pierwszego, umożliwiają nawigację ←→

### 5.5. Synchronizacja z Pro Tools

Przy każdym odświeżeniu markerów (co 500 ms):
- Sprawdzane są numery markerów w `_filtered_markers` względem aktualnej listy z PT
- Usunięte markery są automatycznie usuwane z wyników wyszukiwania
- Aktualizowane są `_current_search_index` i `_planner_step_boundaries`
- Komunikat "⚠️ Usunięto N markerów z listy"

---

## 6. Analiza Markerów (Analysis Engine)

### 6.1. Przepływ Danych

```
PTSL get_memory_locations()
    ↓
Filtrowanie typów (is_marker_location — tylko Markery, nie Clips/Groups/Tracks)
    ↓
Opcjonalne filtrowanie H-markerów (ignoruj_H checkbox)
    ↓
Opcjonalne filtrowanie zakresu (timecode → samples)
    ↓
build_analysis(markers, min_occurrences=0)
    ↓
Wzbogacenie o Mega Kategorie
    ↓
Wyświetlenie w QPlainTextEdit + aktualizacja overlayów
```

### 6.2. Kategoryzacja Markerów

**Algorytm `get_category_keyword()`:**
1. Tokenizacja nazwy (split po whitespace)
2. Identyfikacja tokenu "H" (na początku, osobno lub z suffixem) — markery pomocnicze
3. Identyfikacja prefiksów typu: `D`, `UD`, `U` (dialog, user dialog, user)
4. Wykrywanie wzorców numerycznych: `01-NAZWA`, `01 NAZWA`, `NAZWA-01`, `NAZWA_01`
5. Multi-token categories: `UD DIALOG`, `D DIALOG`, `D ZWYKLY`, `UD ZWYKLY`
6. Pojedynczy token jako keyword
7. Fallback: cała nazwa jako keyword

**`is_marker_location()`:** Sprawdza czy `time_properties` obiektu memory location wskazuje na typ "Marker" (nie Clip, Group, Track itp.)

### 6.3. Struktura Wyniku (AnalysisResult)

```python
@dataclass
class AnalysisResult:
    generated_at: datetime        # UTC timestamp
    total_markers: int            # Całkowita liczba markerów
    with_comments: int            # Z komentarzem
    without_comments: int         # Bez komentarza
    category_count: int           # Liczba unikalnych kategorii
    top_categories: list[CategoryDetails]  # Top 10
    all_categories: list[CategoryDetails]  # Wszystkie
    markers_without_comment: list[str]     # Nazwy markerów bez komentarza
    report_text: str              # Sformatowany raport tekstowy
```

### 6.4. CategoryDetails

```python
@dataclass
class CategoryDetails:
    keyword: str                  # Słowo kluczowe kategorii
    count: int                    # Liczba markerów
    percentage: float             # Procent wszystkich markerów
    secondary_groups: list[tuple[str, int]]  # Podgrupy (np. "ud dialog": 5)
```

### 6.5. Mega Kategorie

Umożliwiają grupowanie wielu kategorii w nadrzędne grupy tematyczne.

**Konfiguracja:**
- JSON przechowywany w katalogu konfiguracyjnym
- `keywords`: lista słów do wyszukiwania substringowego w nazwach markerów
- `exact_keywords`: lista słów do dokładnego dopasowania (zachowuje oryginalną wielkość liter, w GUI wyświetlane w cudzysłowie)

**Wyświetlanie:**
- W raporcie jako sekcja "PROPOZYCJE DO ZAGRANIA RAZEM"
- W panelu Top 10 jako pomarańczowe, pogrubione wpisy z 🔗
- Klikalne — przeszukują substringowo po słowach kluczowych

**`get_suggestions_with_details(markers, min_count=5)`:**
- Zwraca listę `(category_name, total_count, marker_counts)`
- `marker_counts` to dict `{marker_name: count}` dla poszczególnych nazw pasujących do mega kategorii
- Filtrowanie `min_count` — minimalna łączna liczba by pokazać kategorię

---

## 7. System Profili

**ProfileManager** zarządza wieloma zestawami konfiguracji:

Każdy profil zawiera:
- `HotkeySettings` (skróty klawiszowe)
- `MegaCategoriesConfig` (mega kategorie)
- `CueMessagesConfig` (komunikaty cue)

**Operacje:**
- **Przełączanie:** Zapisuje bieżącą konfigurację do starego profilu, ładuje nowy, kopiuje pliki konfiguracyjne do głównej lokalizacji, restartuje HotkeyManager z nowymi ustawieniami
- **Dodawanie:** Pyta o nazwę (QInputDialog), kopiuje bieżącą konfigurację do nowego profilu
- **Usuwanie:** Nie można usunąć profilu domyślnego. Po usunięciu przełącza na domyślny.
- **Zapis:** Przy każdej zmianie profilu lub ręcznie

---

## 8. System MIDI

- **Inicjalizacja:** Przy zaznaczeniu checkboxa 🎹 MIDI. Otwiera pierwszy dostępny port MIDI Out lub tworzy wirtualny port "MarkerPilot MIDI"
- **Działanie:** Podczas nagrywania (stan transportu "Recording") wysyła Note On: kanał 1, nuta 60 (C4), velocity 100
- **Zatrzymanie:** Przy przejściu w idle/playing/stopped → Note Off (velocity 0)
- **Zamknięcie:** Przy cleanup → Note Off + close_port()

---

## 9. Automatyzacja I/O (Disable Track I/O)

Funkcja `_disable_all_track_io()` wyłącza Input i Output dla wszystkich ścieżek audio w Mix window:

1. Zaznacza wszystkie ścieżki przez PTSL (`select_all_tracks()`)
2. Uruchamia AppleScript do znalezienia selektorów Input/Output w Mix window
   - Szuka po atrybucie `AXDescription` zawierającym "Input"/"Output"
   - Fallback: bierze pierwsze dwa pop-up buttony w pierwszej grupie ścieżek
3. Używa **pyautogui** do wykonania **Option+click** na selektorze Input → otwiera menu
4. AppleScript klika "No Input" w menu (lub nawiguje strzałkami w górę + Enter)
5. Powtarza dla Output → klika "No Output"

---

## 10. System Toast/Powiadomień

`_show_transient_message(text, duration_ms)`:
- Jeśli okno główne ukryte → używa `QSystemTrayIcon.showMessage()` (powiadomienie systemowe)
- Jeśli okno widoczne → `QStatusBar.showMessage()` + toast label
- Toast label: QLabel z flagami ToolTip, FramelessWindowHint, WA_ShowWithoutActivating, WA_TransparentForMouseEvents. Styl: ciemne tło (rgba(20, 20, 20, 220)), biały tekst 12pt bold, border-radius 12px
- Pozycja: Wyśrodkowany na górze ekranu Pro Tools (lub primary screen), 80 px od góry
- Auto-ukrywanie po `duration_ms`

---

## 11. Stany Aplikacji

| Stan | Zachowanie |
|------|-----------|
| **ONLINE** | Pobieranie markerów co 500 ms, transport co 120 ms, zielony wskaźnik |
| **OFFLINE** | Timer rekonekcji co 4 s, czerwony wskaźnik, zachowana ostatnia analiza |
| **Window hidden** | Aplikacja działa w tle: globalne skróty, odświeżanie, analiza — wszystko aktywne. Tray icon dostępny. |
| **Window visible** | Pełna interakcja UI, wszystkie timery aktywne |
| **Cleanup/Quit** | Zapis stanów okien, zatrzymanie wszystkich timerów i wątków, odłączenie gRPC, zamknięcie MIDI |

---

## 12. Semantyczny Silnik AI (Opcjonalny)

- **SemanticEngine** (`semantic_engine.py`): Wykorzystuje model sentence-transformers (`all-MiniLM-L6-v2`) do analizy semantycznej nazw markerów
- **SuggestionEngine** (`suggestion_engine.py`): Proponuje następny marker na podstawie podobieństwa semantycznego
- **AiWindow** (`ai_window.py`): Okno do zadawania pytań w języku naturalnym i wyszukiwania markerów semantycznie
- Modele pobierane przez `download_model.py`

---

## 13. Logowanie i Debugowanie

- Logger główny: `__name__` (np. `marker_analysis_tool.main_window`)
- Logger worker: `__name__ + ".worker"`
- Performance logging: znaczniki `[PERF]` dla wywołań PTSL >500 ms lub >1 s
- Transport logging: znaczniki `[TIMELINE]`, `[PREROLL]`
- Nawigacja: znaczniki `[PERF]` dla `go_to_next/previous_marker`, `_jump_to_marker`
- Synchronizacja: znaczniki `[SYNC]`
- Wszystkie logi do `app_debug.log`

---

## 14. Pliki Stanu i Konfiguracji

Wszystkie używają `QSettings("MarkerAnalysisTool", ...)`:

| Klucz | Przechowuje |
|-------|------------|
| `WindowStates/overlay_visible` | bool — widoczność licznika |
| `WindowStates/marker_info_visible` | bool |
| `WindowStates/categories_visible` | bool |
| `WindowStates/status_visible` | bool |
| `WindowStates/planner_info_visible` | bool |
| `WindowStates/opacity` | int (20-100) |
| `WindowStates/midi_on_rec` | bool |
| `MarkerCountOverlay/geometry` | QByteArray — pozycja i rozmiar |
| `MarkerInfoWindow/geometry` | QByteArray |
| `MarkerInfoWindow/horizontal_layout` | bool |
| `TopCategoriesWindow/geometry` | QByteArray |
| `StatusWindow/geometry` | QByteArray |

---

## 15. Podsumowanie Przepływu Pracy (Workflow)

1. **Start:** Uruchomienie aplikacji → automatyczna próba połączenia z Pro Tools (PTSL gRPC)
2. **Połączenie:** Wykrycie sesji → pobranie markerów → analiza → wyświetlenie raportu
3. **Monitorowanie:** Co 500 ms odświeżanie markerów, aktualizacja analizy i overlayów
4. **Praca z markerami:**
   - Przeglądanie kategorii w panelu Top 10 → klikanie by przeskakiwać
   - Wyszukiwanie markerów (Cmd+Alt+Ctrl+F) → nawigacja strzałkami (Cmd+Alt+Ctrl+←→)
   - Planowanie sekwencji w Planatorze → wykonywanie kroków
   - Podgląd markerów wokół kursora (MarkerInfoWindow)
   - Monitorowanie tempa pracy (MarkerCountOverlay z tempem znikania/h)
5. **Nagrywanie:** StatusWindow pokazuje stan transportu, preroll, nagrywanie. Opcjonalnie MIDI Note On.
6. **Konfiguracja:** Profile do szybkiego przełączania zestawów ustawień, SettingsDialog do edycji.
7. **Cue Messages:** Wyświetlanie komunikatów na ekranie podczas nagrywania przez globalne skróty.
8. **Zakończenie:** Zamknięcie okna → aplikacja w tray. Zakończenie przez menu tray → cleanup.