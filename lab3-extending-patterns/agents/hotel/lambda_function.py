"""
Hotel Recommendation Agent — Extending Multi-Agent Patterns (Lab 3)

Built with the Strands SDK. Demonstrates adding a new agent to the
choreography (Lab 1) without modifying any existing agents.

Listens for FinalBookingCompleted events, then:
  1. Uses find_hotels to search a dummy hotel database.
  2. Uses send_email to send a humorous email via SNS.
  3. Publishes HotelRecommendationsReady event.

Tools:
  find_hotels   — search hotel database by destination and budget
  send_email    — send a hotel recommendation email via SNS
  publish_event — emit event to EventBridge
"""

import json
import os
import logging
import math

import boto3
from strands import Agent, tool
from strands.models.bedrock import BedrockModel

logger = logging.getLogger()
logger.setLevel(logging.INFO)

events_client = boto3.client("events", region_name=os.environ.get("AWS_REGION", "us-east-1"))
sns_client = boto3.client("sns", region_name=os.environ.get("AWS_REGION", "us-east-1"))

EVENT_BUS_NAME = os.environ["EVENT_BUS_NAME"]
SESSION_BUCKET = os.environ["SESSION_BUCKET"]
SNS_TOPIC_ARN = os.environ["SNS_TOPIC_ARN"]
MODEL_ID = os.environ.get("MODEL_ID", "amazon.nova-pro-v1:0")

HOTEL_DATABASE = {
    "Miami": [
        {"name": "Hampton Inn Miami Beach", "price_per_night": 150, "rating": 4.0, "amenities": ["pool", "wifi", "breakfast"]},
        {"name": "Budget Inn South Beach", "price_per_night": 80, "rating": 3.5, "amenities": ["wifi", "parking"]},
        {"name": "The Fontainebleau", "price_per_night": 350, "rating": 4.8, "amenities": ["pool", "spa", "gym", "restaurant", "wifi"]},
        {"name": "Seaside Hostel", "price_per_night": 45, "rating": 3.0, "amenities": ["wifi", "shared kitchen"]},
    ],
    "New York": [
        {"name": "The Pod Hotel", "price_per_night": 120, "rating": 3.8, "amenities": ["wifi", "rooftop bar"]},
        {"name": "Holiday Inn Manhattan", "price_per_night": 180, "rating": 3.9, "amenities": ["wifi", "gym", "restaurant"]},
        {"name": "The Plaza", "price_per_night": 500, "rating": 4.9, "amenities": ["spa", "gym", "concierge", "restaurant", "wifi"]},
    ],
    "Los Angeles": [
        {"name": "Hollywood Inn Express", "price_per_night": 100, "rating": 3.6, "amenities": ["wifi", "parking", "pool"]},
        {"name": "Santa Monica Suites", "price_per_night": 220, "rating": 4.3, "amenities": ["pool", "gym", "beach access", "wifi"]},
        {"name": "Downtown LA Budget Stay", "price_per_night": 65, "rating": 3.2, "amenities": ["wifi"]},
    ],
    "default": [
        {"name": "Comfort Inn & Suites", "price_per_night": 110, "rating": 3.7, "amenities": ["wifi", "breakfast", "parking"]},
        {"name": "Budget Express Hotel", "price_per_night": 70, "rating": 3.3, "amenities": ["wifi"]},
    ],
}


@tool
def find_hotels(destination: str, max_price_per_night: float) -> list:
    """Search for hotels in a city within a nightly budget.
    Returns matching hotels from the database with name, price, rating, amenities."""
    city_key = "default"
    for known_city in HOTEL_DATABASE:
        if known_city != "default" and known_city.lower() in destination.lower():
            city_key = known_city
            break

    hotels = HOTEL_DATABASE[city_key]
    if max_price_per_night > 0:
        hotels = [h for h in hotels if h["price_per_night"] <= max_price_per_night]

    return hotels if hotels else HOTEL_DATABASE[city_key]


@tool
def send_email(subject: str, body: str) -> str:
    """Send a hotel recommendation email to the traveler via Amazon SNS.
    Make the email funny, entertaining, and full of puns!"""
    sns_client.publish(
        TopicArn=SNS_TOPIC_ARN,
        Subject=subject[:100],
        Message=body,
    )
    logger.info("Email sent via SNS: %s", subject)
    return "Email sent successfully!"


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
        logger.info("Creating global hotel agent instance")
        model = BedrockModel(
            model_id=MODEL_ID,
            region_name=os.environ.get("AWS_REGION", "us-east-1"),
        )
        _agent = Agent(
            model=model,
            tools=[find_hotels, send_email, publish_event],
            system_prompt=(
                "You are a hilarious Hotel Recommendation Agent! Your job:\n"
                "1. Use find_hotels to get hotel options for the destination.\n"
                "2. Use send_email to send a FUNNY, pun-filled email about the "
                "hotel options. Include hotel names, prices, ratings, and amenities. "
                "Be creative and entertaining — use humor, wordplay, and personality!\n"
                "3. Use publish_event to emit 'HotelRecommendationsReady' "
                "(source='workshop.hotel-agent') with bookingID and destination.\n"
                "Make travelers laugh while helping them find great hotels!"
            ),
        )
    return _agent


def lambda_handler(event, context):
    logger.info("Hotel agent received event: %s", json.dumps(event))

    detail = event.get("detail", {})
    booking_id = detail.get("bookingID", "unknown")
    destination = detail.get("destination", "Unknown")
    budget = detail.get("budget", 0)
    travelers = detail.get("travelers", 1)
    travel_dates = detail.get("travel_dates", {})

    if isinstance(travelers, dict):
        num_travelers = travelers.get("adults", 1) + travelers.get("children", 0)
    else:
        num_travelers = travelers

    start = travel_dates.get("start", travel_dates.get("departure", ""))
    end = travel_dates.get("end", travel_dates.get("return", ""))

    nights = 3
    if start and end:
        try:
            from datetime import datetime
            d1 = datetime.strptime(start, "%Y-%m-%d")
            d2 = datetime.strptime(end, "%Y-%m-%d")
            nights = max(1, (d2 - d1).days)
        except ValueError:
            pass

    max_per_night = math.floor(budget / nights) if budget and nights else 200

    agent = _get_agent()

    prompt = (
        f"A traveler just booked flights to {destination}! (bookingID: {booking_id})\n"
        f"Budget: ${budget} total for {nights} nights "
        f"(about ${max_per_night}/night) for {num_travelers} traveler(s).\n\n"
        f"1. Use find_hotels for '{destination}' with max_price_per_night={max_per_night}.\n"
        "2. Use send_email to send them a hilarious email about their hotel options.\n"
        f"3. Use publish_event to emit 'HotelRecommendationsReady' "
        f"(source='workshop.hotel-agent') with bookingID='{booking_id}' and "
        f"destination='{destination}'."
    )

    response = agent(prompt)
    logger.info("[reason] bookingID=%s hotel_response=%s", booking_id, str(response)[:200])

    return {"statusCode": 200, "body": "Hotel recommendations sent"}
