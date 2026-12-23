"""Build script for Puyu's Personal Blog.

Run with:  python build.py
Requires:  pip install -r requirements.txt  &&  npm install
"""
import hashlib
import html
import json
import re

import yaml
from oxie import Site, SiteConfig

from graph import build_graph_page, post_id

config = SiteConfig(
    # source/, src/ and docs/ are the defaults; override them if you move things.
    collect_dirs={
        # Everything in source/image is copied to docs/image ...
        "source/image": "docs/image",
        # ... and source/static lands at the site root, next to index.html.
        "source/static": "docs",
    },
    # Syntax highlighting stylesheet written to docs/pygments.css.
    pygments_style="github-dark",
    # Compiles src/styles.css into docs/styles.css with Tailwind + daisyUI.
    # Set to None if you want to manage CSS yourself.
    css_build_command=("npm", "run", "build:css"),
    # Linked data: a post with a LinkedData field in its front matter can link
    # to entities such as wd:Q154770; prefixes are in source/workspace.yaml.
    # Published as JSON-LD in each such page, and in posts_metadata.jsonld by
    # merge_mentions() below. That is this site's one site-wide data file, so
    # oxie's own (docs/linked-data/) are off; set linked_data_dir to
    # "linked-data" to publish them, e.g. once posts state facts.
    linked_data=True,
    linked_data_dir=None,

    # --- Optional pages -------------------------------------------------
    # Both templates below live in src/ but are switched off, because this
    # blog has no content for them yet.
    #
    # Reading notes: a standalone page that pulls the list from
    # github.com/PaulWang1905/Readings at view time, so it needs nothing
    # in this repo. Turn it on with:
    #   simple_pages={"readings_note_template.html": "readings_note.html"},
    # then add a /readings_note.html link to src/header.html.
    #
    # Photography: needs source/photo/photos.md plus the images, and
    # Pillow for the thumbnails. Turn it on with:
    #   photography=True, thumbnails=True,
    # then add a /photography.html link to src/header.html.
)

# --- Post-build: the subscribe page ------------------------------------
# docs/feed.xml is a document, not a page, so a browser shows it as raw XML
# to anyone who clicks an RSS link expecting something readable. The usual
# fix — an XSLT stylesheet on the feed — has an expiry date now: Chrome
# disables XSLT on 17 November 2026, and Firefox and WebKit intend to
# follow. So the readable version is a real HTML page instead.
#
# This runs after Site.build() rather than through oxie's `simple_pages`,
# which renders with only meta_data and phrases in context; the page also
# needs the posts. Tailwind has already run by this point, but styles.css
# scans src/**/*.html as well as docs/, so the template's classes survive.
FEED_PAGE_TEMPLATE = "feed_page_template.html"
FEED_PAGE_OUTPUT = "feed.html"


def build_feed_page(site):
    """Render docs/feed.html, the human-readable face of docs/feed.xml."""
    posts = site.posts[:site.config.feed_max_items]
    rendered = site.template(FEED_PAGE_TEMPLATE).render(
        meta_data=site.meta_data,
        phrases=site.meta_data["phrases"],
        posts=posts,
    )
    path = site.config.output_dir / FEED_PAGE_OUTPUT
    path.write_text(rendered, encoding="utf-8")
    print(f"Feed page written to {path} ({len(posts)} items)")


# --- Post-build: the table ----------------------------------------------
# docs/table.html deals every post out as a card and turns the aphorisms
# into a deck to draw from: the playful counterpart to the home page's
# index. Built here for the same reason as the feed page: it needs the
# posts, which `simple_pages` does not pass.
TABLE_PAGE_TEMPLATE = "table_template.html"
TABLE_PAGE_OUTPUT = "table.html"


def build_table_page(site):
    """Render docs/table.html, every post as a card on a table."""
    rendered = site.template(TABLE_PAGE_TEMPLATE).render(
        meta_data=site.meta_data,
        phrases=site.meta_data["phrases"],
        posts=site.posts,
    )
    path = site.config.output_dir / TABLE_PAGE_OUTPUT
    path.write_text(rendered, encoding="utf-8")
    print(f"Table page written to {path} ({len(site.posts)} cards)")


# --- Post-build: mentions in the posts metadata --------------------------
# oxie writes docs/posts_metadata.jsonld from front matter alone. This adds
# what each post's text refers to, the links such as [Schoenberg](wd:Q154770),
# as schema.org `mentions` on that post's BlogPosting. A post without any is
# left as it was.
POSTS_METADATA = "posts_metadata.jsonld"


def merge_mentions(site):
    """Add each post's linked entities to docs/posts_metadata.jsonld."""
    path = site.config.output_dir / POSTS_METADATA
    data = json.loads(path.read_text(encoding="utf-8"))
    mentions = {
        post.full_link: [{"@id": triple.object} for triple in post.linked_data.graph.mentions]
        for post in site.posts if post.linked_data
    }
    total = 0
    for item in data["itemListElement"]:
        if found := mentions.get(item["@id"]):
            item["mentions"] = found
            total += len(found)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Mentions merged into {path} ({total} in {len(mentions)} posts)")


# --- Post-build: the map of mentions -------------------------------------
# Under each post that links to entities, template.html draws a map: the
# post, a curve to each thing it mentions, and a line on to any other post
# that mentions the same thing. source/entities.yaml says what each thing is.
# A post's map needs every other post's mentions, so posts are rendered once
# by Site.build(), then the ones with a map again here.
ENTITIES_FILE = "entities.yaml"
KINDS = ("person", "work", "place", "idea", "thing")
LINK = re.compile(r'<a\b[^>]*?\bhref="([^"]*)"[^>]*>(.*?)</a>', re.S)


def load_entities(site):
    """source/entities.yaml, as {full IRI: {kind, name, about}}."""
    path = site.config.source_dir / ENTITIES_FILE
    if not path.exists():
        return {}
    expand = site.linked_data.workspace.namespaces.expand
    entities = {}
    for reference, entry in (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).items():
        if entry.get("kind") not in KINDS:
            raise ValueError(f"{path}: {reference}: kind must be one of {', '.join(KINDS)}")
        entities[expand(reference)] = entry
    return entities


def mark_entities(content, mentions):
    """Give a post's entity links their kind, for the colour, and a tooltip.

    Only attributes are added to the links; the post's text is left alone.
    """
    for item in mentions or ():
        if item["kind"]:
            title = ", ".join(filter(None, (item["name"], item["about"])))
            link = f'href="{html.escape(item["iri"])}"'
            content = content.replace(
                link, f'{link} data-kind="{item["kind"]}" title="{html.escape(title)}"')
    return content


def draw_mentions(site):
    """Render again, with its map, every post that mentions something."""
    posts = [post for post in site.posts if post.linked_data and post.linked_data.graph.mentions]
    if not posts:
        return
    entities = load_entities(site)
    mentioned_by = {}
    for post in posts:
        for triple in post.linked_data.graph.mentions:
            mentioned_by.setdefault(triple.object, []).append(post)

    missing = set()
    for post in posts:
        # The post's own words for each thing, in the order they appear
        words = {}
        for iri, text in LINK.findall(post.content):
            words.setdefault(html.unescape(iri), html.unescape(re.sub(r"<[^>]+>", "", text)))
        mentions = []
        for iri, text in words.items():
            if post not in mentioned_by.get(iri, ()):
                continue  # an ordinary link
            entry = entities.get(iri, {})
            if not entry:
                missing.add(iri)
            mentions.append({
                "iri": iri,
                "words": text,
                "kind": entry.get("kind"),
                "name": entry.get("name"),
                "about": entry.get("about"),
                "also": [other for other in mentioned_by[iri] if other is not post],
            })
        # Together by kind, so the curves run in bands of one colour
        mentions.sort(key=lambda item: KINDS.index(item["kind"]) if item["kind"] else len(KINDS))
        site.env.globals["mention_maps"][post.link] = mentions
        post.render()
    print(f"Mentions drawn in {len(posts)} posts")
    for iri in sorted(missing):
        print(f"  not in {ENTITIES_FILE}, shown in grey: {iri}")


# --- Post-build: a version on the stylesheet ----------------------------
# Every page links /styles.css. Browsers keep a copy of it for a while
# (GitHub Pages allows 10 minutes), so just after a deploy a visitor can
# get a new page with the old stylesheet, and see it broken: the header's
# glass, for one, needs the stylesheet it was built with. Putting the
# stylesheet's own fingerprint in the link (/styles.css?v=1a2b3c4d5e) gives
# every new stylesheet a new address, so each page loads the stylesheet it
# was built with. Runs last, once styles.css and every page are written.
STYLESHEET_LINK = re.compile(r'href="/styles\.css(?:\?v=[0-9a-f]+)?"')


def version_stylesheet(site):
    """Point every page in docs/ at this build's styles.css, by fingerprint."""
    out = site.config.output_dir
    version = hashlib.sha256((out / "styles.css").read_bytes()).hexdigest()[:10]
    pages = 0
    for page in out.rglob("*.html"):
        text = page.read_text(encoding="utf-8")
        linked = STYLESHEET_LINK.sub(f'href="/styles.css?v={version}"', text)
        if linked != text:
            page.write_text(linked, encoding="utf-8")
            pages += 1
    print(f"Stylesheet linked as styles.css?v={version} in {pages} pages")


if __name__ == "__main__":
    site = Site(config)
    # For template.html; draw_mentions() fills the maps in
    site.env.globals["mention_maps"] = {}
    site.env.filters["mark_entities"] = mark_entities
    site.env.filters["graph_id"] = post_id
    site.build()
    merge_mentions(site)
    draw_mentions(site)
    build_graph_page(site)
    if config.feed:
        build_feed_page(site)
    build_table_page(site)
    version_stylesheet(site)
