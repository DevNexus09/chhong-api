import os

import httpx
import pytest

# Same suite, any target: BASE_URL=https://<app>.up.railway.app pytest
BASE_URL = os.environ.get("BASE_URL", "http://localhost:8000").rstrip("/")


@pytest.fixture(scope="session")
def client():
    with httpx.Client(base_url=BASE_URL, timeout=10) as http:
        yield http
