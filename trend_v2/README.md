# Trend-V2

Handelt met €10 (maximaal €20) in Bitcoin en Ethereum. De bot staat uit totdat je hem aanzet.

## Regels

- Elke munt krijgt de helft van het potje.
- Sluit een munt op zondag boven het gemiddelde van de laatste 100 dagen, dan koopt de bot. Sluit hij eronder, dan verkoopt de bot.
- Is er nog 60% van de inleg over, dan verkoopt de bot alles en koopt hij nooit meer.
- Geen leverage. Orders worden direct uitgevoerd, tot 0,3% slechter dan de beste prijs, of vervallen.

De bot draait elke dag om 6:23 UTC. Zo wordt een gemiste maandag ingehaald en de noodstop dagelijks gecontroleerd. Kopen kan hooguit één keer per week per munt.

## Aanzetten

1. Zet de oude bot uit: `trading_enabled` op `false` in `config.json`. Zolang die aan staat, koopt trend-V2 niet.
2. Kies Actions, Trend V2, Run workflow, `controleren`. De bot leest dan het saldo en laat Kraken voor beide munten een order keuren, zonder iets uit te voeren.
3. Maak onder Settings, Secrets and variables, Actions, Variables de variabele `TREND_V2_LIVE` aan met waarde `ja`.

Uitzetten: verwijder die variabele. Gekochte munten blijven dan staan en de noodstop werkt niet meer.

## Goed om te weten

- De bot onthoudt niets zelf. Hij herkent zijn orders op Kraken aan `tv2-` in het order-id en rekent daarmee zijn potje uit. Andere bezittingen verkoopt hij niet.
- De noodstop wordt één keer per dag gecontroleerd. Bij een snelle daling kan er minder dan 60% overblijven.
- Na een time-out verstuurt de bot niets opnieuw. De run mislukt en de volgende run kijkt eerst op Kraken wat er is gebeurd.
- De logs zijn openbaar zolang de repository openbaar is. Daarin staat het potje van deze bot, niet je hele saldo.
- Start de workflow van de branch `pilot-eur-v2` niet op dezelfde sleutel. Die gebruikt een groter volgnummer, waarna Kraken de andere bots kan weigeren.

## Testen

`python3 -m unittest trend_v2.test_trend_v2` draait de tests tegen een nagebootst Kraken. `python3 -m trend_v2.naspelen` speelt dezelfde regels na op dagkoersen vanaf 2020.
