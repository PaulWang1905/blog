"""Look up, on Wikidata, the things the posts link to.

Run with:  python wikidata.py
Needs the network, and the packages in requirements.txt.

Optional, after linking a post to something new. It:
  - adds the things missing from source/entities.yaml (name, a few words and
    a guess at the kind, for you to check; lines already there are left alone)
  - rewrites source/facts.yaml: what Wikidata says connects those things,
    for the graph page (graph.py)

build.py only reads the two files, so a build never needs the network.
"""
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

import yaml

SOURCE = Path("source")
ENTITIES = SOURCE / "entities.yaml"
FACTS = SOURCE / "facts.yaml"

# What two things can have in common: occupation, movement, genre. More would
# connect everything to everything (nearly everyone here is human).
SHARED = ("P106", "P135", "P136")
# Something in common connects posts if it is shared across at least two of
# them, and says something only if few things share it ("writer" is too many).
SHARED_AT_MOST = 5
# Properties about Wikidata itself rather than about the things
SKIPPED = {"P1889", "P5008", "P910", "P1424", "P1343", "P6104"}

HUMAN = {"Q5", "Q95074", "Q15632617", "Q15773317"}  # and characters
WORK = {"Q571", "Q7725634", "Q47461344", "Q8261", "Q11424", "Q105543609", "Q482994", "Q3331189"}


def fetch(ids, props):
    """Wikidata's records for some Q and P numbers, 50 to a request."""
    ids, found = sorted(ids), {}
    for start in range(0, len(ids), 50):
        query = urllib.parse.urlencode({
            "action": "wbgetentities", "ids": "|".join(ids[start:start + 50]),
            "props": props, "languages": "en", "format": "json"})
        request = urllib.request.Request(
            f"https://www.wikidata.org/w/api.php?{query}",
            headers={"User-Agent": "blog-graph-script/1.0"})
        for attempt in range(4):
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    found.update(json.load(response)["entities"])
                break
            except urllib.error.HTTPError as error:
                if error.code != 429 or attempt == 3:
                    raise
                wait = int(error.headers.get("Retry-After") or 15)
                print(f"Wikidata asks to wait {wait}s")
                time.sleep(wait + 1)
    return found


def text(record, field):
    return record.get(field, {}).get("en", {}).get("value", "")


def values(record, prop):
    """The items a record gives for a property, without withdrawn ones."""
    for claim in record.get("claims", {}).get(prop, ()):
        value = claim["mainsnak"].get("datavalue", {}).get("value")
        if claim["rank"] != "deprecated" and isinstance(value, dict) and value.get("entity-type") == "item":
            yield value["id"]


def guess_kind(record):
    """person, work or place where Wikidata makes it plain, else thing."""
    types = set(values(record, "P31"))
    if types & HUMAN:
        return "person"
    if types & WORK or "P50" in record.get("claims", {}):
        return "work"
    if "P625" in record.get("claims", {}):  # coordinates
        return "place"
    return "thing"


def linked():
    """The Q numbers the posts link to, each with the posts that do."""
    posts = defaultdict(set)
    for path in sorted((SOURCE / "post").rglob("*.md")):
        source = path.read_text(encoding="utf-8")
        if re.search(r"^LinkedData:", source, re.M):
            for number in re.findall(r"\bwd:(Q\d+)", source):
                posts[number].add(path.stem)
    return posts


def add_missing(records):
    """Append a line to entities.yaml for each thing it does not have."""
    source = ENTITIES.read_text(encoding="utf-8") if ENTITIES.exists() else ""
    known = yaml.safe_load(source) or {}
    lines = []
    for number, record in sorted(records.items()):
        if f"wd:{number}" not in known:
            entry = {"kind": guess_kind(record), "name": text(record, "labels") or number,
                     "about": text(record, "descriptions")}
            fields = ", ".join(f"{key}: {json.dumps(value, ensure_ascii=False)}"
                               for key, value in entry.items() if value)
            lines.append(f"wd:{number}: {{{fields}}}\n")
            print(f"Added to {ENTITIES}: {entry['name']}, as a {entry['kind']} (check this)")
    if lines:
        source = source.rstrip("\n") + "\n\n" if source else ""
        ENTITIES.write_text(source + "# Added by wikidata.py\n" + "".join(lines), encoding="utf-8")


def find_facts(records, posts):
    """(thing, property, thing) between linked things, and what they share."""
    facts, holders = {}, defaultdict(set)
    for number, record in records.items():
        for prop in sorted(record.get("claims", {}), key=lambda p: int(p[1:])):
            for value in values(record, prop):
                if value in posts and value != number and prop not in SKIPPED:
                    facts.setdefault((number, value), prop)  # one line for a pair is enough
                elif prop in SHARED and value not in posts:
                    holders[prop, value].add(number)
    shared = {
        key: things for key, things in holders.items()
        if 2 <= len(things) <= SHARED_AT_MOST
        and len(set().union(*(posts[thing] for thing in things))) >= 2
    }
    return facts, shared


def write_facts(facts, shared, records):
    labels = {number: text(record, "labels") for number, record in records.items()}
    wanted = set(facts.values()) | {number for key in shared for number in key}
    labels.update({number: text(record, "labels") for number, record in fetch(wanted, "labels").items()})
    out = ["# What connects the things the posts link to, from Wikidata, for the graph\n"
           "# page. Written by wikidata.py, which replaces the whole file.\n\n"
           "# One thing says something about another: thing, property, its name, thing\n"
           "facts:\n"]
    by_number = lambda item: tuple(int(number[1:]) for number in item[0])
    for (one, other), prop in sorted(facts.items(), key=by_number):
        out.append(f"  - [wd:{one}, {prop}, {json.dumps(labels[prop], ensure_ascii=False)}, wd:{other}]"
                   f"  # {labels[one]}, {labels[other]}\n")
    out.append("\n# Things in different posts have something in common\nshared:\n")
    for (prop, value), things in sorted(shared.items(), key=by_number):
        members = ", ".join(f"wd:{thing}" for thing in sorted(things, key=lambda q: int(q[1:])))
        out.append(f"  - {{property: {prop}, says: {json.dumps(labels[prop])}, value: wd:{value}, "
                   f"name: {json.dumps(labels[value], ensure_ascii=False)}, things: [{members}]}}\n")
    FACTS.write_text("".join(out), encoding="utf-8")
    print(f"{FACTS}: {len(facts)} facts, {len(shared)} things in common")


if __name__ == "__main__":
    posts = linked()
    records = fetch(posts, "claims|labels|descriptions")
    add_missing(records)
    write_facts(*find_facts(records, posts), records)
