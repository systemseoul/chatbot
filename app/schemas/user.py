from datetime import datetime
from pydantic import BaseModel

class UserBase(BaseModel):
    id: str
    name: str
    contact: str

class UserCreate(UserBase):
    pass

class User(UserBase):
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True # Pydantic v2: orm_mode = True for v1
