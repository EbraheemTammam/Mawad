import datetime as dt
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse

from templating import templates

from . import dashboard as dash
from . import exports
from . import repository as repo
from .accounting import PeriodReport, build_report
from .models import (
    WEEKDAYS_AR,
    CompanyForm,
    OwnerForm,
    PartnerForm,
    Period,
    PeriodForm,
    PeriodSettingsForm,
    TransactionForm,
    TripForm,
    TruckForm,
    TxnKind,
)

router = APIRouter(prefix="/transport")


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def require_period(id: int) -> Period:
    period = repo.get_period(id)
    if not period:
        raise HTTPException(404, "Period not found")
    return period


def build(period: Period) -> PeriodReport:
    history = []
    for p in repo.periods(period.company_id):
        history.append((p, repo.trips(p.id), repo.transactions(p.id), repo.period_shares(p.id)))
        if p.id == period.id:
            break
    return build_report(period, history, {t.id: t for t in repo.trucks()}, {p.id: p for p in repo.partners()},
                        {o.id: o for o in repo.owners()})


def current_company_id(request: Request) -> int | None:
    companies = repo.companies(active_only=True) or repo.companies()
    if not companies:
        return None
    wanted = request.query_params.get("company") or request.cookies.get("company")
    ids = [c.id for c in companies]
    return int(wanted) if wanted and wanted.isdigit() and int(wanted) in ids else ids[0]


# --------------------------------------------------------------------------- pages


@router.get("", response_class=HTMLResponse)
def index(request: Request):
    company_id = current_company_id(request)
    if company_id is None:
        return redirect(str(request.url_for("transport_settings")) + "#companies")
    periods = repo.periods(company_id)
    if periods:
        response = redirect(str(request.url_for("period_page", id=periods[-1].id)))
    else:
        company = next(c for c in repo.companies() if c.id == company_id)
        response = templates.TemplateResponse(
            request, "transport/empty.html", {"company": company, "companies": repo.companies(), **_form_data()}
        )
    response.set_cookie("company", str(company_id), max_age=10 * 365 * 86400)
    return response


def _form_data() -> dict:
    return {
        "trucks": repo.trucks(),
        "owners": repo.owners(),
        "partners": repo.partners(),
        "kinds": list(TxnKind),
        "today": dt.date.today(),
    }


@router.get("/periods/{id}", response_class=HTMLResponse)
def period_page(request: Request, id: int):
    period = require_period(id)
    periods = repo.periods(period.company_id)
    index = next(i for i, p in enumerate(periods) if p.id == id)
    company = next(c for c in repo.companies() if c.id == period.company_id)
    trips = repo.trips(id)
    response = templates.TemplateResponse(
        request,
        "transport/period.html",
        {
            "report": build(period),
            "company": company,
            "companies": repo.companies(),
            "periods": periods,
            "prev": periods[index - 1] if index > 0 else None,
            "next": periods[index + 1] if index + 1 < len(periods) else None,
            "trips": trips,
            "trips_by_day": _group_by_day(trips),
            "txns": repo.transactions(id),
            "shares": repo.period_shares(id),
            "truck_map": {t.id: t for t in repo.trucks()},
            "owner_map": {o.id: o for o in repo.owners()},
            "partner_map": {p.id: p for p in repo.partners()},
            **_form_data(),
        },
    )
    response.set_cookie("company", str(period.company_id), max_age=10 * 365 * 86400)
    return response


def _group_by_day(trips):
    days: dict[dt.date, list] = {}
    for trip in trips:
        days.setdefault(trip.date, []).append(trip)
    return [(day, WEEKDAYS_AR[day.weekday()], rows) for day, rows in days.items()]


@router.get("/periods", response_class=HTMLResponse)
def periods_page(request: Request):
    company_id = current_company_id(request)
    if company_id is None:
        return redirect(str(request.url_for("transport_settings")) + "#companies")
    periods = repo.periods(company_id)
    reports = [build(p) for p in periods]  # small data set; simple beats clever here
    return templates.TemplateResponse(
        request,
        "transport/periods.html",
        {"reports": list(reversed(reports)), "company_id": company_id, "companies": repo.companies()},
    )


def all_reports(company_id: int) -> list[PeriodReport]:
    """Every period of a company, oldest first, with the database read once."""
    periods = repo.periods(company_id)
    history = [(p, repo.trips(p.id), repo.transactions(p.id), repo.period_shares(p.id)) for p in periods]
    trucks = {t.id: t for t in repo.trucks()}
    partners = {p.id: p for p in repo.partners()}
    owners = {o.id: o for o in repo.owners()}
    return [build_report(p, history[: i + 1], trucks, partners, owners) for i, p in enumerate(periods)]


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard_page(request: Request, range: str = "all"):
    company_id = current_company_id(request)
    if company_id is None:
        return redirect(str(request.url_for("transport_settings")) + "#companies")
    range_key = range if range in dash.RANGES else "all"
    company = next(c for c in repo.companies() if c.id == company_id)
    data = dash.build_dashboard(all_reports(company_id), range_key, repo.trucks(), repo.owners(),
                                lambda id: str(request.url_for("period_page", id=id)))
    response = templates.TemplateResponse(
        request,
        "transport/dashboard.html",
        {"dash": data, "company": company, "companies": repo.companies(), "range_key": range_key,
         "ranges": dash.RANGE_LABELS},
    )
    response.set_cookie("company", str(company_id), max_age=10 * 365 * 86400)
    return response


@router.get("/settings", response_class=HTMLResponse)
def transport_settings(request: Request):
    return templates.TemplateResponse(
        request,
        "transport/settings.html",
        {
            "companies": repo.companies(),
            "company_usage": repo.company_usage(),
            "owners": repo.owners(),
            "owner_usage": repo.owner_usage(),
            "trucks": repo.trucks(),
            "partners": repo.partners(),
            "settings": repo.get_settings(),
            "weekdays": WEEKDAYS_AR,
            "log": repo.config_log(),
        },
    )


# --------------------------------------------------------------------------- trips & transactions


def _back(request: Request, period_id: int, anchor: str) -> RedirectResponse:
    return redirect(f"{request.url_for('period_page', id=period_id)}#{anchor}")


@router.post("/companies/{company_id}/trips")
def create_trip(request: Request, company_id: int, form: Annotated[TripForm, Form()]):
    return _back(request, _save_trip(company_id, form), "trips")


@router.post("/companies/{company_id}/trips/{id}")
def update_trip(request: Request, company_id: int, id: int, form: Annotated[TripForm, Form()]):
    return _back(request, _save_trip(company_id, form, id), "trips")


def _save_trip(company_id: int, form: TripForm, id: int | None = None) -> int:
    try:
        return repo.save_trip(company_id, form, id)
    except repo.MissingDistance as exc:  # the form requires it; this guards direct posts
        raise HTTPException(422, str(exc)) from exc


@router.post("/periods/{period_id}/trips/{id}/delete")
def delete_trip(request: Request, period_id: int, id: int):
    repo.delete_row("trips", id)
    return _back(request, period_id, "trips")


@router.post("/companies/{company_id}/transactions")
def create_transaction(request: Request, company_id: int, form: Annotated[TransactionForm, Form()]):
    return _back(request, repo.save_transaction(company_id, form), "money")


@router.post("/companies/{company_id}/transactions/{id}")
def update_transaction(request: Request, company_id: int, id: int, form: Annotated[TransactionForm, Form()]):
    return _back(request, repo.save_transaction(company_id, form, id), "money")


@router.post("/periods/{period_id}/transactions/{id}/delete")
def delete_transaction(request: Request, period_id: int, id: int):
    repo.delete_row("transactions", id)
    return _back(request, period_id, "money")


# --------------------------------------------------------------------------- periods


@router.post("/companies/{company_id}/periods")
def create_period(request: Request, company_id: int, form: Annotated[PeriodForm, Form()]):
    return redirect(str(request.url_for("period_page", id=repo.create_period(company_id, form))))


@router.post("/periods/{id}")
async def update_period(request: Request, id: int, form: Annotated[PeriodForm, Form()]):
    require_period(id)
    data = await request.form()
    def by_partner(prefix: str) -> dict[int, float]:
        return {int(k.removeprefix(prefix)): float(v or 0) for k, v in data.items() if k.startswith(prefix)}

    repo.update_period(id, form, by_partner("share_"), by_partner("opening_p"))
    return redirect(str(request.url_for("period_page", id=id)))


@router.post("/periods/{id}/delete")
def delete_period(request: Request, id: int):
    if not repo.delete_period(id):
        raise HTTPException(400, "Only empty periods can be deleted.")
    return redirect(str(request.url_for("periods_page")))


@router.get("/periods/{id}/export")
def export_period(id: int):
    period = require_period(id)
    company = next(c for c in repo.companies() if c.id == period.company_id)
    report = build(period)
    buffer = exports.period_workbook(report, company, repo.trips(id), repo.transactions(id),
                                     {t.id: t for t in repo.trucks()}, {p.id: p for p in repo.partners()},
                                     {o.id: o for o in repo.owners()})
    filename = f"{company.name} - {period.name} ({period.start_date} - {period.end_date}).xlsx"
    return StreamingResponse(
        buffer,
        media_type=exports.XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


# --------------------------------------------------------------------------- settings


def _settings_redirect(request: Request, anchor: str) -> RedirectResponse:
    return redirect(f"{request.url_for('transport_settings')}#{anchor}")


@router.post("/settings/companies")
@router.post("/settings/companies/{id}")
def save_company(request: Request, form: Annotated[CompanyForm, Form()], id: int | None = None,
                 recalc_from: Annotated[str, Form()] = ""):
    repo.save_master("companies", form, id)
    if id is not None and recalc_from:
        repo.reprice_distance_trips(id, dt.date.fromisoformat(recalc_from))
    return _settings_redirect(request, "companies")


@router.post("/settings/companies/{id}/delete")
def delete_company(request: Request, id: int):
    repo.delete_company(id)
    response = _settings_redirect(request, "companies")
    if request.cookies.get("company") == str(id):
        response.delete_cookie("company")
    return response


@router.post("/settings/owners")
@router.post("/settings/owners/{id}")
def save_owner(request: Request, form: Annotated[OwnerForm, Form()], id: int | None = None):
    repo.save_master("owners", form, id)
    return _settings_redirect(request, "owners")


@router.post("/settings/owners/{id}/delete")
def delete_owner(request: Request, id: int):
    if not repo.delete_owner(id):
        raise HTTPException(400, "Only owners without trucks, trips or payments can be deleted; merge them instead.")
    return _settings_redirect(request, "owners")


@router.post("/settings/owners/{id}/merge")
def merge_owner(request: Request, id: int, target_id: Annotated[int, Form()]):
    repo.merge_owner(id, target_id)
    return _settings_redirect(request, "owners")


@router.post("/settings/trucks")
@router.post("/settings/trucks/{id}")
def save_truck(request: Request, form: Annotated[TruckForm, Form()], id: int | None = None):
    repo.save_master("trucks", form, id)
    return _settings_redirect(request, "trucks")


@router.post("/settings/partners")
@router.post("/settings/partners/{id}")
def save_partner(request: Request, form: Annotated[PartnerForm, Form()], id: int | None = None):
    repo.save_master("partners", form, id)
    return _settings_redirect(request, "partners")


@router.post("/settings/periods")
def save_period_settings(request: Request, form: Annotated[PeriodSettingsForm, Form()]):
    repo.save_settings({k: str(v) for k, v in form.model_dump().items()})
    return _settings_redirect(request, "periods")
