"""The graph page: every linked post, what it mentions, and what connects them.

build.py calls build_graph_page() after the posts' own maps are drawn. This
module gathers the graph, works out how each pair of posts connects, and
places everything, so the page is a finished drawing before any script runs.
src/graph_template.html draws it.

The things come from the posts' links and source/entities.yaml; what connects
them beyond that, from source/facts.yaml, written by wikidata.py. Without that
file the graph has only the mentions.
"""
import math
import random
import re
from itertools import combinations

import yaml

TEMPLATE = "graph_template.html"
OUTPUT = "graph.html"
FACTS_FILE = "facts.yaml"

# Two drawings of the same graph: a wide one, and a tall one for phones. In
# px at full size, so the type is the size it says.
WIDE, TALL = 900, 390
POST_SIZE, THING_SIZE, SHARED_SIZE = 14, 13, 12
LINE = 1.25     # line height
GAP = 7         # the least space between two things


# --- What is in the graph -----------------------------------------------

def slug(text):
    return re.sub(r"\W+", "-", text).strip("-")


def post_id(link):
    """A post's name on the graph page: /graph.html#p-silver_age opens there."""
    return "p-" + slug(link.rsplit("/", 1)[-1].removesuffix(".html"))


def gather(site):
    """The nodes and edges, from the posts' maps and facts.yaml."""
    maps = site.env.globals["mention_maps"]
    nodes, edges = {}, []
    things = {}  # IRI -> node id
    for post in site.posts:
        if not maps.get(post.link):
            continue
        name = post_id(post.link)
        nodes[name] = {
            "id": name, "type": "post", "label": post.title, "url": post.link,
            "iri": post.full_link, "summary": post.summary,
            "lang": post.post_meta_data.get("Language") or "en",
            "date": post.date.strftime("%-d %B %Y"),
        }
        for item in maps[post.link]:
            if item["iri"] not in things:
                thing_id = things[item["iri"]] = slug(item["iri"].rstrip("/").rsplit("/", 1)[-1])
                nodes[thing_id] = {
                    "id": thing_id, "type": "thing", "kind": item["kind"] or "other",
                    "label": item["name"] or item["words"], "about": item["about"],
                    "iri": item["iri"], "lang": "en" if item["name"] else nodes[name]["lang"],
                }
            edges.append({"from": name, "to": things[item["iri"]], "type": "mention",
                          "words": item["words"]})

    path = site.config.source_dir / FACTS_FILE
    if path.exists():
        expand = site.linked_data.workspace.namespaces.expand
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        # A fact about something no post links to any more is left out
        for one, prop, says, other in data.get("facts") or ():
            one, other = things.get(expand(one)), things.get(expand(other))
            if one and other:
                edges.append({"from": one, "to": other, "type": "fact", "says": says, "property": prop})
        for item in data.get("shared") or ():
            members = [things[expand(ref)] for ref in item["things"] if expand(ref) in things]
            if len(members) < 2:
                continue
            iri = expand(item["value"])
            shared_id = slug(iri.rsplit("/", 1)[-1])
            nodes[shared_id] = {"id": shared_id, "type": "shared", "label": item["name"],
                                "about": item["says"], "iri": iri, "lang": "en"}
            for member in members:
                edges.append({"from": member, "to": shared_id, "type": "shared",
                              "says": item["says"], "property": item["property"]})
    return nodes, edges


def connections(nodes, edges):
    """How each pair of posts connects, the most direct ways first.

    Three ways: they mention the same thing; one thing in each has something
    in common with the other; or a fact joins a thing in one to a thing in
    the other. Each is (kind of way, what to say, the nodes on the way).
    """
    mentions, facts, members = {}, [], {}
    for edge in edges:
        if edge["type"] == "mention":
            mentions.setdefault(edge["from"], set()).add(edge["to"])
        elif edge["type"] == "fact":
            facts.append(edge)
        else:
            members.setdefault(edge["to"], []).append(edge["from"])
    pairs = []
    for one, other in combinations(mentions, 2):
        both = mentions[one] & mentions[other]
        ways = [{"type": "same", "things": [thing], "path": [one, thing, other]}
                for thing in sorted(both)]
        for shared, things in members.items():
            left = [t for t in things if t in mentions[one]]
            right = [t for t in things if t in mentions[other]]
            if left and right and set(left) != set(right):
                ways.append({"type": "shared", "shared": shared,
                             "things": list(dict.fromkeys(left + right)),
                             "path": [one, *left, shared, *right, other]})
        for fact in facts:
            ends = fact["from"], fact["to"]
            if both & set(ends):
                continue  # already connected by that thing itself
            if (ends[0] in mentions[one] and ends[1] in mentions[other]
                    or ends[1] in mentions[one] and ends[0] in mentions[other]):
                ways.append({"type": "fact", "fact": fact, "things": list(ends),
                             "path": [one, *ends, other]})
        if ways:
            pairs.append({"posts": [one, other], "ways": ways})
    return pairs


# --- Where everything goes ----------------------------------------------

def text_width(text, size, bold=False):
    """About how wide some text is, on the wide side: no font to measure."""
    em = 0.0
    for char in text:
        if ord(char) >= 0x2E80:
            em += 1.0
        elif char in "iljtfrI.,:;'’|()[]- ":
            em += 0.36
        elif char in "mwMW@%":
            em += 0.92
        elif char.isupper() or char.isdigit():
            em += 0.68
        else:
            em += 0.58
    return em * size * (1.05 if bold else 1)


def wrap(text, size, most, bold=False):
    """Break a label into lines of at most `most` px where the words allow;
    Chinese may break between any two characters."""
    pieces = re.findall(r"[⺀-\uffef]|[^\s⺀-\uffef]+\s*|\s+", text)
    lines = [""]
    for piece in pieces:
        if lines[-1] and text_width((lines[-1] + piece).rstrip(), size, bold) > most:
            lines.append("")
        lines[-1] += piece
    return [line.strip() for line in lines if line.strip()]


def measure(nodes, edges):
    """Each node's label in lines, and its box around the point it sits on."""
    degree = {}
    for edge in edges:
        degree[edge["to"]] = degree.get(edge["to"], 0) + (edge["type"] == "mention")
    for node in nodes.values():
        if node["type"] == "post":
            node["lines"] = wrap(node["label"], POST_SIZE, 132, bold=True)
            width = max(text_width(line, POST_SIZE, True) for line in node["lines"]) + 26
            height = len(node["lines"]) * POST_SIZE * LINE + 16
            node["w"], node["h"] = round(width, 1), round(height, 1)
            node["box"] = (-width / 2, -height / 2, width / 2, height / 2)
        else:
            size = THING_SIZE if node["type"] == "thing" else SHARED_SIZE
            node["r"] = 6 + 3 * (degree.get(node["id"], 0) > 1) if node["type"] == "thing" else 5
            node["lines"] = wrap(node["label"], size, 104)
            width = max(max(text_width(line, size) for line in node["lines"]), 2 * node["r"])
            node["box"] = (-width / 2, -node["r"] - 1, width / 2,
                           node["r"] + 4 + len(node["lines"]) * size * LINE)


def clusters(ids, links):
    """The graph's separate parts, the largest first."""
    left, parts = set(ids), []
    for start in ids:
        if start not in left:
            continue
        part, queue = [], [start]
        left.discard(start)
        while queue:
            node = queue.pop()
            part.append(node)
            for near in links[node]:
                if near in left:
                    left.discard(near)
                    queue.append(near)
        parts.append(part)
    return sorted(parts, key=len, reverse=True)


def settle(ids, links, boxes, squash, seed, rounds=180):
    """Place one connected part: things push apart, lines pull together.
    `squash` above 1 makes it wider than tall, below 1 taller than wide."""
    rng = random.Random(seed)
    spread = 34 * math.sqrt(len(ids))
    at = {i: [rng.uniform(-spread, spread) * squash, rng.uniform(-spread, spread) / squash] for i in ids}
    size = {i: math.hypot(boxes[i][2] - boxes[i][0], boxes[i][3] - boxes[i][1]) / 2 for i in ids}
    pairs = list(combinations(ids, 2))
    joined = {(a, b) for a in ids for b in links[a]}
    for step in range(rounds):
        heat = 26 * (1 - step / rounds) + 0.6
        push = {i: [0.0, 0.0] for i in ids}
        for a, b in pairs:
            dx, dy = (at[a][0] - at[b][0]) / squash, (at[a][1] - at[b][1]) * squash
            far = math.hypot(dx, dy) or 0.01
            room = size[a] + size[b]
            force = room * room * 0.5 / far
            if (a, b) in joined or (b, a) in joined:
                force -= far * far / (room * 0.8)
            fx, fy = dx / far * force, dy / far * force
            push[a][0] += fx; push[a][1] += fy
            push[b][0] -= fx; push[b][1] -= fy
        for i in ids:
            fx = push[i][0] - at[i][0] * 0.8 / squash
            fy = push[i][1] - at[i][1] * 0.8 * squash
            force = math.hypot(fx, fy) or 0.01
            step_size = min(force, heat)
            at[i][0] += fx / force * step_size
            at[i][1] += fy / force * step_size
    return at


def part_boxes(at, boxes, gap=GAP):
    """Push overlapping boxes apart until none touch."""
    ids = list(at)
    for _ in range(600):
        moved = False
        for a, b in combinations(ids, 2):
            A, B = boxes[a], boxes[b]
            dx = min(at[a][0] + A[2], at[b][0] + B[2]) - max(at[a][0] + A[0], at[b][0] + B[0]) + gap
            dy = min(at[a][1] + A[3], at[b][1] + B[3]) - max(at[a][1] + A[1], at[b][1] + B[1]) + gap
            if dx <= 0.01 or dy <= 0.01:
                continue
            moved = True
            axis = 0 if dx < dy else 1
            middle = [(at[i][axis] + (boxes[i][axis] + boxes[i][axis + 2]) / 2) for i in (a, b)]
            half = (dx if axis == 0 else dy) / 2 + 0.05
            sign = 1 if middle[0] >= middle[1] else -1
            at[a][axis] += sign * half
            at[b][axis] -= sign * half
        if not moved:
            return True
    return False


def cross(p, q, r, s):
    """Whether the line pq crosses the line rs."""
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return side(p, q, r) * side(p, q, s) < 0 and side(r, s, p) * side(r, s, q) < 0


def through(p, q, at, box):
    """Whether the line pq runs through a box: across either diagonal."""
    (x, y), (x0, y0, x1, y1) = at, box
    return (cross(p, q, (x + x0, y + y0), (x + x1, y + y1))
            or cross(p, q, (x + x0, y + y1), (x + x1, y + y0)))


def crossings(at, boxes, edges, moved=None):
    """How tangled a drawing is: lines crossing (2 each), and lines through
    labels (3 each). With `moved`, only what involves those nodes."""
    cost = 0
    for n, (a, b) in enumerate(edges):
        near = moved is None or a in moved or b in moved
        for c, d in edges[n + 1:]:
            if (near or c in moved or d in moved) and a not in (c, d) and b not in (c, d):
                cost += 2 * cross(at[a], at[b], at[c], at[d])
        for i in (at if near else moved):
            if i not in (a, b):
                cost += 3 * through(at[a], at[b], at[i], boxes[i])
    return cost


def untangle(at, boxes, edges, seed=1, rounds=8000, slack=0.1):
    """Move single things, or swap two, where that leaves fewer tangles and
    shorter lines. Nothing leaves the frame (a little taller, for room to
    move) or comes to touch another."""
    rng = random.Random(seed)
    ids = list(at)
    x0, y0, x1, y1 = frame(at, boxes)
    y1 += (y1 - y0) * slack
    ends = {i: [line for line in edges if i in line] for i in ids}

    def free(moving):
        for i in moving:
            box, (x, y) = boxes[i], at[i]
            if x + box[0] < x0 or x + box[2] > x1 or y + box[1] < y0 or y + box[3] > y1:
                return False
            for j in ids:
                if j != i:
                    other, (u, v) = boxes[j], at[j]
                    if (x + box[0] < u + other[2] + GAP and u + other[0] < x + box[2] + GAP
                            and y + box[1] < v + other[3] + GAP and v + other[1] < y + box[3] + GAP):
                        return False
        return True

    def cost(moving):
        lines = {line for i in moving for line in ends[i]}
        return (crossings(at, boxes, edges, moving)
                + sum(math.dist(at[a], at[b]) for a, b in sorted(lines)) / 60)

    for _ in range(rounds):
        one, way = rng.choice(ids), rng.random()
        if way < 0.35 and len(ids) > 1:
            moving = {one, rng.choice([i for i in ids if i != one])}
            new = dict(zip(sorted(moving), [list(at[i]) for i in sorted(moving, reverse=True)]))
        elif way < 0.75 and ends[one]:  # beside something it is joined to
            a, b = rng.choice(ends[one])
            x, y = at[b if a == one else a]
            turn, far = rng.uniform(0, math.tau), rng.uniform(40, 170)
            moving = {one}
            new = {one: [x + far * math.cos(turn), y + far * math.sin(turn)]}
        else:
            moving = {one}
            new = {one: [rng.uniform(x0, x1), rng.uniform(y0, y1)]}
        old = {i: at[i] for i in moving}
        at.update(new)
        if free(moving):
            after = cost(moving)
            at.update(old)
            if after < cost(moving) - 0.01:
                at.update(new)
        else:
            at.update(old)
    return at


def frame(at, boxes):
    return (min(at[i][0] + boxes[i][0] for i in at), min(at[i][1] + boxes[i][1] for i in at),
            max(at[i][0] + boxes[i][2] for i in at), max(at[i][1] + boxes[i][3] for i in at))


def place(nodes, edges, width, margin=14, space=26):
    """Place everything on a drawing `width` px wide. Returns the positions
    and the height. Always the same for the same graph."""
    boxes = {i: node["box"] for i, node in nodes.items()}
    links = {i: [] for i in nodes}
    lines = [(edge["from"], edge["to"]) for edge in edges]
    for a, b in lines:
        links[a].append(b)
        links[b].append(a)
    room = width - 2 * margin
    parts = []
    for ids in clusters(list(nodes), links):
        inside = [line for line in lines if line[0] in links and line[0] in set(ids)]
        area = sum((boxes[i][2] - boxes[i][0] + GAP) * (boxes[i][3] - boxes[i][1] + GAP) for i in ids)
        best = None
        # A few tries from different starts and shapes; keep the least tangled
        # one that fits the width, and among those the most compact
        tries = 3 if len(ids) < 60 else 1
        for seed in range(tries):
            for squash in (1.45, 1.15, 0.9, 0.7, 0.5):
                if math.sqrt(area * 2.2) * squash > room * 1.35:
                    continue
                loose = settle(ids, links, boxes, squash, seed)
                for tight in (1, 0.75, 0.55):
                    at = {i: [x * tight, y * tight] for i, (x, y) in loose.items()}
                    for _ in range(12):
                        if not part_boxes(at, boxes):
                            break
                        x0, y0, x1, y1 = frame(at, boxes)
                        if x1 - x0 <= room:
                            break
                        middle = (x0 + x1) / 2  # too wide: press it in, then part again
                        press = room / (x1 - x0) * 0.95
                        for i in at:
                            at[i][0] = middle + (at[i][0] - middle) * press
                    else:
                        continue
                    x0, y0, x1, y1 = frame(at, boxes)
                    if x1 - x0 > room + 0.5:
                        continue
                    # Tangles, and the height it takes on the page
                    cost = crossings(at, boxes, inside) + max(x1 - x0, room * 0.6) * (y1 - y0) / area * 6
                    if best is None or cost < best[0]:
                        best = cost, at, (x0, y0, x1, y1)
        if best is None:
            raise ValueError(f"graph.py: no way found to fit {len(ids)} nodes in {width}px")
        at = untangle(best[1], boxes, inside)
        parts.append((at, frame(at, boxes)))

    # Lay the parts out in rows, each part on the shortest place it fits
    parts.sort(key=lambda part: -(part[1][3] - part[1][1]))
    where, rows = {}, []
    for at, (x0, y0, x1, y1) in parts:
        w, h = x1 - x0, y1 - y0
        for row in rows:
            if row["w"] + space + w <= room:
                break
        else:
            row = {"w": -space, "h": 0, "parts": []}
            rows.append(row)
        row["parts"].append((at, x0, y0, w, h, row["w"] + space))
        row["w"] += space + w
        row["h"] = max(row["h"], h)
    top = margin
    for row in rows:
        spare = (room - row["w"]) / (len(row["parts"]) + 1)
        for index, (at, x0, y0, w, h, left) in enumerate(row["parts"], 1):
            for i, (x, y) in at.items():
                where[i] = (round(margin + left + spare * index + x - x0, 1),
                            round(top + (row["h"] - h) / 2 + y - y0, 1))
        top += row["h"] + space
    return where, math.ceil(top - space + margin)


# --- The page -----------------------------------------------------------

def build_graph_page(site):
    """Render docs/graph.html."""
    nodes, edges = gather(site)
    if not nodes:
        return
    measure(nodes, edges)
    wide, wide_height = place(nodes, edges, WIDE)
    tall, tall_height = place(nodes, edges, TALL)
    for i, node in nodes.items():
        node["x"], node["y"] = wide[i]
        node["tx"], node["ty"] = tall[i]
        del node["box"]
    rendered = site.template(TEMPLATE).render(
        meta_data=site.meta_data,
        phrases=site.meta_data["phrases"],
        nodes=nodes,
        edges=edges,
        pairs=connections(nodes, edges),
        post_count=len(site.posts),
        wide=(WIDE, wide_height),
        tall=(TALL, tall_height),
        sizes={"post": POST_SIZE, "thing": THING_SIZE, "shared": SHARED_SIZE, "line": LINE},
    )
    path = site.config.output_dir / OUTPUT
    path.write_text(rendered, encoding="utf-8")
    print(f"Graph page written to {path} ({len(nodes)} nodes, {len(edges)} lines)")
