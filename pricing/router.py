import datetime as dt
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError

from templating import templates

from . import repository as repo
from .analysis import build_analysis
from .estimator import FIT_ADJUST, recommend
from .models import EstimateForm, Fit, JobForm, Kind, Pressure

router = APIRouter(prefix="/pricing")


def _context(**extra) -> dict:
    return {"kinds": list(Kind), "pressures": list(Pressure), "fits": list(Fit), "today": dt.date.today(),
            "latest_diesel": repo.latest_diesel(), **extra}


@router.get("", response_class=HTMLResponse)
def jobs_page(request: Request):
    return templates.TemplateResponse(request, "pricing/jobs.html", _context(jobs=repo.jobs(), tab="jobs"))


@router.post("/jobs")
def create_job(form: Annotated[JobForm, Form()]):
    repo.save_job(form)
    return RedirectResponse("/pricing#jobs", status_code=303)


@router.post("/jobs/{id}")
def update_job(id: int, form: Annotated[JobForm, Form()]):
    if not repo.get_job(id):
        raise HTTPException(404, "Job not found")
    repo.save_job(form, id)
    return RedirectResponse("/pricing#jobs", status_code=303)


@router.post("/jobs/{id}/delete")
def delete_job(id: int):
    repo.delete_job(id)
    return RedirectResponse("/pricing#jobs", status_code=303)


@router.get("/estimate", response_class=HTMLResponse)
def estimate_page(request: Request, kind: Annotated[str | None, Query()] = None):
    """With query parameters (kind, distance_km, diesel_price, pressure, date) it also shows the estimate."""
    form, result, error = None, None, None
    if kind:
        try:
            form = EstimateForm.model_validate(dict(request.query_params))
        except ValidationError:
            error = "تحقق من البيانات: المسافة وسعر السولار يجب أن تكون أرقامًا موجبة."
        if form:
            result = recommend(repo.jobs(), form.kind, form.distance_km, form.diesel_price, form.pressure, form.date)
    return templates.TemplateResponse(
        request, "pricing/estimate.html",
        _context(form=form, result=result, error=error, has_jobs=bool(repo.jobs()), fit_adjust=FIT_ADJUST * 100,
                 tab="estimate"),
    )


@router.get("/analysis", response_class=HTMLResponse)
def analysis_page(request: Request):
    return templates.TemplateResponse(request, "pricing/analysis.html",
                                      _context(a=build_analysis(repo.jobs()), fit_adjust=FIT_ADJUST * 100, tab="analysis"))
