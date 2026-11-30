"""
AERIVA AI — LangGraph & Groq AI Food Agent
Dynamically analyzes, guesses, and estimates calories and nutritional data for any food using LangGraph and Groq API.
Does not rely on static calorie tables.
"""

import os
import json
import re
import base64
from typing import TypedDict, List, Dict, Any, Optional
from pathlib import Path
from dotenv import load_dotenv

# Load .env from project root
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

from langgraph.graph import StateGraph, START, END

# In-memory query cache for instant autocomplete responses
_AI_SUGGESTIONS_CACHE: Dict[str, List[Dict[str, Any]]] = {}
_AI_CALORIE_CACHE: Dict[str, Dict[str, Any]] = {}


def get_groq_llm(model: str = "openai/gpt-oss-120b", temperature: float = 0.1):
    """Initializes ChatGroq using the user-provided GROQ_API_KEY with high token ceiling for big meals."""
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        return None

    try:
        from langchain_groq import ChatGroq
        return ChatGroq(
            model=model,
            temperature=temperature,
            groq_api_key=api_key,
            max_tokens=3500,
            timeout=35
        )
    except Exception as e:
        print("Failed to initialize ChatGroq:", e)
        return None


def resilient_json_parse(text: str) -> Dict[str, Any]:
    """Robust multi-pass JSON extractor that survives markdown, trailing commas, comments, and unescaped newlines."""
    if not text:
        return {}
    clean = str(text).strip()

    # Strip code fences if present
    clean = re.sub(r"^```(?:json)?\s*", "", clean)
    clean = re.sub(r"\s*```$", "", clean)

    # Extract outermost JSON object if surrounded by prose
    match = re.search(r"(\{.*\})", clean, re.DOTALL)
    if match:
        clean = match.group(1).strip()

    # Attempt 1: direct parse
    try:
        return json.loads(clean)
    except Exception:
        pass

    # Attempt 2: strip trailing commas before } or ]
    clean_no_trailing = re.sub(r",\s*([\]\}])", r"\1", clean)
    try:
        return json.loads(clean_no_trailing)
    except Exception:
        pass

    # Attempt 3: fix unescaped newlines and tabs within JSON string values
    def sanitize_strings(s: str) -> str:
        result = []
        in_string = False
        escape = False
        for ch in s:
            if ch == "\\" and not escape:
                escape = True
                result.append(ch)
            elif ch == "\"" and not escape:
                in_string = not in_string
                result.append(ch)
            elif ch == "\n" and in_string:
                result.append("\\n")
            elif ch == "\r" and in_string:
                result.append("\\r")
            elif ch == "\t" and in_string:
                result.append("\\t")
            else:
                if escape:
                    escape = False
                result.append(ch)
        return "".join(result)

    sanitized = sanitize_strings(clean_no_trailing)
    try:
        return json.loads(sanitized)
    except Exception:
        pass

    # Attempt 4: try finding any valid JSON block inside
    try:
        for sub in re.finditer(r"\{(?:[^{}]|(?R))*\}", sanitized):
            try:
                return json.loads(sub.group(0))
            except Exception:
                continue
    except Exception:
        pass

    return {}



# =====================================================================
# LANGGRAPH STATE DEFINITION
# =====================================================================

class FoodAgentState(TypedDict, total=False):
    food_name: str
    quantity: float
    is_skipped: bool
    ai_raw_response: str
    parsed_food_name: str
    items_breakdown: List[Dict[str, Any]]
    serving_description: str
    calories_per_unit: float
    total_calories: float
    protein_g: float
    carbs_g: float
    fat_g: float
    category: str
    is_junk: bool
    healthy_swap: str
    explanation: str
    confidence: str
    error: Optional[str]


# =====================================================================
# LANGGRAPH NODES
# =====================================================================

def validate_input_node(state: FoodAgentState) -> Dict[str, Any]:
    """Validates food name, quantity, and checks for skipped meal."""
    raw_name = str(state.get("food_name", "")).strip()
    qty = max(0.1, float(state.get("quantity", 1.0)))

    if not raw_name:
        return {
            "is_skipped": False,
            "error": "Food name cannot be empty.",
            "total_calories": 0.0,
            "explanation": "No food specified."
        }

    if "skip" in raw_name.lower():
        return {
            "food_name": raw_name,
            "quantity": qty,
            "is_skipped": True,
            "parsed_food_name": raw_name.title(),
            "serving_description": "Meal skipped",
            "calories_per_unit": 0.0,
            "total_calories": 0.0,
            "category": "Skipped",
            "is_junk": False,
            "healthy_swap": "",
            "explanation": "Meal recorded as skipped (0 kcal).",
            "confidence": "high"
        }

    return {
        "food_name": raw_name,
        "quantity": qty,
        "is_skipped": False
    }


def groq_food_agent_node(state: FoodAgentState) -> Dict[str, Any]:
    """Calls Groq LLM to dynamically guess, deconstruct big meals, and estimate accurate calories and macros."""
    if state.get("is_skipped") or state.get("error"):
        return state

    food = state["food_name"]
    qty = state["quantity"]

    # Check cache first
    cache_key = f"{food.lower().strip()}_{qty}"
    if cache_key in _AI_CALORIE_CACHE:
        return _AI_CALORIE_CACHE[cache_key]

    llm = get_groq_llm(model="openai/gpt-oss-120b", temperature=0.1)
    if not llm:
        # If user hasn't set GROQ_API_KEY or key is invalid, fallback cleanly
        return heuristic_ai_estimate(food, qty, note="Groq API key not set in .env")

    system_prompt = (
        "You are an expert AI Indian and global culinary nutritionist and portion estimation master.\n"
        "Analyze the provided food item or meal description and its quantity.\n\n"
        "### CRITICAL RULE FOR BIG / COMPOSITE MEALS, THALIS, COMBOS & FEASTS:\n"
        "1. If the input contains a composite meal, thali, combo, platter, buffet, multi-item order, or multiple dishes "
        "(e.g. 'South Indian Thali with 2 pooris, rice, dal, paneer curry, curd, and gulab jamun' or '3 rotis, chicken curry, dal and rice' or 'Burger with large fries and soda'):\n"
        "   - You MUST identify and itemize EVERY individual dish, side, bread, curry, sweet, or drink into the `items_breakdown` list.\n"
        "   - Provide realistic portions for each component (e.g. '2 pooris', '1 cup rice (150g)', '1 bowl dal (150g)').\n"
        "   - Assign realistic individual calories to each component.\n"
        "   - The `total_calories` MUST equal the mathematical sum of all components in `items_breakdown` multiplied by the overall quantity.\n"
        "2. NUTRITIONAL REFERENCE BENCHMARKS (DO NOT UNDERESTIMATE):\n"
        "   - 1 Phulka / Plain Roti (35-40g): 85-95 kcal | 3g P, 17g C, 1g F\n"
        "   - 1 Poori (fried): 140-160 kcal | 3g P, 17g C, 8g F\n"
        "   - 1 Bhatura: 280-310 kcal | 6g P, 38g C, 12g F\n"
        "   - 1 Butter Naan: 290-330 kcal | 7g P, 44g C, 10g F\n"
        "   - 1 Paratha (plain griddle): 230-260 kcal | 5g P, 30g C, 10g F\n"
        "   - 1 cup Steamed White Rice (150-160g cooked): 200-210 kcal | 4g P, 44g C, 0.5g F\n"
        "   - 1 cup Jeera Rice / Pulao: 240-270 kcal | 5g P, 45g C, 6g F\n"
        "   - 1 plate Biryani (300-350g): 450-600 kcal | 18-24g P, 55g C, 18g F\n"
        "   - 1 bowl Dal Tadka / Yellow Dal (150g): 130-160 kcal | 8g P, 20g C, 3.5g F\n"
        "   - 1 bowl Dal Makhani (rich butter/cream, 150g): 220-270 kcal | 9g P, 22g C, 14g F\n"
        "   - 1 bowl Sambar (150g): 100-130 kcal | 5g P, 16g C, 2.5g F\n"
        "   - 1 bowl Paneer Curry / Butter Masala (150g): 250-320 kcal | 12g P, 10g C, 20g F\n"
        "   - 1 bowl Chicken Curry (150g): 240-300 kcal | 25g P, 8g C, 16g F\n"
        "   - 1 bowl Mutton / Lamb Curry (150g): 300-380 kcal | 24g P, 6g C, 24g F\n"
        "   - 1 bowl Curd / Plain Dahi (100g): 60-75 kcal | 4g P, 5g C, 4g F\n"
        "   - 1 bowl Raita (120g): 70-90 kcal | 4g P, 6g C, 4g F\n"
        "   - 1 piece Gulab Jamun: 140-170 kcal | 3g P, 26g C, 6g F\n"
        "   - 1 piece Rasgulla: 120-140 kcal | 4g P, 24g C, 2g F\n"
        "   - South Indian Thali (full meal): 950-1300 kcal total\n"
        "   - North Indian Thali (full meal): 1000-1450 kcal total\n"
        "   - Fast food combo (burger + medium fries + soft drink): 900-1200 kcal total\n"
        "3. Output strictly valid JSON with no markdown and no extra text:\n"
        "{\n"
        '  "parsed_food_name": "Standard food or meal name",\n'
        '  "items_breakdown": [\n'
        '    {"item_name": "Component name", "portion": "quantity/grams", "calories": 250}\n'
        '  ],\n'
        '  "serving_description": "Detailed portion summary",\n'
        '  "calories_per_unit": 1100,\n'
        '  "total_calories": 1100,\n'
        '  "protein_g": 35.0,\n'
        '  "carbs_g": 140.0,\n'
        '  "fat_g": 38.0,\n'
        '  "category": "e.g. South Indian Thali, North Indian Main Course, Combo Meal, etc.",\n'
        '  "is_junk": false,\n'
        '  "healthy_swap": "Actionable healthier alternative or portion advice",\n'
        '  "explanation": "Nutritional summary explaining the total calculation"\n'
        "}"
    )

    user_prompt = f"Food item or meal: '{food}' | Overall Quantity: {qty}"

    try:
        response = llm.invoke([
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ])
        content = response.content.strip()

        data = resilient_json_parse(content)
        if not data:
            raise ValueError(f"Could not parse JSON from LLM: {content[:100]}")

        # Parse items breakdown if provided
        items_breakdown = []
        raw_items = data.get("items_breakdown")
        if isinstance(raw_items, list):
            for itm in raw_items:
                if isinstance(itm, dict):
                    i_name = str(itm.get("item_name") or itm.get("name") or "").strip()
                    i_portion = str(itm.get("portion") or itm.get("quantity") or "1 serving").strip()
                    try:
                        i_cal = round(float(itm.get("calories") or 0.0), 1)
                    except Exception:
                        i_cal = 0.0
                    if i_name:
                        items_breakdown.append({
                            "item_name": i_name,
                            "portion": i_portion,
                            "calories": i_cal
                        })

        cals_unit = float(data.get("calories_per_unit", 0.0))
        total_cals = float(data.get("total_calories", 0.0))

        # Reconcile total with sum of breakdown items if multi-component
        if items_breakdown:
            breakdown_sum = sum(it.get("calories", 0.0) for it in items_breakdown)
            if breakdown_sum > 0:
                if total_cals <= 0 or (total_cals < breakdown_sum * 0.75):
                    total_cals = breakdown_sum * qty
                if cals_unit <= 0 or (cals_unit < breakdown_sum * 0.75):
                    cals_unit = breakdown_sum

        if total_cals <= 0 and cals_unit > 0:
            total_cals = round(cals_unit * qty, 1)
        elif total_cals > 0 and cals_unit <= 0:
            cals_unit = round(total_cals / max(0.1, qty), 1)
        elif total_cals <= 0 and cals_unit <= 0:
            total_cals = 250.0
            cals_unit = 250.0

        result = {
            "parsed_food_name": str(data.get("parsed_food_name", food.title())),
            "items_breakdown": items_breakdown,
            "serving_description": str(data.get("serving_description", f"{qty} serving")),
            "calories_per_unit": round(cals_unit, 1),
            "total_calories": round(total_cals, 1),
            "protein_g": round(float(data.get("protein_g", 0.0)), 1),
            "carbs_g": round(float(data.get("carbs_g", 0.0)), 1),
            "fat_g": round(float(data.get("fat_g", 0.0)), 1),
            "category": str(data.get("category", "General Food")),
            "is_junk": bool(data.get("is_junk", False)),
            "healthy_swap": str(data.get("healthy_swap", "")),
            "explanation": str(data.get("explanation", f"AI estimated based on {food}")),
            "confidence": "high (Groq AI)"
        }

        # Cache valid result
        _AI_CALORIE_CACHE[cache_key] = result
        return result

    except Exception as e:
        print("Groq Food Agent invocation error:", e)
        return heuristic_ai_estimate(food, qty, note=f"Groq API call error: {str(e)[:50]}")


def _parse_heuristic_component(text: str) -> Dict[str, Any]:
    """Helper to parse a single dish/component into accurate portion, calories and macros."""
    t = text.strip().lower()
    qty = 1.0

    # Match leading quantity e.g. "2 pooris", "3 rotis", "200g rice", "1/2 cup"
    qty_match = re.match(r"^(\d+(?:\.\d+)?)\s*(?:x\s*)?(.*)", t)
    if qty_match:
        try:
            qty = float(qty_match.group(1))
            t = qty_match.group(2).strip()
        except Exception:
            pass

    cal_unit = 180.0
    p = 5.0
    c = 25.0
    f = 5.0
    clean_name = text.strip().title() or "Food Item"

    if any(k in t for k in ["poori", "puri"]):
        cal_unit, p, c, f = 150.0, 3.2, 17.0, 8.0
        clean_name = f"{int(qty)} Pooris" if qty > 1 else "Poori"
    elif any(k in t for k in ["bhatura", "bhature"]):
        cal_unit, p, c, f = 295.0, 6.0, 38.0, 13.0
        clean_name = f"{int(qty)} Bhaturas" if qty > 1 else "Bhatura"
    elif any(k in t for k in ["roti", "chapati", "phulka"]):
        cal_unit, p, c, f = 88.0, 3.1, 17.5, 0.9
        clean_name = f"{int(qty)} Rotis" if qty > 1 else "Roti"
    elif any(k in t for k in ["naan", "kulcha"]):
        cal_unit, p, c, f = 290.0, 7.5, 43.0, 9.5
        clean_name = f"{int(qty)} Naans" if qty > 1 else "Butter Naan"
    elif any(k in t for k in ["paratha", "parotta"]):
        cal_unit, p, c, f = 245.0, 5.0, 32.0, 11.0
        clean_name = f"{int(qty)} Parathas" if qty > 1 else "Paratha"
    elif any(k in t for k in ["biryani"]):
        cal_unit, p, c, f = 500.0, 20.0, 58.0, 19.0
        clean_name = "Biryani Portion"
    elif any(k in t for k in ["fried rice", "pulao", "jeera rice"]):
        cal_unit, p, c, f = 250.0, 5.0, 45.0, 6.0
        clean_name = "Rice Dish"
    elif any(k in t for k in ["rice", "chawal", "sadam"]):
        cal_unit, p, c, f = 205.0, 4.2, 44.5, 0.5
        clean_name = "Steamed Rice (1 cup)"
    elif any(k in t for k in ["dal", "sambar", "rasam"]):
        cal_unit, p, c, f = 150.0, 8.0, 20.0, 3.5
        clean_name = "Dal / Sambar (1 bowl)"
    elif any(k in t for k in ["paneer", "cottage cheese"]):
        cal_unit, p, c, f = 285.0, 13.0, 11.0, 21.0
        clean_name = "Paneer Curry (1 bowl)"
    elif any(k in t for k in ["chicken", "murgh"]):
        cal_unit, p, c, f = 280.0, 26.0, 8.0, 15.0
        clean_name = "Chicken Curry (1 bowl)"
    elif any(k in t for k in ["mutton", "lamb", "goat"]):
        cal_unit, p, c, f = 340.0, 24.0, 6.0, 24.0
        clean_name = "Mutton Curry (1 bowl)"
    elif any(k in t for k in ["curd", "dahi", "yogurt", "raita"]):
        cal_unit, p, c, f = 75.0, 4.0, 5.5, 3.8
        clean_name = "Curd / Raita (1 bowl)"
    elif any(k in t for k in ["jamun", "sweet", "halwa", "rasgulla", "kheer", "dessert", "laddu", "ladoo"]):
        cal_unit, p, c, f = 160.0, 3.0, 27.0, 5.5
        clean_name = "Indian Sweet"
    elif any(k in t for k in ["egg", "boiled egg"]):
        cal_unit, p, c, f = 75.0, 6.3, 0.6, 5.2
        clean_name = f"{int(qty)} Boiled Eggs" if qty > 1 else "Boiled Egg"
    elif any(k in t for k in ["salad", "cucumber", "onion", "papad"]):
        cal_unit, p, c, f = 45.0, 1.5, 7.0, 1.0
        clean_name = "Salad / Papad"
    elif any(k in t for k in ["fries", "french fries"]):
        cal_unit, p, c, f = 330.0, 3.8, 44.0, 16.0
        clean_name = "French Fries"
    elif any(k in t for k in ["burger"]):
        cal_unit, p, c, f = 460.0, 19.0, 42.0, 24.0
        clean_name = "Burger"
    elif any(k in t for k in ["pizza"]):
        cal_unit, p, c, f = 285.0, 12.0, 33.0, 11.5
        clean_name = "Pizza Slice"
    elif any(k in t for k in ["coke", "pepsi", "soda", "cold drink"]):
        cal_unit, p, c, f = 140.0, 0.0, 35.0, 0.0
        clean_name = "Soft Drink"

    total_c = round(cal_unit * qty, 1)
    return {
        "item_name": clean_name,
        "portion": f"{qty:g} portion" if qty != 1 else "1 serving",
        "calories": total_c,
        "protein": round(p * qty, 1),
        "carbs": round(c * qty, 1),
        "fat": round(f * qty, 1)
    }


def heuristic_ai_estimate(food: str, qty: float, note: str = "") -> Dict[str, Any]:
    """Smart fallback estimator that accurately decomposes composite meals, thalis, combos, and feasts."""
    clean = food.lower().strip()

    # Detect if input is a composite / multi-item meal
    is_composite = (
        any(k in clean for k in ["thali", "combo", "buffet", "platter", "feast", "bhojanam", "meal"]) or
        "," in clean or " with " in clean or " and " in clean or " + " in clean or " & " in clean
    )

    items_breakdown = []

    if is_composite:
        # Check for generic South / North Indian Thali without itemized text
        if "south indian thali" in clean and not any(k in clean for k in ["with", ",", "+"]):
            items_breakdown = [
                {"item_name": "2 Pooris", "portion": "2 pieces", "calories": 300.0, "protein": 6.4, "carbs": 34.0, "fat": 16.0},
                {"item_name": "Steamed Rice", "portion": "1 cup (160g)", "calories": 205.0, "protein": 4.2, "carbs": 44.5, "fat": 0.5},
                {"item_name": "Sambar & Rasam", "portion": "1 bowl (150g)", "calories": 130.0, "protein": 5.0, "carbs": 18.0, "fat": 3.0},
                {"item_name": "Vegetable Curry", "portion": "1 bowl (150g)", "calories": 160.0, "protein": 4.0, "carbs": 14.0, "fat": 9.0},
                {"item_name": "Curd (Dahi)", "portion": "1 small cup (100g)", "calories": 70.0, "protein": 3.5, "carbs": 5.0, "fat": 3.5},
                {"item_name": "Gulab Jamun", "portion": "1 piece", "calories": 150.0, "protein": 3.0, "carbs": 26.0, "fat": 5.0}
            ]
        elif "north indian thali" in clean and not any(k in clean for k in ["with", ",", "+"]):
            items_breakdown = [
                {"item_name": "2 Butter Rotis", "portion": "2 rotis", "calories": 210.0, "protein": 6.2, "carbs": 35.0, "fat": 4.5},
                {"item_name": "Paneer Butter Masala", "portion": "1 bowl (150g)", "calories": 280.0, "protein": 12.0, "carbs": 10.0, "fat": 21.0},
                {"item_name": "Dal Makhani", "portion": "1 bowl (150g)", "calories": 240.0, "protein": 9.0, "carbs": 22.0, "fat": 12.0},
                {"item_name": "Jeera Rice", "portion": "1 cup (150g)", "calories": 230.0, "protein": 4.5, "carbs": 42.0, "fat": 5.0},
                {"item_name": "Boondi Raita", "portion": "1 bowl (120g)", "calories": 90.0, "protein": 4.0, "carbs": 8.0, "fat": 4.5},
                {"item_name": "Gulab Jamun", "portion": "1 piece", "calories": 150.0, "protein": 3.0, "carbs": 26.0, "fat": 5.0}
            ]
        else:
            # Split by delimiters
            raw_parts = re.split(r",\s*|\s+with\s+|\s+and\s+|\s*\+\s*|\s*&\s*", clean, flags=re.IGNORECASE)
            for part in raw_parts:
                p_clean = part.strip()
                if not p_clean or p_clean in ["a", "an", "the"]:
                    continue
                # If part is just "south indian thali" prefix, include base if needed
                if p_clean in ["south indian thali", "north indian thali", "thali", "buffet", "combo", "meal"]:
                    continue
                parsed_c = _parse_heuristic_component(p_clean)
                items_breakdown.append(parsed_c)

    # If breakdown successfully assembled
    if items_breakdown and len(items_breakdown) > 1:
        total_cal_unit = sum(it["calories"] for it in items_breakdown)
        total_p = sum(it.get("protein", 0.0) for it in items_breakdown)
        total_c = sum(it.get("carbs", 0.0) for it in items_breakdown)
        total_f = sum(it.get("fat", 0.0) for it in items_breakdown)
        total_cal = round(total_cal_unit * qty, 1)

        clean_breakdown = [
            {"item_name": it["item_name"], "portion": it["portion"], "calories": round(it["calories"], 1)}
            for it in items_breakdown
        ]

        return {
            "parsed_food_name": food.title(),
            "items_breakdown": clean_breakdown,
            "serving_description": f"{qty:g} composite meal ({len(items_breakdown)} items itemized)",
            "calories_per_unit": round(total_cal_unit, 1),
            "total_calories": total_cal,
            "protein_g": round(total_p * qty, 1),
            "carbs_g": round(total_c * qty, 1),
            "fat_g": round(total_f * qty, 1),
            "category": "Composite Meal / Thali",
            "is_junk": False,
            "healthy_swap": "Opt for steamed rice over fried breads and replace sweets with fresh fruits.",
            "explanation": f"AI estimated by decomposing {len(items_breakdown)} meal items ({note})",
            "confidence": "heuristic breakdown"
        }

    # Single-item fallback estimation
    single = _parse_heuristic_component(food)
    total_cal = round(single["calories"] * qty, 1)

    return {
        "parsed_food_name": food.title(),
        "items_breakdown": [],
        "serving_description": f"{qty:g} serving",
        "calories_per_unit": single["calories"],
        "total_calories": total_cal,
        "protein_g": round(single.get("protein", total_cal * 0.05) * qty, 1),
        "carbs_g": round(single.get("carbs", total_cal * 0.15) * qty, 1),
        "fat_g": round(single.get("fat", total_cal * 0.04) * qty, 1),
        "category": "Indian Cuisine",
        "is_junk": False,
        "healthy_swap": "",
        "explanation": f"AI estimation ({note})",
        "confidence": "heuristic fallback"
    }


def format_response_node(state: FoodAgentState) -> Dict[str, Any]:
    """Ensures numeric calories and clean payload structure."""
    state["total_calories"] = round(float(state.get("total_calories", 0.0)), 1)
    return state


# =====================================================================
# BUILD & COMPILE LANGGRAPH
# =====================================================================

food_graph_builder = StateGraph(FoodAgentState)

food_graph_builder.add_node("validate_input", validate_input_node)
food_graph_builder.add_node("groq_food_agent", groq_food_agent_node)
food_graph_builder.add_node("format_response", format_response_node)

food_graph_builder.add_edge(START, "validate_input")
food_graph_builder.add_edge("validate_input", "groq_food_agent")
food_graph_builder.add_edge("groq_food_agent", "format_response")
food_graph_builder.add_edge("format_response", END)

food_graph = food_graph_builder.compile()


def calculate_food_calories_langgraph(food_name: str, quantity: float = 1.0) -> Dict[str, Any]:
    """Entry point invoking the LangGraph Food Agent."""
    result = food_graph.invoke({
        "food_name": food_name,
        "quantity": quantity
    })

    return {
        "food_name": result.get("parsed_food_name") or food_name,
        "items_breakdown": result.get("items_breakdown", []),
        "quantity": result.get("quantity", quantity),
        "calories": result.get("total_calories", 0.0),
        "calories_per_unit": result.get("calories_per_unit", 0.0),
        "serving_description": result.get("serving_description", ""),
        "category": result.get("category", "Indian Food"),
        "macros": {
            "protein": result.get("protein_g", 0.0),
            "carbs": result.get("carbs_g", 0.0),
            "fat": result.get("fat_g", 0.0)
        },
        "is_junk": result.get("is_junk", False),
        "healthy_swap": result.get("healthy_swap", ""),
        "explanation": result.get("explanation", ""),
        "confidence": result.get("confidence", "AI")
    }


# =====================================================================
# AI AUTOCOMPLETE & DYNAMIC GUESSING (GROQ POWERED)
# =====================================================================

def guess_food_suggestions_langgraph(query: str, limit: int = 6) -> List[Dict[str, Any]]:
    """
    Dynamically guesses matching Indian food dishes on the fly using Groq API.
    Does NOT use a static stored database.
    """
    q = query.strip().lower()
    if not q:
        # Default smart staples
        q = "popular indian breakfast and dinner"

    # Check cache
    if q in _AI_SUGGESTIONS_CACHE:
        return _AI_SUGGESTIONS_CACHE[q][:limit]

    llm = get_groq_llm(model="openai/gpt-oss-120b", temperature=0.1)
    if not llm:
        # Fast fallback guesses when API key is not yet set
        fallbacks = [
            {"name": f"{query.title()} Masala", "calories": 240, "portion": "1 bowl (150g)", "category": "Curries"},
            {"name": f"{query.title()} Dosa", "calories": 220, "portion": "1 medium dosa", "category": "South Indian"},
            {"name": f"{query.title()} Biryani", "calories": 360, "portion": "1 plate", "category": "Rice & Biryani"},
            {"name": f"{query.title()} Paratha", "calories": 280, "portion": "1 piece", "category": "Breads & Rotis"},
            {"name": f"{query.title()} Curry", "calories": 250, "portion": "1 bowl", "category": "Curries"}
        ]
        return fallbacks[:limit]

    prompt = (
        f"The user is typing in a search box: '{query}'. "
        "Predict and guess 5 to 6 popular Indian dishes they might be typing (covering South/North/Street Indian foods). "
        "For each dish, provide: name, typical calories per standard serving, portion description, and category. "
        "Return ONLY a valid JSON array of objects with keys: name, calories, portion, category. "
        "No explanation, no markdown backticks."
    )

    try:
        res = llm.invoke(prompt)
        text = res.content.strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text)

        items = json.loads(text)
        if isinstance(items, list):
            cleaned = []
            for it in items:
                if isinstance(it, dict) and "name" in it:
                    cleaned.append({
                        "name": str(it.get("name")),
                        "calories": round(float(it.get("calories", 200))),
                        "portion": str(it.get("portion", "1 serving")),
                        "category": str(it.get("category", "Indian Food"))
                    })
            if cleaned:
                _AI_SUGGESTIONS_CACHE[q] = cleaned
                return cleaned[:limit]

    except Exception as e:
        print("Groq guess suggestions error:", e)

    return [
        {"name": f"{query.title()}", "calories": 200, "portion": "1 serving", "category": "Indian Cuisine"}
    ]


# =====================================================================
# AI FOOD IMAGE VISION IDENTIFICATION (GROQ QWEN MULTIMODAL)
# =====================================================================

def analyze_food_image_langgraph(image_bytes: bytes, mime_type: str = "image/jpeg") -> Dict[str, Any]:
    """
    Analyzes an uploaded food image using Groq's multimodal vision model (qwen/qwen3.8-27b).
    Identifies:
    - What food dish it is
    - Estimated quantity / portion size (e.g. 2 pieces, 1 bowl, 1 plate)
    - Calories per unit and total estimated calories
    - Macronutrients (protein, carbs, fat)
    - Detailed visual description of what is on the plate
    """
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        raise ValueError("GROQ_API_KEY not configured in .env file.")

    from groq import Groq
    import io
    from PIL import Image

    client = Groq(api_key=api_key)

    # Ensure image has valid dimensions (at least 64px, at most 1024px) for Qwen Vision
    try:
        pil_img = Image.open(io.BytesIO(image_bytes))
        if pil_img.mode in ("RGBA", "P"):
            pil_img = pil_img.convert("RGB")
        w, h = pil_img.size
        if max(w, h) > 1024:
            pil_img.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        elif min(w, h) < 64:
            pil_img = pil_img.resize((max(128, w * 2), max(128, h * 2)))

        buf = io.BytesIO()
        pil_img.save(buf, format="JPEG", quality=85)
        clean_bytes = buf.getvalue()
        mime_type = "image/jpeg"
    except Exception as img_err:
        print("Image preprocessing note:", img_err)
        clean_bytes = image_bytes

    # Encode image to base64
    b64_str = base64.b64encode(clean_bytes).decode("utf-8")
    data_url = f"data:{mime_type};base64,{b64_str}"

    system_instruction = (
        "You are a Michelin-grade culinary computer vision specialist and master Indian & global food expert.\n"
        "Examine the food image closely with meticulous precision. Follow these strict visual discrimination rules:\n\n"
        "### 1. BREAD & CARBOHYDRATE DISCRIMINATION (CRITICAL):\n"
        "- **POORI / PURI**: Golden-yellow or golden-brown, circular, thin, puffed with fried blisters/bubbles, deep-fried in oil/ghee. "
        "If you see circular deep-fried puffed blistered breads, they are POORI / PURI (or BHATURA if very large/leavened). "
        "NEVER classify deep-fried puffy breads as paratha, roti, or chapati!\n"
        "- **BHATURA / BHATURE**: Large, puffy, leavened deep-fried bread, oval or large round, thick, traditionally paired with dark Chole.\n"
        "- **PARATHA / ALOO PARATHA**: Griddle-cooked (tawa) flatbread with browned circular spots, layered or stuffed texture. "
        "Aloo Paratha clearly shows potato/spice stuffing inside a flat griddle-roasted wheat bread, NOT a deep-fried puffed oil bubble!\n"
        "- **ROTI / PHULKA / CHAPATI**: Thin unleavened flatbread roasted dry on a tawa with light brown charred spots, no oil fry.\n"
        "- **NAAN / KULCHA**: Teardrop or oval leavened flatbread with charred tandoor blisters.\n"
        "- **DOSA**: Thin, crispy golden-brown crepe rolled or folded into a cylinder, cone, or triangle.\n"
        "- **IDLI / VADA**: Steamed white spongy rice cakes (Idli) or golden donut-shaped savory lentil fritters (Medu Vada).\n"
        "- **PAV / BUN**: Soft leavened fluffy dinner rolls (for Pav Bhaji, Vada Pav) or sesame burger buns.\n\n"
        "### 2. CURRIES, GRAVIES & SIDES:\n"
        "- **CHANA MASALA / CHOLE**: Chickpeas in spiced reddish-brown or yellow-brown gravy, often garnished with green chilies/ginger/coriander.\n"
        "- **ALOO BHAJI / SABZI**: Potatoes cooked dry or in a spiced yellow turmeric gravy, often with mustard seeds.\n"
        "- **DAL TADKA / DAL MAKHANI / RAJMA**: Lentil stews (yellow dal, black dal with kidney beans, or red kidney beans).\n"
        "- **SOOJI HALWA / SHEERA**: Semolina sweet pudding with ghee and cardamom, served in firm/grainy scoops or mounds on the plate. "
        "DO NOT mistake solid sweet halwa scoops for liquid raita!\n"
        "- **RAITA**: Liquid/creamy yogurt in a bowl or cup, NOT dry grainy solid mounds.\n\n"
        "### 3. RICE, CURD, GRAINS & CONDIMENTS:\n"
        "- **CURD RICE / DADDOJANAM / THAYIR SADAM WITH PICKLE (ACHAR)**: Creamy white mixture of soft mashed rice and curd/yogurt, often with tempering (mustard seeds, curry leaves) and commonly topped or served with spicy dark-red/brown mango/lemon pickle (Achar), podi, or chutney. If you see white creamy rice/curd with a reddish-brown pickle dollop in the center, classify it as Curd Rice with Pickle (Thayir Sadam) or Dahi Chawal with Achar.\n"
        "- **DAHI / CURD / YOGURT WITH JAGGERY OR CHUTNEY**: Plain thick white curd/yogurt topped with dark jaggery lump, date paste, or sweet/tangy chutney.\n"
        "- **BIRYANI / PULAO / FRIED RICE**: Spiced basmati rice with meat or vegetables, yellow/orange spices, whole spices.\n"
        "- **KHICHDI / PONGAL**: Soft porridge of rice and lentils, seasoned with cumin, black pepper, and ghee.\n"
        "- **POHA / UPMA**: Flattened rice with turmeric and peanuts, or roasted semolina with vegetables and mustard seeds.\n\n"
        "### 4. CLASSIC COMBINATIONS:\n"
        "- **Curd Rice with Pickle**: Curd Rice + spicy Mango/Lime Pickle (Achar).\n"
        "- **Poori Chana with Halwa** (or Halwa Poori): Poori + Chana Masala + Sooji Halwa.\n"
        "- **Chole Bhature**: Large puffed Bhatura + spicy Chole.\n"
        "- **Poori Bhaji**: Poori + spiced Aloo potato curry.\n"
        "- **Idli Vada Sambar**: Steamed idlis, crispy medu vada, vegetable lentil stew, and coconut chutney.\n"
        "- **Pav Bhaji**: Buttered pav bread rolls + thick vegetable mash gravy.\n"
        "- **Burger & Sides**: Patty, bun, sauce, fries, ketchup.\n\n"
        "### 5. MULTI-ITEM ANALYSIS:\n"
        "Detect every individual food component on the plate (e.g., bread, curry, sweet/side). "
        "Provide an accurate composite dish name, as well as an `items_breakdown` list specifying each item.\n\n"
        "Output strictly valid JSON with no markdown:\n"
        "{\n"
        '  "food_name": "Accurate Canonical Dish Name (e.g. Poori Chana with Halwa, Chicken Biryani, Masala Dosa)",\n'
        '  "items_breakdown": [\n'
        '    {"item_name": "Poori", "portion": "3 pieces", "calories": 540},\n'
        '    {"item_name": "Chana Masala", "portion": "1 bowl (approx 200g)", "calories": 250},\n'
        '    {"item_name": "Sooji Halwa", "portion": "2 scoops", "calories": 350}\n'
        '  ],\n'
        '  "portion_description": "Detailed description of all items and portions visible",\n'
        '  "quantity": 1.0,\n'
        '  "calories_per_unit": 1140,\n'
        '  "total_calories": 1140,\n'
        '  "protein_g": 22.0,\n'
        '  "carbs_g": 145.0,\n'
        '  "fat_g": 48.0,\n'
        '  "category": "Indian Breakfast / Thali",\n'
        '  "is_junk": false,\n'
        '  "healthy_swap": "Actionable swap or portion advice",\n'
        '  "visual_explanation": "Detailed step-by-step culinary explanation of visual traits (bread texture, cooking method, sides)"\n'
        "}"
    )

    try:
        response = client.chat.completions.create(
            model="qwen/qwen3.8-27b",
            messages=[
                {"role": "system", "content": system_instruction},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Identify every food item on this plate with exact precision, distinguishing cooking methods and specific bread/curry/sweet types. Return JSON only."},
                        {"type": "image_url", "image_url": {"url": data_url}}
                    ]
                }
            ],
            max_tokens=2500,
            temperature=0.1,
            timeout=35.0
        )

        content = response.choices[0].message.content.strip()
        data = resilient_json_parse(content)
        if not data:
            # Fallback regex extraction
            json_match = re.search(r"\{.*\}", content, re.DOTALL)
            if json_match:
                data = json.loads(json_match.group(0))
            else:
                data = {}

        # Flexible extraction of fields
        food_name = str(data.get("food_name") or data.get("dish_name") or data.get("name") or "Identified Dish")

        # Quantity parsing
        raw_qty = data.get("quantity", 1.0)
        if isinstance(raw_qty, (int, float)):
            qty = max(0.1, float(raw_qty))
        else:
            qty_match = re.search(r"(\d+(?:\.\d+)?)", str(raw_qty))
            qty = float(qty_match.group(1)) if qty_match else 1.0

        # Calorie parsing
        raw_total_cal = data.get("total_calories") or data.get("calories") or 0.0
        cal_unit = float(data.get("calories_per_unit") or 0.0)
        try:
            total_cal = float(raw_total_cal)
        except Exception:
            total_cal = 0.0

        portion_desc = str(data.get("portion_description") or data.get("portion") or f"{qty} serving")
        explanation = str(data.get("visual_explanation") or data.get("description") or f"Identified as {food_name} via Groq Vision AI")

        # Parse granular item breakdown if multi-component meal (e.g. Poori + Chana + Halwa)
        items_breakdown = []
        raw_items = data.get("items_breakdown")
        if isinstance(raw_items, list):
            for itm in raw_items:
                if isinstance(itm, dict):
                    i_name = str(itm.get("item_name") or itm.get("name") or "").strip()
                    i_portion = str(itm.get("portion") or itm.get("quantity") or "1 serving").strip()
                    try:
                        i_cal = round(float(itm.get("calories") or 0.0), 1)
                    except Exception:
                        i_cal = 0.0
                    if i_name:
                        items_breakdown.append({
                            "item_name": i_name,
                            "portion": i_portion,
                            "calories": i_cal
                        })

        if (total_cal <= 0 or total_cal is None) and items_breakdown:
            breakdown_sum = sum(itm.get("calories", 0.0) for itm in items_breakdown)
            if breakdown_sum > 0:
                total_cal = breakdown_sum
                cal_unit = total_cal / qty
        elif total_cal <= 0 and cal_unit > 0:
            total_cal = cal_unit * qty
        elif total_cal > 0 and cal_unit <= 0:
            cal_unit = total_cal / qty
        elif total_cal <= 0 and cal_unit <= 0:
            total_cal = 280.0
            cal_unit = 280.0

        return {
            "food_name": food_name,
            "items_breakdown": items_breakdown,
            "portion_description": portion_desc,
            "quantity": round(qty, 2),
            "calories": round(total_cal, 1),
            "total_calories": round(total_cal, 1),
            "calories_per_unit": round(cal_unit, 1),
            "macros": {
                "protein": float(data.get("protein_g", data.get("protein", 0.0))),
                "carbs": float(data.get("carbs_g", data.get("carbs", 0.0))),
                "fat": float(data.get("fat_g", data.get("fat", 0.0)))
            },
            "category": str(data.get("category", "Main Course")),
            "is_junk": bool(data.get("is_junk", False)),
            "healthy_swap": str(data.get("healthy_swap", "")),
            "explanation": explanation,
            "confidence": "high (Groq Vision AI)"
        }

    except Exception as e:
        print("Groq Vision analysis error:", e)
        raise ValueError(f"Could not analyze food image: {str(e)}")

