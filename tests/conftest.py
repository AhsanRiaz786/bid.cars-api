import pytest

from db import Database
from service import VinService
from tests.helpers import FakeScraper


@pytest.fixture
def database(tmp_path):
    db = Database(str(tmp_path / 'test.db'))
    yield db
    db.close()


@pytest.fixture
def fake_scraper():
    return FakeScraper()


@pytest.fixture
def vin_service(database, fake_scraper):
    return VinService(database, fake_scraper, archiver=None)
