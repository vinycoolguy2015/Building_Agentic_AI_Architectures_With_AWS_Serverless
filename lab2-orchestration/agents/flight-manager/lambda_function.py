"""
Flight Manager Agent — Orchestration Pattern (Lab 2)

Built with the Strands SDK. Invoked by Step Functions to search
flights. Returns structured JSON via ResultSelector.

Tools:
  search_flights     — find available flights for a route
  evaluate_options   — rank flights by price/preference
  check_availability — verify seat availability
"""

import json
import os
import logging

from strands import Agent, tool
from strands.models.bedrock import BedrockModel

logger = logging.getLogger()
logger.setLevel(logging.INFO)

MODEL_ID = os.environ.get("MODEL_ID", "amazon.nova-pro-v1:0")


@tool
def search_flights(
    origin: str,
    destination: str,
    departure_date: str,
    return_date: str,
    num_travelers: int,
    airline_preference: str,
) -> dict:
    """Search for available flights matching criteria."""
    import hashlib
    seed = int(hashlib.md5(f"{origin}{destination}{departure_date}".encode()).hexdigest()[:8], 16)

    airlines = ["American", "Delta", "United", "JetBlue", "Southwest"]
    flights = []
    for i in range(3):
        airline = airlines[(seed + i) % len(airlines)]
        base_price = 200 + ((seed + i * 137) % 400)
        flights.append({
            "airline": airline,
            "flight_number": f"{airline[:2].upper()}{100 + (seed + i) % 900}",
            "departure_time": f"{6 + ((seed + i) % 15):02d}:00",
            "duration_hours": 2 + (seed + i) % 5,
            "price_per_person": base_price,
            "total_price": base_price * num_travelers,
            "stops": (seed + i) % 2,
        })
    return {"flights": sorted(flights, key=lambda f: f["total_price"])}


@tool
def evaluate_options(flights: list, budget: float, airline_preference: str) -> dict:
    """Evaluate flight options against budget and preference."""
    within_budget = [f for f in flights if f["total_price"] <= budget]
    preferred = [f for f in within_budget if airline_preference.lower() in f["airline"].lower()]

    best = (preferred or within_budget or flights or [None])[0]
    return {
        "best_option": best,
        "within_budget": bool(best and best["total_price"] <= budget),
        "flights_found": len(flights),
    }


@tool
def check_availability(airline: str, flight_number: str, date: str) -> dict:
    """Check seat availability for a specific flight."""
    import hashlib
    seed = int(hashlib.md5(f"{flight_number}{date}".encode()).hexdigest()[:4], 16)
    seats = 2 + seed % 50
    return {
        "flight_number": flight_number,
        "seats_available": seats,
        "available": seats > 0,
    }


_agent = None

def _get_agent() -> Agent:
    global _agent
    if _agent is None:
        logger.info("Creating global flight manager agent instance (orchestration)")
        model = BedrockModel(
            model_id=MODEL_ID,
            region_name=os.environ.get("AWS_REGION", "us-east-1"),
        )
        _agent = Agent(
            model=model,
            tools=[search_flights, evaluate_options, check_availability],
            system_prompt=(
                "You are a Flight Manager Agent. When given travel details:\n"
                "1. Use search_flights to find options.\n"
                "2. Use evaluate_options to rank them against budget/preference.\n"
                "3. Optionally use check_availability for the best option.\n"
                "Report the results clearly."
            ),
        )
    return _agent


def lambda_handler(event, context):
    logger.info("Flight manager (orch) received: %s", json.dumps(event))

    origin = event.get("origin", "Unknown")
    destination = event.get("destination", "Unknown")
    travel_dates = event.get("travel_dates", {})
    budget = event.get("budget", 0)
    travelers = event.get("travelers", {})
    airline_pref = event.get("airline_preference", "any")

    num_travelers = travelers if isinstance(travelers, int) else (
        travelers.get("adults", 1) + travelers.get("children", 0)
    )
    start = travel_dates.get("departure", travel_dates.get("start", "2026-09-15"))
    end = travel_dates.get("return", travel_dates.get("end", "2026-09-20"))

    agent = _get_agent()
    prompt = (
        f"Search flights: {origin} → {destination}, {start} to {end}, "
        f"{num_travelers} travelers, budget ${budget}, prefer {airline_pref}.\n"
        "Use search_flights then evaluate_options."
    )
    response = agent(prompt)
    logger.info("Flight result: %s", str(response)[:200])

    import hashlib
    seed = int(hashlib.md5(f"{origin}{destination}{start}".encode()).hexdigest()[:8], 16)
    airlines = ["American", "Delta", "United", "JetBlue", "Southwest"]
    flights = []
    for i in range(3):
        airline = airlines[(seed + i) % len(airlines)]
        base_price = 200 + ((seed + i * 137) % 400)
        flights.append({
            "airline": airline,
            "flight_number": f"{airline[:2].upper()}{100 + (seed + i) % 900}",
            "price_per_person": base_price,
            "total_price": base_price * num_travelers,
        })
    flights.sort(key=lambda f: f["total_price"])
    best = flights[0] if flights else None
    within = bool(best and best["total_price"] <= budget)

    return {
        "statusCode": 200,
        "flights_found": len(flights),
        "flight_options": flights,
        "best_option": best,
        "within_budget": within,
    }
