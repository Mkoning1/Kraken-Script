# Brede bot

Handelt met €10 (maximaal €20) in één munt tegelijk, gekozen uit alle bruikbare euromunten op Kraken. De bot staat uit totdat je hem aanzet.

## Regels

- **Welke munten:** alles wat Kraken in euro verhandelt, ook memecoins. Niet: stablecoins, goud, kopieën van andere munten, Bitcoin en Ethereum (die doet trend-V2), munten waarvan de minimale order te groot is en munten met meer dan 1% verschil tussen koop- en verkoopprijs.
- **Kopen:** alleen als Bitcoin boven zijn gemiddelde van 20 dagen staat. De bot koopt een munt die na een half uur hoger sluit dan de hoogste koers van de 3 dagen ervoor. Breken er meer uit, dan kiest hij de munt met de meeste omzet in 15 dagen.
- **Verkopen:** direct na de aankoop staat er een stop op Kraken, 25% onder de hoogste koers sindsdien. Die loopt mee omhoog en werkt ook als GitHub niet draait.
- **Winst veiligstellen:** staat de munt 25% hoger dan bij aankoop, dan verkoopt de bot de helft. De stop voor de rest begint dan opnieuw vanaf de koers van dat moment.
- **Noodstop:** is het potje gehalveerd, dan verkoopt de bot alles en koopt hij nooit meer.
- Geen leverage.

De bot kijkt op elk heel en half uur en kan dan ook kopen, zolang hij geen munt bezit. Een run duurt twee uur en start daarna zelf de volgende.

## Wat de test liet zien

Getest op halfuurkoersen van Binance, inclusief munten die daar verdwenen zijn, met kosten en spread. De tabel geldt voor een start met €10 op een willekeurig moment sinds juli 2023 en een looptijd van een jaar.

| | Eens per 4 uur, top van 9 dagen | Elk half uur, top van 3 dagen (nu) | Zelfde, Bitcoin-filter van 30 dagen |
|---|---|---|---|
| Middelste uitkomst na een jaar | €5,00 | €6,90 | €9,50 |
| Kans op winst | 15% | 23% | 45% |
| Kans op verdubbeling | 2% | 3% | 3% |
| Kans op de noodstop, rond €5 | 73% | 38% | 21% |

De eerste twee kolommen gebruiken het Bitcoin-filter van 20 dagen. Instellen kan met `BTC_KAARSEN` in `strategie.py`. De test doet gemiddeld maar 6 aankopen per jaar, dus toeval speelt een grote rol. Met een top van 2 tot 5 dagen lag de kans op de noodstop tussen 38% en 59%.

Dit is geen bewezen winstgevende strategie. De regels zijn gekozen nadat de testresultaten bekend waren. Een stop van 20% of 30% deed het in dezelfde test veel slechter, dus een deel van het verschil kan toeval zijn.

## Aanzetten

1. Zet de oude bot uit: `trading_enabled` op `false` in `config.json`. Zolang die aan staat, koopt deze bot niet.
2. Kies Actions, Brede bot, Run workflow, `controleren`. De bot leest dan het saldo en laat Kraken een koop-order en een stop keuren, zonder iets uit te voeren.
3. Maak onder Settings, Secrets and variables, Actions, Variables de variabele `BREDE_BOT_LIVE` aan met waarde `ja`. De inleg is €10, of het bedrag in `BREDE_BOT_INLEG` (maximaal 20).

Daarna start de bot vanzelf, uiterlijk na een paar uur. Meteen starten: Run workflow, `live`.

Uitzetten: verwijder `BREDE_BOT_LIVE` en annuleer de lopende run in Actions. Zonder annuleren stopt de bot binnen ongeveer twee uur. Een munt die de bot nog heeft, blijft staan met de stop op Kraken. Trek die stop zelf in als je de munt wilt houden.

## Goed om te weten

- De bot onthoudt niets zelf. Hij herkent zijn orders op Kraken aan `brd-` in het order-id en rekent daarmee zijn potje uit. Andere bezittingen verkoopt hij niet.
- Een stop is geen garantie. Bij een plotselinge daling kan de verkoopprijs lager liggen dan 25% onder de top.
- Staat Kraken voor een munt geen stop toe, dan verkoopt de bot die munt meteen en koopt hij niets meer tot je hebt gekeken.
- Samen met trend-V2 gebruiken kan, maar dan moet er voor allebei genoeg geld op Kraken staan.
- De logs zijn openbaar zolang de repository openbaar is. Daarin staat het potje van deze bot, niet je hele saldo.

## Testen

`python3 -m unittest brede_bot.test_brede_bot` draait de tests tegen een nagebootst Kraken.
