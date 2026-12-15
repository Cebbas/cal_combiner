# Changelog

Alla nämnvärda ändringar i Cal Combiner dokumenteras här.

## 0.0.35 – 2026-12-15
- Nytt utseende i panelen: toppfält som i Home Assistants egna sidor (med ☰ på mobil), kortare introtext, rundade knappar, tydligare fokus på fält och en diskretare *Ta bort*-knapp längst till höger. Samma stil som Cal Activity Sensors, Family Todo och Family Planner.
- Knappen för ny kalender heter nu **+ Ny** i stället för bara ett plustecken.

## 0.0.34 – 2026-12-15
- Ny: flytta en händelse mellan källorna i en sammanslagen kalender, eller till och från den egna kalendern. Görs i Family Planner-kortet 0.5.4+ (*Källkalender* i redigeringsdialogen) eller via websocket-kommandona `cal_combiner/event_sources` och `cal_combiner/move_event`. Händelsen skapas först i målet och tas sedan bort ur ursprunget. Fungerar inte för återkommande händelser.
- Ny: varje sammanslagen kalender är en egen enhet under Inställningar → Enheter. Kalenderns namn är oförändrat.

## 0.0.33 – 2026-12-15
- Ny: färgen som väljs i panelen blir även kalenderns färg i Home Assistants egen kalendervy och kalenderkort. Tas färgen bort i panelen tas den bort i HA också, men inte om en annan färg valts i HA:s entitetsinställningar. Befintliga kalendrar utan HA-färg får panelfärgen vid start.
- Ny: när en källkalender inte svarar visar reparationen under Inställningar → Reparationer vilken integration och vilket konto källan tillhör. Har integrationen stöd för ny inloggning, som Google Kalender, finns en **Åtgärda**-knapp som startar den.
- Ny: diagnostik (*Ladda ner diagnostik*). Token, källor, filter, byt-namn-regler, namn och bild maskeras.

## 0.0.32 – 2026-12-13
- Fixat: panelen laddas om efter en uppdatering. Panelens adress innehåller nu integrationens version, så att mobilappen inte fortsätter visa en gammal sparad panel, till exempel utan den nya menyknappen.

## 0.0.31 – 2026-12-13
- Ny: menyknapp (☰) i panelen på mobil och smal skärm. Den öppnar Home Assistants sidomeny, så att du kan ta dig från panelen utan att backa ut.

## 0.0.30 – 2026-12-05
- Ändrat: färgen som väljs i panelen skickas till Family Planner via dess tjänst `family_planner.set_calendar_color` istället för att skriva direkt i Family Planners lagring. Tjänsten tar Family Planners eget lås (så en samtidig sparning i dess sidopanel inte kan skriva över färgen, eller tvärtom) och uppdaterar dess påminnelser. Kräver Family Planner 0.5.2 eller senare - med en äldre version skickas ingen färg dit.

## 0.0.29 – 2026-12-04
- Borttaget: aviseringen "Cal Combiner: <namn> är klar". Den skapades på nytt vid varje omstart och varje gång en kalender sparades i panelen, och pekade bara vidare till panelen. Befintliga sådana aviseringar tas bort automatiskt vid start.

## 0.0.28 – 2026-12-04
- Ny: välj färg per kalender i panelen ("Färg (kalenderappar och Family Planner)"). Färgen skickas som `calendar-color` till iPhone/Mac och skrivs även in i Family Planner för de personer/kalendrar där den här kalendern är vald. Bara färger valda i panelen skickas till Family Planner - inte färger en kalenderapp sätter själv (iOS slumpar färger när ett konto läggs till). En färg ändrad på telefonen syns dock i panelen. "Ingen färg" låter appen välja själv och lämnar Family Planner orört.

## 0.0.27 – 2026-12-04
- Fix (CalDAV/iOS): `/.well-known/caldav` (RFC 6764) pekar nu vidare till servern. iPhone letar där när kontot verifieras ("Klar" i kontoinställningarna); utan den fick verifieringen 404, iOS provade andra portar och visade "Kan inte ansluta med SSL".
- CalDAV-anrop loggas nu på info-nivå direkt, utan att loggnivån behöver ändras (den ändringen försvann vid varje omstart). En egen `logger:`-inställning för modulen gäller fortfarande.

## 0.0.26 – 2026-12-03
- Fix (CalDAV/iOS): kalendrarna angav inte `current-user-privilege-set`, så Apple Kalender behandlade dem som skrivskyddade och försökte skapa en egen kalender på servern (`MKCALENDAR`), vilket nekades. Det var orsaken till att iPhone visade "Kunde inte uppdatera kalendrar" trots att synken gick igenom. Kontot och varje kalender anger nu läs- och skrivbehörighet (samt `owner` och `principal-URL`).

## 0.0.25 – 2026-12-02
- Fix (CalDAV/iOS): servern stödde inte `PROPPATCH`, som Apple Kalender använder för att spara kalenderns färg och ordning. Anropet fick 405 direkt från HA (utan att synas i loggen) och iPhone visade "Kunde inte uppdatera kalendrar" vid varje uppdatering, trots att själva synken gick igenom. Färg och ordning sparas nu per kalender och skickas tillbaka i `PROPFIND`; andra egenskaper kvitteras.
- Fix (CalDAV): `PROPFIND` direkt på ett enskilt event stöds nu (en del klienter kontrollerar etag så).
- Ny (CalDAV): anrop under `/api/cal_combiner/dav` som ingen hanterare tar emot loggas nu som varning med metod och sökväg, istället för att besvaras tyst med 404/405. Saknade metoder syns då direkt i loggen.

## 0.0.24 – 2026-12-02
- Ny (CalDAV): servern godtar nu även en Home Assistant-token (`Authorization: Bearer …`) från en administratör, som alternativ till CalDAV-lösenordet. En admin-token ger redan full kontroll över Home Assistant, så inget nytt öppnas, men det gör det möjligt att testa och felsöka CalDAV-servern med skript utan att känna till lösenordet. Token från användare som inte är admin nekas. Kalenderappar använder fortfarande användarnamn/lösenord som tidigare.

## 0.0.23 – 2026-11-28
- Säkerhet: redigering och borttagning av källevent (via HA eller CalDAV) godtar nu bara de källkalendrar som faktiskt ingår i den sammanslagna kalendern. Tidigare kunde ett påhittat event-id nå vilken skrivbar kalender som helst i Home Assistant.
- Säkerhet: aviseringen när en kalender är klar innehåller inte längre prenumerationslänken med den hemliga token (aviseringar syns för alla användare). Länken och CalDAV-inloggningen finns i Cal Combiner-panelen, som bara administratörer ser. En äldre avisering med token ersätts automatiskt vid nästa omstart.

## 0.0.22 – 2026-11-15
- Fix: återkommande egna event hamnade en timme fel efter omställningen till vintertid (eller sommartid). Serien upprepades med den fasta tidsförskjutning som gällde när eventet skapades (t.ex. +02:00), så en träning varje tisdag 17:00 som skapats i oktober visades 16:00 från november. Serier upprepas nu i Home Assistants tidszon och behåller klockslaget. Redan sparade undantag (borttagna eller ändrade tillfällen) flyttas automatiskt över till rätt tillfälle vid uppstart.
- Fix (CalDAV): återkommande serier skickas nu med `TZID=Europe/Stockholm` (HA:s tidszon) och ett `VTIMEZONE`-block, så att även iPhone/Mac räknar ut tillfällena rätt över sommartidsskiftet. Enstaka event skickas fortfarande i UTC.
- Fix (ICS-länken): tider skickas i UTC istället för med påhittad `TZID="UTC+02:00"`, och varje event har `DTSTAMP`.
- Fix (CalDAV/iOS): `EXDATE` och `RECURRENCE-ID` på återkommande egna event skickades fortfarande ut med en påhittad `TZID="UTC+02:00"` utan `VTIMEZONE` (0.0.19 fixade bara `DTSTART`/`DTEND`). Det klienten skickar tillbaka – i UTC eller i sin egen zon – mappas nu till rätt tillfälle.
- Fix (CalDAV): `calendar-multiget` (som Apple Kalender använder för att hämta just de event som ändrats) besvarades som en full listning. Nu returneras exakt de efterfrågade resurserna, och 404 för de som inte finns.
- Fix: varje VEVENT har nu `DTSTAMP` (krävs enligt RFC 5545).
- Fix: en källa som återanvänder samma uid utan `recurrence_id` kan inte längre ge dubbla CalDAV-adresser – dubbletter fick hela kontosynken på iOS att fallera ("Kunde inte uppdatera kalendrar").

## 0.0.21 – 2026-11-15
- Fix: händelser från källkalendrar fick aldrig sitt riktiga `uid`. Tjänsten `calendar.get_events` (som användes för att hämta dem) skickar bara med start/slut/titel/beskrivning/plats - inte `uid` eller `recurrence_id` - så alla tillfällen i en serie fick samma titelbaserade id. Följderna: redigering/borttagning av ett källevent kunde inte hitta rätt händelse i källan (det som tidigare beskrevs som att upprepning "tyst struntas i"), och i ICS-länken/CalDAV delade alla tillfällen i en serie samma UID och samma resurs, så kalenderappar kunde visa bara ett av dem. Källor läses nu direkt från källentiteten (`async_get_events`), och varje tillfälle får ett eget id som bär med sig dess `recurrence_id` - redigera/ta bort når exakt det tillfället i källan. Tjänsten används bara som reserv om entiteten inte går att slå upp.
- Prestanda: källkalendrarna hämtas parallellt istället för en i taget.
- Fix: CalDAV `REPORT` tillämpade källornas filter men inte namnbytesreglerna - en app som synkar via REPORT såg de råa titlarna.
- Obs: eftersom källeventens id ändras visas händelser som tidigare dolts via Family Planner-kortets "Dölj i vecko-/månadskalender" igen och behöver döljas en gång till.

## 0.0.20 – 2026-09-09
- Ny: en källkalender som slutat svara syns nu som en riktig repair-issue (Inställningar → Repairs) istället för bara en persistent notification. Den höjs dock inte förrän källan misslyckats två pollningar i rad (~10 min) istället för direkt vid en enstaka tillfällig blip, och försvinner igen automatiskt så fort källan svarar.

## 0.0.19 – 2026-09-09
- Fix: en event-tid vars tidszon är en fast offset (t.ex. en kalenderapps eget "US/Pacific" som lagrats som `-07:00`, snarare än en namngiven zon som HA:s egna events alltid har) fick tidigare en påhittad, ogiltig `TZID` (t.ex. `"UTC-07:00"`) utan matchande `VTIMEZONE`-block när den skickades ut via CalDAV. Strikta klienter (inklusive vår egen PUT-hantering, som läser tillbaka det vi själva skickat ut) kan inte slå upp en sådan TZID och tolkar tiden som tidszonslös istället för att flagga ett fel - vilket kraschade efterföljande listningar av eventet. Alla utgående datum/tider normaliseras nu till UTC (`Z`) innan de skickas, vilket alltid går att tolka entydigt oavsett klient. Hittades via ett återinfört CalDAV-interoptest (se Tester i IDEAS.md) som denna gång är committat i `tests/`.

## 0.0.18 – 2026-09-09
- Ny: `calendar/event/update` på den egna kalendern kan nu skicka med ett `rrule`-fält - gör om en tidigare skapad, enskild händelse till en riktig återkommande serie i efterhand (eller ändrar en befintlig series regel), utan att skapa om den. Ett tomt/uteblivet `rrule`-fält rör aldrig en befintlig series recurrence (bara vanliga fält som titel/tid ändras) - bara en explicit satt rrule-sträng (eller en explicit tom sådan, som återställer till en enkel händelse) påverkar den.

## 0.0.16 – 2026-09-09
- Fix: PROPFIND (depth 1) mot en kalender-collection räknade om alla dess källkalendrar live över ett fönster på 400 dagar bakåt + 730 dagar framåt – på varje enskild synk-poll, för varje exponerad kalender. Sedan 0.0.14:s ctag-fix synkar klienter om betydligt oftare (precis som tänkt), vilket gjorde den redan tunga PROPFIND-hanteringen vanlig nog att orsaka timeouts hos klienten – syntes som "Kunde inte uppdatera kalendrar" på iOS med flera exponerade kalendrar. Fönstret är nu 90 dagar bakåt + 365 dagar framåt; en REPORT med ett eget tidsintervall (så som klienter normalt frågar efter den data de faktiskt visar) påverkas inte.

## 0.0.14 – 2026-09-09
- Fix: CalDAV-kontots `getctag` (Apple Kalender/Thunderbird/DAVx5 m.fl. använder den för att billigt avgöra "har något ändrats" innan de synkar om) ökade bara vid ändringar i kalenderns egen lagring – aldrig när koordinatorns periodiska poll upptäckte att en källkalender fått ett nytt/ändrat/borttaget event. Källkalenderändringar syntes därför i HA:s egen kalendervy men inte hos CalDAV-anslutna appar, som trodde inget hade hänt. `getctag` trycks nu upp även när pollens sammanslagna resultat skiljer sig från föregående poll.

## 0.0.13 – 2026-08-07
- Ny: namnbytesregler går att flytta upp/ner (↑/↓, numrerade rader) i panelen – ankrade regler (`^...$`) är ordningsberoende och innan detta gick fel ordning bara att fixa genom att radera och lägga till på nytt.

## 0.0.12 – 2026-08-07
- Ny: namnbytesregler kan nu rikta titel, beskrivning eller plats (tidigare bara titeln).
- Ny: Förhandsgranska-knapp för filter/namnbyte – visar vad ett osparat filter/namnbyte faktiskt gör mot källans riktiga kommande event (60 dagar framåt) innan man sparar.
- Ny: "Synka nu"-knapp på varje kalenderkort som tvingar en omedelbar poll av alla källor istället för att vänta upp till 5 minuter.
- Fix: trasiga regex-mönster i filter eller namnbyte gav tidigare bara en tyst varning i HA:s log – valideras nu vid spara och ger ett tydligt felmeddelande i panelen.
- Fix: tar bort kalenderns egen `OwnCalendarStore`-fil när kalendern tas bort – tidigare låg alla dess egna event kvar på disk för evigt.

## 0.0.11 – 2026-08-07
- Ny: byt namn på event per källa – en ordnad lista regex-ersättningsregler per källkalender, redigerbar i panelen under samma ruta som filtret. Körs på titeln efter filtreringen, slår igenom i kalendervyn, ICS-prenumerationen och CalDAV.

## 0.0.10 – 2026-08-07
- Fix: loggar nu varje inkommande CalDAV-request (metod/path/statuskod) för att kunna skilja "request kom aldrig fram" (t.ex. en fjärrproxy som stryper WebDAV-metoder) från "request kom fram men misslyckades tyst", efter en rapport om att PUT (nya event) från en iPhone aldrig nådde servern.

## 0.0.9 – 2026-08-07
- Fix: kvarvarande aktivitetssensor-entries från innan 0.0.7 (den typen finns inte längre här, bara i Cal Activity Sensors) kraschade `async_setup_entry` med `KeyError: 'token'` eftersom bara sammanslagna kalendrar någonsin fick en token. De tas nu bort automatiskt vid uppstart med en notis om varför.

## 0.0.8 – 2026-08-04
- Städat: dokumentationen (README/IDEAS) synkad med 0.0.7:s omskrivning, och mappen `cal_activity_sensors/` flyttad ut ur det här repot till sitt eget.

## 0.0.7 – 2026-08-04
- Ändrat: aktivitetssensorerna (`binary_sensor`/`sensor`) är utbrutna till en egen, fristående integration – [Cal Activity Sensors](https://github.com/Cebbas/cal_activity_sensors). Cal Combiner har inget "entry type"-begrepp längre.
- Ändrat: CalDAV är ombyggt från en server per sammanslagen kalender till EN delad server för hela installationen, med en kalender-collection per sammanslagen kalender du kryssar i. Ny flik "Server" i panelen ersätter kontokortet som tidigare satt på varje kalenderkort. Nya kalendrar kryssas i automatiskt.
- Fix: redigering/borttagning (via CalDAV eller HA:s egen kalendervy) av ett event från en källkalender som inte stödjer uppdatering/borttagning kraschade okontrollerat istället för att ge ett tydligt felmeddelande.
- Fix: ICS-feed-tokenjämförelsen använder nu konstant-tidsjämförelse (`hmac.compare_digest`).

## 0.0.6 – 2026-08-03
- Ny: riktig tvåvägssync via ett CalDAV-konto (server-URL/användarnamn/lösenord i panelen) – skapa, redigera och ta bort event direkt i Apple Kalender, Thunderbird eller Android+DAVx5. Google Kalender saknar stöd för externa CalDAV-konton i alla sina appar och förblir read-only via den befintliga ICS-prenumerationen.
- Ny: återkommande event (upprepning) stöds nu på den egna kalendern – skapa via HA:s kalendervy, panelen eller CalDAV; redigera/ta bort en hel serie eller bara ett enstaka tillfälle.
- Ny: aktivitetslogg per kalender/sensor i panelen ("Senaste händelser") – visar skapade/ändrade/borttagna kalendrar, filter och event samt käll-status.
- Fix: heldagsevent kunde krascha ("Expected all values to have a timezone") på grund av en datum/datetime-tolkningsbugg i både den egna kalendern och hämtning från källkalendrar.

## 0.0.5 – 2026-08-03
- Slog ihop den dolda, automatiskt skapade "(egen)"-kalenderentiteten med den sammanslagna vyn – en enda kalenderentitet visar nu både sammanslaget resultat och äger event du skapar direkt på den.

## 0.0.4 – 2026-07-29
- Fixade att panelen renderades i light DOM utan `attachShadow`, vilket lät panelens CSS läcka ut och korrupta Home Assistants eget layout utanför panelen.

## 0.0.3 – 2026-07-29
- Markerade panelens JS som `trust_external` för att undvika en `confirm()`-edge case.

## 0.0.2 – 2026-07-29
- Ersatte textfältet för bild-URL med riktig bilduppladdning (`/api/image/upload`), samma mekanism som Person/Area-bilder.

## 0.0.1 – 2026-07-29
- Nollställde versionsschemat till 0.0.x.
- Fixade en tom "Kalendrar"-flik och la till per-post-underflikar i panelen.

## Initial commit
- Första versionen av Cal Combiner: sammanslagning av flera kalenderentiteter, prenumererbar ICS-länk, egen skrivbar kalender per merge, filter per källa, aktivitetssensorer, sidopanel.
