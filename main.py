# Necessary imports
import os
from dotenv import load_dotenv
from sqlalchemy import create_engine, text, Column, String, Integer
from sqlalchemy.orm import DeclarativeBase, Query, sessionmaker
from pydantic import BaseModel, Field, EmailStr, field_validator, ConfigDict, computed_field
from fastapi import Depends, FastAPI, HTTPException, Path, Query
from fastapi.middleware.cors import CORSMiddleware

# load environment variables from .env file
load_dotenv()
DATABASE_URL = os.getenv("DATABASE_URL")

# ---------- Database setup ----------
engine = create_engine(DATABASE_URL)

with engine.connect() as conn:
    version = conn.execute(text("SELECT version()")).scalar()
    print(f"Connected to {version.split(',')[0]}")

SessionLocal = sessionmaker(bind=engine)

# ---------- SQLAlchemy models ----------
class Base(DeclarativeBase):
    pass

class StudentDB(Base):
    __tablename__ = "student_records"
    id     = Column(String, primary_key=True)
    name   = Column(String(50), nullable=False)
    age    = Column(Integer, nullable=False)
    course = Column(String(50), nullable=False)
    marks  = Column(Integer, nullable=False)
    email  = Column(String, unique=True, nullable=False)


Base.metadata.create_all(bind=engine)
print("Table ready...")


# ---------- Pydantic models ----------
def _clean_name(value: str) -> str:
    if not value.replace(" ", "").isalpha():
        raise ValueError("Name must contain only letters and spaces")
    return value.title()


class StudentCreate(BaseModel):
    id: str = Field(..., examples=["S001"])
    name: str = Field(..., min_length=2, max_length=50)
    age: int = Field(..., gt=0, le=100)
    email: EmailStr
    course: str = Field(..., max_length=50)
    marks: int = Field(..., ge=0, le=100)

    @field_validator("name")
    @classmethod
    def check_name(cls, value):
        return _clean_name(value)


class StudentUpdate(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=50)
    age: int | None = Field(None, gt=0, le=100)
    course: str | None = Field(None, max_length=50)
    marks: int | None = Field(None, ge=0, le=100)
    email: EmailStr | None = None

    @field_validator("name")
    @classmethod
    def check_name(cls, value):
        if value is None:
            return value
        return _clean_name(value)


class StudentResponse(StudentCreate):
    model_config = ConfigDict(from_attributes=True)

    @computed_field
    @property
    def grade(self) -> str:
        if self.marks >= 90:
            return "A+"
        elif self.marks >= 80:
            return "A"
        elif self.marks >= 70:
            return "B"
        elif self.marks >= 60:
            return "C"
        else:
            return "F"

# ---------- Dependency ----------
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ---------- App ----------
app = FastAPI(
    title="Student Records API",
    version="1.0.0",
    description="A simple API to manage student records",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Allow all origins
    allow_credentials=True,
    allow_methods=["*"],  # Allow all methods
    allow_headers=["*"],  # Allow all headers
)

# ---------- Routes ----------  
@app.get("/student/{student_id}", response_model=StudentResponse, tags=["GET ROUTE"])
def get_student(
    student_id: str = Path(..., description="The ID of the student to retrieve", examples=["S001"]),
    db=Depends(get_db),
):
    student = db.get(StudentDB, student_id)
    if not student:
        raise HTTPException(status_code=404, detail="Student not found")
    return student

from sqlalchemy.exc import IntegrityError
@app.post("/CreateStudent", response_model=StudentResponse, status_code=201, tags=["POST ROUTE"])
def create_student(student: StudentCreate, db=Depends(get_db)):
    if db.get(StudentDB, student.id):
        raise HTTPException(status_code=400, detail="Student with this ID already exists")
    new_student = StudentDB(**student.model_dump())
    db.add(new_student)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Email {student.email} already exists")
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail="Error occurred while creating student")
    db.refresh(new_student)
    return new_student

@app.put("/UpdateStudent/{student_id}", response_model=StudentResponse, tags=["PUT ROUTE"])
def update_student(
    student_update: StudentUpdate,
    student_id: str = Path(..., description="The ID of the student to update", examples=["S001"]),
    db=Depends(get_db),
):
    student = db.get(StudentDB, student_id)
    if not student:
        raise HTTPException(status_code=404, detail="Student not found")

    changes = student_update.model_dump(exclude_unset=True)
    
    for field, value in changes.items():
        setattr(student, field, value)
    
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Email {student_update.email} already exists")
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail="Error occurred while updating student")
    
    db.refresh(student)
    return student

@app.delete("/DeleteStudent/{student_id}", status_code=204, tags=["DELETE ROUTE"])
def delete_student(
    student_id: str = Path(..., description="The ID of the student to delete", examples=["S001"]),
    db=Depends(get_db),
):
    student = db.get(StudentDB, student_id)
    if not student:
        raise HTTPException(status_code=404, detail="Student not found")
    
    db.delete(student)
    db.commit()
    return {"message": f"Student with ID {student_id} has been deleted successfully."}

from sqlalchemy import func

SORT_FIELDS = ["name", "age", "marks"]
SORT_ORDER = ["asc", "desc"]

@app.get("/students", tags=["GET ROUTE"])
def get_all(
    course : str | None= Query(None, description="show only students in this course", examples=["Python"]),
    sort_by : str | None = Query(None, description="Sort by marks, age or name"),
    order : str = Query("asc", description="asc or desc", examples=["desc"]),
    page : int = Query(1, ge=1, description="Which page you want (start from 1)"),
    limit:int = Query(2, ge=1, le=100 , description= "How many students on one page (1 to 100)"),
    db=Depends(get_db),
):
    if sort_by is not None and sort_by not in SORT_FIELDS:
        raise HTTPException(status_code=400, detail=f"Invalid sort_by '{sort_by}', Choose from {SORT_FIELDS}")

    if order not in SORT_ORDER:
        raise HTTPException(status_code=400, detail=f"Invalid order '{order}', Choose from {SORT_ORDER}")

    query = db.query(StudentDB) #SELECT * FROM student_records

    if course:              #WHERE -> SELECT * FROM student_records WHERE course == "Python";
        query = query.filter(func.lower(StudentDB.course) == course.lower())

    total_students = query.count()

    if sort_by:
        column = getattr(StudentDB, sort_by)    #"marks" -> StudentDB.marks

        if order == "desc":
            query = query.order_by(column.desc())
        else:
            query = query.order_by(column.asc())

    else:
        query = query.order_by(StudentDB.id)    #Fixed Order, so pages never repeat a student

    start = (page-1) * limit #page=2,limit=2 -> start = 2
    students = query.offset(start).limit(limit).all()

    return {
        "page" : page,
        "limit" : limit,
        "total_students": total_students,
        "students" : students
    }
