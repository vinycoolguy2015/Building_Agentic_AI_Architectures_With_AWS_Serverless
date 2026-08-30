"""
Planner Agent — Orchestration Pattern (Lab 2)

Built with the Strands SDK. Invoked by Step Functions with an
explicit "action" parameter:
  - "extract"            → validate and extract trip details
  - "analyze_and_decide" → aggregate weather + flight data, decide
  - "finalize_booking"   → complete booking after human approval

Tools:
  extract_travel_details — parse the incoming request
  analyze_and_decide     — evaluate data and choose outcome
  finalize_booking       — generate booking confirmation

Returns structured JSON that Step Functions reads via ResultSelector.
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
def extract_travel_details(
    origin: str,
    destination: str,
    travel_dates: dict,
    travelers: dict,
    budget: float,
    airline_preference: str,
    interests: list,
) -> dict:
    """Extract and validate travel request details. Returns structured trip data."""
    return {
        "origin": origin,
        "destination": destination,
        "travel_dates": travel_dates,
        "travelers": travelers,
        "budget": budget,
        "airline_preference": airline_preference,
        "interests": interests,
        "valid": True,
    }


@tool
def analyze_and_decide(
    weather_risk: str,
    within_budget: bool,
    weather_summary: str,
    flight_summary: str,
) -> dict:
    """Analyze weather risk and flight data to make a booking decision.
    Returns 'booked' or 'needs_human_review' with reason."""
    if weather_risk.upper() == "LOW" and within_budget:
        return {
            "decision": "booked",
            "reason": f"Low weather risk and flights within budget. {flight_summary}",
        }
    reasons = []
    if weather_risk.upper() in ("HIGH", "MEDIUM"):
        reasons.append(f"Weather risk is {weather_risk}: {weather_summary}")
    if not within_budget:
        reasons.append("No suitable flights within budget")
    return {
        "decision": "needs_human_review",
        "reason": "; ".join(reasons),
    }


@tool
def finalize_booking(booking_id: str, approved_by: str, reason: str) -> dict:
    """Generate a final booking confirmation after human approval."""
    return {
        "confirmation_id": f"CONF-{booking_id}",
        "status": "confirmed",
        "approved_by": approved_by,
        "summary": f"Booking {booking_id} confirmed. {reason}",
    }


_agent = None

def _get_agent() -> Agent:
    global _agent
    if _agent is None:
        logger.info("Creating global planner agent instance (orchestration)")
        model = BedrockModel(
            model_id=MODEL_ID,
            region_name=os.environ.get("AWS_REGION", "us-east-1"),
        )
        _agent = Agent(
            model=model,
            tools=[extract_travel_details, analyze_and_decide, finalize_booking],
            system_prompt=(
                "You are a travel Planner Agent in an orchestrated workflow. "
                "You will receive an 'action' telling you what to do:\n"
                "- 'extract': Use extract_travel_details to validate the request.\n"
                "- 'analyze_and_decide': Use analyze_and_decide with weather/flight data.\n"
                "- 'finalize_booking': Use finalize_booking after human approval.\n"
                "Always return your tool's result directly."
            ),
        )
    return _agent


def _handle_extract(event: dict) -> dict:
    agent = _get_agent()
    prompt = (
        f"Action: extract. Validate this travel request:\n"
        f"{json.dumps(event, indent=2)}\n\n"
        "Use extract_travel_details with the request fields."
    )
    response = agent(prompt)
    logger.info("Extract response: %s", str(response)[:200])

    return {
        "statusCode": 200,
        "extractedData": {
            "origin": event.get("origin"),
            "destination": event.get("destination"),
            "travel_dates": event.get("travel_dates"),
            "travelers": event.get("travelers"),
            "budget": event.get("budget"),
        },
        "confidence": "high",
        "ready_for_coordination": True,
    }


def _handle_analyze(event: dict) -> dict:
    agent = _get_agent()
    weather = event.get("weather_data", {})
    flights = event.get("flight_data", {})

    prompt = (
        f"Action: analyze_and_decide.\n"
        f"Booking: {event.get('origin')} → {event.get('destination')}, "
        f"budget ${event.get('budget')}\n"
        f"Weather risk_level: {weather.get('risk_level', 'UNKNOWN')}\n"
        f"Weather conditions: {weather.get('conditions', 'unknown')}\n"
        f"Flights within_budget: {flights.get('within_budget', False)}\n"
        f"Best flight: {json.dumps(flights.get('best_option', {}))}\n\n"
        "Use analyze_and_decide with this data."
    )
    response = agent(prompt)
    logger.info("Decision response: %s", str(response)[:200])

    risk = weather.get("risk_level", "MEDIUM")
    budget_ok = flights.get("within_budget", False)
    if risk.upper() == "LOW" and budget_ok:
        decision = "booked"
    else:
        decision = "needs_human_review"

    return {
        "statusCode": 200,
        "decision": decision,
        "decision_reason": f"Weather: {risk}, Budget OK: {budget_ok}",
        "booking_status": "confirmed" if decision == "booked" else "pending_review",
        "booking_confirmation": {
            "confirmation_id": f"CONF-{event.get('bookingID', 'UNKNOWN')}",
            "summary": str(response)[:300],
        } if decision == "booked" else None,
        "message": str(response)[:300],
    }


def _handle_finalize(event: dict) -> dict:
    agent = _get_agent()
    human = event.get("human_approval", {})

    prompt = (
        f"Action: finalize_booking.\n"
        f"Booking {event.get('bookingID')} approved by "
        f"{human.get('approved_by', 'unknown')}.\n"
        f"Reason: {human.get('reason', 'Approved')}\n\n"
        "Use finalize_booking to generate confirmation."
    )
    response = agent(prompt)
    logger.info("Finalize response: %s", str(response)[:200])

    return {
        "statusCode": 200,
        "booking_status": "confirmed",
        "booking_confirmation": {
            "confirmation_id": f"CONF-{event.get('bookingID', 'UNKNOWN')}",
            "summary": str(response)[:300],
        },
        "message": "Booking finalized after human approval",
    }


def lambda_handler(event, context):
    logger.info("Planner (orch) received: %s", json.dumps(event))
    action = event.get("action", "extract")

    if action == "extract":
        return _handle_extract(event)
    elif action == "analyze_and_decide":
        return _handle_analyze(event)
    elif action == "finalize_booking":
        return _handle_finalize(event)
    else:
        return {
            "statusCode": 400,
            "decision": "error",
            "decision_reason": f"Unknown action: {action}",
            "booking_status": "error",
            "booking_confirmation": None,
            "message": f"Unknown action: {action}",
        }
