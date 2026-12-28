# EUR spotpilot • Python 3.11+

Deze zelfstandige branch bevat alleen de nieuwe pilot. **Niet als geheel in main mergen** omdat de oude bestanden in deze branch ontbreken. Stop andere handelsbots op hetzelfde account voordat je deze pilot gebruikt.

## Zonder inloggegevens
Voer `python3 -m unittest -v` en `python3 pilot.py --budget 10` uit. De scan leest alleen openbare marktdata. Een push naar pilot-eur-v2 start uitsluitend de tests en een openbare scan indien Actions aan staat. Logs zijn openbaar.

## Handelsregels
Een sessie zoekt maximaal één koop. Een afgesloten kwartier moet boven de hoogste koers van de vorige twaalf kwartieren sluiten met minstens dubbel hun gemiddelde volume. De grootste procentuele uitbraak krijgt voorrang. Maximaal 0,3% spread, biedprijs boven de uitbraakgrens en laatprijs hoogstens 1% boven de slotkoers. Geen hefboom. De bot gebruikt maximaal 95% van het gekozen budget vóór kosten met 0,8% geraamde aankoopkosten. Hij rondt af naar beneden en controleert ordermin en costmin.

Kraken AddGroup koppelt een direct uitvoerbare limietkoop (IOC) aan een winsttrigger van +10% en verliestrigger van −5% ten opzichte van de limietprijs. Dit zijn bruto triggers, geen gegarandeerde uitvoeringsprijzen. Gedeeltelijke uitvoering, restsaldo, slippage, kosten en storingen kunnen het resultaat veranderen. Bij afwijzing volgt geen losse koop. Geen bewijs voor winstgevendheid. De volledige inzet kan verloren gaan.

## Live • alleen na controle
De private API en acceptatie van IOC binnen AddGroup zijn nog niet getest op een account. Gebruik uitsluitend een apart EUR-saldo zonder andere bezittingen en zonder andere actieve bots. Een API-sleutel beperkt het bedrag niet. Gebruik een eigen sleutel met rechten voor saldo, open en gesloten orders en orders aanmaken/wijzigen. Geen opname of storting. Deel geen sleutels via chat, code of logs.

1. Controleer de code en schakel oude bots uit. Gebruik uitsluitend een vertrouwde machine of een afgeschermde GitHub Environment met naam kraken-pilot, beperkt tot de branch pilot-eur-v2. De workflow gebruikt KRAKEN_API_KEY en KRAKEN_API_SECRET en geeft ze aan Python door als PILOT_KEY en PILOT_SECRET. Bestaande repository secrets werken ook. Environment secrets met dezelfde naam hebben voorrang. Controleer of andere workflows dezelfde sleutel gebruiken. Gebruik geen eerder openbaar gemaakte sleutel.
2. GitHub vereist het workflowbestand ook op de standaardbranch voor Run workflow. Kopieer daarvoor uitsluitend .github/workflows/pilot.yml na controle naar main. Kies Actions → EUR pilot → Run workflow → pilot-eur-v2. Kies eerst scan en daarna account-check. Deze controle leest saldo en open en gesloten orders zonder deze te publiceren of een order in te dienen. Schrijfrechten worden hiermee niet getest. Alleen ONE-BRACKET activeert één sessie van maximaal twaalf scans. Start nooit twee sessies tegelijk. Geen automatische herstart.
3. Lokaal alternatief met dezelfde twee omgevingsgeheimen en PILOT_ARM ingesteld op ONE-BRACKET is `python3 pilot.py --live --budget 10 --rounds 12`. De bot stopt bij aanwezige crypto, open orders of gesloten orders van de laatste 24 uur.
4. Controleer op Kraken na elke sessie de uitvoering, beide uitgangen en het saldo. Ook na een time-out kan de order zijn geplaatst. Herhaal dan niets tot je de status hebt vastgesteld. Stoppen van de workflow annuleert geen beursorders. Bij annuleren van één gekoppelde uitgang kan de andere ook vervallen. Controleer open posities handmatig.

Documentatie: [Kraken AddGroup](https://docs.kraken.com/api-reference/trading/add-group) en [GitHub Actions](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow).
