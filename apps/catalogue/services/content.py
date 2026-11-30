"""The client's item list, read from atglace-content/items.md.

Each item is a ``### slug`` heading followed by ``Key: value`` lines (Name, Category,
Needs power, Options, Description). Options may carry a note in brackets, which is
ignored: ``Options (cushion color): blue, pink`` and ``Options: pink, white (photos ...)``.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings

CONTENT_DIR = Path(settings.BASE_DIR) / "atglace-content"
ITEMS_FILE = CONTENT_DIR / "items.md"
PHOTOS_DIR = CONTENT_DIR / "photos"
FOUNDER_PHOTO = CONTENT_DIR / "founder.jpg"

FIELD = re.compile(r"^(?P<key>[A-Za-z ]+?)(?:\s*\([^)]*\))?:\s*(?P<value>.*)$")


@dataclass
class ItemSpec:
    slug: str
    name: str = ""
    category: str = ""
    description: str = ""
    needs_power: bool = False
    options: list = field(default_factory=list)

    @property
    def short_description(self):
        """The description's opening sentence (two when the first is very short), for cards."""
        sentences = re.findall(r"[^.!?]+[.!?]", self.description) or [self.description]
        text = sentences[0].strip()
        if len(text) < 40 and len(sentences) > 1:
            text = f"{text} {sentences[1].strip()}"
        return text if len(text) <= 200 else text[:197].rsplit(" ", 1)[0] + "..."


def _options(value):
    value = re.sub(r"\([^)]*\)", "", value)
    return [option.strip().capitalize() for option in value.split(",") if option.strip()]


def parse_items(text):
    """ItemSpecs from the items.md text, in file order."""
    specs = []
    current = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("### "):
            current = ItemSpec(slug=line[4:].strip())
            specs.append(current)
            continue
        if current is None or line.startswith("#"):
            continue
        parsed = FIELD.match(line)
        if parsed is None:
            continue
        key, value = parsed["key"].strip().lower(), parsed["value"].strip()
        if key == "name":
            current.name = value
        elif key == "category":
            current.category = value
        elif key == "description":
            current.description = value
        elif key == "options":
            current.options = _options(value)
        elif key == "needs power":
            current.needs_power = value.lower().startswith("yes")
    return specs


def load_items(path=ITEMS_FILE):
    return parse_items(Path(path).read_text(encoding="utf-8"))
