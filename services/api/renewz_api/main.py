"""FastAPI application: health, content, auth, employer roles, candidate portal and evaluations."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from renewz_api import (
    routes_auth,
    routes_candidate,
    routes_evaluations,
    routes_outcomes,
    routes_review,
    routes_roles,
)
from renewz_core import PIPELINE_VERSION
from renewz_core.content import Assignment, Framework, load_assignments, load_framework
from renewz_core.errors import DomainError
from renewz_core.settings import get_settings

app = FastAPI(title="Renewz API", version="0.4.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_settings().web_base_url.rstrip("/")],
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["Authorization", "Content-Type"],
)
app.include_router(routes_auth.router)
app.include_router(routes_roles.router)
app.include_router(routes_candidate.router)
app.include_router(routes_evaluations.router)
app.include_router(routes_review.router)
app.include_router(routes_outcomes.router)


@app.exception_handler(DomainError)
def _domain_error(_request: Request, exc: DomainError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "pipeline_version": PIPELINE_VERSION}


@app.get("/framework/{version}", response_model=Framework)
def get_framework(version: str) -> Framework:
    try:
        return load_framework(version)
    except FileNotFoundError:
        raise HTTPException(404, f"framework {version} not found") from None


@app.get("/assignments")
def list_assignments(role_key: str | None = None) -> list[dict]:
    return [
        {
            "code": a.code,
            "version": a.version,
            "role_key": a.role_key,
            "title": a.title,
            "time_box_minutes": a.time_box_minutes,
            "primary_signals": a.primary_signals,
        }
        for a in load_assignments()
        if role_key is None or a.role_key == role_key
    ]


@app.get("/assignments/{code}/{version}", response_model=Assignment)
def get_assignment(code: str, version: str) -> Assignment:
    for a in load_assignments():
        if a.code == code and a.version == version:
            return a
    raise HTTPException(404, f"assignment {code}@{version} not found")
