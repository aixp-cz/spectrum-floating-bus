# Deník

## Volba

Klíčové slovo je ZX Spectrum. V `aixp.github.io/_experiments` už leží beeperová polyfonie, střídání dvou barevných sad, neuronová síť na 48K, kazetové formáty a smyčka 6502. Beru jinou vlastnost stroje: plovoucí sběrnici (floating bus) na 48K, Issue 3 a novější.

Otázka: procesor, který nikdy nečte videoram, dokáže z neosazeného portu složit obraz? A rozhoduje o tom horní bajt adresy portu?

Model beru z emulátoru Fuse (první bajt obrazu na T-stavu 14338, komentář v `spectrum_unattached_port`) a z tabulky, kterou Hikaru v roce 2017 naměřil na železe. Ramsoftův průvodce z roku 2002 uvádí 14347. Ten rozdíl změřím, nebudu ho průměrovat.

Nejde o rychlejší kopírování obrazovky. Běžné LDIR z videoram je kratší. Jde o to, co sběrnice prozradí.

## Model

Rozvrh hodnot na neosazeném portu je ten z Fuse: první bajt bitmapy na T-stavu 14338, pak bitmapa, atribut, bitmapa, atribut a čtyři cykly `FF`. Stejnou osmici naměřil Hikaru v roce 2017 na 48K. Vstupní instrukce vzorkuje na posledním T-stavu I/O cyklu, zdržení portu `40FFh` je `ula_contend_port_early` / `late` a na 48K stejná tabulka 6, 5, 4, 3, 2, 1, 0, 0 jako u paměti. Issue 1/2 bez spideru a Amstrad +2A/+3 v modelu nejsou.

První kresba obrazu byla špatně: `screen_offset` bere sloupec bajtu a já jí předával číslo pixelu, takže se vše složilo do `x mod 32` a žádný bajt nebyl `FF`. Opraveno, test pak napočítal 102 bajtů `FF`.

## Co vyšlo

Smyčka `IN E,(C)` / `LD (HL),E` / `INC HL` / `LD A,0` má 32 T-stavů. Snímek jich má 69888, tedy přesně 2184 průchodů, a fáze se mezi snímky nehne. Jeden snímek dá 768 bajtů bitmapy a žádný atribut. Osm fází (0, 2, 8, 10, 16, 18, 24, 26) složí všech 6144 bajtů, pořád bez barev. Posun o 2 T-stavy není instrukce; posun o 34 T-stavů je (čtyřikrát `LD r,n` a `INC rr`) a 34 ≡ 2 (mod 32).

Kratší smyčka bez výplně má 25 T-stavů. 69888 mod 25 = 13, fáze sama ujíždí. Bitmapa je kompletní za 25 snímků, atributy za 11.

Port `40FFh`: ze všech 69888 zarovnání jednoho `IN` nevyjde ani jeden bajt bitmapy. Atributů je 384, právě liché sloupce, tedy druhý bajt každé dvojice, kterou ULA čte. To sedí s popisem na zxdesign.info. Těsná ukládací smyčka na tomtéž portu (224 startů, 4 snímky, periody 25 a 32) zůstane na `FF`: bitmapa 0, nejvýš jeden sejmutý atribut.

Dekodér posunutý o 1 T-stav, o −1 i o 9 (rozdíl Ramsoft 2002 proti 14338) z 768 pixelových vzorků neuloží nic. `FF` nelze brát jako „to byl klid“: v obrazu je 102 takových bajtů bitmapy.

## Co jsem neudělal

Nesestavil jsem klasickou čekací smyčku z her (ta na atribut cíleně čeká) a nepouštěl jsem to ve Fuse ani na desce. `JP` uvnitř dvaatřicítkové smyčky by fázi rozbil; v modelu proto není a na stránce je to napsané.

## Popularizace

Laboratorní `docs/index.html` je přejmenovaná na `docs/laborator.html`. Popularizační stránka je nové `docs/index.html`. Generátor `write_page` zapisuje laboratorní stránku.
