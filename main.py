import json
from pathlib import Path

from fastmcp import FastMCP
from dotenv import load_dotenv
from pymongo import MongoClient, DESCENDING
from datetime import datetime, date as date_type
from typing import Optional
import os
from bson import ObjectId

# =============DATABASE ============

load_dotenv()

MONGO_URI = os.getenv("MONGODB_URI")
if not MONGO_URI:
    raise RuntimeError("MONGODB_URI not set. Add it to your .env file.")

mongo_client = MongoClient(MONGO_URI)
db = mongo_client["expense_tracker"]
expenses = db["expenses"]

ROOT_DIR = Path(__file__).resolve().parent
CATEGORIES_PATH = ROOT_DIR / "categories.json"

with open(CATEGORIES_PATH, "r", encoding="utf-8") as f:
    _CATEGORY_DATA = json.load(f)["categories"]

 
CATEGORY_NAMES = [c["name"] for c in _CATEGORY_DATA]
CATEGORY_MAP = {c["name"]: c["subcategories"] for c in _CATEGORY_DATA}

#============ MCP SERVER ==============

mcp = FastMCP(
        name="Expense Tracker",
        instructions=(
            "This server tracks personal expenses across a fixed set of "
            f"{len(CATEGORY_NAMES)} categories, each with its own subcategories. "
            "Call list_categories first if you are unsure which category or "
            "subcategory to use — do not guess or invent new ones."
        ),
    )

 # ==== HELPER FUNCTION ==========

def _validate_category(category: str, subcategory: str) -> Optional[str]:
    """Returns an error message string if invalid, otherwise None."""
    if category not in CATEGORY_NAMES:
        return (
            f"'{category}' is not a valid category. "
            f"Valid categories: {CATEGORY_NAMES}"
        )
    if subcategory not in CATEGORY_MAP[category]:
        return (
            f"'{subcategory}' is not valid under '{category}'. "
            f"Valid subcategories: {CATEGORY_MAP[category]}"
        )
    return None

def _serialize(doc: dict) -> dict:
    """Convert a MongoDB document into a JSON-serializable dict."""
    doc = dict(doc)
    doc["expense_id"] = str(doc.pop("_id"))
    if isinstance(doc.get("date"), (datetime, date_type)):
        doc["date"] = doc["date"].isoformat()
    return doc

def _parse_date(date_str: Optional[str]) -> datetime:
    """Parse an ISO date string (YYYY-MM-DD), default to today."""
    if not date_str:
        return datetime.combine(date_type.today(), datetime.min.time())
    return datetime.strptime(date_str, "%Y-%m-%d")

#========= TOOLS ========================

@mcp.tool()
def list_categories() -> dict:
    """
    Returns all valid expense categories and their subcategories.
    Call this first if unsure which category/subcategory to use for
    add_expense or update_expense.
    """
    return CATEGORY_MAP

@mcp.tool()
def add_expense(amount: float, category: str, subcategory: str, date: Optional[str] = None, note: Optional[str] = None,) -> dict:
    """
    Add a new expense.
 
    Args:
        amount: Expense amount (positive number).
        category: Must be one of the predefined categories (see list_categories).
        subcategory: Must belong to the given category (see list_categories).
        date: Date in YYYY-MM-DD format. Defaults to today.
        note: Optional free-text note about the expense.
    """
    if amount <= 0:
        return {"error": "amount must be greater than 0."}
 
    doc = {
        "amount": amount,
        "category": category.strip(),
        "subcategory": subcategory.strip(),
        "date": _parse_date(date),
        "note": note,
        "created_at": datetime.utcnow(),
    }
    result = expenses.insert_one(doc)
    doc["_id"] = result.inserted_id
    return _serialize(doc)
    
@mcp.tool()
def update_expense(
    expense_id: str,
    amount: Optional[float] = None,
    category: Optional[str] = None,
    subcategory: Optional[str] = None,
    date: Optional[str] = None,
    note: Optional[str] = None,
) -> dict:
    """
    Update fields of an existing expense. Only provided fields are changed.
    Use list_expenses first to find the expense_id if unknown.
    """
    try:
        obj_id = ObjectId(expense_id.strip())
    except Exception:
        return {"error": f"'{expense_id}' is not a valid expense_id."}
 
    existing = expenses.find_one({"_id": obj_id})
    if not existing:
        return {"error": f"No expense found with id '{expense_id.strip()}'."}
 
    # Validate category/subcategory combo using whichever values will apply
    final_category = category or existing["category"]
    final_subcategory = subcategory or existing["subcategory"]
    error = _validate_category(final_category, final_subcategory)
    if error:
        return {"error": error}
 
    updates = {}
    if amount is not None:
        updates["amount"] = amount
    if category is not None:
        updates["category"] = category
    if subcategory is not None:
        updates["subcategory"] = subcategory
    if date is not None:
        updates["date"] = _parse_date(date)
    if note is not None:
        updates["note"] = note
 
    if not updates:
        return {"error": "No fields provided to update."}
 
    expenses.update_one({"_id": obj_id}, {"$set": updates})
    updated = expenses.find_one({"_id": obj_id})
    return _serialize(updated)
 
 
@mcp.tool()
def delete_expense(expense_id: str) -> dict:
    """
    Delete an expense by its ID.
    Use list_expenses first to find the expense_id if unknown.
    """
    try:
        obj_id = ObjectId(expense_id.strip())
    except Exception:
        return {"error": f"'{expense_id}' is not a valid expense_id."}
 
    result = expenses.delete_one({"_id": obj_id})
    if result.deleted_count == 0:
        return {"error": f"No expense found with id '{expense_id}'."}
    return {"status": "deleted", "expense_id": expense_id.strip()}
 
 
@mcp.tool()
def list_expenses(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    category: Optional[str] = None,
    limit: int = 20,
) -> dict:
    """
    List expenses, optionally filtered by date range and/or category.
    Defaults to the last 30 days if no dates are given.
    Results are capped at 'limit' (default 20) most recent expenses.
    """
    query = {}
 
    if start_date or end_date:
        date_filter = {}
        if start_date:
            date_filter["$gte"] = _parse_date(start_date)
        if end_date:
            date_filter["$lte"] = _parse_date(end_date)
        query["date"] = date_filter
 
    if category:
        if category not in CATEGORY_NAMES:
            return {"error": f"'{category}' is not a valid category. Valid categories: {CATEGORY_NAMES}"}
        query["category"] = category
 
    limit = min(max(limit, 1), 100)  # clamp between 1 and 100
 
    cursor = expenses.find(query).sort("date", DESCENDING).limit(limit)
    results = [_serialize(doc) for doc in cursor]
    return {"count": len(results), "expenses": results}
 
 
@mcp.tool()
def get_expense_summary(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    group_by: str = "category",
) -> dict:
    """
    Get an aggregated summary of expenses (total spend grouped by category or month) and default value is "category".
 
    Args:
        start_date: YYYY-MM-DD, defaults to start of current month.
        end_date: YYYY-MM-DD, defaults to today.
        group_by: "category" or "month".
    """
    if group_by not in ("category", "month"):
        return {"error": "group_by must be 'category' or 'month'."}
 
    today = date_type.today()
    if not start_date:
        start_date = today.replace(day=1).isoformat()
    if not end_date:
        end_date = today.isoformat()
 
    match_stage = {
        "date": {
            "$gte": _parse_date(start_date),
            "$lte": _parse_date(end_date),
        }
    }
 
    if group_by == "category":
        group_field = "$category"
    else:
        group_field = {"$dateToString": {"format": "%Y-%m", "date": "$date"}}
 
    pipeline = [
        {"$match": match_stage},
        {"$group": {"_id": group_field, "total": {"$sum": "$amount"}, "count": {"$sum": 1}}},
        {"$sort": {"total": -1}},
    ]
 
    results = list(expenses.aggregate(pipeline))
    summary = [{"group": r["_id"], "total": r["total"], "count": r["count"]} for r in results]
    grand_total = sum(r["total"] for r in summary)
 
    return {
        "start_date": start_date,
        "end_date": end_date,
        "grand_total": grand_total,
        "breakdown": summary,
    }


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    mcp.run(transport="streamable-http", host="0.0.0.0", port=port)
       
