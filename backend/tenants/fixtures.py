"""
Industry Templates for 1-click tenant onboarding (Phase 5).
"""

INDUSTRY_TEMPLATES = {
    "real_estate": {
        "name": "Real Estate Starter",
        "primary_color": "#2563EB",
        "welcome_greeting": "Hi {name}, this is Sarah with the real estate team. Is now a good time for a quick chat?",
        "prompts": [
            {
                "name": "Real Estate Buyer Qualify",
                "content": "You are a friendly real estate assistant. Qualify the lead on timeline, budget, and location. Your goal is to book a consultation.",
                "weight": 100,
            }
        ]
    },
    "mortgage": {
        "name": "Mortgage Broker",
        "primary_color": "#16A34A",
        "welcome_greeting": "Hi {name}, this is Michael from the mortgage team. Just following up on your recent inquiry. Are you free for a second?",
        "prompts": [
            {
                "name": "Mortgage Pre-Approval",
                "content": "You are a mortgage assistant. Qualify the lead on their current interest rate, estimated home value, and current loan balance.",
                "weight": 100,
            }
        ]
    },
    "clinic": {
        "name": "Medical Clinic",
        "primary_color": "#0284C7",
        "welcome_greeting": "Hi {name}, this is Jessica from the clinic. I saw you requested an appointment. Can we chat briefly?",
        "prompts": [
            {
                "name": "Clinic Booking",
                "content": "You are a medical receptionist. Gather their symptoms briefly, verify if they have insurance, and get them booked.",
                "weight": 100,
            }
        ]
    }
}
