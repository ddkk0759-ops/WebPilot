"""Seeded shopping and events site. No answer keys or task ids are embedded in its pages."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from random import Random

from pydantic import Field

from webpilot.models import Schema

STATIC = Path(__file__).parent / "static"
COLORS = {
    "橙色": "#f37b24",
    "蓝色": "#2366e1",
    "绿色": "#239754",
    "紫色": "#9145d2",
}


class Product(Schema):
    sku: str
    name: str
    category: str
    price: int
    weight: int
    description: str
    icon: str
    stock: int = 8
    swatches: list[str] = Field(default_factory=list)


class Order(Schema):
    number: str
    product: str
    state: str
    date: str
    pickup: str


class World(Schema):
    products: list[Product]
    orders: list[Order]
    coupon: str
    minimum: int
    reduction: int
    colors: dict[str, str]
    delay: int
    dialog: bool

    def product(self, name: str) -> Product:
        return next(p for p in self.products if p.name == name)

    def order(self, number: str) -> Order:
        return next(o for o in self.orders if o.number == number)


def make_world(seed: int) -> World:
    rng = Random(seed)
    swatches = list(COLORS)
    rng.shuffle(swatches)
    # Prices, stock, order and product placement vary independently of the agent.
    items = [
        ("pine", "云杉日行包", "背包", 349, 580, "18 L · 城市与山林", "pack"),
        ("ridge", "砾石徒步包", "背包", 429, 740, "26 L · 轻装远足", "pack"),
        ("mist", "云岫轻量帐篷", "帐篷", 899, 1530, "双人 · 三季防雨", "tent"),
        ("dawn", "晨光露营灯", "照明", 149, 280, "暖光 · 续航 18 h", "lamp"),
        ("peak", "岩脊登山杖", "登山杖", 219, 230, "单支 · 折叠碳纤维", "pole"),
        ("lake", "青湖水壶", "水具", 129, 175, "650 ml · 食品级钛", "bottle"),
        ("fern", "蕨谷越野包", "背包", 269, 420, "12 L · 山径跑", "pack"),
        ("alpine", "高原重装包", "背包", 729, 1210, "48 L · 多日穿越", "pack"),
        ("drift", "流岚旅行包", "背包", 389, 690, "22 L · 通勤旅行", "pack"),
    ]
    products = []
    for sku, name, category, base, weight, desc, icon in items:
        price = base + rng.randrange(-6, 7) * 10 if category == "背包" else base
        products.append(
            Product(
                sku=sku,
                name=name,
                category=category,
                price=price,
                weight=weight + rng.randrange(-10, 11) * 10,
                description=desc,
                icon=icon,
                stock=0 if sku == "fern" else 8,
                swatches=swatches if sku == "mist" else [],
            )
        )
    # Make the minima and weight comparisons unambiguous for every seed.
    for field in ("price", "weight"):
        seen = set()
        for p in products:
            number = getattr(p, field)
            while number in seen:
                number += 1
            setattr(p, field, number)
            seen.add(number)
    rng.shuffle(products)
    orders = [
        Order(
            number=number,
            product=p.name,
            state=state,
            date=f"3 月 {rng.randint(12, 24)} 日",
            pickup=f"{rng.randint(100000, 999999)}",
        )
        for number, p, state in zip(
            ["QY-1042", "QY-2208", "QY-3715"],
            products[:3],
            ["派送中", "运输中", "待取件"],
            strict=True,
        )
    ]
    return World(
        products=products,
        orders=orders,
        coupon=f"HIKE{rng.randint(100, 999)}",
        minimum=400,
        reduction=rng.choice([40, 50, 60]),
        colors=COLORS,
        delay=rng.randint(220, 520),
        dialog=seed % 3 == 1,
    )


@lru_cache(maxsize=8)
def asset(filename: str) -> bytes:
    if filename not in {"index.html", "style.css", "app.js", "illustrations.js"}:
        raise ValueError("未知资源")
    return (STATIC / filename).read_bytes()


def render_page(world: World) -> bytes:
    # Order details are fetched only after lookup, never shipped with the catalog.
    data = world.model_dump_json(exclude={"orders"}).replace("<", r"\u003c")
    return asset("index.html").replace(b"__WORLD_DATA__", data.encode())
