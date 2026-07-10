from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from .models import TenantConfig

@api_view(["POST"])
@permission_classes([IsAuthenticated])
def submit_wizard(request):
    """
    Complete the onboarding wizard. Sets up the initial business profile
    and provisions the TenantConfig with standard defaults based on industry.
    """
    membership = request.user.memberships.first()
    if not membership:
        return Response({"error": "No tenant found"}, status=400)
    
    tenant = membership.tenant
    config, _ = TenantConfig.objects.get_or_create(tenant=tenant)
    
    industry = request.data.get("industry")
    business_name = request.data.get("business_name")
    agent_name = request.data.get("agent_name", "Hailey")
    
    config.business_name = business_name
    config.agent_name = agent_name
    
    if industry == "real_estate":
        config.agent_prompt = f"You are {agent_name}, an AI assistant for {business_name}, a real estate agency. Your goal is to qualify leads by asking about their budget, timeline, and pre-approval status before booking a property tour."
        config.welcome_greeting = f"Hi, this is {agent_name} calling on behalf of {business_name}. I saw you were looking at some properties online, do you have a few minutes to chat?"
    elif industry == "medical":
        config.agent_prompt = f"You are {agent_name}, a virtual receptionist for {business_name}. Your goal is to collect patient symptoms and book an appointment with a doctor."
        config.welcome_greeting = f"Hello, this is {agent_name} from {business_name}. How can I help you today?"
    else:
        config.agent_prompt = f"You are {agent_name}, a virtual assistant for {business_name}. Answer questions and book appointments."
        config.welcome_greeting = f"Hello, this is {agent_name} from {business_name}. How can I help you?"
        
    config.save()
    
    return Response({"message": "Onboarding complete", "config": {
        "business_name": config.business_name,
        "agent_name": config.agent_name,
        "agent_prompt": config.agent_prompt,
        "welcome_greeting": config.welcome_greeting
    }})
