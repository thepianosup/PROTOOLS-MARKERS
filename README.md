# MarkerPilot

## Do czego służy ten program?

MarkerPilot pomaga podczas nagrywania efektów dźwiękowych (foley/SFX) w Pro Tools. Pokazuje dodatkowe ekraniki i informacje dla imitatora oraz listę batchy (serii dźwięków) do zagrania. Dzięki temu praca jest znacznie szybsza.

## Jak uruchomić?

1. Uruchom Pro Tools i otwórz sesję.
2. Odpal program (z katalogu projektu: `python -m marker_analysis_tool`).
3. Gdy połączenie działa, status w oknie jest **ONLINE** (zielony).

## Główne funkcje

| Funkcja | Opis |
|---------|------|
| **Lista markerów** | Wszystkie markery z sesji. Kliknięcie = skok do markera w Pro Tools. |
| **Top 10 kategorii** | Najczęstsze kategorie markerów – kliknij, aby przeskoczyć do następnego markera z tej kategorii. |
| **Mega kategorie** | Grupy tematyczne (np. BIURO, KUCHNIA) – kliknij, aby znaleźć wszystkie pasujące markery. |
| **Wyszukiwarka** | Szukaj markerów po nazwie lub kategorii. |
| **Planer** | Ułóż plan nagrania z kategorii (kroki) i wykonuj go po kolei. |
| **Ekranik STATUS** | Pokazuje, który krok planu grasz teraz i ile markerów zostało. |
| **Ekraniki dla imitatora** | Wyświetlają komunikaty cue na ekranie aktora. |
| **Pasek postępu** | Liczba nagranych markerów i prędkość pracy (markery/h). |

## Skróty klawiszowe

| Skrót | Akcja |
|-------|-------|
| **Ctrl+Alt+→** | Następny marker |
| **Ctrl+Alt+←** | Poprzedni marker |
| **Enter** | Skok do wybranego markera |

Skróty trzeba włączyć przyciskiem z klawiaturą (⌨️).

## Profile i ustawienia

- **Profile** – zapisuj układ mega kategorii dla różnych projektów (przyciski + i −).
- **Ustawienia (⚙)** – edycja mega kategorii, skrótów i komunikatów cue.
- Checkbox **EN** – przełącza nazwy kategorii na angielskie.

## Problemy?

- **OFFLINE** – sprawdź, czy Pro Tools jest uruchomiony i czy PTSL jest włączone.
- **Brak markerów** – kliknij w okno Pro Tools i wróć do MarkerPilot (odświeża się automatycznie).
- Program nigdy nie blokuje Pro Tools – nie przeszkadza w nagrywaniu.
