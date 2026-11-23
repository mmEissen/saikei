import pytest
import syrupy.assertion
import syrupy.extensions.single_file


class SVGSnapshotExtension(syrupy.extensions.single_file.SingleFileSnapshotExtension):
    """Stores each snapshot as a viewable .svg file."""

    file_extension = "svg"
    _write_mode = syrupy.extensions.single_file.WriteMode.TEXT


@pytest.fixture
def svg_snapshot(
    snapshot: syrupy.assertion.SnapshotAssertion,
) -> syrupy.assertion.SnapshotAssertion:
    return snapshot.use_extension(SVGSnapshotExtension)
