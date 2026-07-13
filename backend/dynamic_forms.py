from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator


class FormOption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str = Field(min_length=1, max_length=128)
    label: str = Field(min_length=1, max_length=256)


class FormField(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
    type: Literal["text", "textarea", "number", "select", "checkbox", "date", "file"]
    label: str = Field(min_length=1, max_length=256)
    required: bool = False
    options: list[FormOption] = Field(default_factory=list, max_length=100)
    min_length: int | None = Field(default=None, ge=0, le=100_000)
    max_length: int | None = Field(default=None, ge=1, le=100_000)
    min: float | None = None
    max: float | None = None

    @model_validator(mode="after")
    def validate_constraints(self) -> "FormField":
        if self.type == "select" and not self.options:
            raise ValueError("select должен содержать options")
        if self.type != "select" and self.options:
            raise ValueError("options допустимы только для select")
        if self.min_length is not None and self.max_length is not None and self.min_length > self.max_length:
            raise ValueError("min_length не может быть больше max_length")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("min не может быть больше max")
        return self


class FormSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fields: list[FormField] = Field(default_factory=list, max_length=100)

    @field_validator("fields")
    @classmethod
    def unique_names(cls, fields: list[FormField]) -> list[FormField]:
        names = [field.name for field in fields]
        if len(names) != len(set(names)):
            raise ValueError("Имена полей формы должны быть уникальны")
        return fields


def validate_form_schema(value: dict[str, Any] | None) -> dict[str, Any]:
    try:
        return FormSchema.model_validate(value or {"fields": []}).model_dump(exclude_none=True)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail={"message": "Некорректная схема формы", "errors": exc.errors()}) from exc


def validate_form_data(schema_value: dict[str, Any] | None, data: dict[str, Any] | None) -> dict[str, Any]:
    schema = FormSchema.model_validate(schema_value or {"fields": []})
    values = data or {}
    allowed = {field.name for field in schema.fields}
    unknown = set(values) - allowed
    if unknown:
        raise HTTPException(status_code=422, detail=f"Неизвестные поля формы: {', '.join(sorted(unknown))}")

    result: dict[str, Any] = {}
    for field in schema.fields:
        value = values.get(field.name)
        empty = value is None or value == ""
        if field.required and empty:
            raise HTTPException(status_code=422, detail=f"Поле «{field.label}» обязательно")
        if empty:
            if field.name in values:
                result[field.name] = value
            continue
        if field.type in {"text", "textarea", "file", "select", "date"} and not isinstance(value, str):
            raise HTTPException(status_code=422, detail=f"Поле «{field.label}» должно быть строкой")
        if field.type in {"text", "textarea", "file"}:
            if field.min_length is not None and len(value) < field.min_length:
                raise HTTPException(status_code=422, detail=f"Поле «{field.label}» слишком короткое")
            if field.max_length is not None and len(value) > field.max_length:
                raise HTTPException(status_code=422, detail=f"Поле «{field.label}» слишком длинное")
        elif field.type == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise HTTPException(status_code=422, detail=f"Поле «{field.label}» должно быть числом")
            if field.min is not None and value < field.min:
                raise HTTPException(status_code=422, detail=f"Поле «{field.label}» меньше допустимого")
            if field.max is not None and value > field.max:
                raise HTTPException(status_code=422, detail=f"Поле «{field.label}» больше допустимого")
        elif field.type == "checkbox" and not isinstance(value, bool):
            raise HTTPException(status_code=422, detail=f"Поле «{field.label}» должно быть boolean")
        elif field.type == "select" and value not in {option.value for option in field.options}:
            raise HTTPException(status_code=422, detail=f"Недопустимое значение поля «{field.label}»")
        elif field.type == "date":
            try:
                date.fromisoformat(value)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=f"Поле «{field.label}» должно быть датой YYYY-MM-DD") from exc
        result[field.name] = value
    return result
