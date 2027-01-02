"""Matches on the IPTV channels, for the start page, and what the people here usually watch.

Big lists have "event" channels whose name says what they show: "[Viaplay SE] (15/12) 20:55 Man City - Bradford".
The name gives the teams, the day and the start, so a match is listed from its start until it should be over: an
old name drops out by itself. The league is rarely written out; it follows from the teams, or from the service.
The programme guide adds matches on ordinary channels, but only where it says when the match itself starts
("Matchen börjar 21:00"): a programme without that can be a repeat.

What counts as big: the leagues chosen under Välj kanaler → Sport, the teams written there, and (with nothing
chosen) what has been watched. That is worked out on this PC from the lists. The pictures: sport_pics.py.
"""
from __future__ import annotations

import logging
import functools
import re
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter
from pydantic import BaseModel

from . import disk, iptv, loose, quick, sport_pics, sport_world

log = logging.getLogger("iptv.sport")
router = APIRouter()

AHEAD = 8 * 3600          # matches starting within this are listed (with none of yours by then: the next day's)
PER_LEAGUE, MOST = 5, 18  # at most this many of one league (your teams always), and in all

# ---------------------------------------------------------------- leagues

# key: (sport, label, weight, on from the start, minutes from the listed start until it should be over)
LEAGUES: dict[str, tuple[str, str, int, bool, int]] = {
    "cl": ("Fotboll", "Champions League", 90, True, 150),
    "pl": ("Fotboll", "Premier League", 85, True, 135),
    "allsvenskan": ("Fotboll", "Allsvenskan", 75, True, 135),
    "fb-landslag": ("Fotboll", "Landskamper", 72, True, 150),
    "laliga": ("Fotboll", "La Liga", 70, True, 135),
    "seriea": ("Fotboll", "Serie A", 65, True, 135),
    "bundesliga": ("Fotboll", "Bundesliga", 62, True, 135),
    "el": ("Fotboll", "Europa League och Conference League", 60, True, 150),
    "cup": ("Fotboll", "Inhemska cuper", 58, True, 165),
    "ligue1": ("Fotboll", "Ligue 1", 50, True, 135),
    "championship": ("Fotboll", "Championship", 35, False, 135),
    "eliteserien": ("Fotboll", "Eliteserien (Norge)", 35, False, 135),
    "ettan": ("Fotboll", "Ettan", 20, False, 135),
    "dam-cl": ("Fotboll", "Champions League, damer", 60, False, 150),
    "dam": ("Fotboll", "Damfotboll, ligor och cuper", 45, False, 135),
    "shl": ("Ishockey", "SHL", 80, True, 170),
    "ih-landslag": ("Ishockey", "VM och JVM", 85, True, 170),
    "chl": ("Ishockey", "Champions Hockey League", 60, True, 170),
    "nhl": ("Ishockey", "NHL", 55, True, 180),
    "ha": ("Ishockey", "HockeyAllsvenskan", 50, False, 170),
    "hockeyettan": ("Ishockey", "Hockeyettan", 20, False, 170),
    "liiga": ("Ishockey", "Finska ligan", 20, False, 170),
    "hb-landslag": ("Handboll", "EM och VM", 70, False, 135),
    "handbollsligan": ("Handboll", "Handbollsligan", 35, False, 120),
    "nba": ("Basket", "NBA", 50, False, 170),
    "euroleague": ("Basket", "Europacuper", 30, False, 140),
    "basketligan": ("Basket", "Svenska basketligan", 25, False, 140),
    "ssl": ("Innebandy", "Svenska Superligan", 30, False, 150),
    "bandy": ("Bandy", "Elitserien", 30, False, 140),
    "dart": ("Annat", "Dart", 40, False, 240),
    "snooker": ("Annat", "Snooker", 25, False, 240),
    "kampsport": ("Annat", "Boxning och MMA", 40, False, 240),
    "skidor": ("Annat", "Skidor", 30, False, 150),
}
DEFAULT = [k for k, v in LEAGUES.items() if v[3]]


@functools.lru_cache(maxsize=50000)
def norm(name: str) -> str:
    """"Malmö FF" -> "malmo", "HC Davos" -> "davos": how a club is written differs from list to list."""
    s = (name or "").lower().replace("ø", "o").replace("æ", "ae").replace("ß", "ss").replace("ł", "l").replace("đ", "d").replace("ı", "i").replace("&", " ")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    words = re.findall(r"[a-z0-9]+", re.sub(r"['’.]", "", s))
    kept = [w for w in words if w not in _DROP]
    return " ".join(kept or words)


_DROP = set("fc if ik hc bk ff cf afc acf ac as sc ssc hf hk bbk ifk cd rc ud sd vfb vfl rb ec bc fk aif the de club hockey ishockey".split())

# Clubs: "name=other name=another". A club keeps one identity however it is written.
_CLUBS = {
    "pl": "Arsenal|Aston Villa=Villa|Bournemouth|Brentford|Brighton=Brighton Hove Albion|Chelsea|Coventry City=Coventry|Crystal Palace=Palace|Everton|"
          "Fulham|Hull City=Hull|Ipswich Town=Ipswich|Leeds United=Leeds|Liverpool|Manchester City=Man City|Manchester United=Man United=Man Utd|"
          "Newcastle United=Newcastle=Newcastle Utd|Nottingham Forest=Forest=Nottingham=Nott'm Forest|Sunderland|Tottenham Hotspur=Tottenham=Spurs",
    "championship": "Birmingham City=Birmingham|Blackburn Rovers=Blackburn|Bolton Wanderers=Bolton|Bristol City|Burnley|Cardiff City=Cardiff|"
                    "Charlton Athletic=Charlton|Derby County=Derby|Lincoln City=Lincoln|Norwich City=Norwich|Middlesbrough|Millwall|Portsmouth|"
                    "Preston North End=Preston|Queens Park Rangers=QPR|Sheffield United|Southampton|Stoke City=Stoke|Swansea City=Swansea|Watford|"
                    "West Bromwich Albion=West Brom=West Bromwich|West Ham United=West Ham|Wolverhampton Wanderers=Wolverhampton=Wolves|Wrexham",
    "laliga": "Alavés|Athletic Bilbao=Athletic Club=Athletic|Atlético Madrid=Atletico|Barcelona=Barca|Celta Vigo=Celta|Deportivo La Coruña=Deportivo|Elche|"
              "Espanyol|Getafe|Levante|Málaga|Osasuna|Racing Santander=Racing|Rayo Vallecano|Real Betis=Betis|Real Madrid|Real Sociedad|Sevilla|Valencia|Villarreal",
    "seriea": "Atalanta|Bologna|Cagliari|Como|Fiorentina|Frosinone|Genoa|Inter=Inter Milan|Juventus=Juve|Lazio|Lecce|Milan=AC Milan|Monza|Napoli|Parma|"
              "Roma=AS Roma|Sassuolo|Torino|Udinese|Venezia",
    "bundesliga": "Augsburg|Union Berlin|Werder Bremen=Bremen|Borussia Dortmund=Dortmund|Elversberg|Eintracht Frankfurt=Frankfurt|Freiburg|Hamburger SV=Hamburg=HSV|"
                  "Hoffenheim=TSG Hoffenheim|Köln=1 FC Köln=FC Cologne|RB Leipzig=Leipzig|Bayer Leverkusen=Leverkusen|Mainz=Mainz 05|"
                  "Borussia Mönchengladbach=Mönchengladbach=Gladbach|Bayern München=Bayern=Bayern Munich|Paderborn=Paderborn 07|Schalke 04=Schalke|Stuttgart",
    "ligue1": "Angers|Auxerre|Brest|Le Havre|Le Mans|Lens|Lille|Lorient|Lyon=Olympique Lyonnais|Marseille=Olympique Marseille|Monaco|Nice|Paris FC|"
              "Paris Saint-Germain=Paris SG=PSG|Rennes=Stade Rennais|Strasbourg|Toulouse|Troyes",
    "allsvenskan": "AIK|Häcken|Degerfors|Djurgården=Djurgårdens|GAIS|Halmstad=Halmstads|Hammarby|Brommapojkarna|Elfsborg|Göteborg=IFK Göteborg|Sirius|"
                   "Kalmar|Mjällby|Malmö|Västerås SK|Örgryte",
    "eliteserien": "Aalesund|Bodø/Glimt|Brann|Fredrikstad|HamKam|KFUM|Kristiansund|Lillestrøm|Molde|Rosenborg|Sandefjord|Sarpsborg=Sarpsborg 08|Start|"
                   "Tromsø|Vålerenga|Viking",
    "euro": "PSV Eindhoven=PSV|Feyenoord|Ajax|AZ=AZ Alkmaar|Twente|NEC|Porto|Sporting=Sporting CP=Sporting Lissabon|Benfica|Braga|Torreense|Club Brugge=Brugge|"
            "Union Saint-Gilloise=Union SG|Anderlecht|Gent|Sint-Truiden|Slavia Prag=Slavia Prague=Slavia Praha|Sparta Prag=Sparta Prague=Sparta Praha|Viktoria Plzen|"
            "Hradec Kralove|Jablonec|Galatasaray|Fenerbahce|Besiktas|Trabzonspor|Istanbul Basaksehir=Basaksehir|Shakhtar Donetsk=Sjachtar Donetsk=Shakhtar|"
            "Dynamo Kiev=Dynamo Kyiv|AEK Aten=AEK Athens=AEK|Olympiakos=Olympiacos|PAOK|Panathinaikos|OFI|LASK|Sturm Graz|Red Bull Salzburg=Salzburg|Austria Wien|Rapid Wien|"
            "Celtic|Rangers|Hearts=Heart of Midlothian|Hibernian|Motherwell|Lech Poznan|Jagiellonia Bialystok=Jagiellonia|Gornik Zabrze|Rakow Czestochowa=Rakow|GKS Katowice|"
            "AGF=Aarhus|Midtjylland|Köpenhamn=FC Copenhagen=Copenhagen=København|Nordsjælland|Thun|St Gallen|Lugano|Sion|Hapoel Beer Sheva|Maccabi Tel Aviv|Hapoel Tel Aviv|"
            "Beitar Jerusalem|Omonia|Pafos|AEK Larnaca|Apollon Limassol|Dinamo Zagreb|Hajduk Split=HNK Hajduk Split|Röda Stjärnan=Red Star Belgrade=Crvena Zvezda|Vojvodina|"
            "Slovan Bratislava|Zilina|Celje|Ferencvaros|Gyor=ETO Gyor|Universitatea Craiova=U Craiova|Universitatea Cluj|Levski Sofia|CSKA Sofia|Qarabag|Sabah|Kairat|"
            "Shamrock Rovers|Vikingur Reykjavik|KuPS|Riga|Flora|Larne|Lincoln Red Imps|Egnatia|Drita",
    "shl": "Brynäs|Djurgården=Djurgårdens|Färjestad|Frölunda|HV71=HV 71|Björklöven|Linköping|Luleå|Malmö Redhawks=Malmö|Rögle|Skellefteå=Skellefteå AIK|Timrå|Växjö Lakers=Växjö|Örebro",
    "ha": "AIK|Almtuna|BIK Karlskoga=Karlskoga|Kalmar|Leksand=Leksands|Modo|Mora|Nybro Vikings=Nybro|Oskarshamn|Södertälje|Vimmerby|Västerås=Västerås IK|Östersund|Troja-Ljungby",
    "chl": "Adler Mannheim=Mannheim|Bili Tygri Liberec=Liberec|Bordeaux Boxers=Bordeaux|Davos|Dynamo Pardubice=Pardubice|Eisbären Berlin|Fribourg-Gottéron=Fribourg|"
           "Geneve-Servette=Geneve|Graz 99ers=Graz|Herning Blue Fox=Herning|Nitra|KAC=Klagenfurt|Kölner Haie|Red Bull Salzburg=Salzburg|"
           "Skoda Plzen=Plzen|Storhamar|Tychy=GKS Tychy",
    "liiga": "HIFK|HPK|Ilves|Jokerit|Jukurit|JYP|KalPa|Kiekko-Espoo|KooKoo|Kärpät|Lukko|Pelicans|SaiPa|Sport|Tappara|TPS|Ässät",
    "nhl": "Anaheim Ducks=Anaheim|Boston Bruins=Boston|Buffalo Sabres=Buffalo|Calgary Flames=Calgary|Carolina Hurricanes=Carolina|Chicago Blackhawks=Chicago|Colorado Avalanche=Colorado|"
           "Columbus Blue Jackets=Columbus|Dallas Stars=Dallas|Detroit Red Wings=Detroit|Edmonton Oilers=Edmonton|Florida Panthers=Florida|Los Angeles Kings=Los Angeles|Minnesota Wild=Minnesota|"
           "Montreal Canadiens=Montreal|Nashville Predators=Nashville|New Jersey Devils=New Jersey|New York Islanders=NY Islanders|New York Rangers=NY Rangers|Ottawa Senators=Ottawa|"
           "Philadelphia Flyers=Philadelphia|Pittsburgh Penguins=Pittsburgh|San Jose Sharks=San Jose|Seattle Kraken=Seattle|St Louis Blues=St Louis|Tampa Bay Lightning=Tampa Bay|"
           "Toronto Maple Leafs=Toronto|Utah Mammoth=Utah|Vancouver Canucks=Vancouver|Vegas Golden Knights=Vegas|Washington Capitals=Washington|Winnipeg Jets=Winnipeg",
    "nba": "Atlanta Hawks|Boston Celtics|Brooklyn Nets|Charlotte Hornets|Chicago Bulls|Cleveland Cavaliers|Dallas Mavericks|Denver Nuggets|Detroit Pistons|Golden State Warriors|"
           "Houston Rockets|Indiana Pacers|Los Angeles Clippers=LA Clippers|Los Angeles Lakers=LA Lakers|Memphis Grizzlies|Miami Heat|Milwaukee Bucks|Minnesota Timberwolves|"
           "New Orleans Pelicans|New York Knicks|Oklahoma City Thunder|Orlando Magic|Philadelphia 76ers|Phoenix Suns|Portland Trail Blazers|Sacramento Kings|San Antonio Spurs|"
           "Toronto Raptors|Utah Jazz|Washington Wizards",
    "bandy": "Sandviken|Bollnäs|Hammarby|Broberg|Edsbyn|Sirius|Villa Lidköping|Vänersborg|Frillesås|TB Västerås|Västerås SK|Vetlanda|Mölndal|Åby/Tjureda|Gripen|Skirö",
}
_NATIONS = ("Sverige=Sweden|Norge=Norway|Danmark=Denmark|Finland|Island=Iceland|Tyskland=Germany|Frankrike=France|Spanien=Spain=Spania|Portugal|Italien=Italy=Italia|"
            "England|Skottland=Scotland|Wales|Nordirland=Northern Ireland|Irland=Ireland|Nederländerna=Netherlands=Nederland=Holland|Belgien=Belgium=Belgia|"
            "Schweiz=Switzerland=Sveits|Österrike=Austria=Østerrike|Polen=Poland|Tjeckien=Czechia=Czech Republic=Tsjekkia|Slovakien=Slovakia|Ungern=Hungary=Ungarn|"
            "Rumänien=Romania|Bulgarien=Bulgaria|Kroatien=Croatia=Kroatia|Serbien=Serbia|Slovenien=Slovenia|Montenegro|Bosnien=Bosnia=Bosnia Hercegovina=Bosnien Hercegovina|"
            "Nordmakedonien=North Macedonia=Nord Makedonia|Albanien=Albania|Kosovo|Grekland=Greece=Hellas|Turkiet=Turkey=Tyrkia|Ukraina=Ukraine|Lettland=Latvia=Latvia|"
            "Litauen=Lithuania|Estland=Estonia|Färöarna=Faroe Islands=Færøyene|Kazakstan=Kazakhstan|USA|Kanada=Canada|Brasilien=Brazil=Brasil|Argentina|Japan|Marocko=Morocco=Marokko")


def _index(text: str) -> dict[str, str]:
    """written name (normalised) -> the club's own name"""
    out = {}
    for club in text.split("|"):
        names = club.split("=")
        for n in names:
            out.setdefault(norm(n), names[0])
    return out


CLUBS = {k: _index(v) for k, v in _CLUBS.items()}
NATIONS = _index(_NATIONS)
COUNTRY = {"pl": "en", "championship": "en", "laliga": "es", "seriea": "it", "bundesliga": "de", "ligue1": "fr", "allsvenskan": "se", "eliteserien": "no"}
FOOTBALL = [*COUNTRY, "euro"]
BIG = {norm(x) for x in ("Arsenal|Chelsea|Liverpool|Manchester City|Manchester United|Tottenham Hotspur|Barcelona|Real Madrid|Atlético Madrid|Inter|Juventus|Milan|"
                         "Napoli|Roma|Bayern München|Borussia Dortmund|Paris Saint-Germain|AIK|Djurgården|Hammarby|Malmö|Göteborg|Frölunda|Färjestad|"
                         "Skellefteå|Luleå").split("|")}

# The service in brackets decides where the teams can't: [Hockey] is Hockeyettan, whoever plays.
_SERVICE = [(r"^hockey", "hockeyettan"), (r"^hand", "handbollsligan"), (r"^innebnd?y|^innebandy", "ssl"), (r"^ettan", "ettan"),
            (r"^euroleague", "euroleague"), (r"^fanseat", "dam"), (r"^prime", "pl")]
# League names as they are written in titles and in the guide.
_WORDS = [(r"coppa italia|copa del rey|engelska ligacupen|carabao|fa[- ]cup|dfb[- ]pokal|svenska cupen|coupe de france", "cup"),
          (r"women.s champions league|champions league.*dam", "dam-cl"), (r"damallsvenskan|\bwsl\b|women.s super league", "dam"),
          (r"champions hockey league|\bchl\b", "chl"), (r"uefa champions league|fotboll: champions league", "cl"), (r"europa league|conference league", "el"),
          (r"hockeyallsvenskan", "ha"), (r"\bshl\b", "shl"), (r"\bnhl\b", "nhl"), (r"\bnba\b", "nba"), (r"euroleague|eurocup", "euroleague"),
          (r"premier league(?! darts)", "pl"), (r"engelska championship|efl championship", "championship"), (r"allsvenskan", "allsvenskan"),
          (r"la ?liga", "laliga"), (r"serie a\b", "seriea"), (r"bundesliga", "bundesliga"), (r"ligue 1", "ligue1"),
          (r"\bdarts?\b", "dart"), (r"snooker|scottish open|uk championship|shenzhen open", "snooker"),
          (r"\bufc\b|\bmma\b|\[boxing\]|boxning|fight night", "kampsport"),
          (r"skandinavi\w+ cup|norgescup|v[äa]rldscup.*(skid|l[äa]ng)", "skidor")]
# Sports and leagues from all over (sport_world.py): after the Swedish ones above, which know their clubs.
_OLD_KEYS = set(LEAGUES)  # (the leagues there were before the world's: a choice made then doesn't know the new ones)
_GENERIC: list[tuple[str, str]] = []  # a sport named and nothing else: tried when the clubs have told nothing (league_of)
for _k, _sport, _label, _weight, _on, _min, _rx in sport_world.WORLD:
    LEAGUES.setdefault(_k, (_sport, _label, _weight, _on, _min))
    (_GENERIC if _k.endswith("-ovrigt") or _k == "fb-us-other" else _WORDS).append((_rx, _k))
_WORDS.extend((rx, k) for rx, k in sport_world.MORE_WORDS)
DEFAULT = [k for k, v in LEAGUES.items() if v[3]]
_NOT = re.compile(r"(?i)press conference|presskonf|launch|highlight|h[öo]jdpunkt|review|preview|magasin|on the fly|whiparound|multiview|studio|shortcut|"
                  r"rallyradio|radio |sportowe abc|f[öo]lg og h[øo]r|weigh[- ]?in|classic")
_YOUTH = re.compile(r"(?i)\bU\s?-?(?:1\d|2\d)\s?[HFPD]?\b|\bjunior")

_NAME = re.compile(r"^\s*\[([^\]]+)\]\s*\((\d{1,2})/(\d{1,2})\)\s*(\d{1,2}):(\d{2})\s+(.+?)\s*$")
_SEP = re.compile(r"\s+(?:vs?\.?|x|@|[-–—])\s+", re.I)
# The list writes a dash between names as "vs", also inside one name: put those together again.
_JOINED = [(re.compile(r"(?i)paris saint\s+vs\s+germain"), "Paris Saint-Germain"), (re.compile(r"(?i)troja\s+vs\s+ljungby"), "Troja-Ljungby")]


# ---------------------------------------------------------------- time

def _summer(utc: datetime) -> bool:
    def last_sunday(month: int) -> datetime:
        d = datetime(utc.year, month, 31, 1)
        return d - timedelta(days=(d.weekday() + 1) % 7)
    return last_sunday(3) <= utc < last_sunday(10)


def _epoch(local: datetime, hours: int) -> float:
    """A wall clock `hours` from UTC in winter (Europe's summer time is added), as a timestamp. By hand: Windows
    has no time zone list of its own."""
    utc = local - timedelta(hours=hours)
    if _summer(utc):
        utc -= timedelta(hours=1)
    return utc.replace(tzinfo=timezone.utc).timestamp()


_ZONE = {"United Kingdom": 0, "Ireland": 0, "Portugal": 0, "Finland": 2, "Baltic": 2, "Greece": 2, "Romania": 2, "Japan": 9}


def _zone(service: str, group: str) -> int:
    if re.match(r"(?i)hbo ?max se", service):
        return 2  # these names are an hour late: the same matches on [MAX NO] and the real starts show it
    return _ZONE.get(iptv.country_of(group), 1)


# The other way an event is written in a channel's name: "PRIME UK 06|  Ministry of Education Cup (2026-12-25 12:43:00)",
# "US| ESPN+ 002 [Hockey: Union at Yale (2026-12-24 11:00:00)]". Each service has its own clock, hours from UTC in winter: measured
# against matches whose start is known (25 Dec 2026). A service that couldn't be measured isn't here, and isn't read.
_DATED_NAME = re.compile(r"^(?P<t>.*?)\s*(?:-\s*start:\s*)?\(?(20\d\d)-(\d\d)-(\d\d) (\d\d):(\d\d):\d\d\)?\s*\]?\s*$")
_DATED_ZONE = dict.fromkeys(("United Kingdom - Prime Video", "France - Prime Video", "Italy - Prime Video", "Netherland - Prime Video", "USA - Prime Video",
                             "Italy - Ppv-live Events", "Italy - DAZN", "Italy - DAZN Evento", "Spain - DAZN", "Switzerland - DAZN", "Japan - DAZN",
                             "Brazil - Disney+", "Brazil - FHD", "Latino - Disney+", "United Kingdom - Dart PPV"), 0) | {
    "Germany - DAZN": 1, "France - DAZN": 1, "France - DAZN S2 Sports": 1, "USA - ESPN Plus": -5, "USA - Peacock": -5}


def _dated(c: dict) -> tuple[str, str, float] | None:
    """(service, title, start) of a channel named in that way."""
    zone = _DATED_ZONE.get(c.get("group") or "")
    m = _DATED_NAME.match(c["name"]) if zone is not None else None
    if not m:
        return None
    title = re.sub(r"^.{0,24}?\d{1,3}\s*[|\[]+\s*", "", m["t"]).strip(" [(")
    local = datetime(*(int(x) for x in m.groups()[1:]))
    return "", title, _epoch(local, zone) if zone else local.replace(tzinfo=timezone.utc).timestamp()


def _when(day: int, month: int, hour: int, minute: int, zone: int, now: float) -> float | None:
    """The time nearest to now that these can mean (the names have no year)."""
    best = None
    for year in {datetime.fromtimestamp(now + d * 86400, timezone.utc).year for d in (-180, 0, 180)}:
        try:
            t = _epoch(datetime(year, month, day, hour, minute), zone)
        except ValueError:
            continue
        if best is None or abs(t - now) < abs(best - now):
            best = t
    return best


# ---------------------------------------------------------------- which league

@functools.lru_cache(maxsize=30000)
def _by_words(text: str) -> str | None:
    return next((k for rx, k in _WORDS if re.search(rx, text, re.I)), None)


def _in(league: str, team: str) -> str | None:
    return CLUBS[league].get(norm(team))


def _nations(start: float) -> str:
    """Two countries: which sport follows from the time of year."""
    d = datetime.fromtimestamp(start, timezone.utc)
    md = (d.month, d.day)
    if md >= (12, 26) or md <= (1, 6) or (5, 8) <= md <= (5, 31):
        return "ih-landslag"  # the junior championship over New Year, the championship in May
    if md >= (11, 25) or md <= (2, 2):
        return "hb-landslag"  # women's championship in December, men's in January
    return "fb-landslag"


def league_of(service: str, title: str, a: str, b: str, start: float) -> str | None:
    """The league of a match, or None when it can't be told (then it isn't listed)."""
    if _YOUTH.search(title) or _NOT.search(title):
        return None
    for rx, k in _SERVICE:
        if re.match(rx, service, re.I):
            return k
    said = _by_words(title)
    if said:
        return said
    if norm(a) in NATIONS and norm(b) in NATIONS:
        return _nations(start)
    if all(norm(t).split()[-1:] and norm(t).split()[-1] in _NBA_SHORT for t in (a, b)):
        return "nba"          # "Knicks - Spurs": one of them is also Tottenham
    if re.match(r"(?i)expressen", service):  # its two leagues share no teams but a few towns
        return "bandy" if _in("bandy", a) or _in("bandy", b) else "basketligan"
    day = datetime.fromtimestamp(start, timezone.utc).weekday()
    fa = {k for k in FOOTBALL if _in(k, a)}
    fb = {k for k in FOOTBALL if _in(k, b)}
    english = {"pl", "championship"}
    if re.match(r"(?i)vgtv", service) and ((fa & english) or (fb & english)):
        return "dam"      # VG+ has the English women's league, not the men's
    spanish_cup = (fa or fb) == {"laliga"} and not (fa and fb)
    if re.match(r"(?i)disney", service) and day in (1, 2) and (fa or fb) and not (fa & fb) and not spanish_cup:
        return "dam-cl"   # Disney+ has the women's Champions League (and Copa del Rey); the men's is elsewhere
    us = re.match(r"(?i)viap", service) is not None
    for k in ("shl", "ha", "liiga", "nba"):
        if _in(k, a) and _in(k, b):
            return k
    if _in("nhl", a) and _in("nhl", b) and (us or len(norm(a).split()) + len(norm(b).split()) > 3):
        return "nhl"      # "Boston - Florida" is hockey on Viaplay; elsewhere it may be college sports
    ha, hb = ({k for k in ("shl", "liiga", "chl") if _in(k, t)} for t in (a, b))
    if ha and hb and ("chl" in ha | hb or ha != hb) and not (fa and fb):
        return "chl"
    same = fa & fb - {"euro"}
    if same:
        return next(k for k in COUNTRY if k in same)
    if fa and fb:
        if {COUNTRY.get(k) for k in fa} & {COUNTRY.get(k) for k in fb} - {None}:
            return "cup"  # same country, different divisions
        return "el" if day == 3 else "cl" if day in (1, 2) else None
    top = (fa | fb) & {"pl", "laliga", "seriea", "bundesliga", "ligue1"}
    if top:
        return "cup"  # a top club against one that isn't in any list: an early cup round
    said = next((k for rx, k in _GENERIC if re.search(rx, f"{service} {title}", re.I)), None)
    if said:
        return said
    if re.match(r"(?i)veikkaus", service) and int(start // 60) % 5 == 3 and all(re.fullmatch(r"[^\W\d_]{2,}(?: [^\W\d_.]+){1,2}", t) for t in (a, b)):
        return "bordtennis"   # (two people, a new match every five minutes, day and night)
    return "fotboll-ovrigt" if any(re.search(r"\b(?:FC|FK|AFC|CF|SK)\b", t) for t in (a, b)) else None


# ---------------------------------------------------------------- the matches

_CUP = {"en": "Engelsk cup", "es": "Copa del Rey", "it": "Coppa Italia", "de": "DFB-Pokal", "fr": "Franska cupen", "se": "Svenska cupen"}


def _short(league: str, a: str, b: str) -> str:
    """The league as the card says it: for a cup, which one."""
    if league == "cup":
        for k, country in COUNTRY.items():
            if _in(k, a) or _in(k, b):
                return _CUP.get(country, "Cup")
        return "Cup"
    return {"el": "Europacup", "fb-landslag": "Landskamp", "hb-landslag": "Handbollsmästerskap", "ih-landslag": "Hockeymästerskap"}.get(league) or LEAGUES[league][1].split(" (")[0]


def _split(title: str) -> tuple[str, str, str] | None:
    """"Coppa Italia: Bologna – Palermo | Round 1" -> (the title, "Bologna", "Palermo")."""
    for rx, to in _JOINED:
        title = rx.sub(to, title)
    main = re.sub(r"\([^)]*\)|\s#\d+\b", " ", title.split(" | ")[0])
    main = re.sub(r"^\[[^\]]*\]\s*", "", main)
    parts = [p.strip(" .") for p in _SEP.split(re.sub(r"^[^:]{3,40}:\s+", "", main))]
    if len(parts) != 2 or not all(re.search(r"[^\W\d_]{2}", p) for p in parts):
        return None
    return title, parts[0], parts[1]


@functools.lru_cache(maxsize=30000)
def team_id(league: str, name: str) -> str:
    """One identity for a team in its league, however it is written."""
    n = norm(name)
    for k in ([league] if league in CLUBS else []) + (["shl", "chl", "liiga"] if league == "chl" else FOOTBALL if LEAGUES[league][0] == "Fotboll" else []):
        if n in CLUBS[k]:
            return norm(CLUBS[k][n])
    return norm(NATIONS[n]) if n in NATIONS else n


_NBA_SHORT = {norm(v).split()[-1] for v in CLUBS["nba"].values()}
_COUNTRY_RANK = {"Sweden": 0, "Sverige": 0, "Norway": 1, "Norge": 1, "Denmark": 2, "United Kingdom": 3}


def _service_label(c: dict) -> str:
    g = c.get("group") or ""
    country, _, name = g.partition(" - ")
    label = iptv.COUNTRY_SV.get(country, country)
    return f"{name} ({label})" if name and country not in ("Sweden", "Sverige") else name or label


def _event(c: dict, now: float) -> dict | None:
    """The match a channel's name tells of, if it is on now or soon."""
    m = _NAME.match(c["name"])
    group = c.get("group") or ""
    if c.get("drm"):
        return None
    if m:
        service, day, month, hour, minute, title = m.groups()
        start = _when(int(day), int(month), int(hour), int(minute), _zone(service, group), now)
    elif dated := _dated(c):
        service, title, start = dated
    else:
        return None
    if start is None or not now - 5 * 3600 < start < now + 24 * 3600:
        return None
    two = _split(title)
    if two and re.search(r"(?i)\b\d+ (?:winner|loser)\b", title):
        return None  # "105 Winner v 107 Winner": who plays isn't known
    if two:
        title, a, b = two
        league = league_of(service, title, a, b, start)
        if league and LEAGUES[league][0] in sport_world.SOLO_SPORTS:
            two = None  # "Formula 1: Italian Grand Prix - Race" is no match between two
            a = b = ""
    else:
        a = b = ""
        league = None if _NOT.search(title) or _YOUTH.search(title) else _by_words(f"{service} {title}")
        if league and LEAGUES[league][0] in sport_world.TEAM_SPORTS:
            league = None  # "NHL On The Fly": a programme about it, not a match
    if not league:
        return None
    return {"league": league, "start": start, "a": a, "b": b, "title": f"{a} – {b}" if two else re.sub(r"^\s*\[[^\]]*\]\s*(?=\S)", "", title.split(" | ")[0]),
            "ids": sorted((team_id(league, a), team_id(league, b))) if two else [norm(title.split(" | ")[0])],
            "rank": (_COUNTRY_RANK.get(iptv.country_of(group), 9), c.get("num") or 0), "cid": c["id"], "label": _service_label(c)}


_BEGINS = re.compile(r'Matchen börjar:.*?data-start="(\d{9,11})"')


def _from_guide(c: dict, now: float) -> list[dict]:
    """Matches the guide is sure about: it gives the start of the match itself, within the programme."""
    out = []
    for a, b, title, desc, *_ in iptv.guide.get(c["id"]) or []:
        if b < now or a > now + 24 * 3600:
            continue
        m = _BEGINS.search(desc or "")
        if not m or not a - 600 <= float(m[1]) <= b or _NOT.search(title):
            continue  # (also a start on another day: the guide copies the next match's text to every slot)
        league = _by_words(title)
        if league:
            out.append({"league": league, "start": float(m[1]), "a": "", "b": "", "title": title.split(": ", 1)[-1], "ids": [], "stop": b,
                        "rank": (_COUNTRY_RANK.get(iptv.country_of(c.get("group") or ""), 9), c.get("num") or 0),
                        "cid": c["id"], "label": iptv._strip(c["name"])[0]})
    return out


def find(now: float | None = None) -> list[dict]:
    """Every match told of on the chosen channel groups from 5 h back to a day ahead, each once."""
    now = now or time.time()
    want = iptv.chosen_groups()
    cs = [c for c in list(iptv.channels.values()) if (c.get("group") or "Övrigt") in want and not c.get("x18")]
    out: list[dict] = []
    for e in sorted((e for e in (_event(c, now) for c in cs) if e), key=lambda e: e["rank"]):
        for m in out:
            if m["ids"] == e["ids"] and abs(m["start"] - e["start"]) < 100 * 60:
                m["copies"].append((e["cid"], e["label"]))
                break
        else:
            out.append(e | {"copies": [(e["cid"], e["label"])]})
    of, _ = iptv.families()
    for c in sorted(cs, key=lambda c: (_COUNTRY_RANK.get(iptv.country_of(c.get("group") or ""), 9), c.get("num") or 0)):
        if of.get(c["id"], c["id"]) != c["id"] or c.get("drm"):
            continue
        for e in _from_guide(c, now):  # only when the list doesn't name the teams of a match at that time
            if not any(m["league"] == e["league"] and abs(m["start"] - e["start"]) < 3600 for m in out):
                out.append(e | {"copies": [(e["cid"], e["label"])]})
    for m in out:
        m["stop"] = min(m.get("stop") or 9e12, m["start"] + LEAGUES[m["league"]][4] * 60)
    return [m for m in out if m["stop"] > now]


_cache: dict = {"key": None, "at": 0.0, "all": []}
_cache_lock = threading.Lock()


def _key() -> tuple:
    return (iptv._fam["gen"], len(iptv.guide), tuple(sorted(iptv.chosen_groups())))


def _renew(key: tuple) -> None:
    try:
        found = find()
        with _cache_lock:
            _cache.update(all=found, key=key, at=time.time())
    except Exception:
        log.exception("couldn't put the matches together")
        _cache["at"] = max(_cache["at"], time.time() - 30)  # (tried again in half a minute, not by every asker)
    finally:
        _cache["making"] = False


def current() -> list[dict]:
    """The matches on now or later today. Putting them together takes 0.1-0.9 s, and every channel that is opened
    asks: so the list there is answers at once, and keep_fresh makes it again behind every two minutes (and when the
    guide or the channels changed). Made while the asker waits only when there is none for this choice of channel
    groups, or none younger than half an hour."""
    key, now = _key(), time.time()
    had, age = _cache["key"], now - _cache["at"]
    if had is None or had[2] != key[2] or age > 1800:
        with _cache_lock:
            if _cache["key"] != key or time.time() - _cache["at"] > 1800:
                _cache.update(all=find(), key=key, at=time.time())
    elif age > 600 and not _cache.get("making"):  # (keep_fresh has stopped, or isn't running)
        _cache["making"] = True
        quick.later(_renew, key)
    return [m for m in _cache["all"] if m["stop"] > now]


def keep_fresh() -> None:
    """The matches made again every two minutes, and at once when the guide or the channels changed, so nobody's
    channel waits for them."""
    def loop() -> None:
        while True:
            time.sleep(20)
            try:
                key = _key()
                if not _cache.get("making") and (_cache["key"] != key or time.time() - _cache["at"] > 110):
                    _cache["making"] = True
                    _renew(key)
            except Exception:
                log.exception("couldn't keep the matches fresh")
    threading.Thread(target=loop, daemon=True, name="sport-fresh").start()


def match_on(cid: str, now: float | None = None) -> dict | None:
    """The match a channel shows now (or within half an hour)."""
    now = now or time.time()
    fam = iptv.family_of(cid)
    return next((m for m in current() if m["start"] - 1800 <= now and any(x == cid or iptv.family_of(x) == fam for x, _ in m["copies"])), None)


# ---------------------------------------------------------------- what has been watched

WATCHED_FILE = iptv.DIR / "watched.json"
KEEP_DAYS = 120
_watch_lock = threading.RLock()
# {"teams"|"leagues"|"shows": {id: {"name", "min", "last", "times": [the last starts], ("cid")}}}
watched: dict[str, dict] = {"teams": {}, "leagues": {}, "shows": {}}
_loaded = [False]


def _load() -> None:
    if _loaded[0]:
        return
    with _watch_lock:
        old = disk.read(WATCHED_FILE) or {}
        for k in watched:
            watched[k].update(loose.entries(old.get(k), {"name": str, "min": int, "last": float, "times": [float], "cid": str}, "name", "min", "last", "times"))
        _loaded[0] = True


def _store() -> None:
    disk.keep(WATCHED_FILE, watched, indent=1)


def _note(kind: str, key: str, name: str, start: float, now: float, **more) -> None:
    e = watched[kind].setdefault(key, {"name": name, "min": 0, "times": []})
    e.update(name=name, last=now, min=e["min"] + 1, **more)
    if not any(abs(t - start) < 3600 for t in e["times"]):
        e["times"] = (e["times"] + [start])[-10:]


def note_minute(cid: str, now: float | None = None) -> None:
    """One more minute of this channel was watched."""
    now = now or time.time()
    _load()
    with _watch_lock:
        m = match_on(cid, now)
        if m:
            _note("leagues", m["league"], LEAGUES[m["league"]][1], m["start"], now)
            if m["a"]:
                for t in (m["a"], m["b"]):
                    _note("teams", f"{LEAGUES[m['league']][0]}:{team_id(m['league'], t)}", t, m["start"], now)
        else:
            cur, _ = iptv.now_next(iptv._guide_id(cid), now)
            if cur and cur[2] and not _DULL.search(cur[2]):
                _note("shows", cur[2].strip().lower(), cur[2].strip(), cur[0], now, cid=iptv.family_of(cid))
        for kind in watched.values():
            for k in [k for k, e in kind.items() if now - e["last"] > KEEP_DAYS * 86400]:
                del kind[k]
        _store()


_DULL = re.compile(r"(?i)programmes? coming|no (info|programme)|ingen (info|tablå)|sändningsuppehåll|^tv-?shop|^live$|^viaplay sport$")


def learned() -> dict[str, dict]:
    """What the watching says: a league after 10 minutes, a team after two of its matches (the first says
    nothing about which of the two it was), a programme after 10 minutes."""
    if iptv.prefs.get("learn") is False:
        return {"teams": {}, "leagues": {}, "shows": {}}
    _load()
    with _watch_lock:
        return {"leagues": {k: dict(e) for k, e in watched["leagues"].items() if e["min"] >= 10 and k in LEAGUES},
                "teams": {k: dict(e) for k, e in watched["teams"].items() if e["min"] >= 20 and len(e["times"]) >= 2},
                "shows": {k: dict(e) for k, e in watched["shows"].items() if e["min"] >= 10}}


# ---------------------------------------------------------------- what is shown

def chosen_leagues() -> list[str]:
    """The leagues ticked, else the usual big ones and those that have been watched."""
    picked = iptv.prefs.get("leagues")
    if picked is not None:
        known = set(iptv.prefs.get("leagues_known") or _OLD_KEYS)  # a new league that is on from the start joins a choice made before it was there
        return [k for k in LEAGUES if k in picked or (k in DEFAULT and k not in known)]
    seen = learned()["leagues"]
    return [k for k in LEAGUES if k in DEFAULT or k in seen]


def _is_mine(m: dict, teams: list[str]) -> bool:
    names = [norm(m["a"]), norm(m["b"]), *m["ids"]] if m["a"] else []
    for t in teams:
        n = norm(t)
        if n and any(n == x or set(n.split()) <= set(x.split()) for x in names):
            return True
    return False


def big(now: float | None = None) -> list[dict]:
    now = now or time.time()
    return _big(now, AHEAD) or _big(now, 24 * 3600)


SOON = 20 * 60  # s before its start that the app opens a match or programme


def _playable(start: float, cids, now: float) -> bool:
    """Not for what is on now (or so soon that it can be opened) when every list that has it is away."""
    return start > now + SOON or any(not iptv.away(iptv.list_of(x)) for x in cids)


def _big(now: float, ahead: float) -> list[dict]:
    """The matches for the start page: your teams, those on now with the biggest first, then the coming ones by time."""
    leagues, teams, seen = set(chosen_leagues()), iptv.prefs.get("teams") or [], learned()
    scored = []
    for m in current():
        if m["start"] > now + ahead or not _playable(m["start"], [x for x, _ in m["copies"]], now):
            continue
        mine = _is_mine(m, teams)
        if not mine and m["league"] not in leagues:
            continue
        sport, _, weight, _, _ = LEAGUES[m["league"]]
        follow = any(f"{sport}:{t}" in seen["teams"] for t in m["ids"])
        score = weight + 12 * sum(t in BIG for t in m["ids"]) + 25 * ("sverige" in m["ids"]) + (0 if m["a"] else -15)
        score += 500 * mine + 100 * follow + 20 * (m["league"] in seen["leagues"])
        score += min(len(m["copies"]), 5)  # shown in more places: only decides between equals
        scored.append((score, mine, mine or follow, m))
    scored.sort(key=lambda x: (-(x[3]["start"] <= now), -x[0], x[3]["start"]))
    out, n = [], {}
    for _, mine, keep, m in scored:
        n[m["league"]] = n.get(m["league"], 0) + 1
        if (keep or n[m["league"]] <= PER_LEAGUE) and len(out) < MOST:
            out.append((m, mine))
    # (a stable sort: those on now keep their order, biggest first)
    out.sort(key=lambda x: (not x[1], x[0]["start"] > now, max(x[0]["start"], now)))
    sport_of = {m["cid"]: LEAGUES[m["league"]][0] for m, _ in out}
    photos = sport_pics.photos([(m["cid"], m["league"] if m["league"] in sport_pics.PHOTOS else sport_of[m["cid"]]) for m, _ in out])

    def badges(m: dict) -> list[str]:
        both = [sport_pics.badge(sport_of[m["cid"]], team_id(m["league"], t), t, m["league"]) or "" for t in (m["a"], m["b"])] if m["b"] else []
        return both if any(both) else []

    def photo(m: dict) -> str | None:
        return (sport_pics.ground(sport_of[m["cid"]], team_id(m["league"], m["a"]), m["a"]) if m["b"] else None) or photos.get(m["cid"])

    return [{"photo": photo(m), "badges": badges(m), "id": m["cid"], "title": m["title"], "a": m["a"], "b": m["b"], "sport": LEAGUES[m["league"]][0], "slug": sport_world.slug(sport_world.SHOWN.get(m["league"]) or LEAGUES[m["league"]][0]), "league": _short(m["league"], m["a"], m["b"]),
             "start": m["start"], "stop": m["stop"], "live": m["start"] <= now, "mine": mine, "where": m["copies"][0][1], "copies": len(m["copies"]),
             "channels": [x for x, _ in m["copies"]]} for m, mine in out]


def usual(now: float | None = None) -> list[dict]:
    """Programmes that have been watched before, on now or within three hours on the chosen channels."""
    now = now or time.time()
    shows = learned()["shows"]
    if not shows:
        return []
    want, (of, members) = iptv.chosen_groups(), iptv.families()
    best: dict[str, tuple] = {}
    for cid, progs in list(iptv.guide.items()):
        c = iptv.channels.get(cid)
        if not c or c.get("drm") or c.get("x18"):
            continue
        fam = of.get(cid, cid)
        for a, b, title, _ in progs:
            key = title.strip().lower()
            e = shows.get(key)
            if not e or b < now + 300 or a > now + 3 * 3600 or ((c.get("group") or "Övrigt") not in want and e.get("cid") != fam):
                continue
            if not _playable(a, [cid] + [x for x, _ in members.get(fam, [])], now):
                continue
            rank = (a > now, e.get("cid") != fam, a)  # on now, then on the channel it was watched on
            if key not in best or rank < best[key][0]:
                best[key] = (rank, fam, a, b, title.strip(), e["min"])
    rows = sorted(best.values(), key=lambda x: (x[0][0], -x[5] if not x[0][0] else x[2]))[:15]
    return [{"id": fam, "title": title, "start": a, "stop": b, "live": a <= now, "where": iptv._strip(iptv.channels[fam]["name"])[0],
             "logo": iptv.logo_of(iptv.channels[fam])} for _, fam, a, b, title, _ in rows if fam in iptv.channels]


# ---------------------------------------------------------------- API

@router.get("/api/iptv/matches")
def api_matches():
    iptv.look()
    gone = iptv.all_away()
    more = {"away": gone} if gone else {}  # (the page asks for its film rows again when this changes)
    if iptv.prefs.get("matches") is False:
        return {"matches": [], "usual": []} | more
    found, now = big(), time.time()
    # none of yours: say so, rather than let the row vanish
    # (not while a list is away: yours may be playing, and only not be there to see)
    others = 0 if found or gone else sum(m["start"] < now + AHEAD for m in current())
    return {"matches": found, "usual": usual(), "others": others} | more


@router.post("/api/iptv/watched/{cid}")
def api_watched(cid: str):
    if iptv.prefs.get("learn") is not False and cid in iptv.channels and not iptv.channels[cid].get("x18"):
        note_minute(cid)
    return {"ok": True}


def prefs_out() -> dict:
    count: dict[str, int] = {}
    for m in current():
        count[m["league"]] = count.get(m["league"], 0) + 1
    sports: dict[str, list] = {}
    for k, (sport, label, *_) in LEAGUES.items():
        sports.setdefault(sport, []).append({"key": k, "label": label, "count": count.get(k, 0)})
    seen = learned()
    return {"show": iptv.prefs.get("matches") is not False, "learn": iptv.prefs.get("learn") is not False,
            "custom": iptv.prefs.get("leagues") is not None, "leagues": chosen_leagues(), "teams": iptv.prefs.get("teams") or [],
            "sports": [{"name": s, "leagues": ls} for s, ls in sports.items()],
            "learned": [{"kind": kind, "key": k, "name": e["name"] if kind != "teams" else f"{e['name']} ({k.split(':')[0].lower()})"}
                        for kind in ("teams", "leagues", "shows") for k, e in sorted(seen[kind].items(), key=lambda x: -x[1]["min"])]}


class SportIn(BaseModel):
    show: bool | None = None
    learn: bool | None = None
    leagues: list[str] | None = None
    teams: list[str] | None = None
    reset_leagues: bool = False
    forget: list[str] | None = None   # [kind, key], or ["all"]


@router.get("/api/iptv/sport")
def api_sport():
    return prefs_out()


@router.put("/api/iptv/sport")
def api_set_sport(body: SportIn):
    p = iptv.prefs
    if body.show is not None:
        p["matches"] = body.show
    if body.learn is not None:
        p["learn"] = body.learn
    if body.leagues is not None:
        p["leagues"] = [k for k in LEAGUES if k in body.leagues]
        p["leagues_known"] = list(LEAGUES)  # (what is ticked now is the choice: a league left out stays out)
    if body.teams is not None:
        p["teams"] = list(dict.fromkeys(t.strip()[:60] for t in body.teams if norm(t)))[:40]
    if body.reset_leagues:
        p.pop("leagues", None)
    iptv.save_prefs()
    if body.forget:
        _load()
        with _watch_lock:
            if body.forget == ["all"]:
                for kind in watched.values():
                    kind.clear()
            elif len(body.forget) == 2 and body.forget[0] in watched:
                watched[body.forget[0]].pop(body.forget[1], None)
            _store()
    return prefs_out()
