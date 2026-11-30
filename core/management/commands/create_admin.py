import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from core.models import Role, SchoolSettings, User


class Command(BaseCommand):
    help = "Creates the first IT account on a new installation (or another IT account later)."

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("--name", help="The name of the organisation or database, shown at the top of the menu.")
        parser.add_argument(
            "--without-schulverwaltung", action="store_true",
            help="Own tables only, without pupils, staff and devices: for a server that is not a school. "
                 "Only for a new database, before its first account.",
        )

    def handle(self, *args, **options):
        username = options["username"].strip()
        if User.objects.filter(username__iexact=username).exists():
            raise CommandError("Dieser Benutzername ist vergeben.")
        if options["without_schulverwaltung"] and User.objects.exists():
            raise CommandError("--without-schulverwaltung geht nur bei einer neuen Datenbank ohne Konten.")
        password = getpass.getpass("Passwort (mind. 12 Zeichen): ")
        if password != getpass.getpass("Passwort wiederholen: "):
            raise CommandError("Die Passwörter stimmen nicht überein.")
        try:
            validate_password(password)
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages))
        SchoolSettings.load()
        if options["without_schulverwaltung"]:
            # As the card "Leer" of the app's new-database wizard (client/sidecar/sidecar.py _choose_modules).
            from core.permissions import ensure_roles

            SchoolSettings.objects.filter(pk=1).update(modules_off=["schulverwaltung"])
            ensure_roles()  # Team and Gast instead of the school's roles
        if options["name"]:
            name = options["name"].strip()[:200]
            SchoolSettings.objects.filter(pk=1).update(name=name, short_name=name[:60])
        User.objects.create_user(username, password=password, role=Role.IT)
        self.stdout.write(f"{username} wurde als IT angelegt.")
