# Historie změn

## 2027.01.002

### Bezpečnost

- Odhlášení ukončí relaci i na zařízení: kopie cookie už neplatí.
- Se zapnutým TLS už jedno spojení, které nic neposílá, nezablokuje webovou stránku všem.

### Opravy

- Zařízení už nezůstane zelené, když přestane dostávat odpovědi: data starší než tři intervaly a časový limit jsou ztráta
  spojení, odpověď po kapkách se vzdá a chybný `interval` nebo `timeout` už nezastaví dotazování.
- Porucha displeje, LED nebo bzučáku při startu už neukončí program.
- Časy tichých hodin bez uvozovek (`22:00`) nebo bez minut fungují; chybný se zapíše do logu a použije se výchozí.
- Obrazovka metrik označí stará čísla.
- Dvě uložení nastavení najednou už jedno neztratí.
- Sekce nastavení špatného typu skončí hlášením, ne výpisem chyby.

## 2027.01.001

### Opravy

- Odpověď bez seznamu nálezů (na adrese je jiná služba nebo se změnil tvar) je ztráta spojení, ne „žádné incidenty“: zařízení
  kvůli ní už nerozsvítí zelenou.
- Prázdná sekce v `config.yaml` (`behavior:`, `leds:` bez obsahu) už neshodí službu.
- Chybný cíl náhradního monitoringu (bez `name`, bez adresy, špatná hodnota) už monitoring neukončí: stav nezamrzne.

## 2026.12.008

### Vylepšení

- Stránka na vyžádání ukáže obraz displeje.
- Název zařízení a token pro známku života jdou nastavit na stránce.
- Úroveň logu jde nastavit (`device.log_level`). Odmítnutá nebo selhávající známka života a selhávající metriky jsou varování,
  ohlášené na začátku, místo aby zůstaly skryté.
- Barvy stránky se řídí motivem; stavy offline a boot mají vlastní.

## 2026.12.007

### Opravy

- `/api/logs?n=abc` a hlavička CSRF s ne-ASCII znaky dostanou správnou odpověď místo chyby 500.
- Nastavení jednotlivých LED a časy tichých hodin se kontrolují při uložení; chybný čas už tiché hodiny nepozorovaně nevypne.

## 2026.12.006

### Vylepšení

- Texty na displeji a hlas česky nebo anglicky (`device.language`).
- Stránka ukazuje, že uložená nastavení čekají na restart, a službu restartuje.
- Test spojení řekne, co selhalo: adresa, TLS, klíč, známka života.
- Zvuky od zvolené závažnosti, kritické i v době nerušit a signál o ztrátě a obnovení spojení (vše ve výchozím stavu vypnuto).
- Chybějící nebo rozbitý soubor nastavení se vysvětlí slovy; hledá se i vedle programu; `-c` určí jiný.
- Nastavení zapisované dvěma kartami už další uložení nevrátí zpět.
- Štítky v seznamu incidentů na displeji jsou čitelné.

### Bezpečnost

- Webové rozhraní chce současné heslo ke změně přihlášení nebo adresy Sentinelu; nové přihlašovací údaje ukončí ostatní
  sezení a každé sezení skončí po 12 hodinách.
- Webové rozhraní ukládá jen známá nastavení s platnou hodnotou. Odpovědi se neukládají do cache, referrer se neposílá.
- Text pro hlas už nemůže být vzat jako volba espeaku; jeho délka i fronta jsou omezené.
- `sentinel_api.ca_bundle` pro server s vlastním certifikátem.
- Jednotka systemd je omezená (žádná nová oprávnění ani capabilities, systém jen ke čtení, jen zařízení GPIO, SPI, I2C
  a zvuk). Novou jednotku nainstalujte přes `sudo bash install.sh`.
- Po vypršení sezení stránka přejde na přihlášení; nenačtené nastavení se nikdy neuloží.

### Opravy

- Piper řekne celou větu a nenechá po sobě proces.
- Bez světelného senzoru platí nastavený jas.
- Po restartu se už existující incidenty znovu neohlašují.
- `behavior.calm_acknowledged` (ve výchozím stavu vypnuto): potvrzené nálezy jsou tlumené a nedělají poplach.
- Náhradní monitoring vypisuje jen selhané cíle, se jménem.
- Bliknutí LED kruhu už nepřepíšou barvy stavu.
- Selhání ovladače už neukončí program; zaseknutý program restartuje systemd (nainstalujte novou jednotku).
- LED kruh svítí i při stavech náhradního monitoringu.
- Dotyk během upozornění zůstane na seznamu incidentů.
- Uložení karty Senzory zachová nuly a piny uloží jako čísla; takto poškozená konfigurace se při čtení opraví.
- Displej dostane pro `cs_pin` 8 nebo 7 číslo chip-selectu SPI.
- Aplikace znovu startuje na Pythonu 3.9.
- Barvy stavů a logu fungují v tmavých motivech; uložení každé karty se potvrdí.
- Výpadek Sentinelu je vidět jako výpadek se stářím dat, ne jako „žádné incidenty“.

### Výkon

- Světelný senzor se čte jednou za sekundu, kruh se zapisuje jen při změně a v klidu poloviční rychlostí.
- Dotazy webové stránky se nelogují jeden po druhém.
- Jedno držené spojení se Sentinelem; dotaz, jehož odpověď nikdo nečetl, je pryč.
- Fonty se drží v paměti a na displej se posílá jen změněný snímek.

## 2026.12.005

### Bezpečnost

- API klíč ani token zařízení se neposílají dál, když server odpoví přesměrováním.
- Změna adresy Sentinelu ve webovém rozhraní vyžaduje nové zadání API klíče; token zařízení se se starou adresou odstraní.

## 2026.12.004

### Security

- Řádky logu, nálezy a zprávy se ve webovém rozhraní zobrazují jako prostý text a stránky mají zásady zabezpečení obsahu.
- Limit neúspěšných přihlášení platí i pro souběžné pokusy.
- Instalátor nechává `config.yaml` čitelný jen vlastníkovi; soubor přístupný ostatním se ohlásí při startu.

### Changes

- Bez spojení se Sentinelem a bez vlastních kontrol zařízení ukazuje „offline“ místo zelené.
- V prázdné místnosti se zařízení ztlumí, jen když je vše v pořádku.

### Improvements

- Režim Nerušit a nastavení očí se projeví (po restartu služby, jako všechna nastavení).

### Fixes

- Uložení karty LED už nerozbije nastavení; takto poškozený soubor se při čtení opraví.
- Nastavení se nahrazuje celé najednou, výpadek napájení při ukládání ho nezničí.
- Nález bez stroje už zařízení nezastaví; přihlásit se může i jméno s diakritikou.

## 2026.12.003

- **Webové rozhraní:** tabulka neúspěšných přihlášení je omezená (1000 adres), nemůže tedy růst bez limitu; při startu varování, když UI poslouchá na nešifrovaném HTTP na jiné než loopback adrese.

## 2026.12.002

Zařízení má od teď verzi (soubor `VERSION`, kalendářní verzování jako ostatní komponenty); starší záznamy jsou podle dat.

- **Zabezpečení webu:** heslo se ukládá jako otisk (`python3 hwtool.py hash-password`; scrypt, bez další závislosti; přijme se i bcrypt otisk); stránka už nedostává API klíč, token ani otisk hesla a exportovaná konfigurace je neobsahuje; konfigurační soubor se zapisuje s právy `0600`; každá změna musí nést CSRF token; nové přihlášení založí novou relaci; zbytečná hlavička cross-origin u živých dat je pryč; volitelné HTTPS (`python3 hwtool.py make-cert`, nikdy se potichu nenahradí holým HTTP) a `web_ui.host`.
- **Vzhled:** web i přihlašovací stránka používají motivy Sentinelu (auto, tmavý, světlý, midnight, terminal, sepia, kontrast), barvy jdou z CSS proměnných a přepínač je v hlavičce.
- **Verze** v hlavičce, na přihlašovací stránce a v heartbeatu do Sentinelu.
- **Odstraněno:** `chat_service.py` (nepoužívaná kopie serveru Sentinelu; 1 990 řádků) a zbloudilý `resume.sh`.
- README uvádí Python 3.9 a novější (kód nepoužívá nic novějšího; testováno na 3.10).

## 2026-12-16 — Bezpečnostní audit: žádný výchozí API klíč

- `chat_service.py` (kopie, kterou nic neimportuje) přijímal pevný řetězec `CHANGE_ME` jako API klíč superadmina, když žádný nebyl nastaven. Chybějící klíč teď vypne ověřování klíčem a nastavený se porovnává v konstantním čase.

## 2026-12-14 — Webové rozhraní česky i anglicky

- Webové rozhraní i přihlašovací stránka se přepínají mezi češtinou a angličtinou (tlačítko v záhlaví, volba se pamatuje). Hlášky serveru jsou anglicky; co robot říká a ukazuje na displeji, se nemění.

## 2026-12-12 — Kód anglicky

- Kód, komentáře a vývojářská dokumentace anglicky.

## 2026-12-11 — Licence

- Licence změněna na PolyForm Noncommercial 1.0.0 (dřív MIT).

## 2026-12-08 — První veřejná verze

- Fyzický ukazatel stavu Sentinelu na Raspberry Pi Zero 2 W: LED kruh, displej, bzučák, vibrační motor, dotykový senzor, radar a senzor osvětlení; webové rozhraní a volitelný heartbeat do Sentinelu.
- Když Sentinel není dostupný, robot ukáže „offline" (fialová) místo zelené.
