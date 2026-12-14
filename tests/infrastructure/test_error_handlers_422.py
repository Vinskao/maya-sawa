"""422 responses keep their status and error code across the Starlette constant rename."""

import warnings

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

from maya_sawa.core.errors import errors
from maya_sawa.core.errors.errors import ErrorCode, register_exception_handlers


class Payload(BaseModel):
    n: int


def _client() -> TestClient:
    app = FastAPI()
    register_exception_handlers(app)

    @app.post("/validate")
    def validate(payload: Payload):
        return {"n": payload.n}

    @app.get("/raise422")
    def raise422():
        raise HTTPException(status_code=422, detail="bad")

    return TestClient(app, raise_server_exceptions=False)


def test_validation_error_returns_422_with_validation_code():
    response = _client().post("/validate", json={"n": "not-a-number"})
    assert response.status_code == 422
    assert response.json()["error_code"] == ErrorCode.VALIDATION_ERROR.code


def test_http_422_maps_to_validation_error_code():
    response = _client().get("/raise422")
    assert response.status_code == 422
    assert response.json()["error_code"] == ErrorCode.VALIDATION_ERROR.code


def test_422_error_codes_keep_their_status():
    assert ErrorCode.VALIDATION_ERROR.http_status == 422
    assert ErrorCode.ARTICLE_ALREADY_EXISTS.http_status == 422


def test_error_handlers_use_no_deprecated_status_constants():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        _client().post("/validate", json={"n": "x"})
        _client().get("/raise422")
    assert not [w for w in caught if "HTTP_422_UNPROCESSABLE_ENTITY" in str(w.message)]
    source = open(errors.__file__, encoding="utf-8").read()
    assert "HTTP_422_UNPROCESSABLE_ENTITY" not in source
