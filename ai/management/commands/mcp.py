"""`manage.py mcp --token dfai_…`: the MCP server of this database on stdin/stdout (docs/AI-PLAN.md §5),
for self-hosted servers and development. The token may also come from DATAFLUSS_MCP_TOKEN."""
import os
import sys

from django.core.management.base import BaseCommand, CommandError

from ai import mcp, tools
from ai.models import AccessToken, Change


class Command(BaseCommand):
    help = "Serve the MCP protocol on stdin/stdout for the person the token belongs to."

    def add_arguments(self, parser):
        parser.add_argument("--token", default="", help="An MCP token from Einstellungen → KI (or DATAFLUSS_MCP_TOKEN)")

    def handle(self, *args, **options):
        ctx = context_for(options["token"] or os.environ.get("DATAFLUSS_MCP_TOKEN", ""))
        mcp.serve_stdio(ctx, sys.stdin, sys.stdout)


def context_for(token):
    if not tools.enabled():
        raise CommandError("KI ist für diese Datenbank ausgeschaltet (Einstellungen → KI).")
    row = AccessToken.find(token)
    if row is None:
        raise CommandError("Unbekannter oder widerrufener MCP-Zugang.")
    if not row.user.can("ai.use"):
        raise CommandError("Diese Rolle darf KI nicht nutzen.")
    return tools.Context(user=row.user, source=Change.MCP, may_change=row.may_change)
