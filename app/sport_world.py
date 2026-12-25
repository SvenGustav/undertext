"""Sports and leagues from all over, as the lists and the guide write them (in any of a dozen languages).

Each line: key, sport, the league as it is shown, a weight (which is bigger), whether it is on from the start under
Välj kanaler → Sport, minutes from the start until it should be over, and the words that tell it. The first line
whose words are found in a title wins: so the narrow ones stand before the wide ones. iptv_sport.py adds these to its
own (its leagues are those with club lists, and the Swedish ones); sport_live.py finds what is on now with them.
"""
from __future__ import annotations

import time

import re

# key, sport, league, weight, on from the start, minutes, words
WORLD: list[tuple[str, str, str, int, bool, int, str]] = [
    # --- motorsport
    ("f2f3", "Motorsport", "Formel 2 och 3", 40, False, 150, r"formula ?[23]\b|formel ?[23]\b|formule ?[23]\b|f1 academy"),
    ("formulae", "Motorsport", "Formel E", 45, False, 120, r"formula e\b|formel e\b|formule e\b|e-?prix"),
    ("f1", "Motorsport", "Formel 1", 92, True, 150, r"formula ?(?:1|one|uno)\b|formel ?1\b|formule ?1\b|\bf1\b"),
    ("motogp", "Motorsport", "MotoGP", 88, True, 150, r"moto ?gp|\bmoto ?[23]\b|motomondiale"),
    ("wsbk", "Motorsport", "Superbike", 45, False, 150, r"super ?bike|\bwsbk\b|\bwssp\b"),
    ("nascar", "Motorsport", "NASCAR", 55, False, 200, r"nascar|daytona 500"),
    ("indycar", "Motorsport", "IndyCar", 45, False, 200, r"indy ?car|indy 500|indianapolis 500"),
    ("wrc", "Motorsport", "Rally", 55, False, 150, r"\bwrc\b|world rally|\brall(?:y|ye|yt)\b|rallycross|\bdakar\b"),
    ("wec", "Motorsport", "Sportvagnsracing och GT", 50, False, 200,
     r"\bwec\b|24 ?(?:h|hours|heures|horas|ore) (?:of |du |de |di )?le mans|le mans (?:24|classic|series|hypercar)|\bimsa\b|\bdtm\b|gt3\b|gt world|british gt|n[üu]rburgring|24 ?h(?:ours|\b)|supercars|touring car|\bbtcc\b|carrera cup|supercup|\bstcc\b"),
    ("mx", "Motorsport", "Motocross och speedway", 40, False, 150, r"supercross|motocross|\bmxgp\b|enduro|speedway|flat track"),
    ("motorsport", "Motorsport", "Övrig motorsport", 35, False, 150,
     r"motor ?sports?|motor ?racing|karting|drag ?racing|\bnhra\b|monster (?:jam|truck)|truck series|sprint cars?|autosport|automobilismo|automovilismo|"
     r"\bgp\b.*\b(?:gara|race|qualifying|sprint|practice|carrera|prove)\b|grand prix"),
    # --- football, worldwide (the big European ones are in iptv_sport.py)
    ("eredivisie", "Fotboll", "Eredivisie", 42, False, 135, r"eredivisie|dutch (?:league|cup)|\bknvb\b"),
    ("primeira", "Fotboll", "Primeira Liga", 42, False, 135, r"primeira liga|liga portugal|ta[çc]a de portugal|liga betclic"),
    ("superlig", "Fotboll", "Süper Lig", 38, False, 135, r"s[üu]per lig|trendyol"),
    ("scotland", "Fotboll", "Scottish Premiership", 38, False, 135, r"scottish (?:premiership|cup|championship)|\bspfl\b"),
    ("belgium", "Fotboll", "Jupiler Pro League", 35, False, 135, r"jupiler|belgian (?:pro )?league|belgian cup|croky"),
    ("superliga", "Fotboll", "Superligaen (Danmark)", 35, False, 135, r"superligaen|danish (?:superliga|league)|3f superliga"),
    ("veikkaus", "Fotboll", "Veikkausliiga", 20, False, 135, r"veikkausliiga"),
    ("mls", "Fotboll", "MLS", 50, False, 135, r"\bmls\b|major league soccer|\bnwsl\b|leagues cup"),
    ("ligamx", "Fotboll", "Liga MX", 35, False, 135, r"liga ?mx|liguilla"),
    ("brasil", "Fotboll", "Brasileirão", 40, False, 135, r"brasileir[aã]o|campeonato brasileiro|copa do brasil|brazilian (?:serie|league)"),
    ("argentina", "Fotboll", "Liga Profesional (Argentina)", 35, False, 135, r"liga profesional|copa argentina|superliga argentina"),
    ("saudi", "Fotboll", "Saudi Pro League", 40, False, 135, r"saudi pro league|roshn saudi|king.s cup"),
    ("asien", "Fotboll", "Asien och Oceanien", 30, False, 135, r"\bj[ -]?league|\bk[ -]?league|\ba[ -]?league|chinese super league|indian super league|afc champions|asian cup|afc cup"),
    ("libertadores", "Fotboll", "Libertadores och Sudamericana", 45, False, 150, r"libertadores|sudamericana|conmebol|copa am[ée]rica"),
    ("afrika", "Fotboll", "Afrikanska mästerskap", 35, False, 150, r"\bcaf\b|afcon|africa cup of nations|coupe d.afrique|cosafa"),
    ("concacaf", "Fotboll", "Concacaf", 30, False, 135, r"concacaf|gold cup"),
    ("fb-lower", "Fotboll", "Lägre ligor i Europa", 30, False, 135,
     r"2\. ?bundesliga|bundesliga 2|serie b\b|segunda divisi|laliga ?2|hypermotion|ligue 2|league (?:one|two)\b|efl (?:league|cup|trophy)|3\. liga|eerste divisie|superettan|obos-?ligaen"),
    ("fb-other", "Fotboll", "Övriga ligor i Europa", 30, False, 135,
     r"ekstraklasa|fortuna liga|nemzeti bajnoks|swiss super league|admiral bundesliga|austrian bundesliga|czech first league|super league greece|ukrainian premier|russian premier"),
    # --- other team sports
    ("nfl", "Amerikansk fotboll", "NFL", 75, False, 200, r"\bnfl\b|national football league|super bowl"),
    ("ncaa-fb", "Amerikansk fotboll", "College football", 45, False, 210,
     r"college football|ncaaf|ncaa football|cfp (?:semi|national|first)|(?:rose|orange|sugar|cotton|fiesta|peach|citrus|holiday|gator|alamo|liberty) bowl"),
    ("fb-us-other", "Amerikansk fotboll", "Övrig amerikansk fotboll", 20, False, 210, r"american football|gridiron"),
    ("mlb", "Baseboll", "MLB", 50, False, 200, r"\bmlb\b|major league baseball|world series"),
    ("baseball", "Baseboll", "Övrig baseboll", 25, False, 200, r"\bnpb\b|\bkbo\b|baseball|\bwbc\b"),
    ("ncaa-bb", "Basket", "College basket", 40, False, 140, r"ncaa(?:m|w)? (?:basket|tournament)|college basketball|march madness|ncaab"),
    ("wnba", "Basket", "WNBA", 30, False, 140, r"wnba"),
    ("basket-eu", "Basket", "Europeiska basketligor", 30, False, 140,
     r"\bacb\b|liga endesa|basketball bundesliga|lega basket|basketball champions league|\bfiba\b|eurobasket|betclic [ée]lite|\bnbl\b"),
    ("khl", "Ishockey", "KHL", 30, False, 170, r"\bkhl\b|kontinental hockey"),
    ("hockey-eu", "Ishockey", "Europeiska hockeyligor", 30, False, 170,
     r"deutsche eishockey|penny del|swiss national league|ice hockey league|\bicehl\b|tipsport extraliga|czech extraliga|slovak extraliga|\belh\b|\bahl\b|spengler cup"),
    ("liiga", "Ishockey", "Finska ligan", 20, False, 170, r"\bliiga\b|\bmestis\b"),
    ("hb-eu", "Handboll", "Europeisk klubbhandboll", 35, False, 120,
     r"ehf (?:champions|european|cup)|handball champions league|handball-?bundesliga|\bhbl\b|starligue|liga asobal"),
    ("hb-landslag", "Handboll", "EM och VM", 70, False, 135,
     r"handball (?:world|european) championship|handball-?(?:em|wm)\b|vm i handboll|em i handboll|ehf euro"),
    ("rugby", "Rugby", "Rugby", 40, False, 110,
     r"rugby|six nations|\bnrl\b|super rugby|top ?14|\burc\b|all blacks|wallabies|springboks|state of origin"),
    ("afl", "Australiensisk fotboll", "AFL", 30, False, 150, r"\bafl\b|aussie rules|australian football"),
    ("cricket", "Cricket", "Cricket", 40, False, 480, r"cricket|\bipl\b|big bash|\bt20i?\b|the hundred|\bsa20\b|\bashes\b"),
    ("volley", "Volleyboll", "Volleyboll", 30, False, 120, r"volley|siatk[oó]w|pallavolo|voleibol|\bvnl\b|superlega|tauron liga|plusliga"),
    # --- tennis, golf, cycling
    ("golf-majors", "Golf", "Majors och Ryder Cup", 60, False, 300,
     r"the masters|masters tournament|pga championship|u\.?s\.? open (?:golf|championship)|the open championship|british open|ryder cup|solheim cup|presidents cup"),
    ("golf", "Golf", "PGA Tour och DP World Tour", 45, False, 300, r"\bpga\b|dp world|european tour|liv golf|\blpga\b|\bgolf\b|korn ferry|pnc championship|tour championship"),
    ("tennis-gs", "Tennis", "Grand Slam", 70, False, 240, r"australian open|roland.garros|french open|wimbledon|\bus open\b|(?:tennis|tenis) grand slam|grand slam (?:tennis|tenis)"),
    ("tennis", "Tennis", "ATP och WTA", 50, False, 240, r"\batp\b|\bwta\b|davis cup|billie jean king cup|united cup|\bten+is\b|masters 1000|\bitf\b|laver cup|next gen finals|hopman"),
    ("cykel-grand", "Cykling", "Tour de France, Giro och Vuelta", 60, False, 300, r"tour de france|giro d.italia|vuelta a espa[ñn]a|\bla vuelta\b"),
    ("cykling", "Cykling", "Cykling", 40, False, 300,
     r"cycling|cyclisme|ciclismo|radsport|cyklokros|cyclo-?cross|\buci\b|paris\s?[-–]\s?roubaix|mil[aeé]no?\s?[-–]\s?san ?remo|paris\s?[-–]\s?nice\b(?= 20|:| \()|li[eè]ge\s?[-–]\s?bastogne|strade bianche|il lombardia|wielren|\bcykel|zesdaagse"),
    # --- winter
    ("biathlon", "Vintersport", "Skidskytte", 65, False, 120, r"biathlon|skidskytte|skiskydning|skiskyting"),
    ("alpint", "Vintersport", "Alpint", 55, False, 150,
     r"alpine ski|alpint|slalom|downhill(?! skate)|super-?g\b|storslalom|ski alpin|sci alpino|esqu[ií] alpino|hahnenkamm|kitzb[üu]hel|lauberhorn|wengen|\bfis\b"),
    ("skridsko", "Vintersport", "Skridsko och konståkning", 40, False, 150,
     r"speed ?skating|skridsko|sk[øo]jter|figure skating|konst[åa]kning|short track|eiskunstlauf|patinage|pattinaggio"),
    ("curling", "Vintersport", "Curling", 30, False, 180, r"curling"),
    ("bob", "Vintersport", "Bob, rodel och skeleton", 30, False, 150, r"bobsl|bobsleigh|\bluge\b|rodel|skeleton"),
    # --- fights, the rest
    ("wrestling", "Kampsport", "Wrestling", 40, False, 180, r"\bwwe\b|\baew\b|wrestling|smackdown|monday night raw|royal rumble|wrestlemania|\bnjpw\b"),
    ("hast", "Hästsport", "Hästsport", 30, False, 150,
     r"horse racing|horse show|show ?jumping|salto ecuestre|saut d.obstacles|springridning|dressage|dressyr|equestrian|ridsport|\btrav\b|\bv(?:75|86|64)\b|galopp|racing\.com|cheltenham|royal ascot|grand national|melbourne cup|kentucky derby"),
    ("friidrott", "Friidrott", "Friidrott", 40, False, 180, r"athletics|friidrott|diamond league|leichtathletik|atletica|athl[ée]tisme|world athletics"),
    ("simning", "Simning", "Simning och simhopp", 35, False, 150, r"swimming|simning|schwimm|nata[cç][aã]o|nuoto|natation|world aquatics|simhopp|\bisl\b|water ?polo|vattenpolo"),
    ("racket", "Racketsport", "Padel och racketsport", 30, False, 150, r"padel|badminton|table tennis|bordtennis|squash|pickleball|tischtennis|\bwtt\b|\bbwf\b"),
    ("bordtennis", "Racketsport", "Bordtennis", 3, False, 30, r"\btt[- ]?cup\b|setka cup"),
    ("gymnastik", "Gymnastik", "Gymnastik", 30, False, 150, r"gymnastic|gymnastik|turnen|ginnastica|gimnasia"),
    # --- a sport named, but no league (only a match between two teams counts: see sport_live.py)
    ("fotboll-ovrigt", "Fotboll", "Övrig fotboll", 20, False, 135, r"\bfootball\b|\bfotboll\b|\bsoccer\b|\bfutebol\b|\bcalcio\b|\bf[uú]tbol\b|\bfu(?:ß|ss)ball\b|\bpi[łl]ka no[żz]na\b|\bvoetbal\b"),
    ("ishockey-ovrigt", "Ishockey", "Övrig ishockey", 20, False, 170, r"\bice hockey\b|\bishockey\b|\bhockey\b|\beishockey\b|\bj[äa][äa]kiekko\b"),
    ("basket-ovrigt", "Basket", "Övrig basket", 20, False, 140, r"\bbasket(?:ball)?\b|\bbaloncesto\b|\bpallacanestro\b|\bkoszyk[óo]wka\b|\bkoripallo\b"),
    ("handboll-ovrigt", "Handboll", "Övrig handboll", 20, False, 120, r"\bhandball\b|\bhandboll\b|\bh[åa]ndball\b|\bhandbal\b|\bpi[łl]ka r[ęe]czna\b|\bbalonmano\b|\bpallamano\b"),
]

# Words for leagues iptv_sport.py has already (its own come first there): more ways each is written.
MORE_WORDS: list[tuple[str, str]] = [
    (r"\bb\.(?:premier|one|next|league)\b", "basket-ovrigt"),  # (Japan's)
    (r"premiere league|canal\+ premiere|english premier", "pl"),
    (r"\bpdc\b|world matchplay|world darts|grand slam of darts", "dart"),
    (r"world snooker|champion of champions|german masters|welsh open|\bwst\b|\bbilliards?\b|biljard|billard|\bpool\b(?= (?:tour|match|final))", "snooker"),
    (r"bellator|\bpfl\b|one championship|cage warriors|\bboxing\b|\bboxe\b|\bboxeo\b|\bboks\b|\bboxen\b|kickbox|\bkarate\b|\bjudo\b", "kampsport"),
    (r"cross.?country|langlauf|langrenn|l[äa]ngd[åa]kning|ski ?jumping|skispringen|backhoppning|skihopp|nordic combined|skiathlon|tour de ski|holmenkollen|vasaloppet|nordic ski", "skidor"),
    (r"fifa world cup|world cup qualif|wc qualif|vm-?kval|vm i fotboll|nations league|uefa euro|em-?kval|international friendl|landskamp|fifa friendly|copa del mundo|\bmondiali\b", "fb-landslag"),
]

# Sports whose matches are told by the two teams: a title with no teams in it is a programme about it, not a match.
TEAM_SPORTS = {"Fotboll", "Ishockey", "Handboll", "Basket", "Innebandy", "Bandy", "Amerikansk fotboll", "Baseboll", "Rugby", "Cricket", "Volleyboll",
               "Australiensisk fotboll"}
# Sports with no two teams: a title with a "-" in it is not a match between two (the race, and which one).
SOLO_SPORTS = {"Motorsport", "Vintersport", "Cykling", "Golf", "Hästsport", "Friidrott", "Simning", "Gymnastik"}
# The sports as they are shown on the Sport page, biggest first. (The leagues that sit under "Annat" are shown by their own sport.)
SHOWN = {"dart": "Dart och snooker", "snooker": "Dart och snooker", "kampsport": "Kampsport", "skidor": "Vintersport"}
ORDER = ["Fotboll", "Motorsport", "Ishockey", "Basket", "Tennis", "Amerikansk fotboll", "Handboll", "Golf", "Cykling", "Vintersport", "Kampsport",
         "Baseboll", "Rugby", "Cricket", "Innebandy", "Bandy", "Volleyboll", "Dart och snooker", "Friidrott", "Simning", "Hästsport", "Racketsport",
         "Gymnastik", "Australiensisk fotboll"]


# When a league or an event is on at all: (month, day, month, day), from the first day to the last, one or more. What a guide
# shows out of season is a repeat (the Abu Dhabi Grand Prix in the second half of December), whatever its title says.
SEASON = {
    "f1": [(3, 1, 12, 8)], "f2f3": [(3, 1, 12, 8)], "formulae": [(12, 1, 8, 15)], "motogp": [(3, 1, 11, 25)], "wsbk": [(2, 15, 11, 10)],
    "nascar": [(2, 1, 11, 15)], "indycar": [(3, 1, 10, 5)], "wrc": [(1, 15, 11, 30)], "wec": [(3, 1, 11, 20)], "mx": [(1, 1, 10, 31)],
    "tennis-gs": [(1, 8, 2, 5), (5, 18, 6, 14), (6, 24, 7, 18), (8, 20, 9, 15)], "golf-majors": [(4, 1, 9, 30)],
    "cykel-grand": [(5, 1, 9, 25)], "tennis": [(1, 1, 11, 28)], "mlb": [(3, 20, 11, 5)], "afl": [(3, 1, 10, 5)],
}


def in_season(key: str, now: float) -> bool:
    """False for a league that is not on at this time of year; True for all the others."""
    spans = SEASON.get(key)
    if not spans:
        return True
    d = time.localtime(now)
    today = (d.tm_mon, d.tm_mday)
    return any((m1, d1) <= today <= (m2, d2) if (m1, d1) <= (m2, d2) else today >= (m1, d1) or today <= (m2, d2) for m1, d1, m2, d2 in spans)


def slug(sport: str) -> str:
    return re.sub(r"[^a-z]+", "-", sport.lower().replace("å", "a").replace("ä", "a").replace("ö", "o")).strip("-")
