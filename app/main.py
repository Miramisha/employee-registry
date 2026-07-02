from datetime import date
from pathlib import Path
from uuid import uuid4

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from starlette.templating import Jinja2Templates

from .database import Base, engine, get_db
from .models import Employee

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "static" / "uploads"
MAX_PHOTO_SIZE = 200 * 1024
ALLOWED_IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}

Base.metadata.create_all(bind=engine)

app = FastAPI(title="Реестр сотрудников")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")


def full_name(employee: Employee) -> str:
    return " ".join(part for part in [employee.last_name, employee.first_name, employee.middle_name] if part)


def employee_age(employee: Employee) -> int | None:
    if not employee.birth_date:
        return None
    today = date.today()
    return today.year - employee.birth_date.year - ((today.month, today.day) < (employee.birth_date.month, employee.birth_date.day))


templates.env.filters["full_name"] = full_name
templates.env.filters["age"] = employee_age


def parse_date(value: str | None) -> date | None:
    if not value:
        return None
    return date.fromisoformat(value)


async def save_photo(photo: UploadFile | None) -> str | None:
    if not photo or not photo.filename:
        return None
    if photo.content_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(status_code=400, detail="Разрешены только изображения jpg, png, webp или gif")
    content = await photo.read()
    if len(content) > MAX_PHOTO_SIZE:
        raise HTTPException(status_code=400, detail="Максимальный размер фото — 200 кБ")
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    suffix = ALLOWED_IMAGE_TYPES[photo.content_type]
    filename = f"{uuid4().hex}{suffix}"
    (UPLOAD_DIR / filename).write_bytes(content)
    return f"/static/uploads/{filename}"


@app.get("/")
def registry(
    request: Request,
    q: str = "",
    gender: list[str] | None = None,
    age_from: int | None = None,
    age_to: int | None = None,
    page: int = 1,
    db: Session = Depends(get_db),
):
    stmt = select(Employee).order_by(Employee.id.desc())
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Employee.last_name.ilike(like), Employee.first_name.ilike(like), Employee.middle_name.ilike(like), Employee.phone.ilike(like)))
    if gender:
        stmt = stmt.where(Employee.gender.in_(gender))

    employees = list(db.scalars(stmt))
    if age_from is not None:
        employees = [e for e in employees if employee_age(e) is not None and employee_age(e) >= age_from]
    if age_to is not None:
        employees = [e for e in employees if employee_age(e) is not None and employee_age(e) <= age_to]

    per_page = 10
    total_pages = max(1, (len(employees) + per_page - 1) // per_page)
    page = max(1, min(page, total_pages))
    start = (page - 1) * per_page
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "employees": employees[start:start + per_page],
            "q": q,
            "gender": gender or [],
            "age_from": age_from,
            "age_to": age_to,
            "page": page,
            "total_pages": total_pages,
        },
    )


@app.get("/employees/new")
def new_employee(request: Request):
    return templates.TemplateResponse("form.html", {"request": request, "employee": None, "action": "/employees"})


@app.post("/employees")
async def create_employee(
    last_name: str = Form(...),
    first_name: str = Form(...),
    middle_name: str | None = Form(None),
    birth_date: str | None = Form(None),
    phone: str | None = Form(None),
    gender: str = Form(...),
    photo: UploadFile | None = File(None),
    db: Session = Depends(get_db),
):
    employee = Employee(
        last_name=last_name.strip(), first_name=first_name.strip(), middle_name=(middle_name or "").strip() or None,
        birth_date=parse_date(birth_date), phone=(phone or "").strip() or None, gender=gender,
        photo_path=await save_photo(photo),
    )
    db.add(employee)
    db.commit()
    return RedirectResponse("/", status_code=303)


@app.get("/employees/{employee_id}/edit")
def edit_employee(employee_id: int, request: Request, db: Session = Depends(get_db)):
    employee = db.get(Employee, employee_id)
    if not employee:
        raise HTTPException(status_code=404, detail="Сотрудник не найден")
    return templates.TemplateResponse("form.html", {"request": request, "employee": employee, "action": f"/employees/{employee_id}"})


@app.post("/employees/{employee_id}")
async def update_employee(
    employee_id: int,
    last_name: str = Form(...),
    first_name: str = Form(...),
    middle_name: str | None = Form(None),
    birth_date: str | None = Form(None),
    phone: str | None = Form(None),
    gender: str = Form(...),
    photo: UploadFile | None = File(None),
    db: Session = Depends(get_db),
):
    employee = db.get(Employee, employee_id)
    if not employee:
        raise HTTPException(status_code=404, detail="Сотрудник не найден")
    employee.last_name = last_name.strip()
    employee.first_name = first_name.strip()
    employee.middle_name = (middle_name or "").strip() or None
    employee.birth_date = parse_date(birth_date)
    employee.phone = (phone or "").strip() or None
    employee.gender = gender
    new_photo = await save_photo(photo)
    if new_photo:
        employee.photo_path = new_photo
    db.commit()
    return RedirectResponse("/", status_code=303)


@app.post("/employees/{employee_id}/delete")
def delete_employee(employee_id: int, db: Session = Depends(get_db)):
    employee = db.get(Employee, employee_id)
    if not employee:
        raise HTTPException(status_code=404, detail="Сотрудник не найден")
    db.delete(employee)
    db.commit()
    return RedirectResponse("/", status_code=303)
