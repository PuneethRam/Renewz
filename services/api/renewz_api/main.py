"""FastAPI application. Week 2: health and read-only content endpoints."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException

from renewz_core import PIPELINE_VERSION
from renewz_core.content import Assignment, Framework, load_assignments, load_framework

app = FastAPI(title="Renewz API", version="0.1.0")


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
