"""
Flight Manager Agent — Choreography Pattern (Lab 1)

Built with the Strands SDK. Listens for DatesFinalized events,
searches flights, and publishes FlightSearchCompleted.

Tools:
  search_flights      — find available flights for a route
  evaluate_options    — rank flights by price/preference
  publish_event       — emit result event to EventBridge
"""

import json
import os
import logging

import boto3
from strands import Agent, tool
from strands.models.bedrock import BedrockModel

logger = logging.getLogger()
logger.setLevel(logging.INFO)

events_client = boto3.client("events", region_name=os.environ.get("AWS_REGION", "us-east-1"))

EVENT_BUS_NAME = os.environ["EVENT_BUS_NAME"]
SESSION_BUCKET = os.environ["SESSION_BUCKET"]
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
    """Search for available flights matching the given criteria.
    Returns a list of flight options with airline, price, and schedule."""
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
            "departure_time": f"{6 + ((seed + i) % 15):02d}:{['00','15','30','45'][(seed+i)%4]}",
            "arrival_time": f"{9 + ((seed + i) % 15):02d}:{['00','15','30','45'][(seed+i+2)%4]}",
            "duration_hours": 2 + (seed + i) % 5,
            "price_per_person": base_price,
            "total_price": base_price * num_travelers,
            "stops": (seed + i) % 2,
        })

    return {
        "origin": origin,
        "destination": destination,
        "flights": sorted(flights, key=lambda f: f["total_price"]),
    }


@tool
def evaluate_options(
    flights: list,
    budget: float,
    airline_preference: str,
) -> dict:
    """Evaluate flight options against budget and airline preference.
    Returns the best option and whether it's within budget."""
    within_budget = [f for f in flights if f["total_price"] <= budget]
    preferred = [f for f in within_budget if airline_preference.lower() in f["airline"].lower()]

    if preferred:
        best = preferred[0]
    elif within_budget:
        best = within_budget[0]
    elif flights:
        best = flights[0]
    else:
        return {"best_option": None, "within_budget": False, "flights_found": 0}

    return {
        "best_option": best,
        "within_budget": best["total_price"] <= budget,
        "flights_found": len(flights),
    }


@tool
def publish_event(event_source: str, detail_type: str, detail_json: str) -> str:
    """Publish an event to Amazon EventBridge."""
    events_client.put_events(Entries=[{
        "Source": event_source,
        "DetailType": detail_type,
        "Detail": detail_json,
        "EventBusName": EVENT_BUS_NAME,
    }])
    logger.info("Published %s event", detail_type)
    return f"Event {detail_type} published successfully"


_agent = None

def _get_agent() -> Agent:
    global _agent
    if _agent is None:
        logger.info("Creating global flight manager agent instance")
        model = BedrockModel(
            model_id=MODEL_ID,
            region_name=os.environ.get("AWS_REGION", "us-east-1"),
        )
        _agent = Agent(
            model=model,
            tools=[search_flights, evaluate_options, publish_event],
            system_prompt=(
                "You are a Flight Manager Agent for travel planning. Your job:\n"
                "1. Use search_flights to find available flights for the route.\n"
                "2. Use evaluate_options to rank flights against budget/preference.\n"
                "3. Use publish_event to emit a 'FlightSearchCompleted' event "
                "(source='workshop.flight-manager-agent') with bookingID, origin, "
                "destination, flight_options, best_option, within_budget, and "
                "flights_found.\n"
                "Always include the bookingID in the event detail."
            ),
        )
    return _agent


def lambda_handler(event, context):
    logger.info("Flight manager received event: %s", json.dumps(event))

    detail = event.get("detail", {})
    booking_id = detail.get("bookingID")
    origin = detail.get("origin", "Unknown")
    destination = detail.get("destination", "Unknown")
    travel_dates = detail.get("travel_dates", {})
    budget = detail.get("budget", 0)
    travelers = detail.get("travelers", 1)
    airline_pref = detail.get("airline_preference", "any")

    if isinstance(travelers, dict):
        num_travelers = travelers.get("adults", 1) + travelers.get("children", 0)
    else:
        num_travelers = travelers

    start = travel_dates.get("start", travel_dates.get("departure", "2026-09-20"))
    end = travel_dates.get("end", travel_dates.get("return", "2026-09-23"))

    agent = _get_agent()

    prompt = (
        f"Search flights for bookingID: {booking_id}\n"
        f"Route: {origin} → {destination}\n"
        f"Dates: {start} to {end}\n"
        f"Travelers: {num_travelers}, Budget: ${budget} total\n"
        f"Airline preference: {airline_pref}\n\n"
        "1. Use search_flights with these details.\n"
        "2. Use evaluate_options to find the best match for budget and preference.\n"
        "3. Use publish_event to emit 'FlightSearchCompleted' "
        "(source='workshop.flight-manager-agent') with all results and the bookingID."
    )

    response = agent(prompt)
    logger.info("[reason] bookingID=%s flight_response=%s", booking_id, str(response)[:200])

    return {"statusCode": 200, "body": "OK"}
