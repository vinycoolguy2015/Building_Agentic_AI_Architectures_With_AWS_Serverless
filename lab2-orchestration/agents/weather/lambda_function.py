"""
Weather Agent — Orchestration Pattern (Lab 2)

Built with the Strands SDK. Invoked by Step Functions to analyze
weather conditions. Returns structured JSON via ResultSelector.

Tools:
  get_weather_forecast   — retrieve weather data for a destination
  analyze_travel_risk    — assess risk level from conditions
  generate_recommendations — produce travel advice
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
def get_weather_forecast(destination: str, start_date: str, end_date: str) -> dict:
    """Get weather forecast for a destination during specific dates."""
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
    }


@tool
def analyze_travel_risk(conditions: str, precipitation_chance: str, temperature_high: int) -> dict:
    """Assess travel risk based on weather conditions."""
    risk_factors = []
    precip = int(precipitation_chance.replace("%", ""))

    if "thunderstorm" in conditions.lower() or "storm" in conditions.lower():
        risk_factors.append("Severe weather: thunderstorms expected")
    if precip > 60:
        risk_factors.append(f"High precipitation ({precipitation_chance})")
    if temperature_high > 95:
        risk_factors.append(f"Extreme heat ({temperature_high}°F)")

    if len(risk_factors) >= 2:
        risk_level = "HIGH"
    elif len(risk_factors) == 1:
        risk_level = "MEDIUM"
    else:
        risk_level = "LOW"

    return {"risk_level": risk_level, "risk_factors": risk_factors or ["No significant risks"]}


@tool
def generate_recommendations(risk_level: str, conditions: str, risk_factors: list) -> str:
    """Generate travel recommendations based on weather analysis."""
    if risk_level == "HIGH":
        return f"Caution advised: {', '.join(risk_factors)}. Consider alternative dates."
    elif risk_level == "MEDIUM":
        return f"Moderate conditions expected ({conditions}). Pack accordingly."
    return f"Favorable weather expected ({conditions}). Enjoy your trip!"


_agent = None

def _get_agent() -> Agent:
    global _agent
    if _agent is None:
        logger.info("Creating global weather agent instance (orchestration)")
        model = BedrockModel(
            model_id=MODEL_ID,
            region_name=os.environ.get("AWS_REGION", "us-east-1"),
        )
        _agent = Agent(
            model=model,
            tools=[get_weather_forecast, analyze_travel_risk, generate_recommendations],
            system_prompt=(
                "You are a Weather Agent. When given a destination and dates:\n"
                "1. Use get_weather_forecast to check conditions.\n"
                "2. Use analyze_travel_risk to assess the risk.\n"
                "3. Use generate_recommendations for travel advice.\n"
                "Summarize findings clearly."
            ),
        )
    return _agent


def lambda_handler(event, context):
    logger.info("Weather (orch) received: %s", json.dumps(event))

    destination = event.get("destination", "Unknown")
    travel_dates = event.get("travel_dates", {})
    start = travel_dates.get("departure", travel_dates.get("start", "2026-09-15"))
    end = travel_dates.get("return", travel_dates.get("end", "2026-09-20"))

    agent = _get_agent()
    prompt = (
        f"Analyze weather for {destination} from {start} to {end}.\n"
        "Use all three tools in sequence."
    )
    response = agent(prompt)
    logger.info("Weather result: %s", str(response)[:200])

    import hashlib
    seed = int(hashlib.md5(f"{destination}{start}".encode()).hexdigest()[:8], 16)
    conditions_map = {0: "Sunny", 1: "Partly Cloudy", 2: "Thunderstorms", 3: "Rainy", 4: "Hot and Humid"}
    condition = conditions_map[seed % 5]

    risk_factors = []
    if seed % 5 == 2:
        risk_factors.append("Thunderstorms")
    if seed % 5 == 4:
        risk_factors.append("Extreme heat")

    risk_level = "HIGH" if len(risk_factors) >= 1 and seed % 5 == 2 else ("MEDIUM" if risk_factors else "LOW")

    return {
        "statusCode": 200,
        "weather_analysis": str(response)[:300],
        "risk_level": risk_level,
        "conditions": condition,
        "recommendation": str(response)[:200],
    }
