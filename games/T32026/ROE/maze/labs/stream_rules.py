"""Reply rules for the API desk's live stream. The running game reloads this file whenever you save your copy of it.

handle(seq, body, notices, state) returns a reply dict, or None when no reply is due, or raises Unknown(reason)
for something these rules do not cover: then edit them. `notices` holds every notice so far (each has
"effective_from"); `state` is rebuilt from the first message whenever you save an edit. These rules cover every
change seen on 28 and 29 Nov 2026: item lists, currencies, coupons, refunds, the version 2 order format, repeated
messages, merchandise tax, cancellations, loyalty points, "every Nth unit free" offers, late orders (placed_seq),
corrections and reconciliation. Numbers (rates, discounts, tax) are read from the notices, never assumed.
"""
import re


class Unknown(Exception):
    """A message these rules cannot answer yet."""


def active(notices, seq):
    return sorted((n for n in notices if int(n.get("effective_from", 0)) <= seq), key=lambda n: int(n.get("effective_from", 0)))


def settings(notices, seq):
    found = {"rates": {"INR": 1.0}, "coupons": {}, "tax": 0, "points": 0, "free": {}}
    for notice in active(notices, seq):
        text = str(notice.get("notice", ""))
        for code, value in re.findall(r"1 ([A-Z]{3})(?: cent| paisa| unit)? = ([\d.]+) paise", text):
            found["rates"][code] = float(value)
        for code, value in re.findall(r"\b([A-Z][A-Z0-9]{2,}) = (\d+)% off", text):
            found["coupons"][code] = int(value)
        for sku, every in re.findall(r'sku "([^"]+)", every (\d+)(?:st|nd|rd|th) unit in a line is free', text):
            found["free"][sku] = int(every)
        tax = re.search(r"Merch lines get (\d+)% tax", text)
        if tax:
            found["tax"] = int(tax[1])
        if "Loyalty points" in text:
            per = re.search(r"total in paise ÷ (\d+)", text)
            found["points"] = int(per[1]) if per else 5000
    return found


def normalise(body):
    if body.get("v") == 2 and isinstance(body.get("order"), dict) and "ref" in body["order"]:
        order = dict(body["order"])
        lines = order.pop("lines", [])
        items = []
        for line in lines:
            items.append({**{k: v for k, v in line.items() if k not in ("price_cents", "count")},
                          "unit_price": line.get("price_cents"), "qty": line.get("count")})
        top = {k: v for k, v in body.items() if k not in ("v", "order")}
        return {**top, **{k: v for k, v in order.items() if k != "ref"}, "id": order["ref"], "items": items}
    return body


def only(mapping, allowed, what):
    extra = sorted(set(mapping) - set(allowed))
    if extra:
        raise Unknown(f"new field in {what}: {', '.join(extra)}")


def purchase(seq, body, rules):
    only(body, {"type", "id", "price", "quantity", "items", "currency", "coupon", "category"}, "a purchase")
    if "items" in body:
        lines = []
        for item in body["items"]:
            only(item, {"unit_price", "qty", "category", "sku"}, "an item")
            every = rules["free"].get(item.get("sku"))
            paid = item["qty"] - item["qty"] // every if every else item["qty"]  # the offer comes before tax and coupon
            lines.append((item["unit_price"] * paid, item.get("category")))
    else:
        lines = [(body["price"] * body["quantity"], body.get("category"))]
    if any(category not in (None, "food", "merch") for _, category in lines):
        raise Unknown("a new item category")
    hundredths = sum(value * (100 + rules["tax"] if category == "merch" else 100) for value, category in lines)
    off = rules["coupons"].get(body.get("coupon"), 0)  # an unknown code gives no discount
    currency = body.get("currency", "INR")
    if currency not in rules["rates"]:
        raise Unknown(f"no exchange rate for {currency}")
    exact = hundredths * (100 - off) * rules["rates"][currency]  # tax, coupon, conversion, then one rounding
    total = int((exact + 5000 + 1e-6) // 10000)
    reply = {"id": body["id"], "total": total}
    if rules["points"]:
        reply["points"] = total // rules["points"]
    return reply


def handle(seq, body, notices, state):
    body = normalise(body)
    if "id" not in body:
        return None  # a notice or a snapshot
    orders, answered = state.setdefault("orders", {}), state.setdefault("answered", {})
    if body["id"] in answered:
        return answered[body["id"]]  # the same message again: the same answer, nothing applied twice
    kind = body.get("type", "purchase")
    if kind == "purchase":
        body = dict(body)
        placed = int(body.pop("placed_seq", seq))  # a late order is priced with the rules of the moment it was placed
        reply = purchase(placed, body, settings(notices, placed))
        orders[body["id"]] = {"total": reply["total"], "refunded": 0, "cancelled": False, "placed": placed,
                              "coupon": body.get("coupon"), "currency": body.get("currency", "INR")}
    elif kind == "correction":
        only(body, {"type", "id", "order_id", "lines"}, "a correction")
        order = orders.get(body["order_id"])
        if order is None:
            reply = {"id": body["id"], "error": "UNKNOWN_ORDER"}
        elif order["cancelled"]:
            reply = {"id": body["id"], "error": "ORDER_CANCELLED"}
        else:
            lines = [{**{k: v for k, v in line.items() if k not in ("price_cents", "count")},
                      "unit_price": line.get("unit_price", line.get("price_cents")), "qty": line.get("qty", line.get("count"))}
                     for line in body["lines"]]
            redo = {"id": body["order_id"], "items": lines, "currency": order["currency"], "coupon": order["coupon"]}
            order["total"] = purchase(order["placed"], redo, settings(notices, order["placed"]))["total"]
            reply = {"id": body["id"], "order_id": body["order_id"], "total": order["total"], "remaining": order["total"] - order["refunded"]}
    elif kind == "reconcile":
        only(body, {"type", "id"}, "a reconciliation")
        reply = {"id": body["id"], "orders": len(orders),
                 "open": sum(o["total"] - o["refunded"] for o in orders.values() if not o["cancelled"])}
    elif kind == "refund":
        only(body, {"type", "id", "order_id", "amount", "currency"}, "a refund")
        if body.get("currency", "INR") != "INR":
            raise Unknown("a refund in another currency")
        order = orders.get(body["order_id"])
        if order is None:
            reply = {"id": body["id"], "error": "UNKNOWN_ORDER"}
        elif order["cancelled"]:
            reply = {"id": body["id"], "error": "ORDER_CANCELLED"}
        elif body["amount"] > order["total"] - order["refunded"]:
            reply = {"id": body["id"], "error": "REFUND_TOO_LARGE"}
        else:
            order["refunded"] += body["amount"]
            reply = {"id": body["id"], "order_id": body["order_id"], "refunded": order["refunded"], "remaining": order["total"] - order["refunded"]}
    elif kind == "cancel":
        only(body, {"type", "id", "order_id"}, "a cancellation")
        order = orders.get(body["order_id"])
        if order is None:
            reply = {"id": body["id"], "error": "UNKNOWN_ORDER"}
        elif order["cancelled"]:
            reply = {"id": body["id"], "error": "ORDER_CANCELLED"}
        else:
            reply = {"id": body["id"], "order_id": body["order_id"], "status": "cancelled", "refund": order["total"] - order["refunded"]}
            order["cancelled"], order["refunded"] = True, order["total"]
    else:
        raise Unknown(f"a new message type: {kind}")
    answered[body["id"]] = reply
    return reply
