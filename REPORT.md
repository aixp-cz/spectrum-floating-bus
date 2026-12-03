# Obraz, který odejde neosazeným portem

## Co jsem si vybral

Klíčové slovo bylo ZX Spectrum. Vedle už leží beeper, střídání dvou barevných sad, neuronová síť na 48K, kazety a smyčka 6502. Vzal jsem floating bus na 48K: ULA při kreslení rastru nechává na datové sběrnici bajty videoram a procesor je přečte z portu, na kterém žádné zařízení není.

Otázka byla, jestli program, který do videoram nikdy nesáhne, složí obraz zpátky, a jestli o tom rozhoduje horní bajt adresy portu.

## Proč zrovna tohle

Je to vlastnost stroje, ne algoritmus položený na stroj. Rozvrh je známý dost na to, aby se dal ověřit proti dvěma nezávislým popisům (Fuse, Hikaru 2017) a aby se dal spočítat omyl staršího popisu (Ramsoft 2002, první bajt až na T-stavu 14347). A výsledek je vidět: buď se kruh a nápis složí, nebo je rámeček prázdný.

## Co vzniklo

`floating_bus.py` je model Issue 3+ 48K. Smyčka běží v nekolizní paměti. Laboratorní stránka je v `docs/laborator.html`, popularizační v `docs/index.html`, obrázky vedle nich, čísla v `docs/results.json`.

- Port `00FFh`, perioda 32 T-stavů: 768 bajtů bitmapy za snímek, za osm fází všech 6144. Atributy tahle mřížka mine. Bez posunu fáze zůstane navždy na těch 768, protože 69888 je násobek 32.
- Posun o 2 T-stavy mezi fázemi nejde jednou instrukcí. Jde prodleva 34 T-stavů, protože 34 ≡ 2 (mod 32) a složit ji z `LD r,n` a `INC rr`.
- Port `00FFh`, nejkratší ukládací smyčka (25 T-stavů): fáze sama ujíždí (zbytek 13). Celá bitmapa za 25 snímků, všech 768 atributů za 11.
- Port `40FFh`: ze 69888 možných zarovnání jednoho `IN` ani jeden bajt bitmapy. 384 atributů, jen druhý bajt každé dvojice. Těsná ukládací smyčka na tom portu spadne do `FF` a obraz nesloží.
- Hodiny o jeden T-stav vedle, a dekodér, který rozvrhu věří, zahodí všech 768 vzorků. Stejně dopadne dekodér podle rozvrhu z roku 2002.
- V obrazu je 102 bajtů bitmapy rovných `FF`. Od klidu sběrnice je neodliší hodnota, jen čas.

Optimistický `LDIR` 6912 bajtů po 21 T-stavech je 2,08 snímku. Osm snímků floating busu je pomalejší a kolize při čtení videoram `LDIR` jen prodlouží, pořád ne natolik, aby se vyplatilo číst obraz portem. Smysl je v tom, co port prozradí, ne v kopírování.

## Co nefungovalo

První kresba adresovala sloupec bajtem `x mod 32`, protože funkce na adresu obrazu čeká číslo sloupce a dostala číslo pixelu. Kruh byl složený doleva a počítadlo bajtů `FF` ukazovalo nulu. Našlo se to až na tvrzení, že plný blok má být `FF`.

Těsná smyčka na `40FFh` není způsob, jak číst barvy, i když jednorázový `IN` na ten port barvu (tu druhou v dvojici) vidět může. Hry, které si tak hlídají paprsek, musí čekat jiným tempem. Tu čekací smyčku jsem už nesestavoval.

Model není běh ve Fuse a není měření na desce. Issue 1/2 bez úpravy spider floating bus nemá, +2A/+3 ho vrací jinde a s bitem 0 vždy jedničkovým.

## Další hodina

Sestavil bych čekací smyčku, kterou hry opravdu používají, a změřil, za kolik T-stavů se trefí do druhého atributu. Pak tentýž vzorkovač proti Fusu, ne jen proti jeho okomentovanému zdroji. A zvlášť řádek pro +2A, kde je z bajtu jen sedm bitů.
