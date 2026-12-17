"""Run a private, loopback-only invoice review workspace."""

import csv
import os
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from engine import analyze
from ledger import Conflict, decide, load, save
from reports import demo, render, workbook


class Files(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invoice: str = Field(max_length=1600000)
    rates: str = Field(max_length=12000)


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    state: Literal["Pending", "Claim", "Waived"]
    version: int = Field(ge=0)
    note: str = Field(max_length=200, pattern=r"^[^\x00-\x1f]*$")


def create_app(path):
    app = FastAPI(title="Parcel Audit Desk", version="1.0")
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
    )

    @app.middleware("http")
    async def local_only(req: Request, call_next):
        origin = req.headers.get("origin")
        if (
            req.method not in ("GET", "HEAD")
            and origin
            and origin != str(req.base_url).rstrip("/")
        ):
            return JSONResponse({"detail": "Use the local app origin"}, status_code=403)
        if int(req.headers.get("content-length", "0")) > 2200000:
            return JSONResponse({"detail": "File too large"}, status_code=413)
        response = await call_next(req)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.exception_handler(KeyError)
    def missing(req, exc):
        return JSONResponse({"detail": "Audit or line not found"}, status_code=404)

    @app.get("/", response_class=HTMLResponse)
    def home():
        key = save(path, demo())
        return render(load(path, key), True)

    @app.get("/desk/{key}", response_class=HTMLResponse)
    def desk(key: str):
        return render(load(path, key), True)

    @app.post("/audits")
    def upload(files: Files):
        try:
            audit = analyze(files.invoice, files.rates)
        except (ValueError, csv.Error) as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"id": save(path, audit)}

    @app.get("/audits/{key}")
    def details(key: str):
        return load(path, key)

    @app.put("/audits/{key}/lines/{line}")
    def review(key: str, line: str, body: Review):
        try:
            decide(path, key, line, body.version, body.state, body.note)
        except Conflict:
            raise HTTPException(
                409, "This line changed in another tab. Reload before reviewing."
            ) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"version": body.version + 1}

    @app.get("/audits/{key}/download/{kind}")
    def download(key: str, kind: Literal["xlsx", "html"]):
        audit = load(path, key)
        if kind == "xlsx":
            payload = workbook(audit)
            media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        else:
            payload = render(audit)
            media = "text/html"
        return Response(
            payload,
            media_type=media,
            headers={
                "Content-Disposition": f'attachment; filename="audit-{key[:12]}.{kind}"'
            },
        )

    return app


app = create_app(Path(os.getenv("AUDIT_DB", "audits.db")))
