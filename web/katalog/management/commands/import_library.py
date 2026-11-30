"""Publishes DataFluss's own database templates (tables/library) as official templates of the catalog, with their
screenshots from katalog/library_pictures (made by scripts/template_screenshots.py)."""
import json
from pathlib import Path

from django.core.files import File
from django.core.management.base import BaseCommand
from django.db import transaction

from katalog import pictures as pics, services
from katalog.models import Picture, Template, Version
from tables import template_check as tc

CATEGORY = {"filme": "sammlung", "buecherei": "bildung", "termine": "verein", "inventar": "arbeit", "wiki": "sammlung"}
PICTURES = Path(__file__).resolve().parents[2] / "library_pictures"


def pictures_of(template_id, folder=PICTURES):
    """The screenshots of one template: <id>-1.webp, <id>-2.webp, … in that order."""
    found = [p for p in Path(folder).glob(f"{template_id}-*.webp") if p.stem.rsplit("-", 1)[-1].isdigit()]
    return sorted(found, key=lambda p: int(p.stem.rsplit("-", 1)[-1]))[:pics.MAX_FILES]


def attach(version, paths):
    """Puts the pictures on a version, converted like every upload (katalog/pictures.py)."""
    with transaction.atomic():
        for picture in version.pictures.all():
            picture.image.delete(save=False)
            picture.delete()
        for order, path in enumerate(paths):
            with path.open("rb") as handle:
                content, width, height = pics.convert(File(handle, name=path.name))
            picture = Picture(version=version, width=width, height=height, order=order)
            picture.image.save("bild.webp", content, save=True)


class Command(BaseCommand):
    help = "Veröffentlicht die mitgelieferten Datenbank-Vorlagen als offizielle Vorlagen, mit ihren Bildern."

    def add_arguments(self, parser):
        parser.add_argument("folder", nargs="?", default=str(tc.LIBRARY))
        parser.add_argument("--pictures", default=str(PICTURES), help="Folder with <id>-<n>.webp screenshots.")
        parser.add_argument("--replace-pictures", action="store_true",
                            help="Also replace the pictures of versions that already have some (after new screenshots).")

    def handle(self, folder, pictures, replace_pictures, **options):
        for path in sorted(Path(folder).glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            if not data.get("database") or data.get("listed") is False:
                continue
            shots = pictures_of(data["id"], pictures)
            template = Template.objects.filter(key=data["id"]).first()
            if template is not None and template.versions.filter(number=data["version"], status=Version.APPROVED).exists():
                version = template.versions.get(number=data["version"], status=Version.APPROVED)
                if shots and (replace_pictures or not version.pictures.exists()):
                    attach(version, shots)
                    self.stdout.write(f"{data['id']} {data['version']}: schon da, {len(shots)} Bilder gesetzt")
                else:
                    self.stdout.write(f"{data['id']} {data['version']}: schon da")
                continue
            version, problems = services.submit(None, path.read_bytes(), CATEGORY.get(data["id"], "sonstiges"), template=template, official=True)
            if problems:
                self.stderr.write(f"{data['id']}: {' '.join(problems)}")
                continue
            if shots:
                attach(version, shots)
            services.approve(version, None, "")
            self.stdout.write(f"{data['id']} {data['version']}: veröffentlicht, {len(shots)} Bilder")
