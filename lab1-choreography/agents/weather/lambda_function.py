"""
Weather Agent — Choreography Pattern (Lab 1)

Built with the Strands SDK. Listens for DatesFinalized events,
analyzes weather conditions, and publishes WeatherAnalysisCompleted.

Tools:
  get_weather_forecast   — retrieve weather data for a destination
  analyze_travel_risk    — assess risk level from weather conditions
  publish_event          — emit result event to EventBridge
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
s3 = boto3.client("s3")

EVENT_BUS_NAME = os.environ["EVENT_BUS_NAME"]
SESSION_BUCKET = os.environ["SESSION_BUCKET"]
MODEL_ID = os.environ.get("MODEL_ID", "amazon.nova-pro-v1:0")


@tool
def get_weather_forecast(destination: str, start_date: str, end_date: str) -> dict:
    """Get weather forecast for a destination during specific dates.
    Returns temperature range, conditions, and precipitation chance."""
    import hashlib
    seed = int(hashlib.md5(f"{destination}{start_date}".encode()).hexdigest()[:8], 16)

    conditions_map = {
        0: ("Sunny", 85, 95, 10),
        1: ("Partly Cloudy", 78, 88, 25),
        2: ("Thunderstorms", 75, 85, 80),
        3: ("Rainy", 70, 80, 65),
        4: ("Hot and Humid", 88, 98, 40),
    }
    idx = seed % 5
    condition, low, high, precip = conditions_map[idx]

    return {
        "destination": destination,
        "dates": {"start": start_date, "end": end_date},
        "temperature_range_f": {"low": low, "high": high},
        "conditions": condition,
        "precipitation_chance": f"{precip}%",
        "humidity": f"{50 + (seed % 40)}%",
    }


@tool
def analyze_travel_risk(
    conditions: str,
    precipitation_chance: str,
    temperature_high: int,
) -> dict:
    """Assess travel risk based on weather conditions.
    Returns risk_level (LOW/MEDIUM/HIGH) and risk_factors."""
    risk_factors = []
    precip = int(precipitation_chance.replace("%", ""))

    if "thunderstorm" in conditions.lower() or "storm" in conditions.lower():
        risk_factors.append("Severe weather: thunderstorms expected")
    if precip > 60:
        risk_factors.append(f"High precipitation chance ({precipitation_chance})")
    if temperature_high > 95:
        risk_factors.append(f"Extreme heat ({temperature_high}°F)")

    if len(risk_factors) >= 2:
        risk_level = "HIGH"
    elif len(risk_factors) == 1:
        risk_level = "MEDIUM"
    else:
        risk_level = "LOW"

    return {
        "risk_level": risk_level,
        "risk_factors": risk_factors if risk_factors else ["No significant risks identified"],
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
        logger.info("Creating global weather agent instance")
        model = BedrockModel(
            model_id=MODEL_ID,
            region_name=os.environ.get("AWS_REGION", "us-east-1"),
        )
        _agent = Agent(
            model=model,
            tools=[get_weather_forecast, analyze_travel_risk, publish_event],
            system_prompt=(
                "You are a Weather Agent for travel planning. Your job:\n"
                "1. Use get_weather_forecast to check conditions at the destination.\n"
                "2. Use analyze_travel_risk to assess the risk level.\n"
                "3. Use publish_event to emit a 'WeatherAnalysisCompleted' event "
                "(source='workshop.weather-agent') with bookingID, destination, "
                "risk_level, conditions, temperature_range, risk_factors, and "
                "a recommendation string.\n"
                "Always include the bookingID in the event detail."
            ),
        )
    return _agent


def lambda_handler(event, context):
    logger.info("Weather agent received event: %s", json.dumps(event))

    detail = event.get("detail", {})
    booking_id = detail.get("bookingID")
    destination = detail.get("destination", "Unknown")
    travel_dates = detail.get("travel_dates", {})

    start = travel_dates.get("start", travel_dates.get("departure", "2026-09-20"))
    end = travel_dates.get("end", travel_dates.get("return", "2026-09-23"))

    agent = _get_agent()

    prompt = (
        f"Analyze weather for bookingID: {booking_id}\n"
        f"Destination: {destination}\n"
        f"Travel dates: {start} to {end}\n\n"
        "1. Use get_weather_forecast for this destination and dates.\n"
        "2. Use analyze_travel_risk with the forecast results.\n"
        "3. Use publish_event to emit 'WeatherAnalysisCompleted' "
        "(source='workshop.weather-agent') with all weather data and the bookingID."
    )

    response = agent(prompt)
    logger.info("[reason] bookingID=%s weather_response=%s", booking_id, str(response)[:200])

    return {"statusCode": 200, "body": "OK"}
