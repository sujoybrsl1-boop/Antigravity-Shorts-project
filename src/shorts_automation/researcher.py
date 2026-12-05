"""Automatic US History & Mysteries topic discovery and fact gathering."""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import quote

import requests

from config.settings import Settings
from shorts_automation.db import AutomationDB

logger = logging.getLogger("shorts_automation.researcher")

USER_AGENT = "USHistoryShortsBot/1.0 (https://github.com/sujoybrsl1-boop/Antigravity-Shorts-project)"


@dataclass(frozen=True)
class SeedTopic:
    slug: str
    title: str
    era: str
    location: str
    wikipedia_title: str
    loc_query: str
    hook_angle: str
    mystery_question: str
    verified_facts: tuple[str, ...]


# Strictly United States history & mysteries with documented historical events
US_HISTORY_SEED_TOPICS: tuple[SeedTopic, ...] = (
    SeedTopic(
        slug="lost-colony-of-roanoke-1587",
        title="The Lost Colony of Roanoke",
        era="1587–1590",
        location="Roanoke Island, North Carolina",
        wikipedia_title="Roanoke_Colony",
        loc_query="Roanoke Island colony Virginia Dare engraving",
        hook_angle="In 1590, an English captain returned to North Carolina and found 115 colonists gone without a trace.",
        mystery_question="What actually happened to the people of Roanoke after the word CROATOAN was carved into a post?",
        verified_facts=(
            "John White left 115 English colonists on Roanoke Island in August 1587 to sail back to England for supplies.",
            "Naval war with Spain delayed White's return for three years until August 1590.",
            "White found the settlement dismantled and the letters CRO carved on a tree and CROATOAN carved on a palisade post.",
            "Before leaving in 1587, colonists agreed to carve a Maltese cross if they fled under attack, and no cross was found.",
            "Archaeological evidence on nearby Hatteras Island shows 16th-century European copper and artifacts mixed with Croatan Native sites.",
        ),
    ),
    SeedTopic(
        slug="db-cooper-skyjacking-1971",
        title="The D.B. Cooper Hijacking",
        era="November 24, 1971",
        location="Portland to Seattle, Pacific Northwest",
        wikipedia_title="D._B._Cooper",
        loc_query="Boeing 727 Northwest Orient FBI sketch",
        hook_angle="In 1971, a man in a dark suit hijacked a US airliner, took $200,000, and vanished into freezing night skies.",
        mystery_question="Did D.B. Cooper survive his 10,000-foot parachute jump over Washington, or did the wilderness claim him?",
        verified_facts=(
            "On November 24, 1971, a passenger using the alias Dan Cooper hijacked Northwest Orient Flight 305.",
            "In Seattle, he exchanged 36 passengers for four parachutes and $200,000 in marked twenty-dollar bills.",
            "After ordering the Boeing 727 to fly low toward Mexico City, he lowered the rear airstair and jumped over southwestern Washington.",
            "In 1980, an eight-year-old boy named Brian Ingram found $5,800 of decayed ransom bills along the Columbia River.",
            "The FBI officially suspended active investigation into the case, codenamed NORJAK, in July 2016.",
        ),
    ),
    SeedTopic(
        slug="uss-cyclops-disappearance-1918",
        title="The Vanishing of USS Cyclops",
        era="March 1918",
        location="Barbados to Baltimore, Atlantic Ocean",
        wikipedia_title="USS_Cyclops_(AC-4)",
        loc_query="USS Cyclops AC-4 collier US Navy",
        hook_angle="In 1918, a 542-foot US Navy ship carrying 306 people vanished in calm seas without sending a single distress call.",
        mystery_question="How did the largest single non-combat loss in US Navy history leave behind zero wreckage?",
        verified_facts=(
            "USS Cyclops was a massive Proteus-class collier carrying nearly 11,000 tons of manganese ore bound for Baltimore.",
            "She departed Barbados on March 4, 1918, with 306 crew and passengers aboard, and was never seen again.",
            "Weather reports around her route showed no major storms, and no SOS signal was ever received.",
            "Before sailing, her captain reported one cracked cylinder on the starboard engine, leaving her running on reduced power.",
            "Her sister ships USS Proteus and USS Nereus also vanished along similar Atlantic routes during World War II.",
        ),
    ),
    SeedTopic(
        slug="flight-19-bermuda-triangle-1945",
        title="The Mystery of Flight 19",
        era="December 5, 1945",
        location="Fort Lauderdale, Florida",
        wikipedia_title="Flight_19",
        loc_query="TBM Avenger Navy bomber 1945 Florida",
        hook_angle="In December 1945, five US Navy torpedo bombers took off from Florida on a clear afternoon and never came back.",
        mystery_question="Why did a rescue plane sent to find Flight 19 also vanish that very same night?",
        verified_facts=(
            "On December 5, 1945, five TBM Avenger bombers carrying 14 Navy airmen departed Naval Air Station Fort Lauderdale.",
            "Flight leader Lieutenant Charles Taylor radioed that both of his compasses were malfunctioning over the Bahamas.",
            "Assuming he was over the Florida Keys, Taylor led the squadron northeast out into the open Atlantic instead of west toward land.",
            "A Martin PBM Mariner flying boat with 13 crew launched to search for them and exploded in mid-air 23 minutes later.",
            "Despite one of the largest sea searches of the era, no trace of the five Avengers or 27 men was ever recovered.",
        ),
    ),
    SeedTopic(
        slug="battle-of-los-angeles-1942",
        title="The 1942 Battle of Los Angeles",
        era="February 24–25, 1942",
        location="Los Angeles, California",
        wikipedia_title="Battle_of_Los_Angeles",
        loc_query="Los Angeles air raid searchlights 1942",
        hook_angle="Three months after Pearl Harbor, US anti-aircraft guns fired over 1,400 shells into the Los Angeles night sky.",
        mystery_question="What were coastal batteries shooting at for hours when zero enemy planes were ever confirmed?",
        verified_facts=(
            "On the night of February 24, 1942, radar stations detected unidentified contacts 120 miles west of Los Angeles.",
            "At 2:25 AM, air raid sirens triggered a citywide blackout across Southern California.",
            "Coast artillery fired more than 1,400 anti-aircraft shells at glowing objects caught in searchlight beams.",
            "Five civilians died from falling shell fragments and blackout traffic collisions, yet no aircraft were shot down.",
            "In 1983, the US Office of Air Force History concluded the incident began with a stray weather balloon and wartime nerves.",
        ),
    ),
    SeedTopic(
        slug="escape-from-alcatraz-1962",
        title="The 1962 Escape from Alcatraz",
        era="June 11, 1962",
        location="San Francisco Bay, California",
        wikipedia_title="June_1962_Alcatraz_escape",
        loc_query="Alcatraz Federal Penitentiary San Francisco",
        hook_angle="In 1962, three inmates left dummy heads in their beds and vanished into freezing San Francisco Bay.",
        mystery_question="Did Frank Morris and the Anglin brothers drown in the bay, or pull off America's boldest prison break?",
        verified_facts=(
            "Frank Morris along with brothers John and Clarence Anglin spent months chipping prison concrete with sharpened spoons.",
            "They crafted lifelike papier-mache heads topped with real barbershop hair to fool night guards.",
            "On June 11, 1962, they climbed through utility vents to the roof and launched a raft stitched from 50 raincoats.",
            "While the FBI closed its active file in 1979 concluding they drowned, a waterproof pouch and raft paddle washed ashore.",
            "The US Marshals Service still keeps the case open until the fugitives would reach age 99.",
        ),
    ),
    SeedTopic(
        slug="great-molasses-flood-1919",
        title="Boston's Great Molasses Flood",
        era="January 15, 1919",
        location="Boston, Massachusetts",
        wikipedia_title="Great_Molasses_Flood",
        loc_query="Boston Molasses Flood 1919 North End",
        hook_angle="In January 1919, a 25-foot wave roared through Boston at 35 miles per hour—and it wasn't water.",
        mystery_question="How did a neglected steel tank turn sweet molasses into one of America's strangest urban disasters?",
        verified_facts=(
            "On January 15, 1919, a 50-foot steel tank in Boston's North End burst, releasing 2.3 million gallons of molasses.",
            "The dense wall of molasses tore an elevated railway girder and crushed buildings, killing 21 people and injuring 150.",
            "Modern engineering studies proved cold winter molasses slowed escape while warm fermentation pressure stressed weak steel.",
            "A six-year lawsuit became a landmark ruling holding corporations legally accountable for negligent construction.",
        ),
    ),
    SeedTopic(
        slug="ghost-blimp-l8-1942",
        title="Mystery of Ghost Blimp L-8",
        era="August 16, 1942",
        location="Daly City, California",
        wikipedia_title="L-8",
        loc_query="US Navy L-8 blimp 1942 California",
        hook_angle="In 1942, a US Navy patrol blimp drifted into a California town—motors running, coffee warm, and both pilots gone.",
        mystery_question="What happened to Ernest Cody and Charles Adams mid-flight off the Golden Gate?",
        verified_facts=(
            "On August 16, 1942, Navy blimp L-8 launched from Treasure Island on an anti-submarine patrol off San Francisco.",
            "At 7:50 AM, the crew radioed they were investigating a suspicious oil slick and dropped a smoke float.",
            "Hours later, the partially deflated airship drifted inland and crashed onto a street in Daly City.",
            "Investigators found both depth charges intact, the radio working, and life jackets missing—without any crew inside.",
            "Neither Lieutenant Ernest Cody nor Ensign Charles Adams was ever found, leaving the Navy inquiry unresolved.",
        ),
    ),
    SeedTopic(
        slug="beale-ciphers-treasure-1885",
        title="The Beale Ciphers Gold Mystery",
        era="1820–1885",
        location="Bedford County, Virginia",
        wikipedia_title="Beale_ciphers",
        loc_query="Declaration of Independence Virginia Bedford 1885",
        hook_angle="A locked box in Virginia allegedly held three coded pages pointing to $43 million in buried Frontier gold.",
        mystery_question="Why has only one of the three Beale ciphers ever been solved in more than 140 years?",
        verified_facts=(
            "In 1885, a pamphlet published in Lynchburg, Virginia, described three ciphertexts left behind by frontiersman Thomas J. Beale.",
            "Using the US Declaration of Independence as a book key, the second cipher decoded a tale of buried gold and silver.",
            "Ciphers one and three—supposedly naming the exact burial site and rightful heirs—remain unbroken today.",
            "Cryptanalysts still debate whether the story is a lost Virginia fortune or a brilliant 19th-century literary hoax.",
        ),
    ),
    SeedTopic(
        slug="gardner-museum-heist-1990",
        title="The Gardner Museum Art Heist",
        era="March 18, 1990",
        location="Boston, Massachusetts",
        wikipedia_title="Isabella_Stewart_Gardner_Museum_theft",
        loc_query="Isabella Stewart Gardner Museum Boston",
        hook_angle="In 1990, two men dressed as Boston police walked into a museum and pulled off a $500 million theft in 81 minutes.",
        mystery_question="Why do empty frames still hang on the Gardner Museum walls more than three decades later?",
        verified_facts=(
            "In the early hours of March 18, 1990, thieves posing as Boston police talked security guards into buzzing them inside.",
            "They handcuffed the guards in the basement and stole 13 masterpieces by Rembrandt, Vermeer, Degas, and Manet.",
            "By museum founder Isabella Stewart Gardner's will, empty frames remain in place awaiting the paintings' return.",
            "Despite a $10 million reward—the largest private art bounty in history—not a single work has been recovered.",
        ),
    ),
    SeedTopic(
        slug="new-madrid-earthquakes-1811",
        title="When the Mississippi Ran Backward",
        era="1811–1812",
        location="New Madrid, Missouri Territory",
        wikipedia_title="1811%E2%80%931812_New_Madrid_earthquakes",
        loc_query="New Madrid earthquake Mississippi River 1811",
        hook_angle="In the winter of 1811, earthquakes inside America's heartland were so violent they made the Mississippi River flow backward.",
        mystery_question="How did a silent fault deep beneath Missouri shake church bells a thousand miles away in Boston?",
        verified_facts=(
            "Between December 1811 and February 1812, three massive earthquakes estimated above magnitude 7 struck New Madrid.",
            "Uplifts along the riverbed created temporary waterfalls and forced sections of the Mississippi to surge upstream.",
            "Sand blows erupted from cracked farmland while the sunken earth formed Tennessee's Reelfoot Lake.",
            "Because North America's eastern crust transmits waves farther than California, shocks rattled windows on the East Coast.",
        ),
    ),
    SeedTopic(
        slug="carroll-a-deering-ghost-ship-1921",
        title="Ghost Ship Carroll A. Deering",
        era="January 31, 1921",
        location="Cape Hatteras, North Carolina",
        wikipedia_title="Carroll_A._Deering",
        loc_query="Carroll A Deering schooner Cape Hatteras 1921",
        hook_angle="In 1921, a five-masted American schooner grounded off North Carolina with food on the stove and every sailor missing.",
        mystery_question="Why did five federal agencies investigate the Carroll A. Deering and still close the file unsolved?",
        verified_facts=(
            "On January 31, 1921, the five-masted schooner Carroll A. Deering ran hard aground on Diamond Shoals off Cape Hatteras.",
            "Rescuers who boarded four days later found full sails set, lifeboats gone, and a meal prepared in the galley.",
            "Every logbook, navigation instrument, and all eleven crew members had vanished without explanation.",
            "The US government investigated mutiny, piracy, and storm evacuation, yet no crew member was ever seen again.",
        ),
    ),
    SeedTopic(
        slug="nikola-tesla-missing-papers-1943",
        title="Nikola Tesla's Seized Trunks",
        era="January 1943",
        location="New Yorker Hotel, New York City",
        wikipedia_title="Nikola_Tesla",
        loc_query="Nikola Tesla portrait New York laboratory",
        hook_angle="Hours after Nikola Tesla died alone in New York in 1943, federal agents locked his hotel room and hauled away his files.",
        mystery_question="What did an MIT professor find when the US government asked him to inspect Tesla's secret notebooks?",
        verified_facts=(
            "Nikola Tesla died in Room 3327 of the Hotel New Yorker on January 7, 1943, amid World War II.",
            "The US Office of Alien Property quickly sealed his rooms and seized dozens of trunks and metal cabinets.",
            "MIT electrical engineer John G. Trump reviewed the papers for particle-beam weapons and deemed them speculative.",
            "Years later, Tesla's nephew Sava Kosanovic claimed missing notebooks and box counts never matched full inventories.",
        ),
    ),
    SeedTopic(
        slug="edgar-allan-poe-final-days-1849",
        title="Edgar Allan Poe's Final Mystery",
        era="October 1849",
        location="Baltimore, Maryland",
        wikipedia_title="Death_of_Edgar_Allan_Poe",
        loc_query="Edgar Allan Poe portrait Baltimore 1849",
        hook_angle="In 1849, Edgar Allan Poe vanished for five days, reappeared in a stranger's clothes, and died screaming a mysterious name.",
        mystery_question="What actually happened to America's master of macabre during his lost week in Baltimore?",
        verified_facts=(
            "On October 3, 1849, Edgar Allan Poe was found delirious outside Gunner's Hall tavern in Baltimore during an election.",
            "He was wearing cheap, ill-fitting clothes that were not his own and could never explain how he got there.",
            "Over four days in Washington College Hospital, Poe repeatedly cried out the name Reynolds before dying on October 7.",
            "His medical records vanished, fueling theories from cooping voter fraud to rabies and carbon monoxide poisoning.",
        ),
    ),
    SeedTopic(
        slug="culper-spy-ring-agent-355-1778",
        title="Washington's Secret Agent 355",
        era="1778–1780",
        location="New York & Setauket, Long Island",
        wikipedia_title="Agent_355",
        loc_query="George Washington Culper Spy Ring Revolutionary War",
        hook_angle="During the Revolutionary War, one coded number inside George Washington's spy ring changed American independence forever.",
        mystery_question="Who was Agent 355, the mysterious female operative hidden inside British-occupied New York?",
        verified_facts=(
            "In George Washington's Culper Spy Ring cipher book, the number 355 stood simply for the word lady.",
            "Coded letters from Abraham Woodhull mention a 355 living in New York who helped expose Benedict Arnold's treason.",
            "Her intelligence network protected French allies landing in Rhode Island from a surprise British fleet attack.",
            "More than two centuries later, historians still debate her true identity, leaving Agent 355 a Revolutionary enigma.",
        ),
    ),
    SeedTopic(
        slug="ambrose-bierce-disappearance-1913",
        title="Ambrose Bierce Vanishes in 1913",
        era="December 1913",
        location="Chihuahua, Mexico / US Border",
        wikipedia_title="Ambrose_Bierce",
        loc_query="Ambrose Bierce Civil War author portrait",
        hook_angle="At age 71, Civil War veteran and sharp-tongued writer Ambrose Bierce crossed the Rio Grande—and vanished into history.",
        mystery_question="Did Bierce fall beside Pancho Villa's army, or stage America's most literary disappearing act?",
        verified_facts=(
            "In October 1913, famed journalist and Devil's Dictionary author Ambrose Bierce toured his old Civil War battlefields.",
            "He crossed from El Paso into revolutionary Mexico, writing a final letter from Chihuahua dated December 26, 1913.",
            "In it he wrote: As to me, I leave here tomorrow for an unknown destination.",
            "Despite decades of searches by historians and writers, no grave, body, or verified record of his death was ever found.",
        ),
    ),
)


class TopicResearcher:
    """Discovers and enriches non-duplicate US History & Mysteries topics."""

    def __init__(self, settings: Settings, db: AutomationDB, timeout: float = 12.0) -> None:
        self.settings = settings
        self.db = db
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})

    def research_next_topic(self, forced_topic: str | None = None) -> dict[str, Any]:
        """Select a fresh US History & Mysteries topic and enrich it with live Wikipedia & LOC data."""
        used_slugs = self.db.get_used_topic_slugs()

        if forced_topic:
            seed = self._find_seed_by_name_or_slug(forced_topic)
            if seed is None:
                return self._research_dynamic_topic(forced_topic, used_slugs)
            if seed.slug in used_slugs:
                logger.warning("Forced topic '%s' already exists in DB; allowing explicit research build.", seed.slug)
            return self._enrich_seed_topic(seed)

        for seed in US_HISTORY_SEED_TOPICS:
            if seed.slug not in used_slugs:
                dossier = self._enrich_seed_topic(seed)
                logger.info("Selected fresh seed topic: %s (%s)", dossier["title"], dossier["slug"])
                return dossier

        # All curated seeds used -> dynamically search Wikipedia for fresh US history mysteries!
        dynamic = self._discover_from_wikipedia(used_slugs)
        if dynamic:
            return dynamic

        raise RuntimeError(
            "All curated US History & Mysteries topics have been used and live Wikipedia discovery returned no unused topic."
        )

    def _find_seed_by_name_or_slug(self, query: str) -> SeedTopic | None:
        q = query.strip().lower()
        for s in US_HISTORY_SEED_TOPICS:
            if q == s.slug or q in s.title.lower():
                return s
        return None

    def _enrich_seed_topic(self, seed: SeedTopic) -> dict[str, Any]:
        wiki = self._fetch_wikipedia_summary(seed.wikipedia_title)
        loc_images = self._fetch_loc_images(seed.loc_query)
        wiki_images = self._fetch_wikipedia_media(seed.wikipedia_title)

        archival_urls: list[str] = []
        if wiki.get("original_image"):
            archival_urls.append(wiki["original_image"])
        for u in wiki_images + loc_images:
            if u not in archival_urls:
                archival_urls.append(u)

        facts = list(seed.verified_facts)
        summary = wiki.get("extract") or " ".join(facts[:2])
        source_urls = []
        if wiki.get("page_url"):
            source_urls.append(wiki["page_url"])
        else:
            source_urls.append(f"https://en.wikipedia.org/wiki/{seed.wikipedia_title}")

        return {
            "slug": seed.slug,
            "title": seed.title,
            "era": seed.era,
            "location": seed.location,
            "hook_angle": seed.hook_angle,
            "mystery_question": seed.mystery_question,
            "summary": summary,
            "verified_facts": facts,
            "source_urls": source_urls,
            "archival_image_urls": archival_urls[:8],
            "research_mode": "wikipedia+loc+curated" if wiki else "curated_offline_fallback",
        }

    def _research_dynamic_topic(self, query: str, used_slugs: set[str]) -> dict[str, Any]:
        slug = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-") or "us-history-mystery"
        wiki_search = self._search_wikipedia(f"{query} United States history")
        title = wiki_search[0] if wiki_search else query
        wiki_slug_title = title.replace(" ", "_")
        wiki = self._fetch_wikipedia_summary(wiki_slug_title)
        extract = wiki.get("extract") or f"{query} remains an intriguing chapter in United States history."
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", extract) if len(s.strip()) > 25]
        facts = sentences[:5] if sentences else [extract]
        archival = []
        if wiki.get("original_image"):
            archival.append(wiki["original_image"])
        archival.extend(self._fetch_wikipedia_media(wiki_slug_title))
        archival.extend(self._fetch_loc_images(query))

        unique_slug = slug
        counter = 2
        while unique_slug in used_slugs:
            unique_slug = f"{slug}-{counter}"
            counter += 1

        return {
            "slug": unique_slug,
            "title": wiki.get("title") or title,
            "era": "United States History",
            "location": "United States",
            "hook_angle": facts[0],
            "mystery_question": f"What real evidence explains {wiki.get('title') or title}?",
            "summary": extract,
            "verified_facts": facts,
            "source_urls": [wiki.get("page_url") or f"https://en.wikipedia.org/wiki/{quote(wiki_slug_title)}"],
            "archival_image_urls": list(dict.fromkeys(archival))[:8],
            "research_mode": "wikipedia_dynamic",
        }

    def _discover_from_wikipedia(self, used_slugs: set[str]) -> dict[str, Any] | None:
        queries = [
            "unsolved mysteries United States history",
            "missing ships American history",
            "American folklore historical mysteries",
            "famous US historical disappearances",
        ]
        for q in queries:
            titles = self._search_wikipedia(q)
            for title in titles:
                slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
                if slug and slug not in used_slugs:
                    return self._research_dynamic_topic(title, used_slugs)
        return None

    def _fetch_wikipedia_summary(self, wiki_title: str) -> dict[str, str]:
        url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(wiki_title, safe='()_%')}"
        try:
            resp = self.session.get(url, timeout=self.timeout)
            if resp.status_code != 200:
                return {}
            data = resp.json()
            return {
                "title": str(data.get("title", "")),
                "extract": str(data.get("extract", "")),
                "page_url": str(data.get("content_urls", {}).get("desktop", {}).get("page", "")),
                "original_image": str(data.get("originalimage", {}).get("source", "")),
            }
        except Exception as exc:
            logger.debug("Wikipedia summary fetch skipped (%s): %s", wiki_title, exc)
            return {}

    def _fetch_wikipedia_media(self, wiki_title: str) -> list[str]:
        url = f"https://en.wikipedia.org/api/rest_v1/page/media-list/{quote(wiki_title, safe='()_%')}"
        urls: list[str] = []
        try:
            resp = self.session.get(url, timeout=self.timeout)
            if resp.status_code != 200:
                return urls
            for item in resp.json().get("items", []):
                if item.get("type") != "image":
                    continue
                srcset = item.get("srcset") or []
                candidate = ""
                if srcset:
                    candidate = str(srcset[-1].get("src", ""))
                elif item.get("original"):
                    candidate = str(item["original"].get("source", ""))
                if candidate.startswith("//"):
                    candidate = "https:" + candidate
                if candidate.lower().endswith((".jpg", ".jpeg", ".png")):
                    urls.append(candidate)
        except Exception as exc:
            logger.debug("Wikipedia media-list fetch skipped (%s): %s", wiki_title, exc)
        return urls[:6]

    def _fetch_loc_images(self, query: str) -> list[str]:
        url = f"https://www.loc.gov/pictures/search/?q={quote(query)}&fo=json&c=6"
        urls: list[str] = []
        try:
            resp = self.session.get(url, timeout=self.timeout)
            if resp.status_code != 200:
                return urls
            for item in resp.json().get("results", []):
                image = item.get("image") or {}
                candidate = str(image.get("full") or image.get("thumb") or "")
                if candidate.startswith("//"):
                    candidate = "https:" + candidate
                if candidate.startswith("http"):
                    urls.append(candidate)
        except Exception as exc:
            logger.debug("LOC archival image fetch skipped (%s): %s", query, exc)
        return urls[:6]

    def _search_wikipedia(self, query: str) -> list[str]:
        url = (
            "https://en.wikipedia.org/w/api.php"
            f"?action=query&list=search&srsearch={quote(query)}&srlimit=6&format=json"
        )
        try:
            resp = self.session.get(url, timeout=self.timeout)
            if resp.status_code != 200:
                return []
            items = resp.json().get("query", {}).get("search", [])
            return [str(it["title"]) for it in items if it.get("title")]
        except Exception as exc:
            logger.debug("Wikipedia search skipped (%s): %s", query, exc)
            return []
