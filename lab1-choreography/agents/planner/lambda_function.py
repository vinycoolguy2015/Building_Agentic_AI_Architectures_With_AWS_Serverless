"""
Planner Agent — Choreography Pattern (Lab 1)

Built with the Strands SDK. Handles three event types:
  - TravelRequestSubmitted  → extract details, publish DatesFinalized
  - WeatherAnalysisCompleted / FlightSearchCompleted → aggregate, decide
  - HumanApprovalDecision   → finalize or reject booking

Tools:
  extract_travel_details  — parse and validate the incoming request
  publish_event           — emit an event to EventBridge
  analyze_and_decide      — evaluate weather + flight data, decide outcome

Session state is persisted in S3 via Strands S3SessionManager.
"""

import json
import os
import logging

import boto3
from strands import Agent, tool
from strands.models.bedrock import BedrockModel
from strands.session.s3_session_manager import S3SessionManager

logger = logging.getLogger()
logger.setLevel(logging.INFO)

events_client = boto3.client("events", region_name=os.environ.get("AWS_REGION", "us-east-1"))
s3 = boto3.client("s3")

EVENT_BUS_NAME = os.environ["EVENT_BUS_NAME"]
SESSION_BUCKET = os.environ["SESSION_BUCKET"]
MODEL_ID = os.environ.get("MODEL_ID", "amazon.nova-pro-v1:0")

# ── Tools ────────────────────────────────────────────────────────────────────

@tool
def extract_travel_details(
    origin: str,
    destination: str,
    travel_dates: dict,
    travelers: int,
    budget: float,
    airline_preference: str,
    interests: list,
) -> dict:
    """Extract and validate travel request details.
    Returns the validated trip data as a structured dictionary."""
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
def publish_event(event_source: str, detail_type: str, detail_json: str) -> str:
    """Publish an event to Amazon EventBridge.
    event_source: e.g. 'workshop.planner-agent'
    detail_type: e.g. 'DatesFinalized'
    detail_json: JSON string of the event detail payload"""
    events_client.put_events(Entries=[{
        "Source": event_source,
        "DetailType": detail_type,
        "Detail": detail_json,
        "EventBusName": EVENT_BUS_NAME,
    }])
    logger.info("Published %s event", detail_type)
    return f"Event {detail_type} published successfully"


@tool
def analyze_and_decide(
    booking_id: str,
    weather_risk: str,
    within_budget: bool,
    weather_summary: str,
    flight_summary: str,
) -> dict:
    """Analyze weather risk and flight availability to make a booking decision.
    Returns decision: 'approved' or 'needs_human_review' with reason."""
    if weather_risk.upper() == "LOW" and within_budget:
        return {
            "decision": "approved",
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


# ── Session helpers ──────────────────────────────────────────────────────────

def _get_session(booking_id: str) -> dict:
    key = f"sessions/{booking_id}/state.json"
    try:
        obj = s3.get_object(Bucket=SESSION_BUCKET, Key=key)
        return json.loads(obj["Body"].read().decode())
    except s3.exceptions.NoSuchKey:
        return {}


def _save_session(booking_id: str, state: dict):
    key = f"sessions/{booking_id}/state.json"
    s3.put_object(
        Bucket=SESSION_BUCKET, Key=key,
        Body=json.dumps(state), ContentType="application/json",
    )


# ── Agent singleton (re-used across warm Lambda invocations) ─────────────────

_agent = None

def _get_agent(booking_id: str) -> Agent:
    global _agent
    if _agent is None:
        logger.info("Creating global planner agent instance")
        model = BedrockModel(
            model_id=MODEL_ID,
            region_name=os.environ.get("AWS_REGION", "us-east-1"),
        )
        _agent = Agent(
            model=model,
            tools=[extract_travel_details, publish_event, analyze_and_decide],
            system_prompt=(
                "You are a travel planning agent (Planner). Your responsibilities:\n"
                "1. When receiving a new travel request, use extract_travel_details to "
                "validate it, then use publish_event to emit a 'DatesFinalized' event "
                "with source 'workshop.planner-agent'.\n"
                "2. When receiving weather and flight results, use analyze_and_decide "
                "to make a booking decision, then use publish_event to emit either "
                "'BookingFinalized' + 'FinalBookingCompleted' (if approved) or "
                "'HumanReviewRequired' (if needs review).\n"
                "3. When receiving a human approval, use publish_event to emit "
                "'FinalBookingCompleted' (if approved) or 'BookingRejected' (if rejected).\n"
                "Always include bookingID in every event detail payload."
            ),
        )
    return _agent


# ── Event handlers ───────────────────────────────────────────────────────────

def _handle_travel_request(detail: dict):
    booking_id = detail["bookingID"]
    logger.info("[event] bookingID=%s planner agent received TravelRequestSubmitted", booking_id)

    agent = _get_agent(booking_id)

    state = {
        "bookingID": booking_id,
        "status": "processing",
        "request": detail,
        "weather_result": None,
        "flight_result": None,
    }
    _save_session(booking_id, state)

    prompt = (
        f"Process this new travel request. bookingID: {booking_id}\n"
        f"Request details: {json.dumps(detail, indent=2)}\n\n"
        "1. Use extract_travel_details to validate the request.\n"
        "2. Then use publish_event with source='workshop.planner-agent', "
        "detail_type='DatesFinalized', and include all trip details plus bookingID "
        "in the detail_json."
    )

    response = agent(prompt)
    logger.info("[reason] bookingID=%s agent_response=%s", booking_id, str(response)[:200])

    state["status"] = "dates_finalized"
    _save_session(booking_id, state)


def _handle_agent_result(detail: dict, result_key: str):
    booking_id = detail["bookingID"]
    logger.info("[event] bookingID=%s received %s", booking_id, result_key)

    state = _get_session(booking_id)
    state[result_key] = detail
    _save_session(booking_id, state)

    if state.get("weather_result") and state.get("flight_result"):
        _make_booking_decision(state)


def _make_booking_decision(state: dict):
    booking_id = state["bookingID"]
    logger.info("[event] bookingID=%s both results received, making decision", booking_id)

    agent = _get_agent(booking_id)
    weather = state["weather_result"]
    flights = state["flight_result"]
    request = state.get("request", {})

    prompt = (
        f"Make a booking decision for bookingID: {booking_id}\n\n"
        f"Original request: {json.dumps(request, indent=2)}\n\n"
        f"Weather analysis: {json.dumps(weather, indent=2)}\n\n"
        f"Flight results: {json.dumps(flights, indent=2)}\n\n"
        "1. Use analyze_and_decide with the weather risk_level, whether flights "
        "are within_budget, and summaries.\n"
        "2. If decision is 'approved': use publish_event twice — first emit "
        "'BookingFinalized' then 'FinalBookingCompleted' (source='workshop.planner-agent'). "
        "Include bookingID, origin, destination, travel_dates, budget, travelers.\n"
        "3. If decision is 'needs_human_review': use publish_event to emit "
        "'HumanReviewRequired' with bookingID, reason, and summaries."
    )

    response = agent(prompt)
    logger.info("[reason] bookingID=%s decision=%s", booking_id, str(response)[:200])

    state["status"] = "decided"
    _save_session(booking_id, state)


def _handle_human_decision(detail: dict):
    booking_id = detail["bookingID"]
    decision = detail.get("decision", "rejected")
    logger.info("[event] bookingID=%s human decision: %s", booking_id, decision)

    state = _get_session(booking_id)
    if not state:
        logger.error("No session found for booking %s", booking_id)
        return

    agent = _get_agent(booking_id)
    request = state.get("request", {})

    if decision == "approved":
        prompt = (
            f"Human reviewer approved booking {booking_id}.\n"
            f"Reviewer: {detail.get('reviewer', 'unknown')}\n"
            f"Notes: {detail.get('notes', 'None')}\n"
            f"Original request: {json.dumps(request, indent=2)}\n\n"
            "Use publish_event to emit 'FinalBookingCompleted' with "
            "source='workshop.planner-agent'. Include bookingID, origin, "
            "destination, travel_dates, budget, travelers, and approved_by."
        )
        state["status"] = "booked"
    else:
        prompt = (
            f"Human reviewer rejected booking {booking_id}.\n"
            f"Reason: {detail.get('notes', 'Rejected by reviewer')}\n\n"
            "Use publish_event to emit 'BookingRejected' with "
            "source='workshop.planner-agent'. Include bookingID and reason."
        )
        state["status"] = "rejected"

    response = agent(prompt)
    logger.info("[reason] bookingID=%s finalization=%s", booking_id, str(response)[:200])
    _save_session(booking_id, state)


# ── Lambda entry point ───────────────────────────────────────────────────────

def lambda_handler(event, context):
    logger.info("Planner received event: %s", json.dumps(event))

    detail_type = event.get("detail-type", "")
    detail = event.get("detail", {})

    if detail_type == "TravelRequestSubmitted":
        _handle_travel_request(detail)
    elif detail_type == "WeatherAnalysisCompleted":
        _handle_agent_result(detail, "weather_result")
    elif detail_type == "FlightSearchCompleted":
        _handle_agent_result(detail, "flight_result")
    elif detail_type == "HumanApprovalDecision":
        _handle_human_decision(detail)
    else:
        logger.warning("Unknown event type: %s", detail_type)

    return {"statusCode": 200, "body": "OK"}
