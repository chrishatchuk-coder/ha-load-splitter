from pathlib import Path

import pytest

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    # the test plugin ships its own custom_components package; add ours to it
    import custom_components
    ours = str(Path(__file__).parent / "custom_components")
    if ours not in custom_components.__path__:
        custom_components.__path__.append(ours)
    yield
