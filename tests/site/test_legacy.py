"""Redirects from the first version of the site's URLs."""

import pytest
from flask.testing import FlaskClient

from tests.conftest import Pusher, bundle_dict


@pytest.mark.parametrize(
    "old, new",
    [
        ("/dashboard?committees=J23", "/?committee=J23"),
        ("/dashboard?committees=j19&search=parking", "/?q=parking&committee=J19"),
        ("/dashboard?chambers=Joint", "/?committee=J"),
        ("/dashboard?committees=J19,J23", "/"),
        ("/dashboard?committees=J19&chambers=House", "/?committee=J19"),
        ("/dashboard?states=Compliant&page=3", "/"),
        ("/dashboard?committees=X1", "/"),
        ("/dashboard", "/"),
        ("/faq", "/methodology"),
        ("/tos", "/terms"),
        ("/login", "/signin"),
        ("/register", "/signup"),
    ],
)
def test_v1_urls_move_permanently(client: FlaskClient, old: str, new: str):
    response = client.get(old)
    assert response.status_code == 301 and response.location == new


def test_a_v1_link_from_the_press_lands_on_its_committee(client: FlaskClient, pusher: Pusher):
    pusher.push({"J19": bundle_dict("J19")})
    response = client.get("/dashboard?committees=J19", follow_redirects=True)
    assert response.status_code == 200
    assert '<link rel="canonical" href="http://localhost/committees/194/J19">' in response.text
