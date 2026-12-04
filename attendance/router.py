import datetime as dt
from typing import Annotated
from urllib.parse import quote, urlsplit
from uuid import UUID

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates

from settings import REPORT_TITLE, TEMPLATES_DIR

from . import exports, repository
from .schemas import ExportForm, WorkDayFilter, WorkDayForm, format_hm, format_time_ar, hours

router = APIRouter()
templates = Jinja2Templates(directory=TEMPLATES_DIR)
templates.env.filters["time_ar"] = format_time_ar
templates.env.filters["hours"] = hours
templates.env.filters["hm"] = format_hm
templates.env.globals["now"] = dt.datetime.now


def back_to_list(request: Request) -> RedirectResponse:
    """Redirect to the page the form was submitted from, keeping the active filters."""
    referer = urlsplit(request.headers.get("referer", ""))
    target = f"{referer.path}?{referer.query}" if referer.path == "/" else str(request.url_for("home"))
    return RedirectResponse(target, status_code=303)


def attachment(buffer, filename: str, media_type: str) -> StreamingResponse:
    return StreamingResponse(
        buffer,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.get("/", response_class=HTMLResponse)
def home(request: Request, filters: Annotated[WorkDayFilter, Query()]):
    workdays = repository.list_workdays(filters)
    total_minutes = sum(wd.work_minutes for wd in workdays)
    return templates.TemplateResponse(
        request,
        "home.html",
        {
            "workdays": workdays,
            "filters": filters,
            "start_date": filters.effective_start_date,
            "drivers": repository.list_driver_names(),
            "report_title": REPORT_TITLE,
            "sum_work_hours": sum(hours(wd.work_hours) for wd in workdays),
            "sum_work_minutes": total_minutes,
            "days_count": len({wd.date.date() for wd in workdays}),
        },
    )


@router.post("/create")
def create_workday(request: Request, form: Annotated[WorkDayForm, Form()]):
    repository.insert(form.to_workday())
    return back_to_list(request)


@router.post("/update/{id}")
def update_workday(request: Request, id: UUID, form: Annotated[WorkDayForm, Form()]):
    if not repository.update(form.to_workday(id)):
        raise HTTPException(status_code=404, detail="Workday not found")
    return back_to_list(request)


@router.post("/delete/{id}")
def delete_workday(request: Request, id: UUID):
    repository.delete(id)
    return back_to_list(request)


@router.post("/export_excel")
def export_excel(form: Annotated[ExportForm, Form()]):
    title = f"{REPORT_TITLE} - {form.title}"
    buffer = exports.build_excel(repository.list_workdays(form), title)
    return attachment(buffer, f"{title}.xlsx", exports.XLSX_MEDIA_TYPE)


@router.post("/export_pdf")
def export_pdf(form: Annotated[ExportForm, Form()]):
    title = f"{REPORT_TITLE} - {form.title}"
    buffer = exports.build_pdf(repository.list_workdays(form), title)
    return attachment(buffer, f"{title}.pdf", "application/pdf")
