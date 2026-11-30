"""Attach a folder of photos to catalogue items by file name."""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.catalogue.services.photo_import import import_photos


class Command(BaseCommand):
    help = (
        "Import photos named <item-slug>[-<option>]-<number>.jpg (e.g. chiavari-chair-gold-1.jpg) "
        "onto their items. Files imported before are skipped."
    )

    def add_arguments(self, parser):
        parser.add_argument("folder", help="Folder holding the photos.")
        parser.add_argument(
            "--dry-run", action="store_true", help="Show what would happen; change nothing."
        )

    def handle(self, *args, folder, dry_run, **options):
        path = Path(folder)
        if not path.is_dir():
            raise CommandError(f"{folder} is not a folder.")
        report = import_photos(path, dry_run=dry_run)
        verb = "Would import" if dry_run else "Imported"
        self.stdout.write(f"{verb} {len(report.imported)} photo(s):")
        for name, item, option in report.imported:
            label = f"{item} ({option})" if option else item
            self.stdout.write(f"  matched   {name} -> {label}")
        for name, reason in report.skipped:
            self.stdout.write(f"  skipped   {name}: {reason}")
        for name, reason in report.unmatched:
            self.stdout.write(self.style.WARNING(f"  unmatched {name}: {reason}"))
        for item, style in sorted(report.styles.items()):
            self.stdout.write(f"  style     {item}: {style}")
        note = " (dry run, nothing changed)" if dry_run else ""
        self.stdout.write(
            self.style.SUCCESS(
                f"{len(report.imported)} matched, {len(report.skipped)} skipped, "
                f"{len(report.unmatched)} unmatched{note}."
            )
        )
