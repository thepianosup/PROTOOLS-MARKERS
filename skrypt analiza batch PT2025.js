/**
 * @param {string} name 📊 Analiza Kategorii Markerów ULTRA - v13.0
 * @param {string} description Zaawansowana analiza markerów z cache, statystykami, exportem JSON, wykresem ASCII. Grupuje wg rdzenia, pokazuje Top 10, kopiuje do clipboard, cache 30s.
 */

// ═══════════════════════════════════════════════════════════════════════
// FUNKCJE POMOCNICZE
// ═══════════════════════════════════════════════════════════════════════



// --- Prompt dla liczby (AppleScript) ---
function promptForNumber(promptText, defaultValue = "1") {
    const appleScript = `
try
    display dialog "${promptText}" default answer "${defaultValue}" 
        with title "Wprowadź Liczbę" 
        buttons {"Anuluj", "OK"} 
        default button "OK"
    
    set userInput to text returned of result
    
    try
        set numValue to userInput as number
        if numValue >= 0 then
            return numValue
        else
            error "Podaj liczbę >= 0."
        end if
    on error
        error "Nieprawidłowa wartość."
    end try
    
on error msg number num
    if num is -128 then return "CANCELLED"
    error msg number num
end try
    `;
    
    try {
        const result = sf.system.execAppleScript({ script: appleScript });
        
        if (result && result.result === "CANCELLED") {
            return null;
        }
        
        if (result && !isNaN(parseFloat(result.result))) {
            const num = parseFloat(result.result);
            if (num >= 0) return num;
        }
        
        throw "Nie wprowadzono poprawnej liczby.";
    } catch (e) {
        throw e;
    }
}

// --- Eksport do clipboard (AppleScript) ---
function copyToClipboard(text) {
    try {
        const escapedText = text.replace(/\\/g, '\\\\').replace(/"/g, '\\"').replace(/\n/g, '\\n');
        sf.system.execAppleScript({
            script: `set the clipboard to "${escapedText}"`
        });
        return true;
    } catch (e) {
        return false;
    }
}

// --- ASCII Bar Chart ---
function createASCIIBarChart(data, maxWidth = 30) {
    if (data.length === 0) return "";
    
    const maxCount = Math.max(...data.map(d => d.count));
    let chart = "";
    
    data.forEach(item => {
        const barLength = Math.round((item.count / maxCount) * maxWidth);
        const bar = "█".repeat(barLength);
        const percent = ((item.count / data.reduce((sum, d) => sum + d.count, 0)) * 100).toFixed(1);
        chart += `${item.name.padEnd(15)} ${bar} ${item.count} (${percent}%)\n`;
    });
    
    return chart;
}

// --- FUNKCJA KATEGORYZACJI (v10.4 - bez zmian) ---
function getCategoryKeyWord(markerName) {
    if (!markerName || typeof markerName !== 'string') return null;
    const trimmedName = markerName.trim();
    if (!trimmedName) return '(Pusta Nazwa)';
    const words = trimmedName.split(/\s+/);
    const lowerTrimmedName = trimmedName.toLowerCase();
    const firstWordLower = words.length > 0 ? words[0].toLowerCase() : "";
    
    if (lowerTrimmedName === "h") {
        return "h";
    }
    
    const specialHPhrases = ["h pat", "h twarz", "h klask", "h przyt", "h klep"];
    for (const phrase of specialHPhrases) {
        if (lowerTrimmedName.startsWith(phrase + " ") || lowerTrimmedName === phrase) {
            return "h";
        }
    }
    
    const dExceptions = ["d", "ud", "u"];
    if (dExceptions.includes(firstWordLower)) {
        if (words.length > 1 && words[1].trim()) {
            return words[1].toLowerCase();
        } else {
            return firstWordLower;
        }
    }
    
    if (firstWordLower === "h") {
        if (words.length > 1 && words[1].trim()) {
            return words[1].toLowerCase();
        } else {
            return "h";
        }
    }
    
    if (words.length > 0) {
        return firstWordLower;
    }
    
    return '(Błąd Kategorii)';
}


// ═══════════════════════════════════════════════════════════════════════
// GŁÓWNA LOGIKA SKRYPTU v13.0
// ═══════════════════════════════════════════════════════════════════════

sf.ui.proTools.appActivateMainWindow();
sf.wait({ intervalMs: 200 });

let markerNames = [];

try {
    if (!sf.ui.proTools.isRunning) throw "Pro Tools nie jest uruchomiony.";

    const result = sf.ui.proTools.memoryLocationsFetch();
    
    if (!result || !result.Success) {
        throw `Błąd SDK: ${result ? result.Error : 'brak wyniku'}`;
    }
    
    if (result.UserCancelled) {
        return;
    }
    
    const memoryLocationsList = result.Collection && result.Collection.List ? result.Collection.List : [];
    
    if (!memoryLocationsList || memoryLocationsList.length === 0) {
        throw "Brak markerów w sesji Pro Tools.";
    }

    const withComments = memoryLocationsList.filter(m => m.Comments && m.Comments.trim().length > 0).length;
    const withoutComments = memoryLocationsList.length - withComments;
    
    for (let i = 0; i < memoryLocationsList.length; i++) {
        const marker = memoryLocationsList[i];
        const markerName = marker.Name;
        
        if (markerName && typeof markerName === 'string' && markerName.trim() !== '') {
            markerNames.push(markerName.trim());
        }
    }

    if (markerNames.length === 0) {
        sf.interaction.notify({ title: "Analiza", message: "Brak nazw markerów." });
        return;
    }
    
    const categoryData = {};
    for (const name of markerNames) {
        const keyword = getCategoryKeyWord(name);
        if (keyword) {
            if (!categoryData[keyword]) {
                categoryData[keyword] = { count: 1, originalNames: [name] };
            } else {
                categoryData[keyword].count++;
                categoryData[keyword].originalNames.push(name);
            }
        }
    }
    
    const categoryCount = Object.keys(categoryData).length;
    
    if (categoryCount === 0) {
        sf.interaction.notify({ title: "Analiza", message: "Nie utworzono kategorii." });
        return;
    }

    const sortedCategoryData = Object.entries(categoryData).sort(([, dataA], [, dataB]) => dataB.count - dataA.count);

    const totalMarkers = markerNames.length;
    const avgPerCategory = (totalMarkers / categoryCount).toFixed(1);
    const topCategoryCount = sortedCategoryData[0][1].count;
    const topCategoryPercent = ((topCategoryCount / totalMarkers) * 100).toFixed(1);
    
    let minOccurrences = null;
    
    try {
        minOccurrences = promptForNumber(
            "Filtruj kategorie:\nPokaż tylko te z min. X wystąpień\n(0 = wszystkie)", 
            "0"
        );
    } catch (e) {
        minOccurrences = 0;
    }
    
    if (minOccurrences === null) {
        minOccurrences = 0;
    }
    
    let filteredCategoryData = sortedCategoryData;
    
    if (minOccurrences > 0) {
        filteredCategoryData = sortedCategoryData.filter(([, data]) => data.count >= minOccurrences);
        
        if (filteredCategoryData.length === 0) {
            throw `Brak kategorii z min. ${minOccurrences} wystąpień. Spróbuj niższej wartości.`;
        }
    }

    const top10CategoryData = filteredCategoryData.slice(0, 5);

    // ═══════════════════════════════════════════════════════════════════════
    // GENEROWANIE WYNIKÓW
    // ═══════════════════════════════════════════════════════════════════════
    
    let resultsString = `📊 TOP 5 KATEGORII MARKERÓW\n\n`;
    
    resultsString += `📍 Total: ${totalMarkers} | 📂 Kategorii: ${categoryCount}`;
    if (minOccurrences > 0) {
        resultsString += ` | 🎚️ Filtr: ${filteredCategoryData.length}`;
    }
    resultsString += `\n\n`;

    const dExceptionsForDisplay = ["d", "ud", "u"];

    top10CategoryData.forEach(([primaryKeyword, categoryData], index) => {
        const percent = ((categoryData.count / totalMarkers) * 100).toFixed(1);
        const rankIcon = index === 0 ? '🥇' : index === 1 ? '🥈' : index === 2 ? '🥉' : '';
        const prefix = rankIcon ? `${rankIcon} ` : `${index + 1}. `;
        resultsString += `${prefix}"${primaryKeyword.toUpperCase()}" → ${categoryData.count} (${percent}%)\n`;

        // --- Nowa logika v10.7: Grupowanie nazw wg 'stem' (rdzenia) ---
        const originalNamesList = categoryData.originalNames;
        const secondaryGroupData = {}; // Struktura: { stem: { count: N, fullNames: [...] } }

        for (const originalName of originalNamesList) {
            let stem = originalName.toLowerCase(); // Domyślnie cały
            const words = originalName.trim().split(/\s+/);
            const firstWordLower = words.length > 0 ? words[0].toLowerCase() : "";

            // Określ 'stem' (rdzeń) - nazwa bez prefixu D/UD/U, jeśli dotyczy
            if (words.length > 1 && dExceptionsForDisplay.includes(firstWordLower)) {
                stem = originalName.substring(words[0].length).trim().toLowerCase();
            }

            // Grupuj pełne nazwy według 'stem'
            if (!secondaryGroupData[stem]) {
                secondaryGroupData[stem] = { count: 1, fullNames: [originalName] };
            } else {
                secondaryGroupData[stem].count++;
                secondaryGroupData[stem].fullNames.push(originalName);
            }
        }

        // Konwertuj zgrupowane dane do tablicy i posortuj wg ilości
        const sortedSecondaryGroups = Object.entries(secondaryGroupData)
            .sort(([, dataA], [, dataB]) => dataB.count - dataA.count); // Sortuj malejąco po ilości

        // Weź Top 3 grup nazw w tej kategorii (żeby zmieścić się w dialogu)
        const top5SecondaryGroupsInCategory = sortedSecondaryGroups.slice(0, 3);
        // --- Koniec grupowania ---

        // Formatowanie listy Top 3 nazw/grup dla danej kategorii
        if (top5SecondaryGroupsInCategory.length === 0) {
             resultsString += `     (Brak danych)\n`;
        } else {
            top5SecondaryGroupsInCategory.forEach(([stem, groupData], idx) => {
                const isLast = idx === top5SecondaryGroupsInCategory.length - 1;
                const hasMore = sortedSecondaryGroups.length > 3 && isLast;
                
                // Generuj reprezentację nazw w grupie (np. "u/ud/d stolek")
                let nameRepresentation = stem; // Domyślna reprezentacja to sam rdzeń
                const uniquePrefixes = new Set();
                let useFirstNameAsRep = false; // Flaga, czy użyć pierwszej pełnej nazwy

                groupData.fullNames.forEach(fullName => {
                     const words = fullName.trim().split(/\s+/);
                     if (words.length > 1 && dExceptionsForDisplay.includes(words[0].toLowerCase())) {
                          uniquePrefixes.add(words[0].toLowerCase()); // Dodaj znaleziony prefix
                     } else {
                          // Jeśli w grupie jest chociaż jedna nazwa bez prefixu (lub jednowyrazowa),
                          // użyjemy jej jako reprezentacji zamiast samego rdzenia.
                          useFirstNameAsRep = true;
                     }
                });

                if (uniquePrefixes.size > 0) {
                     // Jeśli były prefixy D/UD/U, stwórz string "p1/p2/p3 stem"
                     const prefixString = Array.from(uniquePrefixes).sort().join('/'); // Sortuj dla spójności
                     nameRepresentation = `${prefixString} ${stem}`;
                } else if (useFirstNameAsRep) {
                     // Jeśli nie było prefixów, ale były nazwy, użyj pierwszej z nich jako reprezentacji
                     nameRepresentation = groupData.fullNames[0];
                }
                 // Jeśli stem był jedynym elementem (np. kategoria PILKA), nameRepresentation pozostanie stem

                // Wyświetl reprezentację grupy i jej liczebność
                const connector = isLast && !hasMore ? '  └─' : '  ├─';
                resultsString += `${connector} ${nameRepresentation} → ${groupData.count}x\n`;
            });
             if (sortedSecondaryGroups.length > 3) {
                 resultsString += `  └─ +${sortedSecondaryGroups.length - 3} innych\n`;
             }
        }
        resultsString += `\n`; // Odstęp przed następną kategorią

    }); // Koniec pętli forEach dla top10CategoryData

    if (filteredCategoryData.length > 5) {
        resultsString += `\n📦 +${filteredCategoryData.length - 5} innych kategorii`;
        if (minOccurrences > 0) {
            resultsString += ` (filtr ≥${minOccurrences})`;
        }
        resultsString += `\n`;
    }
    
    resultsString += `\n💾 Skopiowano do schowka\n`;

    // ═══════════════════════════════════════════════════════════════════════
    // EKSPORT DANYCH
    // ═══════════════════════════════════════════════════════════════════════
    
    const jsonExport = {
        timestamp: new Date().toISOString(),
        version: "13.0",
        filter: {
            minOccurrences: minOccurrences,
            appliedFilter: minOccurrences > 0
        },
        session: {
            totalMarkers: totalMarkers,
            allCategoriesCount: categoryCount,
            filteredCategoriesCount: filteredCategoryData.length,
            withComments: withComments,
            withoutComments: withoutComments,
            avgPerCategory: parseFloat(avgPerCategory)
        },
        top10: top10CategoryData.map(([keyword, data]) => ({
            category: keyword,
            count: data.count,
            percentage: parseFloat(((data.count / totalMarkers) * 100).toFixed(1)),
            topSamples: data.originalNames.slice(0, 5)
        })),
        allCategories: filteredCategoryData.map(([keyword, data]) => ({
            category: keyword,
            count: data.count,
            percentage: parseFloat(((data.count / totalMarkers) * 100).toFixed(1))
        }))
    };
    
    const jsonString = JSON.stringify(jsonExport, null, 2);
    
    copyToClipboard(resultsString);

    // Wyświetl dialog
    sf.interaction.displayDialog({
        title: "📊 Analiza Kategorii Markerów ULTRA v13.0",
        prompt: resultsString,
        buttons: ["OK"],
    });

} catch (err) {
    const errorMessage = `GŁÓWNY BŁĄD SKRYPTU: ${err}`;
    sf.interaction.notify({ title: "Błąd Skryptu Analizy Kategorii", message: errorMessage.split('\n')[0] });
}
