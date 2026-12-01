"""Norwegian: bokmål, with the nynorsk forms that differ where a law or a report is likely to
use them. The first language after English, and new: the word lists are written from knowledge
of how Norwegian laws, regulations and impact assessments (konsekvensutredninger) are worded,
and have been tried on little material. They decide what the model is shown and which
commitments a requirement is compared with; what the model then finds is checked as always.

What the model writes itself, it writes in bokmål; quotes stand as they are in the document."""
from . import Language, stem

SUFFIXES = ("ene", "ane", "ers", "ens", "ets", "er", "ar", "en", "et", "es", "a", "e", "s")   # the longest first
_stems = lambda words: frozenset(stem(w, SUFFIXES) for w in words.split())

STOP = frozenset("""og i jeg det at en et den til er som på de med han av ikke der så var meg seg men ett har om vi min
mitt ha hadde hun nå over da ved fra du ut sin dem oss opp man kan hans hvor eller hva skal selv sjøl her alle vil bli
ble blitt kunne inn når være kom noen noe ville dette denne disse dere deres kun etter ned skulle enn mot også under
mellom før slik samt blant innen uten gjennom dersom hvis fordi mens både enten enkelte hver hvert andre annet annen
slike sitt sine dets dens for ein eit ikkje dei frå berre vere vert blir blei vart nokon noko kva kvar korleis desse
dykk sjølv òg må bør får fikk gjør gjøre gjort den det dei person personer prosjekt prosjektet tiltaket planlagt planlagte
inkludert herunder sørge sikre sikres hvor når hvorvidt har hadde kan kunne""".split())
# What every paragraph of a law and every commitment share ("i medhold av loven", "i samsvar med
# forskriften"): it says nothing of the subject.
BOILERPLATE = _stems("""lov loven lover lova forskrift forskriften forskrifter paragraf ledd bokstav punkt kapittel
bestemmelse bestemmelsen bestemmelser føresegn føresegner henhold medhold samsvar fastsatt fastsett gjeldende gjeldande
tiltakshaver tiltakshavar utbygger utbyggjar forslagsstiller forslagsstillar ansvarlig ansvarleg eier eigar innehaver
myndighet myndighetene styresmakt departementet direktoratet relevant aktuell aktuelle nødvendig naudsynt påkrevd krav
kravet kravene kreves krevst tiltak tiltakene overholde overholdes etterleve etterleves gjennomføre gjennomføres følge
følges oppfylle oppfylles ivareta ivaretas hensyn måte""")
# Words that mean the same in a law and in a report. The stems also serve to open words that are
# written together: "utslippstillatelse" holds "utslipp" and "tillatelse".
SYNONYMS = {stem(w, SUFFIXES): canon for canon, words in {
    "tillatelse": "tillatelse tillatelser løyve konsesjon konsesjoner godkjenning godkjenninger godkjent godkjend samtykke "
                  "dispensasjon dispensasjoner lisens sertifikat",
    "avløp": "avløp avløpsvann spillvann kloakk kloakken avløpsnett renseanlegg",
    "utslipp": "utslipp utslepp utslippene forurensning forurensing forureining",
    "samråd": "samråd høring høringer høyring medvirkning medverknad konsultasjon konsultasjoner folkemøte",
    "støy": "støy støyen støynivå",
    "luft": "luft støv støvet røyk luftkvalitet",
    "vann": "vann vannet vatn vatnet",
    "avfall": "avfall avfallet søppel renovasjon",
    "erstatning": "erstatning erstatninger kompensasjon kompensere kompenseres vederlag",
    "istandsetting": "istandsetting istandsette tilbakeføring tilbakeføre tilbakeføres revegetering rehabilitering "
                     "restaurering restaurere",
    "overvåking": "overvåking overvåke overvåkes overvaking miljøoppfølging måling målinger måleprogram",
    "naturmangfold": "naturmangfold naturmangfald naturtype naturtyper biologisk mangfold",
    "kulturminne": "kulturminne kulturminner kulturmiljø",
}.items() for w in words.split()}

LANGUAGE = Language(
    code="nb", name="Norwegian (bokmål and nynorsk)", reads="Norwegian (bokmål or nynorsk)",
    writes="Norwegian (bokmål)", tesseract="nor",
    # A duty in a law or a regulation: "skal", "må", "plikter", "det er forbudt", "krever tillatelse".
    req_gate=(r"\b(skal|må|plikt\w*|forbudt|forbode|forbyr|forbys|påbudt|ikke tillatt|ikkje tillate|krav\w*|kreves?|"
              r"krevst|krev|pålegg\w*|vilkår\w*|tillatelse\w*|løyve\w*|konsesjon\w*|ansvar\w*|straff\w*)\b"),
    # A promise in a report, or a statement that something is in place. "tiltak" is left out on
    # purpose: in a Norwegian report "tiltaket" is the project itself.
    commit_gate=(r"\b(vil|skal|må|bør|forplikt\w*|sikre\w*|sørge\w*|avbøt\w*|skadereduser\w*|overvåk\w*|overvak\w*|"
                 r"gjennomfør\w*|iverksett\w*|kompenser\w*|erstatt\w*|istandsett\w*|tilbakefør\w*|rehabiliter\w*|"
                 r"tilkobl\w*|tilknytt\w*|innhent\w*|godkjen\w*|tillatelse\w*|løyve\w*|konsesjon\w*|dispensasjon\w*|"
                 r"sertifikat\w*|samråd\w*|medvirkning\w*|høring\w*|installer\w*|etabler\w*|erverv\w*|miljøoppfølging\w*)\b"),
    profile={
        "water_supply": r"vannforsyning\w*|vassforsyning\w*|vannverk\w*|vassverk\w*|drikkevann\w*|drikkevatn\w*|brønn\w*|"
                        r"borehull\w*|vannuttak\w*|vannkilde\w*|kommunalt vann\w*|vanntank\w*",
        "wastewater": r"avløp\w*|spillvann\w*|kloakk\w*|septik\w*|slamavskiller\w*|renseanlegg\w*|utslipp til vann|"
                      r"infiltrasjonsanlegg\w*|sanitæranlegg\w*",
        "water_bodies": r"\belv\w*|\bbekk\w*|vassdrag\w*|våtmark\w*|\bmyr\w*|innsjø\w*|\btjern\w*|\bfjord\w*|strandsone\w*|"
                        r"kantvegetasjon\w*|\bdam(?:men|mer)?\b|flom\w*",
        "land": r"grunnerverv\w*|ekspropri\w*|erstatning\w*|innløs\w*|grunneier\w*|grunneigar\w*|festeavtale\w*|festetomt\w*|"
                r"leieavtale\w*|skjøte\w*|tinglys\w*|fraflytt\w*|reindrift\w*|beiterett\w*",
        "protected_areas": r"naturreservat\w*|nasjonalpark\w*|landskapsvernområde\w*|verneområde\w*|verneplan\w*|vernet område|"
                           r"fred(?:et|a|ning)\w*|kulturminne\w*|kulturmiljø\w*|gravminne\w*|gravhaug\w*|naturtype\w*|"
                           r"rødlist\w*|ramsar\w*",
        "vegetation": r"hogst\w*|flatehogst\w*|skogrydd\w*|vegetasjonsrydd\w*|rydding av|avskoging\w*|trefelling\w*|"
                      r"felling av trær|fjerning av vegetasjon|vegetasjonen fjernes|avdekking\w*",
        "hazardous": r"drivstoff\w*|\bdiesel\w*|sprengstoff\w*|sprengning\w*|kjemikalie\w*|farlige? stoff\w*|farlig avfall|"
                     r"smøreolje\w*|oljeprodukt\w*|olje- og",
        "emissions": r"\bstøv\w*|utslipp til luft|luftforurens\w*|\bstøy\w*|aggregat\w*|knuseverk\w*|knusing\w*|klimagass\w*",
        "solid_waste": r"\bavfall\w*|deponi\w*|massedeponi\w*|renovasjon\w*|overskuddsmasse\w*|avfallsplan\w*",
        "workforce": r"\barbeidere\b|arbeidarar|arbeidsstyrke\w*|\bansatte\b|\btilsette\b|årsverk\w*|bemanning\w*|"
                     r"brakkerigg\w*|anleggsleir\w*|sysselsett\w*",
        "approvals": r"godkjen\w*|tillatelse\w*|løyve\w*|konsesjon\w*|dispensasjon\w*|rammetillatelse\w*|reguleringsplan\w*|"
                     r"sertifikat\w*",
        "consultation": r"høring\w*|høyring\w*|samråd\w*|medvirkning\w*|medverknad\w*|folkemøte\w*|informasjonsmøte\w*|"
                        r"offentlig ettersyn|kommunestyre\w*|fylkeskommune\w*|statsforvalter\w*|sametinget|berørte parter",
    },
    summary_page=r"sammendrag|samandrag|oppsummering",
    coord_word=r"breddegrad|lengdegrad|koordinat\w*|\bGPS\b|\blat\b|\blong?\b",
    grid_page=r"\bUTM\b|EUREF|nordverdi|østverdi|koordinat\w*",
    headings=r"(?:Kapittel|KAPITTEL|Vedlegg|VEDLEGG)\b|Kap\.\s*\d|(?:Del|DEL)\s+[IVX\d]|§+\s*\d",
    stop=STOP, boilerplate=BOILERPLATE, suffixes=SUFFIXES, synonyms=SYNONYMS,
    long_names=r"konsekvensutredning\w*|konsekvensutgreiing\w*|(?-i:\bKU\b)",     # "KU", not "ku" (a cow)
    upper="A-ZÆØÅ", lower="a-zæøåéèêóòôü",
    east_west="EWØV", east="EØ",                      # øst and vest; E and W are written too
    not_stated="ikke oppgitt|ikke angitt|ikke nevnt|ikkje oppgitt|ikkje nemnt|ukjent|ingen",
    signal=frozenset("og av til som er det på med den skal ikke ikkje eller ved kan".split()),
    compounds=True,
    search_hint=("Give both the bokmål and the nynorsk stem where they differ. A stem such as 'støy' also finds "
                 "'støynivå' and 'anleggsstøyen'. Leave out words found all over such a report, like 'søknad', "
                 "'vedlegg' and 'tiltaket'."),
    caution=("Norwegian is new in GRETA and has been tried on little material: check the findings with extra care. "
             "What GRETA finds is written in Norwegian; the headings of the report are in English."),
)
