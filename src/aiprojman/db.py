"""Finding, opening, and upgrading a project's database."""

import pathlib

DATABASE_PATH = pathlib.PurePath(".aiprojman", "aiprojman.db")


class ProjectNotFoundError(Exception):
    """No folder from the start folder upwards contains a project database."""

    def __init__(self, start: pathlib.Path) -> None:
        super().__init__(f"no aiprojman project found in {start} or any parent folder")


def find_database(start: pathlib.Path) -> pathlib.Path:
    """Return the absolute path of the nearest project database at or above ``start``.

    Raises
    ------
    ProjectNotFoundError
        If neither ``start`` nor any of its parent folders contains one.
    """
    folder = start.resolve()
    if folder.is_file():
        folder = folder.parent
    for candidate in (folder, *folder.parents):
        database = candidate / DATABASE_PATH
        if database.is_file():
            return database
    raise ProjectNotFoundError(start)
