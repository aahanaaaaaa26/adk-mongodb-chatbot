"""Pydantic v2 validation schemas and domain rules for MongoDB collections."""

from __future__ import annotations

import re
from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Strict identifier & email patterns
SKU_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9_-]{1,31}$")
CUSTOMER_ID_PATTERN = re.compile(r"^CUST-\d{3,8}$")
ORDER_ID_PATTERN = re.compile(r"^ORD-\d{4,10}$")
EMAIL_PATTERN = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
PHONE_PATTERN = re.compile(r"^\+?[0-9\-\s()]{7,20}$")


class ProductStatus(str, Enum):
    ACTIVE = "active"
    OUT_OF_STOCK = "out_of_stock"
    DISCONTINUED = "discontinued"


class CustomerTier(str, Enum):
    STANDARD = "standard"
    SILVER = "silver"
    GOLD = "gold"
    PLATINUM = "platinum"


class OrderStatus(str, Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


# Explicit state machine preventing invalid order transitions
ALLOWED_ORDER_TRANSITIONS: dict[OrderStatus, set[OrderStatus]] = {
    OrderStatus.PENDING: {OrderStatus.PROCESSING, OrderStatus.CANCELLED},
    OrderStatus.PROCESSING: {OrderStatus.SHIPPED, OrderStatus.CANCELLED},
    OrderStatus.SHIPPED: {OrderStatus.DELIVERED},
    OrderStatus.DELIVERED: set(),
    OrderStatus.CANCELLED: set(),
}

# Collections explicitly allowed for agent interaction
READABLE_COLLECTIONS: frozenset[str] = frozenset({"products", "customers", "orders", "audit_logs"})
WRITABLE_COLLECTIONS: frozenset[str] = frozenset({"products", "customers", "orders"})


class ProductCreate(BaseModel):
    """Schema for inserting a new product record."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    sku: str = Field(..., min_length=2, max_length=32, description="Unique uppercase SKU code")
    name: str = Field(..., min_length=2, max_length=120)
    category: str = Field(..., min_length=2, max_length=60)
    price: float = Field(..., gt=0, le=1_000_000)
    stock: int = Field(..., ge=0, le=1_000_000)
    description: str = Field(default="", max_length=500)
    tags: list[str] = Field(default_factory=list, max_length=15)
    status: ProductStatus = Field(default=ProductStatus.ACTIVE)

    @field_validator("sku")
    @classmethod
    def normalize_sku(cls, value: str) -> str:
        normalized = value.strip().upper()
        if not SKU_PATTERN.match(normalized):
            raise ValueError("SKU must be 2-32 chars using A-Z, 0-9, '-' or '_' (e.g. 'ELEC-101').")
        return normalized

    @field_validator("price")
    @classmethod
    def round_price(cls, value: float) -> float:
        return round(float(value), 2)

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, values: list[str]) -> list[str]:
        cleaned = []
        seen = set()
        for item in values:
            tag = item.strip().lower()
            if tag and len(tag) <= 30 and tag not in seen:
                cleaned.append(tag)
                seen.add(tag)
        return cleaned

    @model_validator(mode="after")
    def sync_status_with_stock(self) -> "ProductCreate":
        if self.stock == 0 and self.status == ProductStatus.ACTIVE:
            self.status = ProductStatus.OUT_OF_STOCK
        return self


class ProductUpdate(BaseModel):
    """Allow-listed patch schema for updating an existing product."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    category: Optional[str] = Field(default=None, min_length=2, max_length=60)
    price: Optional[float] = Field(default=None, gt=0, le=1_000_000)
    stock: Optional[int] = Field(default=None, ge=0, le=1_000_000)
    description: Optional[str] = Field(default=None, max_length=500)
    tags: Optional[list[str]] = Field(default=None, max_length=15)
    status: Optional[ProductStatus] = Field(default=None)

    @field_validator("price")
    @classmethod
    def round_price(cls, value: Optional[float]) -> Optional[float]:
        return round(float(value), 2) if value is not None else None

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, values: Optional[list[str]]) -> Optional[list[str]]:
        if values is None:
            return None
        cleaned = []
        seen = set()
        for item in values:
            tag = item.strip().lower()
            if tag and len(tag) <= 30 and tag not in seen:
                cleaned.append(tag)
                seen.add(tag)
        return cleaned

    @model_validator(mode="after")
    def require_at_least_one_field(self) -> "ProductUpdate":
        if not self.model_dump(exclude_none=True):
            raise ValueError("Provide at least one field to update.")
        return self


class CustomerCreate(BaseModel):
    """Schema for inserting a new customer record."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    customer_id: Optional[str] = Field(
        default=None,
        description="Optional unique ID (e.g. CUST-1005). Auto-generated if omitted.",
    )
    name: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., max_length=160)
    phone: str = Field(default="", max_length=20)
    city: str = Field(..., min_length=2, max_length=80)
    tier: CustomerTier = Field(default=CustomerTier.STANDARD)

    @field_validator("customer_id")
    @classmethod
    def normalize_customer_id(cls, value: Optional[str]) -> Optional[str]:
        if value is None or not value.strip():
            return None
        normalized = value.strip().upper()
        if not CUSTOMER_ID_PATTERN.match(normalized):
            raise ValueError("customer_id must match format 'CUST-1001'.")
        return normalized

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not EMAIL_PATTERN.match(normalized):
            raise ValueError("Invalid email address format.")
        return normalized

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        if not value:
            return ""
        if not PHONE_PATTERN.match(value):
            raise ValueError("Phone number must contain 7-20 valid digits/symbols.")
        return value


class CustomerUpdate(BaseModel):
    """Allow-listed patch schema for updating an existing customer."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    email: Optional[str] = Field(default=None, max_length=160)
    phone: Optional[str] = Field(default=None, max_length=20)
    city: Optional[str] = Field(default=None, min_length=2, max_length=80)
    tier: Optional[CustomerTier] = Field(default=None)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        normalized = value.strip().lower()
        if not EMAIL_PATTERN.match(normalized):
            raise ValueError("Invalid email address format.")
        return normalized

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: Optional[str]) -> Optional[str]:
        if value is None or value == "":
            return value
        if not PHONE_PATTERN.match(value):
            raise ValueError("Phone number must contain 7-20 valid digits/symbols.")
        return value

    @model_validator(mode="after")
    def require_at_least_one_field(self) -> "CustomerUpdate":
        if not self.model_dump(exclude_none=True):
            raise ValueError("Provide at least one field to update.")
        return self


class OrderItemRequest(BaseModel):
    """Line item requested during order creation (price always fetched from DB)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    sku: str = Field(..., min_length=2, max_length=32)
    quantity: int = Field(..., ge=1, le=10_000)

    @field_validator("sku")
    @classmethod
    def normalize_sku(cls, value: str) -> str:
        normalized = value.strip().upper()
        if not SKU_PATTERN.match(normalized):
            raise ValueError(f"Invalid SKU format: '{value}'.")
        return normalized


class OrderCreate(BaseModel):
    """Schema for creating a new order."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    order_id: Optional[str] = Field(default=None, description="Auto-generated if omitted.")
    customer_id: str = Field(..., min_length=4, max_length=20)
    items: list[OrderItemRequest] = Field(..., min_length=1, max_length=25)
    shipping_address: str = Field(..., min_length=5, max_length=250)
    notes: str = Field(default="", max_length=400)

    @field_validator("order_id")
    @classmethod
    def normalize_order_id(cls, value: Optional[str]) -> Optional[str]:
        if value is None or not value.strip():
            return None
        normalized = value.strip().upper()
        if not ORDER_ID_PATTERN.match(normalized):
            raise ValueError("order_id must match format 'ORD-5001'.")
        return normalized

    @field_validator("customer_id")
    @classmethod
    def normalize_customer_id(cls, value: str) -> str:
        normalized = value.strip().upper()
        if not CUSTOMER_ID_PATTERN.match(normalized):
            raise ValueError("customer_id must match format 'CUST-1001'.")
        return normalized


class OrderUpdate(BaseModel):
    """Allow-listed patch schema for updating an existing order."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    status: Optional[OrderStatus] = Field(default=None)
    shipping_address: Optional[str] = Field(default=None, min_length=5, max_length=250)
    notes: Optional[str] = Field(default=None, max_length=400)

    @model_validator(mode="after")
    def require_at_least_one_field(self) -> "OrderUpdate":
        if not self.model_dump(exclude_none=True):
            raise ValueError("Provide at least one field to update.")
        return self
