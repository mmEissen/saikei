import pytest
import syrupy.assertion
import syrupy.extensions.single_file


class HTMLSnapshotExtension(syrupy.extensions.single_file.SingleFileSnapshotExtension):
    """Stores each snapshot as a viewable .html file."""

    file_extension = "html"
    _write_mode = syrupy.extensions.single_file.WriteMode.TEXT


@pytest.fixture
def html_snapshot(
    snapshot: syrupy.assertion.SnapshotAssertion,
) -> syrupy.assertion.SnapshotAssertion:
    return snapshot.use_extension(HTMLSnapshotExtension)
