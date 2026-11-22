"""Command line entrypoint, used by the agent."""

import logging

import click

from aiprojman import core


@click.group()
def main() -> None:
    """Manage project goals together with an AI agent."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )


@main.command()
def version() -> None:
    """Print the aiprojman version."""
    click.echo(core.version())
