# Historie změn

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
