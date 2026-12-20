"""Music tags: a small ``facet:value`` vocabulary on generated songs.

A song's ``tags`` are lowercase ``facet:value`` strings, for example
``["kind:rhythm", "family:afro-cuban", "style:rumba-guaguanco",
"instrument:congas", "meter:6-8"]``. They arrive with the generation request
(``POST /v1/music/generations`` and the batch/async paths), can be edited by
the owner afterwards (``PATCH /api/inference/requests/<id>/``), filter request
lists (``?tag=family:afro-cuban&tag=instrument:congas``, all must match), and
are counted per facet by ``GET /api/inference/music/tags/`` (also
``GET /v1/music/tags``).

Validation is deliberately light: a list of short strings, each lowercased
with inner whitespace folded to ``-``, deduplicated in order, capped in count.
Facets are open (any short word), so a new facet needs no migration; the ones
the library UI knows how to present are listed in ``KNOWN_FACETS``.
"""
import re
from collections import Counter

MAX_TAGS = 32
MAX_TAG_LENGTH = 64

# The facets the music library presents, in display order. Others are kept and
# counted but shown after these.
KNOWN_FACETS = ("kind", "family", "style", "region", "instrument", "mood", "meter")

_FACET_RE = re.compile(r"^[a-z][a-z0-9_-]{0,23}$")


class TagError(ValueError):
    """A ``tags`` value that cannot be stored; the message is client-facing."""


def normalize_tag(raw) -> str:
    """One tag in canonical form, or raise ``TagError``."""
    if not isinstance(raw, str):
        raise TagError("Each tag must be a string like \"family:afro-cuban\".")
    tag = "-".join(raw.strip().lower().split())
    if not tag:
        raise TagError("Tags cannot be blank.")
    if len(tag) > MAX_TAG_LENGTH:
        raise TagError(f"Tag \"{tag[:20]}…\" is longer than {MAX_TAG_LENGTH} characters.")
    facet, sep, value = tag.partition(":")
    # "/" would split the tag's URL (/music/tag/<facet>/<value>), so meters
    # are stored as "meter:6-8" and shown as "6/8".
    value = value.replace("/", "-").strip("-")
    if not sep or not value or not _FACET_RE.match(facet):
        raise TagError(f"Tag \"{tag}\" must look like facet:value (e.g. instrument:congas).")
    return f"{facet}:{value}"


def normalize_tags(raw) -> list[str]:
    """A canonical tag list from a request body value, or raise ``TagError``.

    ``None`` means "no tags" (an empty list).
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise TagError("`tags` must be a list of \"facet:value\" strings.")
    out: list[str] = []
    for item in raw:
        tag = normalize_tag(item)
        if tag not in out:
            out.append(tag)
    if len(out) > MAX_TAGS:
        raise TagError(f"At most {MAX_TAGS} tags per song.")
    return out


def parse_tag_filter(params) -> list[str]:
    """Tags to filter a list by, from ``?tag=a&tag=b`` and/or ``?tags=a,b``.
    Invalid entries are dropped (a filter should never 400)."""
    raw: list[str] = []
    getlist = getattr(params, "getlist", None)
    if getlist is not None:
        raw += getlist("tag")
    elif params.get("tag"):
        raw.append(params.get("tag"))
    if params.get("tags"):
        raw += str(params.get("tags")).split(",")
    out: list[str] = []
    for r in raw:
        try:
            tag = normalize_tag(r)
        except TagError:
            continue
        if tag not in out:
            out.append(tag)
    return out


def split_tag(tag: str) -> tuple[str, str]:
    facet, _, value = tag.partition(":")
    return facet, value


def facet_counts(tag_lists) -> dict:
    """``{facet: [{"value", "tag", "count"}, …]}`` from an iterable of tag
    lists, values sorted by count (desc) then name. Known facets come first in
    ``KNOWN_FACETS`` order, then any others alphabetically."""
    counter: Counter = Counter()
    for tags in tag_lists:
        for tag in set(tags or []):
            counter[tag] += 1
    by_facet: dict[str, list[dict]] = {}
    for tag, n in counter.items():
        facet, value = split_tag(tag)
        by_facet.setdefault(facet, []).append({"value": value, "tag": tag, "count": n})
    order = [f for f in KNOWN_FACETS if f in by_facet] + sorted(
        f for f in by_facet if f not in KNOWN_FACETS
    )
    return {
        f: sorted(by_facet[f], key=lambda e: (-e["count"], e["value"])) for f in order
    }
